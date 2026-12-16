"""可复用的批量动作。

原项目在 device_check / device_monitor / internet_line / port_search 里
各写了一份"循环 ping 后回写状态"的 celery 任务，逻辑几乎一样但字段名不同。
这里用声明式 mixin 统一。
"""
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action

from core.netops import arp_lookup, ping_many, ping_host
from core.oplog import write_operation_log
from core.response import ok


class BatchPingMixin:
    """给模型加一个 /batch_ping/ 接口：并发探测并把结果写回。"""

    ping_field = "ip"
    status_field = None        # 可选：写"在线"/"离线"
    delay_field = None         # 可选：写毫秒
    online_time_field = None   # 可选：写最近在线时间
    online_field = None        # 可选：choices 字段（unknown/online/offline），列表上的"在线"列看这个
    online_text = "在线"
    offline_text = "离线"
    online_value = "online"
    offline_value = "offline"

    @extend_schema(summary="批量探测连通性", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def batch_ping(self, request):
        ids = request.data.get("ids") or []
        queryset = self.get_queryset()
        if ids:
            queryset = queryset.filter(pk__in=ids)
        # 带上探测前后状态：子类要按状态变化触发告警/同步巡检结果
        result = run_batch_ping(self, queryset, include_results=True)
        results = result.pop("results", {})
        pinged_ids = result.pop("ids", [])
        before_online = result.pop("before_online", {})
        self.after_batch_ping(pinged_ids, results, before_online)
        if result["total"] == 0:
            return ok({"total": 0, "online": 0}, msg="没有可探测的目标")
        message = f"批量探测：{result['online']}/{result['total']} 在线"
        write_operation_log(
            request, module=str(self.get_queryset().model._meta.verbose_name)[:50],
            message=message)
        return ok(result, msg=message)

    def after_batch_ping(self, ids, results, before_online):
        """探测完成后的扩展点（如资产要同步巡检状态、按结果触发离线告警）。"""


def run_batch_ping(viewset, queryset=None, results=None, include_results=False):
    """ICMP 并发探测并把结果写回；viewset 需带 ping_field / status_field 等声明。

    页面「批量探测」按钮与定时自动探测共用这一份实现。
    results 可传入上一轮已探测好的 {ip: (reachable, delay)}，避免同一批 IP 重复 ping。
    """
    if queryset is None:
        # 视图可覆写 probe_queryset() 排除不参与自动探测的资产（如临停 / 闲置设备）
        queryset = (viewset.probe_queryset() if hasattr(viewset, "probe_queryset")
                    else viewset.get_queryset())
    objects = list(queryset)
    targets = {obj.id: getattr(obj, viewset.ping_field, None) for obj in objects}
    # 记录探测前状态：告警只认「变化沿」，不能每轮都把离线的设备重复推一遍
    before_online = {}
    if viewset.online_field:
        before_online = {obj.id: getattr(obj, viewset.online_field, None)
                         for obj in objects}
    if results is None:
        hosts = [h for h in targets.values() if h]
        if not hosts:
            empty = {"total": 0, "online": 0}
            if include_results:
                return {**empty, "results": {}, "ids": [], "before_online": before_online}
            return empty
        results = ping_many(sorted(set(hosts)))

    online_count = matched = 0
    now = timezone.now()
    for obj in objects:
        target = targets.get(obj.id)
        if not target or target not in results:
            continue
        matched += 1
        reachable, delay = results[target]
        online_count += 1 if reachable else 0
        update_fields = []
        if viewset.status_field and hasattr(obj, viewset.status_field):
            setattr(obj, viewset.status_field,
                    viewset.online_text if reachable else viewset.offline_text)
            update_fields.append(viewset.status_field)
        if viewset.online_field and hasattr(obj, viewset.online_field):
            setattr(obj, viewset.online_field,
                    viewset.online_value if reachable else viewset.offline_value)
            update_fields.append(viewset.online_field)
        if viewset.delay_field and hasattr(obj, viewset.delay_field):
            setattr(obj, viewset.delay_field, f"{delay}ms" if reachable else "-")
            update_fields.append(viewset.delay_field)
        if reachable and viewset.online_time_field and hasattr(obj, viewset.online_time_field):
            setattr(obj, viewset.online_time_field, now.strftime("%Y-%m-%d %H:%M:%S"))
            update_fields.append(viewset.online_time_field)
        if update_fields:
            obj.save(update_fields=update_fields)

    payload = {"total": matched, "online": online_count}
    if include_results:
        return {**payload, "results": results,
                "ids": [obj.id for obj in objects],
                "before_online": before_online}
    return payload


class AssetLinkedMixin:
    """结果表（巡检 / 监控）按设备管理里的资产自动建行。

    巡检、监控原来是独立台账，同一个交换机要在「设备管理」和这里各登记一次。
    现在统一以设备管理为准：打开页面或执行动作时，把符合条件的资产补齐成结果行，
    资产删了行也跟着级联删（外键 CASCADE），不用人工维护两份。
    """

    asset_types = ()     # 空元组 = 全部资产类型

    def sync_assets(self):
        from plugins.assets.models import Asset

        model = self.get_queryset().model
        assets = Asset.objects.all()
        if self.asset_types:
            assets = assets.filter(asset_type__in=self.asset_types)
        existing = set(model.objects.values_list("asset_id", flat=True))
        pending = [model(asset_id=asset_id)
                   for asset_id in assets.values_list("id", flat=True)
                   if asset_id not in existing]
        if pending:
            model.objects.bulk_create(pending, batch_size=500, ignore_conflicts=True)
        return len(pending)


class ArpSearchMixin:
    """按 IP 反查接入交换机与端口。交换机账号未配置时返回明确提示。"""

    switch_field = "switch_ip"

    @extend_schema(summary="按 IP 查交换机端口", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def arp_search(self, request):
        ip = request.data.get("ip")
        switch_ip = request.data.get("switch_ip")
        if not ip:
            return ok({"found": False, "message": "请提供要查询的 IP"}, msg="缺少参数")
        result = arp_lookup(ip, switch_ip)
        if not result:
            return ok({"found": False, "message": "未查到或未配置交换机采集账号"}, msg="未查到结果")
        return ok({"found": True, **result}, msg="查询成功")
