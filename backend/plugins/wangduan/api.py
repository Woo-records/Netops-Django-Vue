from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.wangduan.models import WangDuan


class WangDuanSerializer(AuditSerializer):
    class Meta:
        model = WangDuan
        fields = "__all__"


@register(key="wangduan", name="网段管理", model=WangDuan, group="资产管理",
          icon="Grid", order=4)
class WangDuanViewSet(ResourceViewSet):
    queryset = WangDuan.objects.all()

    required_fields = ('network', 'name')
    serializer_class = WangDuanSerializer
    filterset_fields = ["type", "vlan"]
    search_fields = ["network", "name", "gateway", "device"]
    ordering_fields = ["id", "network", "type"]
    excel_fields = ("type", "network", "name", "gateway", "vlan", "device")
    excel_filename = "网段管理.xlsx"
