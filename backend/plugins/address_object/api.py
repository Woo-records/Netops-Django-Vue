from rest_framework import serializers

from core.mixins import BatchPingMixin
from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.address_object.models import AddressObject


class AddressObjectSerializer(AuditSerializer):
    device_area = serializers.CharField(source="device.area", read_only=True, default=None)
    device_sn = serializers.CharField(source="device.sn", read_only=True, default=None)
    device_type = serializers.CharField(source="device.type", read_only=True, default=None)

    class Meta:
        model = AddressObject
        fields = "__all__"


@register(key="address_object", name="地址对象", model=AddressObject, group="资产管理",
          icon="Location", order=2)
class AddressObjectViewSet(BatchPingMixin, ResourceViewSet):
    queryset = AddressObject.objects.select_related("device")

    required_fields = ('ip',)
    serializer_class = AddressObjectSerializer
    filterset_fields = ["used_status", "online_status"]
    search_fields = ["ip", "hostname", "device__sn"]
    select_related_fields = ("device",)
    ordering_fields = ["id", "ip", "hostname"]
    excel_fields = ("ip", "hostname", "used_status", "delay", "online_status", "last_time")
    excel_filename = "地址对象.xlsx"
    ping_field = "ip"
    status_field = "online_status"
    delay_field = "delay"
    online_time_field = "last_time"
