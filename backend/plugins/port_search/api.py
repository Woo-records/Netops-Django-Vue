"""端口搜索：按 IP/MAC 定位接入交换机与物理端口。

完整流程（对应原项目 app_port_search）：
1. IP 查找：SSH 登录网关执行 display arp 拿 MAC；
   再按 IP 前缀映射楼层区域，锁定该区域所有 ACC 接入交换机；
2. MAC 查找：直接按 MAC，锁定指定楼层（或全网）的 ACC 交换机；
3. 逐台 SNMP 查 FDB 表定位物理端口，命中即回写。

绑定的数据源是「地址对象」表（hostname 含区域关键字 + ACC，used_status=启用），
与原项目一致——交换机清单不是单独一张表，而是地址对象里 hostname 的约定。
"""
from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action

from core.exceptions import BizError
from core.netops import arp_lookup, snmp_locate_mac
from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.assets.models import Asset
from plugins.address_object.models import AddressObject
from plugins.port_search.models import PortSearch


# IP 前缀 → 交换机命名中的区域关键字（示例映射，请在 settings.PORT_PREFIX_MAP 或此处按实际环境替换）
DEFAULT_PREFIX_MAP = {
    "10.180": "SITE-A-3F", "10.181": "SITE-B-5F", "10.182": "SITE-C-8F",
}


def prefix_map():
    custom = getattr(settings, "PORT_PREFIX_MAP", {}) or {}
    return {**DEFAULT_PREFIX_MAP, **custom}


class PortSearchSerializer(AuditSerializer):
    class Meta:
        model = PortSearch
        fields = "__all__"


@register(key="port_search", name="端口搜索", model=PortSearch, group="资产管理",
          icon="Search", order=9, actions=["add", "del", "export", "list"])
class PortSearchViewSet(ResourceViewSet):
    queryset = PortSearch.objects.all()

    required_fields = ('ip_or_mac',)
    serializer_class = PortSearchSerializer
    filterset_fields = ["type", "status"]
    search_fields = ["ip_or_mac", "mac", "hostname", "ip", "port"]
    excel_fields = ("type", "ip_or_mac", "floor", "mac", "hostname", "ip", "port", "status")
    excel_filename = "端口搜索.xlsx"

    def create(self, request, *args, **kwargs):
        """录入查询条件后立即定位：网关 ARP 拿 MAC → 锁定 ACC → SNMP 定位端口。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(status="正在查找")
        try:
            result = self._locate(obj)
        except BizError as exc:
            obj.status = str(exc)
            obj.save(update_fields=["status", "update_datetime"])
            return ok(self.get_serializer(obj).data, msg=str(exc))
        return ok(self.get_serializer(obj).data, msg=obj.status)

    def _locate(self, obj):
        search_type = obj.type or "IP查找"
        target = (obj.ip_or_mac or "").strip()
        if not target:
            obj.status = "查找失败：未填写查找对象"
            obj.save(update_fields=["status", "update_datetime"])
            return

        found_mac = ""
        if search_type == "IP查找":
            found_mac = self._mac_by_ip(obj, target)
            if not found_mac:
                obj.status = "查找失败：网关未查到 ARP 记录"
                obj.save(update_fields=["status", "update_datetime"])
                return
            obj.mac = found_mac
            obj.save(update_fields=["mac", "update_datetime"])
        else:
            found_mac = target
            obj.mac = found_mac
            obj.save(update_fields=["mac", "update_datetime"])

        # 锁定接入交换机（地址对象里 hostname 含区域关键字 + ACC）
        switches = self._candidate_switches(obj, target)
        if not switches:
            obj.status = "查找失败：未匹配到接入交换机（请先录入地址对象）"
            obj.save(update_fields=["status", "update_datetime"])
            return

        # 逐台 SNMP 定位
        for sw in switches:
            # _candidate_switches 返回的是 dict（资产/地址对象两种来源统一成同一结构）
            hit = snmp_locate_mac(sw["ip"], found_mac)
            if hit:
                obj.ip = hit["ip"]
                obj.port = hit["port"]
                obj.hostname = sw.get("hostname") or hit["ip"]
                obj.status = "查找成功"
                obj.save(update_fields=["ip", "port", "hostname", "status", "update_datetime"])
                return hit

        obj.status = "查找失败：未能定位到物理端口"
        obj.save(update_fields=["status", "update_datetime"])
        return None

    def _mac_by_ip(self, obj, ip):
        """网关 ARP 查 MAC：依次试 .6.1 / .6.21 / .6.22，任一查到就用。"""
        parts = ip.split(".")
        if len(parts) < 2:
            return ""
        ip_prefix = f"{parts[0]}.{parts[1]}"
        suffixes = getattr(settings, "PORT_GATEWAY_SUFFIXES", None)
        if not suffixes:
            base = getattr(settings, "PORT_GATEWAY_SUFFIX", ".6.1")
            suffixes = [base] + [item for item in (".6.1", ".6.21", ".6.22") if item != base]
        for suffix in suffixes:
            result = arp_lookup(ip, f"{ip_prefix}{suffix}")
            mac = (result or {}).get("mac", "")
            if mac:
                return mac
        return ""

    def _candidate_switches(self, obj, target):
        """锁定候选接入交换机：优先用「设备管理」里的 ACC 交换机（迁移后地址对象是空的）。

        老系统把交换机清单放在地址对象表（hostname 含区域关键字 + ACC），
        新系统统一到了资产表；这里先查资产，查不到再回退旧地址对象，兼容迁移前的数据。
        """
        keywords = []
        if obj.type == "IP查找":
            parts = target.split(".")
            ip_prefix = f"{parts[0]}.{parts[1]}" if len(parts) >= 2 else ""
            keyword = prefix_map().get(ip_prefix, "")
            # 没配网段映射就查全部交换机，不再直接报错
            if keyword:
                keywords.append(keyword)
        else:
            floor = (obj.floor or "").strip().upper()
            if floor:
                # 输入 3 或 3F 都能命中名字里带 3F 的交换机
                keywords.append(floor)
                if not floor.endswith("F"):
                    keywords.append(floor + "F")

        def _matches(hostname):
            hostname = (hostname or "").upper()
            return not keywords or any(word.upper() in hostname for word in keywords)

        switches = [
            {"ip": ip, "hostname": hostname}
            for ip, hostname in (Asset.objects
                                 .filter(asset_type="switch", asset_state="in_use")
                                 .exclude(mgmt_ip__isnull=True).exclude(mgmt_ip="")
                                 .values_list("mgmt_ip", "hostname"))
            if _matches(hostname)
        ]
        if switches:
            return switches

        # 兼容旧数据源：地址对象里手工维护的交换机清单
        legacy = AddressObject.objects.filter(used_status="启用")
        return [{"ip": s["ip"], "hostname": s["hostname"]}
                for s in legacy.values("ip", "hostname")
                if s["ip"] and _matches(s["hostname"])]
