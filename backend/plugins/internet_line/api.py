from core.mixins import BatchPingMixin
from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.internet_line.models import InternetLine


class InternetLineSerializer(AuditSerializer):
    class Meta:
        model = InternetLine
        fields = "__all__"


@register(key="internet_line", name="外网线路", model=InternetLine, group="资产管理",
          icon="Share", order=2)
class InternetLineViewSet(BatchPingMixin, ResourceViewSet):
    queryset = InternetLine.objects.all()

    required_fields = ('location', 'ip_segment')
    serializer_class = InternetLineSerializer
    filterset_fields = ["location", "provider", "status"]
    search_fields = ["location", "provider", "number", "ip_segment", "gateway"]
    ordering_fields = ["id", "location", "provider"]
    excel_fields = ("location", "provider", "bandwidth", "number", "ip_segment", "gateway",
                    "ip_available", "local_ip", "contact", "status")
    excel_filename = "外网线路.xlsx"
    ping_field = "local_ip"
    status_field = "status"
    delay_field = "delay"
    online_text = "正常"
    offline_text = "异常"
