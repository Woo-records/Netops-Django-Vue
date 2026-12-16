"""SNMP 指标配置：前端可自定义各设备类型的采集 OID。

历史上本应用还承载「性能监控」（DeviceMonitor/DeviceMonitorLog，ICMP 连通性采集），
与设备巡检完全重复，已于 2026-11 合并进设备巡检（plugins/device_check）：
连通性 + SNMP 性能指标统一在 DeviceCheck 一张表里维护。
"""
from rest_framework import serializers

from core.registry import register
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.device_monitor.models import SnmpOid, SnmpThreshold


class SnmpThresholdSerializer(AuditSerializer):
    key_display = serializers.CharField(source="get_key_display", read_only=True)

    class Meta:
        model = SnmpThreshold
        fields = "__all__"


@register(key="snmp_threshold", name="SNMP告警阈值", model=SnmpThreshold, group="设备监控",
          icon="Warning", order=9)
class SnmpThresholdViewSet(ResourceViewSet):
    """CPU/内存/温度告警阈值：采集值超过阈值时巡检状态标「告警」/「不正常」，前端可调整。"""

    queryset = SnmpThreshold.objects.all()
    serializer_class = SnmpThresholdSerializer
    filterset_fields = ["key"]
    ordering_fields = ["id", "key", "warning", "critical"]
    excel_fields = ("key", "warning", "critical", "description")
    excel_filename = "SNMP告警阈值.xlsx"
    required_fields = ("key", "warning", "critical")


class SnmpOidSerializer(AuditSerializer):
    key_display = serializers.CharField(source="get_key_display", read_only=True)
    device_type_display = serializers.CharField(source="get_device_type_display", read_only=True)

    class Meta:
        model = SnmpOid
        fields = "__all__"


@register(key="snmp_oid", name="SNMP指标配置", model=SnmpOid, group="设备监控",
          icon="Setting", order=8)
class SnmpOidViewSet(ResourceViewSet):
    """SNMP 采集指标自定义配置：前端可增删改，采集任务按这里的 OID 取数。"""

    queryset = SnmpOid.objects.all()
    serializer_class = SnmpOidSerializer
    filterset_fields = ["key", "device_type", "enabled"]
    search_fields = ["name", "oid", "description"]
    ordering_fields = ["id", "key", "name", "device_type"]
    excel_fields = ("name", "device_type", "key", "oid", "version", "community", "enabled", "description")
    excel_filename = "SNMP指标配置.xlsx"
    required_fields = ("name", "key", "oid")
