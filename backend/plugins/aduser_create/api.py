import calendar
import re
import secrets
import string
from datetime import date, datetime

from drf_spectacular.utils import extend_schema
from openpyxl import load_workbook
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.validators import UniqueValidator

from core.atrust_sync import sync_all
from core.exceptions import BizError
from core.ldap_sync import add_user_to_group, create_user, find_user, reuse_user
from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.aduser_create.models import AdUserCreate
from plugins.supplier.models import Supplier


def generate_password(length=8):
    """随机初始密码：默认 8 位，仍然保证大小写字母 + 数字 + 符号四类齐全。

    8 位是交付给供应商手工输入的，太长没人愿意敲；域策略只要求复杂度和
    最小长度，8 位满足要求，也方便电话/微信里口述。
    """
    alphabet = string.ascii_letters + string.digits + "!@#$%"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.isupper() for c in pwd) and any(c.islower() for c in pwd)
                and any(c.isdigit() for c in pwd) and any(c in "!@#$%" for c in pwd)):
            return pwd


def add_months(base: date, months: int) -> date:
    """按月加日期，月末自动收敛（1/31 + 1 个月 → 2/28 或 2/29）。"""
    index = base.month - 1 + months
    year = base.year + index // 12
    month = index % 12 + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _split_groups(value):
    """多选（数组）与手填（逗号/顿号/分号/换行分隔）统一拆成组名列表。"""
    if isinstance(value, (list, tuple)):
        raw = [str(item).strip() for item in value]
    else:
        raw = re.split(r"[,，;；、\n]", str(value or ""))
    return [item for item in (part.strip() for part in raw) if item]


def resolve_security_groups(value, supplier):
    """安全组（可多个）→ [(组 DN, 组名), ...]；留空时回落到供应商默认 VPN 组。

    支持直接传组 DN；传组名时从「供应商管理」已同步的 VPN 组里找 DN，
    优先在本供应商下找（同名组可能属于不同 OU），找不到再全局找。
    找不到就报错而不是先建号再失败，避免出现「账号建了但没进组」的半成品。
    """
    names = _split_groups(value)
    if not names:
        # 未选组＝用该供应商的默认 VPN 组：本行没同步到组时，按供应商名再找一次
        # （同名供应商可能有多行，只有部分行带 vpnGroupDN）
        fallback = (Supplier.objects.filter(name=supplier.name)
                    .exclude(vpnGroupDN__isnull=True).exclude(vpnGroupDN="")
                    .order_by("id").first())
        if fallback:
            return [(fallback.vpnGroupDN, fallback.vpnGroup or "")]
        return [(supplier.vpnGroupDN, supplier.vpnGroup or "")] if supplier.vpnGroupDN else []
    groups, seen = [], set()
    for name in names:
        if "=" in name and "," in name:  # 直接给了 DN
            dn, label = name, name.split(",")[0].split("=", 1)[-1]
        else:
            # 组名 → 组 DN：先在本供应商下找，找不到再按组名全局找
            # （一个账号可能需要加入别家 OU 的组，前端下拉也能搜到其他供应商的组）
            candidates = (Supplier.objects.filter(vpnGroup=name)
                          .exclude(vpnGroupDN__isnull=True).exclude(vpnGroupDN=""))
            group = (candidates.filter(name=supplier.name).first()
                     or candidates.order_by("id").first())
            if not group:
                raise BizError(f"未找到安全组「{name}」，请先在「供应商管理」同步，或从下拉里重新选择")
            dn, label = group.vpnGroupDN, group.vpnGroup or name
        if dn in seen:
            continue
        seen.add(dn)
        groups.append((dn, label))
    return groups


def normalize_expire(months, expire):
    """有效期统一成 (月数, 到期日)：具体日期优先，只有月数按今天推算，都空＝永久。"""
    if months not in (None, ""):
        try:
            months = int(months)
        except (TypeError, ValueError):
            raise BizError("有效期月数必须是数字")
        if not 1 <= months <= 120:
            raise BizError("有效期月数需在 1-120 之间")
    else:
        months = None
    if expire:
        if isinstance(expire, datetime):
            expire = expire.date()
        elif isinstance(expire, str):
            try:
                expire = datetime.strptime(expire.strip()[:10], "%Y-%m-%d").date()
            except ValueError:
                raise BizError("有效期格式应为 2027-12-31")
        return months, expire
    if months:
        return months, add_months(date.today(), months)
    return None, None


