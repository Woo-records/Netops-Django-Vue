from rest_framework import serializers

from core.mixins import ArpSearchMixin
from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.wulian_taizhang.models import WuLianTaiZhang


class WuLianSerializer(AuditSerializer):
    ip = serializers.CharField(source="address.ip", read_only=True, default=None)
    hostname = serializers.CharField(source="address.hostname", read_only=True, default=None)

    class Meta:
        model = WuLianTaiZhang
        fields = "__all__"


@register(key="wulian_taizhang", name="物联网台账", model=WuLianTaiZhang, group="资产管理",
          icon="Histogram", order=15)
class WuLianViewSet(ArpSearchMixin, ResourceViewSet):
    queryset = WuLianTaiZhang.objects.select_related("address")

    required_fields = ('device_mac',)
    serializer_class = WuLianSerializer
    filterset_fields = ["status"]
    search_fields = ["address__ip", "device_mac", "switch_ip", "switch_port"]
    select_related_fields = ("address",)
    excel_fields = ("device_mac", "switch_ip", "switch_hostname", "switch_port", "status")
    excel_filename = "物联网台账.xlsx"
