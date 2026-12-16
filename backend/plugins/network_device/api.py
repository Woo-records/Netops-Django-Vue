from core.mixins import BatchPingMixin
from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.network_device.models import NetworkDevice


class NetworkDeviceSerializer(AuditSerializer):
    class Meta:
        model = NetworkDevice
        fields = "__all__"


@register(key="network_device", name="网络设备台账", model=NetworkDevice, group="资产管理",
          icon="Monitor", order=3)
class NetworkDeviceViewSet(BatchPingMixin, ResourceViewSet):
    queryset = NetworkDevice.objects.all()

    required_fields = ('device_ip',)
    serializer_class = NetworkDeviceSerializer
    filterset_fields = ["device_area", "device_type", "device_vendor", "device_status"]
    search_fields = ["device_ip", "device_sn", "device_model", "device_location"]
    ordering_fields = ["id", "device_ip", "device_area"]
    excel_fields = ("device_area", "device_type", "device_vendor", "device_model", "device_sn",
                    "device_status", "device_ip", "device_location")
    excel_filename = "网络设备台账.xlsx"
    ping_field = "device_ip"
    status_field = "is_online"
    delay_field = "device_delay"
    online_time_field = "online_time"
