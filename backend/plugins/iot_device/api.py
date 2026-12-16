from core.mixins import BatchPingMixin
from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.iot_device.models import IotDevice


class IotDeviceSerializer(AuditSerializer):
    class Meta:
        model = IotDevice
        fields = "__all__"


@register(key="iot_device", name="物联网设备", model=IotDevice, group="资产管理",
          icon="Connection", order=4)
class IotDeviceViewSet(BatchPingMixin, ResourceViewSet):
    queryset = IotDevice.objects.all()

    required_fields = ('device_ip',)
    serializer_class = IotDeviceSerializer
    filterset_fields = ["device_area", "device_type", "device_vendor", "device_status"]
    search_fields = ["device_ip", "device_sn", "device_model", "device_location"]
    ordering_fields = ["id", "device_ip", "device_area"]
    excel_fields = ("device_area", "device_type", "device_vendor", "device_model", "device_sn",
                    "device_status", "device_ip", "device_location")
    excel_filename = "物联网设备.xlsx"
    ping_field = "device_ip"
    status_field = "is_online"
    delay_field = "device_delay"
    online_time_field = "online_time"
