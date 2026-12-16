from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action

from core.ldap_sync import ad_timestamp_to_date, fetch_entries, password_active_days
from core.registry import register
from core.response import ok
from core.viewsets import ResourceViewSet
from plugins.ad_user.models import AdUser


class AdUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdUser
        fields = "__all__"


@register(key="ad_user", name="AD账号总表", model=AdUser, group="账号管理",
          icon="UserFilled", order=1, actions=["list", "export", "del"])
class AdUserViewSet(ResourceViewSet):
    queryset = AdUser.objects.all()

    required_fields = ('sAMAccountName', 'name')
    serializer_class = AdUserSerializer
    filterset_fields = ["is_haiwai", "userAccountControl"]
    search_fields = ["sAMAccountName", "name", "mail", "mobile", "employeeNumber"]
    ordering_fields = ["id", "sAMAccountName", "passwd_active_days"]
    excel_fields = ("sAMAccountName", "name", "employeeNumber", "mail", "mobile",
                    "distinguishedName", "passwd_active_days")
    excel_filename = "AD账号.xlsx"
    http_method_names = ["get", "delete", "post", "head", "options"]

    @extend_schema(summary="从域控同步账号", responses={200: dict})
    @action(methods=["get"], detail=False)
    def sync(self, request):
        """原实现逐条 get_or_create（N 次查询），改为一次取出已有账号做内存比对，
        再 bulk_create / bulk_update，几千账号的同步从数分钟降到数秒。"""
        entries = fetch_entries()
        existing = {u.sAMAccountName: u for u in AdUser.objects.all()}
        to_create, to_update = [], []

        for entry in entries:
            account = entry.get("sAMAccountName")
            if not account:
                continue
            payload = {
                "name": entry.get("cn") or account,
                "employeeNumber": entry.get("employeeNumber") or "",
                "mail": entry.get("mail") or "",
                "mobile": entry.get("mobile") or "",
                "distinguishedName": entry.get("distinguishedName") or "",
                "userAccountControl": str(entry.get("userAccountControl") or ""),
                "pwdLastSet": str(entry.get("pwdLastSet") or ""),
                "whenCreated": str(entry.get("whenCreated") or ""),
                "passwd_active_days": password_active_days(entry.get("pwdLastSet")),
                "is_haiwai": "OU=Overseas" in (entry.get("distinguishedName") or ""),
            }
            obj = existing.get(account)
            if obj:
                for key, value in payload.items():
                    setattr(obj, key, value)
                to_update.append(obj)
            else:
                to_create.append(AdUser(sAMAccountName=account, **payload))

        if to_create:
            AdUser.objects.bulk_create(to_create, batch_size=500, ignore_conflicts=True)
        if to_update:
            AdUser.objects.bulk_update(to_update, [
                "name", "employeeNumber", "mail", "mobile", "distinguishedName",
                "userAccountControl", "pwdLastSet", "whenCreated", "passwd_active_days",
                "is_haiwai", "update_datetime",
            ], batch_size=500)

        return ok({"created": len(to_create), "updated": len(to_update)},
                  msg=f"同步完成：新增 {len(to_create)}，更新 {len(to_update)}")

    @extend_schema(summary="密码即将过期的账号", responses={200: dict})
    @action(methods=["get"], detail=False)
    def expiring(self, request):
        days = int(request.query_params.get("days", 14))
        queryset = AdUser.objects.filter(passwd_active_days__lte=days,
                                         passwd_active_days__gte=0).order_by("passwd_active_days")
        return ok({"count": queryset.count(), "items": AdUserSerializer(queryset[:100], many=True).data})