class GroupListField(serializers.CharField):
    """安全组多选：数组或中英文逗号/顿号分隔的字符串，统一规范成半角逗号入库。"""

    def to_internal_value(self, data):
        if isinstance(data, (list, tuple)):
            data = ",".join(str(item).strip() for item in data if str(item).strip())
        elif isinstance(data, str):
            data = ",".join(part for part in (p.strip() for p in re.split(r"[,，;；、\n]", data))
                            if part)
        return super().to_internal_value(data)


class AdUserCreateSerializer(AuditSerializer):
    security_group = GroupListField(required=False, allow_null=True, allow_blank=True,
                                    max_length=255)

    class Meta:
        model = AdUserCreate
        fields = "__all__"
        # 密码不做 write_only：建号后在列表页可查（内部运维工具口径），导出也含该列

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 账号唯一性自己校验：空账号要回落到手机号，DRF 默认的 UniqueValidator
        # 会在回落之前拿空字符串去查库，且报错文案是「具有 账号 的 账号创建 已存在」，
        # 对使用者毫无指向性。
        field = self.fields.get("account")
        if field:
            field.validators = [v for v in field.validators
                                if not isinstance(v, UniqueValidator)]

    def validate(self, attrs):
        """账号/手机号互备；有效期按月或按具体日期二选一，都空＝永久。"""
        has_account = "account" in attrs
        has_mobile = "mobile" in attrs
        account = (attrs.get("account") or "").strip()
        mobile = (attrs.get("mobile") or "").strip()
        if has_account or has_mobile:
            if not account and not mobile:
                raise serializers.ValidationError(
                    "账号和手机号至少填一个（账号留空时用手机号）")
            if not account:
                account = mobile
                attrs["account"] = account
            qs = AdUserCreate.objects.filter(account=account)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                # 用非字段错误：全局异常处理会给字段错误加「account: 」前缀，
                # 直接 toast 出来反而盖住真正的原因。
                raise serializers.ValidationError(
                    f"账号「{account}」已有创建记录；如需重新提交，请直接编辑那条记录")

        months, expire = normalize_expire(attrs.get("expire_months"), attrs.get("expire"))
        if "expire_months" in attrs or "expire" in attrs:
            attrs["expire_months"] = months
            attrs["expire"] = expire
        return attrs


@register(key="aduser_create", name="账号创建", model=AdUserCreate, group="账号管理",
          icon="Plus", order=2)
