from core.mixins import BatchPingMixin
from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.device_info.models import DeviceInfo


class DeviceInfoSerializer(AuditSerializer):
    class Meta:
        model = DeviceInfo
        fields = "__all__"


@register(key="device_info", name="设备信息", model=DeviceInfo, group="资产管理",
          icon="Cpu", order=1)
class DeviceInfoViewSet(BatchPingMixin, ResourceViewSet):
    queryset = DeviceInfo.objects.all()

    required_fields = ('sn',)
    serializer_class = DeviceInfoSerializer
    filterset_fields = ["area", "category", "type", "vendor", "status"]
    search_fields = ["sn", "ip", "hostname", "model", "vendor"]
    ordering_fields = ["id", "ip", "area", "hostname"]
    excel_fields = ("area", "category", "attribute", "type", "vendor", "model", "sn",
                    "status", "ip", "hostname")
    excel_filename = "设备信息.xlsx"
    ping_field = "ip"
    status_field = "status"
