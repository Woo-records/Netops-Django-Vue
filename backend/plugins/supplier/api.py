from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action

from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.supplier.models import Supplier
from plugins.supplier.sync import sync_suppliers


class SupplierSerializer(AuditSerializer):
    class Meta:
        model = Supplier
        fields = "__all__"


@register(key="supplier", name="供应商管理", model=Supplier, group="账号管理",
          icon="Shop", order=5)
class SupplierViewSet(ResourceViewSet):
    queryset = Supplier.objects.all()

    required_fields = ('name',)
    serializer_class = SupplierSerializer
    filterset_fields = ["vpnGroup"]
    search_fields = ["name", "distinguishedName", "vpnGroup"]
    ordering_fields = ["id", "name"]
    excel_fields = ("name", "distinguishedName", "vpnGroup", "vpnGroupDN")
    excel_filename = "供应商.xlsx"

    @extend_schema(summary="从域控同步供应商 OU 与 VPN 组", responses={200: dict})
    @action(methods=["get"], detail=False)
    def sync(self, request):
        """同步供应商组织单元 + 各自 VPN 组（原项目 sync_ad_supplier 流程）。

        具体逻辑在 plugins/supplier/sync.py：与每周定时任务共用同一份实现，
        手动点按钮和自动跑不会有口径差异。
        """
        result = sync_suppliers()
        return ok(result, msg=(f"同步完成：新增 {result['created']}，更新 {result['updated']}，"
                               f"VPN 组 {result['vpn_filled']} 个（共 {result['total']} 个供应商）"))