class AdUserCreateViewSet(ResourceViewSet):
    queryset = AdUserCreate.objects.all()

    required_fields = ('company',)
    serializer_class = AdUserCreateSerializer
    filterset_fields = ["status", "company", "group"]
    search_fields = ["account", "name", "partner", "company", "mobile"]
    ordering_fields = ["id", "expire", "status"]
    # 导出列：含初始密码（与列表页展示口径一致）
    excel_fields = ("company", "name", "account", "password", "mobile", "expire",
                    "security_group", "group", "partner", "status")
    # 导入模板列：只放建号需要的字段（实际加入的 VPN组/状态由系统回填）
    template_fields = ("company", "name", "account", "password", "mobile",
                       "expire", "security_group", "partner")
    excel_filename = "账号创建.xlsx"

    def list(self, request, *args, **kwargs):
        """Audit each sensitive list read, without copying rows, secrets or filters.

        Initial passwords intentionally remain in the business response. Audit
        scope consists only of the authenticated actor, endpoint and record IDs.
        Chunk IDs to avoid silent detail truncation on unpaginated reads.
        """
        import json
        from uuid import uuid4
        from core.oplog import write_operation_log

        response = super().list(request, *args, **kwargs)
        envelope = getattr(response, "data", {})
        payload = envelope.get("data", []) if isinstance(envelope, dict) else []
        rows = payload.get("data", []) if isinstance(payload, dict) else payload
        rows = rows if isinstance(rows, (list, tuple)) else []
        ids = [int(row["id"]) for row in rows
               if isinstance(row, dict) and isinstance(row.get("id"), int)
               and not isinstance(row["id"], bool)]
        read_id = uuid4().hex
        chunks = [ids[i:i + 200] for i in range(0, len(ids), 200)] or [[]]
        query = getattr(request, "query_params", {})
        allowed_filters = {"page", "limit", "search", "ordering", "status", "company", "group"}
        for index, chunk in enumerate(chunks, 1):
            evidence = {"event": "sensitive_list_read", "read_id": read_id,
                        "returned_count": len(rows), "record_ids": chunk,
                        "unidentified_count": len(rows) - len(ids),
                        "part": index, "parts": len(chunks),
                        "filter_keys": sorted(key for key in query.keys() if key in allowed_filters)}
            written = write_operation_log(request, module="账号创建", message="账号创建列表敏感读取",
                                          detail=json.dumps(evidence, ensure_ascii=False),
                                          status_code=response.status_code, method="GET")
            if not written:
                raise BizError("敏感读取审计暂不可用，请稍后重试")
        return response

    # ---- 建号公共流程 ----
    def _get_supplier(self, company):
        # 同名供应商可能有多行（不同层级下的同名 OU），按 id 固定取最早同步的一行，
        # 避免无 ORDER BY 时同样的操作落到不同 OU。
        supplier = Supplier.objects.filter(name=company).order_by("id").first()
        if not supplier or not supplier.distinguishedName:
            raise BizError(f"未在「供应商管理」里找到「{company}」，请先同步供应商 OU")
        return supplier

    # 域控报「同名账号已存在」时的识别关键词：ldap3 描述、AD 错误码与中文提示都覆盖。
    # 00000527 是「同名但 CN 不同」时 add 抛的约束冲突（SAMAccountName 已占用），
    # 只在 ENTRY_EXISTS 上判断会漏掉这种情况。
    EXISTS_HINTS = ("entry_exists", "entryalreadyexists", "already exists", "已存在",
                    "00000524", "00000527", "000021c8", "constraint_att_type",
                    "samaccountname", "userprincipalname")

    @classmethod
    def _is_exists_error(cls, error):
        text = str(error).lower()
        return any(hint in text for hint in cls.EXISTS_HINTS)

    @staticmethod
    def _fail_status(error, limit=26):
        """status 列只有 32 字，域控报错往往几十上百字，截断后再存，避免把接口打成 500。"""
        return f"失败：{str(error)[:limit]}"

    @staticmethod
    def _refresh_account_snapshot(account):
        """复用账号后把「账号管理」快照刷成刚改密的状态，别让列表还显示已过期。

        密码刚被重置，剩余天数必然等于域策略的最长有效期；精确值等下一轮
        域控同步（每 3 小时）会自己校正，这里只求页面不误导。
        """
        try:
            from django.conf import settings as _settings
            from django.utils import timezone as _tz

            from plugins.aduser_mgt.models import AdUserMgt

            AdUserMgt.objects.filter(account=account).update(
                account_status="启用", lockout_time=None,
                pwd_expire_days=int(getattr(_settings, "AD_PASSWORD_MAX_AGE_DAYS", 180)),
                update_datetime=_tz.now())
        except Exception:  # noqa: BLE001  快照刷不上不影响建号结果
            pass

    def _create_domain_account(self, obj, supplier, groups, user=None):
        """建号；域里已有同名账号时改为「复用」，返回 (obj, 明文密码, 错误, 结果信息)。

        复用的语义与新建交付保持一致：换新密码、解锁（原本禁用则一并启用）、
        到期日与本次配置对齐、加入本次选的安全组。这样同一份名单重复提交不会
        报错，而是把账号刷新成这次要交付的状态。

        自动生成的密码先写进记录再建号：建号成功但加组失败时账号已经存在，
        如果密码只留在内存里，这条记录就永远交付不出去了。
        """
        password = (obj.password or "").strip() or generate_password()
        obj.password = password  # 明文保存（P2-10 已撤销：列表页需可查看/复制初始密码）
        obj.status = "创建中"
        if user is not None:
            obj.modifier = user
        obj.save()
        info = {"reused": False, "reenabled": False}

        # 先查一次域控里有没有同名账号：AD 对「已存在」的报错文案有好几种
        # （ENTRY_EXISTS / CONSTRAINT_ATT_TYPE 卡在 sAMAccountName 或 UPN 上），
        # 靠解析报错容易漏，直接查一次最稳。
        try:
            existing = find_user(obj.account, attributes=["sAMAccountName", "distinguishedName"])
        except Exception:  # noqa: BLE001  查询失败就当不存在，真冲突还有下面的兜底
            existing = None

        if existing:
            error = self._reuse_existing(obj, existing["dn"], password, groups, info)
            if error:
                return obj, password, error, info
        else:
            try:
                dn = create_user(supplier.distinguishedName, obj.account, obj.name or obj.account,
                                 password, mobile=obj.mobile, expire=obj.expire)
                for group_dn, _ in groups:
                    add_user_to_group(dn, group_dn)
            except Exception as exc:  # noqa: BLE001
                if not self._is_exists_error(exc):
                    obj.status = self._fail_status(exc)
                    obj.save(update_fields=["status", "password", "update_datetime"])
                    return obj, password, str(exc), info
                # 查询与建号之间被别人抢先建了：按“复用”再走一遍
                found = find_user(obj.account, attributes=["sAMAccountName", "distinguishedName"])
                if not found:
                    obj.status = self._fail_status(exc)
                    obj.save(update_fields=["status", "password", "update_datetime"])
                    return obj, password, str(exc), info
                error = self._reuse_existing(obj, found["dn"], password, groups, info)
                if error:
                    return obj, password, error, info

        vpn_group = ",".join(label for _, label in groups if label)
        obj.status = "已创建"
        obj.group = vpn_group or obj.group
        obj.save(update_fields=["status", "group", "password", "update_datetime"])
        return obj, password, None, info

    def _reuse_existing(self, obj, dn, password, groups, info):
        """复用已存在的域账号：重置密码 / 解锁 / 到期日对齐 / 补安全组。

        返回错误文案，成功返回 None（成功时把 reused/reenabled 写进 info）。
        """
        try:
            info["reenabled"] = reuse_user(dn, password, expire=obj.expire)
            for group_dn, _ in groups:
                add_user_to_group(dn, group_dn)
        except Exception as exc:  # noqa: BLE001
            obj.status = self._fail_status(exc)
            obj.save(update_fields=["status", "password", "update_datetime"])
            return str(exc)
        info["reused"] = True
        self._refresh_account_snapshot(obj.account)
        return None

    def _result_payload(self, obj, password, error=None, info=None):
        info = info or {}
        reused = bool(info.get("reused"))
        if error:
            message = error
        elif reused:
            expire_text = obj.expire.strftime("%Y-%m-%d") if obj.expire else "永久"
            message = f"账号已存在：已重置密码、解锁并同步到期日（{expire_text}）"
            if info.get("reenabled"):
                message += "，原账号为禁用状态已一并启用"
        else:
            message = "创建成功"
        return {
            "id": obj.id, "account": obj.account, "name": obj.name,
            "password": password, "vpn_group": obj.group or "",
            "expire": obj.expire, "status": obj.status, "reused": reused,
            "success": error is None, "message": message,
        }

    def create(self, request, *args, **kwargs):
        """表单点「确定」就直接到域控建号，不再需要先存申请单、再点一次提交。

        返回里带明文密码，前端弹窗展示并提示「已保存在记录里」。
        """
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        company = serializer.validated_data.get("company") or ""
        supplier = self._get_supplier(company)
        groups = resolve_security_groups(
            serializer.validated_data.get("security_group"), supplier)
        obj = serializer.save(status="创建中")
        obj, password, error, info = self._create_domain_account(
            obj, supplier, groups, user=request.user)
        data = self._result_payload(obj, password, error, info)
        if error:
            return ok(data, msg=f"账号「{obj.account}」创建失败：{error}")
        if info.get("reused"):
            return ok(data, msg=f"账号「{obj.account}」已存在，已重置密码并同步有效期"
                               f"（{'启用' if info.get('reenabled') else '账号原为启用状态'}），"
                               f"请把新密码交给申请人")
        expire_text = obj.expire.strftime("%Y-%m-%d") if obj.expire else "永久"
        return ok(data, msg=f"域账号创建成功（有效期：{expire_text}；"
                            f"安全组：{obj.group or '未加入'}）")

    @extend_schema(summary="提交并执行域账号创建", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def submit(self, request):
        """对已有记录（如失败/待创建）重新执行建号，不会重复新建记录。

        密码留空时自动生成；建号成功后密码保留在记录里（列表页可查）。
        company 传供应商名，后端据此查 supplier 表拿到 OU；
        security_group 传安全组名（留空＝供应商默认 VPN 组），组 DN 由 supplier 表反查；
        expire_months 传 3/6/12 等月数，按提交当天推算到期日，留空且不填 expire 即永久。
        """
        obj = AdUserCreate.objects.filter(pk=request.data.get("id")).first()
        if obj and obj.status == "已创建":
            raise BizError(f"账号「{obj.account}」已创建成功，无需重复提交；"
                           f"如需重新建号，请先删除这条记录或换一个账号")

        # 关键：把 instance 交给序列化器，否则账号唯一性校验会拿这一行自己跟自己比，
        # 每次都报「具有 账号 的 账号创建 已存在」。
        serializer = self.get_serializer(instance=obj, data=request.data,
                                         partial=obj is not None)
        serializer.is_valid(raise_exception=True)

        company = serializer.validated_data.get("company") or (obj.company if obj else "")
        supplier = self._get_supplier(company)
        groups = resolve_security_groups(
            serializer.validated_data.get("security_group")
            if "security_group" in serializer.validated_data
            else (obj.security_group if obj else None), supplier)

        obj = serializer.save(status="创建中")
        obj, password, error, info = self._create_domain_account(
            obj, supplier, groups, user=request.user)
        data = self._result_payload(obj, password, error, info)
        if error:
            return ok(data, msg=f"账号「{obj.account}」创建失败：{error}")
        if info.get("reused"):
            return ok(data, msg=f"账号「{obj.account}」已存在，已重置密码、解锁并同步有效期，"
                               f"请把新密码交给申请人")
        expire_text = obj.expire.strftime("%Y-%m-%d") if obj.expire else "永久"
        return ok(data, msg=f"域账号创建成功（有效期：{expire_text}；"
                            f"安全组：{obj.group or '未加入'}），请把密码交给申请人")

    @extend_schema(summary="批量创建域账号（姓名+手机号）", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def batch_create(self, request):
        """统一选 OU / 安全组，按「姓名 + 手机号」名单批量建号。

        rows = [{"name": "张三", "mobile": "138...", "account": "可选"}]
        账号留空用手机号；初始密码逐条自动生成并明文写进记录，方便直接交付。
        单条失败不影响其他行，失败的也落一条记录（密码保留，便于排查或补加组）。
        """
        company = (request.data.get("company") or "").strip()
        supplier = self._get_supplier(company)
        groups = resolve_security_groups(request.data.get("security_group"), supplier)
        months, expire = normalize_expire(request.data.get("expire_months"),
                                          request.data.get("expire"))
        security_group = ",".join(_split_groups(request.data.get("security_group"))) or None
        partner = (request.data.get("partner") or "").strip() or None
        user = request.user if request.user.is_authenticated else None

        rows = request.data.get("rows") or []
        if not isinstance(rows, list) or not rows:
            raise BizError("名单为空，请按「姓名 手机号」每行一条填写")
        if len(rows) > 50:
            raise BizError("一次最多创建 50 个账号（逐个到域控建号较慢），请分批提交")

        results, errors, seen = [], [], set()
        for index, raw in enumerate(rows, start=1):
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            mobile = str(raw.get("mobile") or "").strip()
            account = str(raw.get("account") or "").strip() or mobile
            if not name and not mobile:
                continue
            if not account:
                errors.append(f"第{index}行：姓名「{name}」缺少手机号，无法生成账号")
                continue
            if account in seen:
                errors.append(f"第{index}行：账号「{account}」在本次名单里重复")
                continue
            seen.add(account)

            # 同账号已有记录时沿用这一条（account 唯一）：把本次批量的姓名/手机/有效期
            # 刷进去，再走「账号已存在就重置密码复用」的流程，而不是报错跳过
            obj = AdUserCreate.objects.filter(account=account).first()
            if obj:
                obj.name = name or obj.name
                obj.mobile = mobile or obj.mobile
                obj.expire = expire
                obj.expire_months = months
                obj.security_group = security_group
                obj.partner = partner or obj.partner
                obj.password = generate_password()
                obj.status = "创建中"
                if user is not None:
                    obj.modifier = user
                obj.save()
            else:
                obj = AdUserCreate.objects.create(
                    company=company, name=name or account, account=account,
                    mobile=mobile or None, expire=expire, expire_months=months,
                    security_group=security_group, partner=partner,
                    creator=user, modifier=user,
                    status="创建中", password=generate_password())
            obj, password, error, info = self._create_domain_account(
                obj, supplier, groups, user=user)
            results.append(self._result_payload(obj, password, error, info))
            if error:
                errors.append(f"第{index}行：账号「{account}」创建失败：{error}")

        created = sum(1 for item in results if item["success"])
        reused = sum(1 for item in results if item["success"] and item.get("reused"))
        failed = len(results) - created
        if not results:
            raise BizError("名单里没有有效数据：每行需要「姓名 手机号」，账号留空时用手机号")
        msg = f"批量创建完成：成功 {created} 个"
        if reused:
            msg += f"（其中 {reused} 个账号原本已存在，已重置密码、解锁并同步到期日）"
        if failed:
            msg += f"，失败 {failed} 个（见下方明细）"
        return ok({"total": len(results), "created": created, "failed": failed,
                   "reused": reused, "items": results, "errors": errors}, msg=msg)

    @extend_schema(summary="同步 aTrust 目录权限", responses={200: dict})
    @action(methods=["post"], detail=False)
    def sync_atrust(self, request):
        """把域控里的组权限下发到深信服 aTrust（与「海外开通」同一动作）。

        新建账号只是在 AD 里加了安全组，aTrust 要等一次目录同步才认这个账号；
        以前得切到「海外开通」页点按钮，建完号在这里点一下就行。
        """
        try:
            results = sync_all()
        except BizError as exc:
            raise BizError(f"aTrust 同步失败：{exc}")
        from core.oplog import write_operation_log

        write_operation_log(request, module="aduser_create", status_code=200,
                            message=f"同步 aTrust 目录权限：{'；'.join(results)}")
        return ok({"results": results}, msg="；".join(results))

    @extend_schema(summary="下载建号导入模板", responses={200: dict})
    @action(methods=["get"], detail=False)
    def export_template(self, request):
        """模板只含建号所需列（供应商OU/姓名/账号/初始密码/移动电话/有效期/对接人）。"""
        from core.excel import excel_response, template_workbook

        buffer = template_workbook(self.get_queryset().model, self.template_fields,
                                   serializer_class=self.get_serializer_class(),
                                   required=self.required_fields)
        return excel_response(buffer, "账号创建导入模板.xlsx")

    @extend_schema(summary="批量导入建号（解析后直接到域控创建账号）", responses={200: dict})
    @action(methods=["post"], detail=False)
    def import_excel(self, request):
        """批量建号框架：解析 Excel 里的 供应商OU/账号/密码/姓名/手机号/有效期，
        逐行到域控创建账号并加入对应供应商 VPN 组，逐行返回成败明细。

        初始密码留空的行自动生成复杂密码；某行失败不影响其他行。
        """
        upload = request.FILES.get("file")
        if not upload:
            raise BizError("请上传 Excel 文件")
        if not upload.name.lower().endswith((".xlsx", ".xlsm")):
            raise BizError("仅支持 .xlsx 文件")
        try:
            wb = load_workbook(upload, read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            raise BizError(f"文件解析失败：{exc}")

        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            raise BizError("文件内容为空")

        # 表头按关键字匹配（verbose_name 或字段名），容许列顺序调整
        alias = {"供应商ou": "company", "供应商": "company", "ou": "company",
                 "姓名": "name", "账号": "account", "初始密码": "password",
                 "密码": "password", "移动电话": "mobile", "手机": "mobile",
                 "手机号": "mobile", "有效期": "expire", "对接人": "partner",
                 "安全组": "security_group", "vpn组": "security_group", "vpn": "security_group",
                 "有效期（月）": "expire_months", "有效期(月)": "expire_months",
                 "有效期月数": "expire_months", "月数": "expire_months"}
        header = []
        for cell in rows[0]:
            text = str(cell or "").strip().replace(" ", "")
            for suffix in ("（必填）", "(必填)", "*", "＊"):
                text = text.replace(suffix, "")
            header.append(alias.get(text) or alias.get(text.lower()) or text)

        created, errors = 0, []
        for line_no, raw in enumerate(rows[1:], start=2):
            if all(cell in (None, "") for cell in raw):
                continue
            row = dict(zip(header, raw))
            company = str(row.get("company") or "").strip()
            account = str(row.get("account") or "").strip()
            if not company:
                errors.append(f"第{line_no}行：缺少供应商OU")
                continue
            if not account:
                errors.append(f"第{line_no}行：缺少账号")
                continue
            supplier = Supplier.objects.filter(name=company).first()
            if not supplier or not supplier.distinguishedName:
                errors.append(f"第{line_no}行：供应商「{company}」不存在，请先在供应商管理同步")
                continue
            if AdUserCreate.objects.filter(account=account).exists():
                errors.append(f"第{line_no}行：账号「{account}」已有创建记录（跳过）")
                continue

            name = str(row.get("name") or "").strip() or account
            mobile = str(row.get("mobile") or "").strip()
            password = str(row.get("password") or "").strip() or generate_password()

            # 有效期：月数优先（按今天推算），否则按 Excel 里的具体日期，都空＝永久
            months = row.get("expire_months")
            expire = None
            if months not in (None, ""):
                try:
                    months = int(float(str(months).strip()))
                except (TypeError, ValueError):
                    months = 0
                if not 1 <= months <= 120:
                    errors.append(f"第{line_no}行：有效期（月）应为 1-120 的数字")
                    continue
                expire = add_months(date.today(), months)
            else:
                months = None
                expire = row.get("expire")
                if isinstance(expire, datetime):
                    expire = expire.date()
                elif isinstance(expire, str) and expire.strip():
                    try:
                        expire = datetime.strptime(expire.strip()[:10], "%Y-%m-%d").date()
                    except ValueError:
                        errors.append(f"第{line_no}行：有效期格式应为 2027-12-31")
                        continue
                else:
                    expire = None

            security_group = str(row.get("security_group") or "").strip()
            try:
                groups = resolve_security_groups(security_group, supplier)
            except BizError as exc:
                errors.append(f"第{line_no}行：{exc}")
                continue
            vpn_group = ",".join(label for _, label in groups if label)

            try:
                dn = create_user(supplier.distinguishedName, account, name,
                                 password, mobile=mobile or None, expire=expire)
                for group_dn, _ in groups:
                    add_user_to_group(dn, group_dn)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"第{line_no}行：账号「{account}」创建失败：{exc}")
                continue

            AdUserCreate.objects.create(
                company=company, name=name, account=account, password=password,
                mobile=mobile or None, expire=expire, expire_months=months,
                security_group=security_group or None, group=vpn_group,
                partner=str(row.get("partner") or "").strip() or None, status="已创建")
            created += 1

        if created == 0 and errors:
            from core.oplog import write_operation_log

            message = f"批量建号「{upload.name}」失败：{len(errors)} 行全部有误"
            write_operation_log(request, module="aduser_create", message=message,
                                detail="\n".join(errors), status_code=400)
            return ok({"count": 0, "skipped": len(errors), "errors": errors},
                      msg=f"{message}（明细已记录到「系统设置 → 操作日志」）")
        skipped = len(errors)
        if skipped:
            from core.oplog import write_operation_log

            message = f"批量建号「{upload.name}」部分失败：成功 {created} 条，失败/跳过 {skipped} 条"
            write_operation_log(request, module="aduser_create", message=message,
                                detail="\n".join(errors), status_code=200)
            return ok({"count": created, "skipped": skipped, "errors": errors}, msg=message)
        return ok({"count": created}, msg=f"批量建号完成：成功创建 {created} 个域账号")
