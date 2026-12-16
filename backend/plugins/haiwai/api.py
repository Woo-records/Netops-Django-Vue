"""海外开通：给指定 AD 账号加入海外 VPN 安全组，并可同步 aTrust 权限。

- 新增/开通：输入域账号 → 后端到域控按 sAMAccountName 查 DN →
  加入配置的海外 VPN 安全组（AD_OVERSEAS_VPN_GROUP）→ 记录结果；
- 同步 aTrust：触发目录同步，把组权限下发。
列表页从域控拉取该组成员同步到本地表，展示当前拥有该组的用户。
"""
from django.conf import settings
from django.core.cache import cache
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action

from core.atrust_sync import sync_all
from core.exceptions import BizError
from core.ldap_sync import add_user_to_group, fetch_entries, find_user, remove_user_from_group
from plugins.aduser_mgt.sync import _last_logon
from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.haiwai.models import HaiWaiUser

GROUP_SYNC_CACHE_KEY = "haiwai_group_synced"


def overseas_group_dn():
    return getattr(settings, "AD_OVERSEAS_VPN_GROUP", "") or ""


def overseas_group_name():
    return overseas_group_dn().split(",")[0].replace("CN=", "")


def sync_group_members():
    """把域控海外安全组成员同步进本地表，返回成员数。

    平台内开通/回收会即时改本地记录；这里补齐平台外（如直接在 AD 里
    加组/移组）的偏差，保证列表永远等于现网组成员名单。
    """
    group_dn = overseas_group_dn()
    group_name = overseas_group_name()
    try:
        members = fetch_entries(
            search_filter=f"(memberOf={group_dn})",
            attributes=["sAMAccountName", "cn", "mail", "distinguishedName",
                        "lastLogonTimestamp"],
        )
    except BizError:
        raise
    except Exception as exc:  # noqa: BLE001 域控抖动等统一给业务提示
        raise BizError(f"读取海外安全组成员失败：{exc}")

    accounts = []
    for m in members:
        account = str(m.get("sAMAccountName") or "").strip()
        if not account:
            continue
        accounts.append(account)
        payload = {
            "name": str(m.get("cn") or account),
            "mail": str(m.get("mail") or ""),
            "distinguishedName": str(m.get("dn") or ""),
            "vpnGroup": group_name,
            "last_logon": _last_logon(m.get("lastLogonTimestamp")),
            "status": "已开通",
        }
        obj = HaiWaiUser.objects.filter(sAMAccountName=account).first()
        if obj:
            for key, value in payload.items():
                setattr(obj, key, value)
            obj.save()
        else:
            HaiWaiUser(sAMAccountName=account, **payload).save()

    # 域控已移出的本地记录清掉（平台外回收的场景），列表只留现网成员
    if accounts:
        HaiWaiUser.objects.exclude(sAMAccountName__in=accounts).delete()
    return len(accounts)


class HaiWaiSerializer(AuditSerializer):
    class Meta:
        model = HaiWaiUser
        fields = "__all__"
        extra_kwargs = {"distinguishedName": {"required": False}}


@register(key="haiwai", name="海外开通", model=HaiWaiUser, group="账号管理",
          icon="Ship", order=3)
class HaiWaiViewSet(ResourceViewSet):
    queryset = HaiWaiUser.objects.all()

    required_fields = ('sAMAccountName',)
    serializer_class = HaiWaiSerializer
    filterset_fields = ["status"]
    search_fields = ["sAMAccountName", "name", "mail"]
    ordering_fields = ["id", "status", "last_logon"]
    excel_fields = ("name", "sAMAccountName", "mail", "distinguishedName", "vpnGroup",
                    "last_logon", "status")
    excel_filename = "海外开通记录.xlsx"

    def list(self, request, *args, **kwargs):
        """列表 = 海外 VPN 组现网成员。5 分钟节流避免每次翻页都查域控。"""
        if not cache.get(GROUP_SYNC_CACHE_KEY):
            count = sync_group_members()
            cache.set(GROUP_SYNC_CACHE_KEY, count, 300)
        return super().list(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        """开通：输入账号 → 域控查 DN → 加入海外安全组 → 记录。"""
        account = (request.data.get("sAMAccountName") or "").strip()
        if not account:
            raise BizError("请填写要开通的域账号(sAMAccountName)")

        entry = find_user(account, attributes=[
            "sAMAccountName", "cn", "mail", "distinguishedName", "memberOf",
            "lastLogonTimestamp"])
        if not entry:
            raise BizError(f"域控中未找到账号「{account}」，请确认账号是否正确")

        group_dn = overseas_group_dn()
        try:
            added = add_user_to_group(entry["dn"], group_dn)
        except BizError as exc:
            raise BizError(f"加组失败：{exc}")

        group_name = group_dn.split(",")[0].replace("CN=", "")
        already = not added
        obj = HaiWaiUser.objects.filter(sAMAccountName=account).first()
        payload = {
            "name": entry.get("cn") or account,
            "mail": entry.get("mail") or "",
            "distinguishedName": entry.get("dn") or "",
            "vpnGroup": group_name,
            "last_logon": _last_logon(entry.get("lastLogonTimestamp")),
            "status": "已开通（原已加入）" if already else "已开通",
        }
        if obj:
            for key, value in payload.items():
                setattr(obj, key, value)
            obj.save()
        else:
            obj = HaiWaiUser(sAMAccountName=account, **payload)
            obj.save()

        msg = (f"「{account}」已在海外安全组({group_name})中，无需重复开通"
               if already else f"海外开通成功：「{account}」已加入安全组 {group_name}")
        cache.delete(GROUP_SYNC_CACHE_KEY)  # 下次进列表立即重新对齐域控
        return ok({
            "id": obj.id, "sAMAccountName": account, "name": payload["name"],
            "vpnGroup": group_name, "status": payload["status"],
        }, msg=msg + "；如需下发到 aTrust，请点「同步 aTrust 权限」")

    def perform_destroy(self, instance):
        """删除开通记录 = 回收权限：先把账号移出海外安全组，再删本地记录。"""
        account = instance.sAMAccountName
        dn = instance.distinguishedName
        if not dn:
            entry = find_user(account, attributes=["sAMAccountName", "distinguishedName"])
            dn = entry["dn"] if entry else None
        if not dn:
            # 账号已在域控中不存在，无需回收，直接清记录
            instance.delete()
            return
        try:
            remove_user_from_group(dn, overseas_group_dn())
        except BizError:
            raise
        instance.delete()
        cache.delete(GROUP_SYNC_CACHE_KEY)  # 回收后列表立即反映现网

    @extend_schema(summary="同步 aTrust 目录权限", responses={200: dict})
    @action(methods=["post"], detail=False)
    def sync_atrust(self, request):
        """触发深信服 aTrust 目录同步（把海外组权限下发到 aTrust）。"""
        try:
            results = sync_all()
        except BizError as exc:
            raise BizError(f"aTrust 同步失败：{exc}")
        return ok({"results": results}, msg="；".join(results))
