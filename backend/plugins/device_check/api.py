"""设备巡检：对资产做连通性检查，结果留快照。

记录不再单独占菜单：前端「设备巡检」页用 Tab 切到记录列表。
"""
import logging
import threading

from django.core.cache import cache
from django.db.models import Case, F, IntegerField, Value, When
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action

from core.mixins import AssetLinkedMixin
from core.netops import ping_many
from core.oplog import write_operation_log
from core.registry import register
from core.response import ok, page_data
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.device_check.models import DeviceCheck, DeviceCheckLog
from plugins.device_monitor.config import (default_interval, fresh_seconds as snmp_fresh_seconds,
                                           get_snmp_cfg, set_snmp_cfg)

# 自动探测配置存在 Redis（AOF 持久化，重启不丢）：
# probe_cfg = {enabled, interval_minutes}，probe_last_run = 上次执行时间
PROBE_CFG_KEY = "probe_cfg"
PROBE_LAST_RUN_KEY = "probe_last_run"
# 代码兜底值：与现场常用口径一致，开了自动探测后默认每 5 分钟一轮
# （现场实际值存在 Redis，页面「巡检与采集设置」可改）
DEFAULT_PROBE_CFG = {"enabled": False, "interval_minutes": 5}

logger = logging.getLogger(__name__)

# 「开始巡检」按钮顺带跑一轮 SNMP 采集：一轮实测约 96 秒（159 台/32 线程），
# 前端按钮超时 180 秒，这里留余量；超时先返回，采集在后台线程继续跑完并回写。
SNMP_ON_DEMAND_BUDGET = 150

# collect_snmp 的非 dict 返回值 → 给用户看的中文说明
_SNMP_RESULT_TEXT = {
    "previous run still in progress": "已有一轮采集正在进行",
    "no targets": "没有可采集的设备",
}


def _run_snmp_now(budget=SNMP_ON_DEMAND_BUDGET):
    """在当前请求里触发一轮 SNMP 采集，最多等 budget 秒。

    返回 (summary, note)：成功时 summary 是 collect_snmp 的统计字典、note 为空；
    没拿到结果时 summary 为 None，note 说明原因（超时/进行中/异常）。
    超时只是"先返回"，后台线程仍会跑完并把指标写回库。
    """
    holder = {}

    def _worker():
        try:
            from django.db import close_old_connections
            close_old_connections()
            from plugins.device_monitor.tasks import collect_snmp
            holder["result"] = collect_snmp()
        except Exception as exc:  # noqa: BLE001  采集失败不该让巡检接口 500
            holder["error"] = exc
            logger.exception("按需 SNMP 采集失败")
        finally:
            try:
                from django.db import close_old_connections
                close_old_connections()
            except Exception:  # noqa: BLE001
                pass

    thread = threading.Thread(target=_worker, name="snmp-on-demand", daemon=True)
    thread.start()
    thread.join(budget)

    if thread.is_alive():
        return None, "采集仍在后台进行，稍后刷新即可"
    if "error" in holder:
        return None, "采集异常，详见后端日志"

    result = holder.get("result")
    if isinstance(result, dict):
        if result.get("status") == "completed":
            return result, ""
        if result.get("status") == "deferred":
            if result.get("reason") == "already_dispatched":
                return None, "已有一轮采集已排队，稍后刷新即可"
            return None, "已有一轮采集正在进行，本次未重复采集，稍后刷新即可"
        if result.get("reason") == "no_targets":
            return None, "没有可采集的设备"
        return None, "采集尚未完成，稍后刷新即可"
    if isinstance(result, str):
        return None, _SNMP_RESULT_TEXT.get(result, result)
    return None, "没有返回结果"



class DeviceCheckSerializer(AuditSerializer):
    asset_name = serializers.CharField(source="asset.name", read_only=True, default=None)
    ip = serializers.CharField(source="asset.mgmt_ip", read_only=True, default=None)
    hostname = serializers.CharField(source="asset.hostname", read_only=True, default=None)
    area = serializers.CharField(source="asset.area", read_only=True, default=None)
    asset_type_display = serializers.CharField(source="asset.get_asset_type_display", read_only=True,
                                               default=None)

    class Meta:
        model = DeviceCheck
        fields = "__all__"


class DeviceCheckLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeviceCheckLog
        fields = "__all__"


@register(key="device_check", name="设备巡检", model=DeviceCheck, group="设备监控",
          icon="CircleCheck", order=6)
class DeviceCheckViewSet(AssetLinkedMixin, ResourceViewSet):
    # 默认把已采到 SNMP 数据的设备排在前面（snmp_time 新的在前，没数据的垫底）
    queryset = DeviceCheck.objects.select_related("asset").order_by(
        F("snmp_time").desc(nulls_last=True), "id")
    serializer_class = DeviceCheckSerializer
    filterset_fields = ["status"]
    search_fields = ["asset__name", "asset__mgmt_ip", "asset__hostname"]
    select_related_fields = ("asset",)
    ordering_fields = ["id", "status", "status_order", "delay", "snmp_time", "cpu", "memory", "temp"]
    excel_fields = ("delay", "uptime", "cpu", "memory", "temp", "status", "snmp_time")
    # 巡检对象 = 设备管理里的网络设备（交换机 / 路由器 / 防火墙 / 无线AC），
    # 连通性巡检与 SNMP 性能指标（CPU/内存/温度，待采集任务）都在这一张表里；
    # 打开页面自动补齐，不需要再在巡检页登记一遍
    asset_types = ("switch", "router", "firewall", "ac")

    def get_queryset(self):
        qs = super().get_queryset().annotate(
            # 默认排序把「不可达 / 告警」置顶，正常设备沉底；
            # 不是过滤，所有设备照常展示
            status_order=Case(
                When(status="不可达", then=Value(0)),
                When(status="告警", then=Value(1)),
                When(status="不正常", then=Value(2)),
                When(status="无数据", then=Value(3)),
                When(status="正常", then=Value(4)),
                default=Value(9),
                output_field=IntegerField(),
            ))
        # 「只看异常」是可选筛选，不再默认启用
        request = getattr(self, "request", None)
        problem = request.query_params.get("problem") if request is not None else None
        if str(problem or "").lower() in ("true", "1", "yes"):
            qs = qs.exclude(status="正常")
        return qs

    def list(self, request, *args, **kwargs):
        self.sync_assets()
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="批量巡检", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def batch_check(self, request):
        """先跑一轮 SNMP 采集，再并发 ping 全部（或选中）资产。

        顺序很关键：先刷新 CPU/内存/温度等指标与 snmp_time，再让 probe_assets
        用新鲜指标判定状态，否则刚采到的数据会被判成"无数据"。
        传 {"snmp": false} 可跳过采集（只做 ICMP）。
        """
        self.sync_assets()
        queryset = self.get_queryset()
        ids = request.data.get("ids")
        if ids:
            queryset = queryset.filter(pk__in=ids)

        snmp_summary = None
        snmp_note = ""
        if request.data.get("snmp", True) not in (False, 0, "0", "false", "False"):
            snmp_summary, snmp_note = _run_snmp_now()

        result = probe_assets(queryset)
        if result is None:
            data = {"total": 0, "snmp": snmp_summary}
            if snmp_note:
                data["snmp_note"] = snmp_note
            return ok(data, msg="没有可巡检的设备（请先在设备管理里填写管理IP）")

        msg = f"巡检完成：{result['online']}/{result['total']} 正常"
        if result.get("skipped"):
            msg += f"，跳过 {result['skipped']} 台非在用资产"
        if snmp_summary:
            msg += (f"；SNMP 已刷新 {snmp_summary.get('collected_ips', 0)}"
                    f"/{snmp_summary.get('targets', 0)} 台")
            if snmp_summary.get("snmp_empty"):
                msg += f"（{snmp_summary['snmp_empty']} 台指标为空）"
            if snmp_summary.get("snmp_down"):
                msg += f"（{snmp_summary['snmp_down']} 台 SNMP 不可达）"
        elif snmp_note:
            msg += f"；SNMP 未完成：{snmp_note}"

        write_operation_log(request, module="设备巡检",
                            message=f"执行批量巡检：{msg}（共 {result['total']} 台）")
        data = {"total": result["total"], "online": result["online"],
                "skipped": result.get("skipped", 0), "snmp": snmp_summary}
        if snmp_note:
            data["snmp_note"] = snmp_note
        return ok(data, msg=msg)

    @extend_schema(summary="按 IP 取趋势数据", responses={200: dict})
    @action(methods=["get"], detail=False)
    def trend(self, request):
        """按管理 IP 查巡检历史曲线（时延/CPU/内存/温度随时间变化）。"""
        ip = request.query_params.get("ip")
        try:
            limit = min(int(request.query_params.get("limit", 50)), 500)
        except (TypeError, ValueError):
            limit = 50
        if not ip:
            return ok({"logs": []}, msg="缺少 ip 参数")
        logs = DeviceCheckLog.objects.filter(ip=ip).order_by("-time")[:limit]
        return ok({"logs": DeviceCheckLogSerializer(logs, many=True).data})

    @extend_schema(summary="查看自动探测配置", responses={200: dict})
    @action(methods=["get"], detail=False)
    def probe_config(self, request):
        """自动探测配置：enabled 开关 + interval_minutes 间隔。"""
        cfg = {**DEFAULT_PROBE_CFG, **(cache.get(PROBE_CFG_KEY) or {})}
        cfg["last_run"] = cache.get(PROBE_LAST_RUN_KEY)
        return ok(cfg)

    @extend_schema(summary="保存自动探测配置", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def set_probe_config(self, request):
        """保存自动探测配置；保存后下一个整分钟滴答即按新配置判断执行。"""
        enabled = bool(request.data.get("enabled"))
        try:
            interval = int(request.data.get("interval_minutes") or 60)
        except (TypeError, ValueError):
            interval = 60
        interval = max(5, min(interval, 1440))  # 5分钟 ~ 24小时
        cache.set(PROBE_CFG_KEY, {"enabled": enabled, "interval_minutes": interval}, None)
        # 重新开启或改配置时清掉上次执行时间，让探测尽快跑第一轮
        cache.delete(PROBE_LAST_RUN_KEY)
        msg = (f"自动探测已开启：每 {interval} 分钟一轮（ICMP ping）"
               if enabled else "自动探测已关闭")
        write_operation_log(request, module="设备巡检", message=f"修改自动探测设置：{msg}")
        return ok({"enabled": enabled, "interval_minutes": interval}, msg=msg)

    @extend_schema(summary="查看SNMP采集频率", responses={200: dict})
    @action(methods=["get"], detail=False)
    def collect_config(self, request):
        """SNMP 采集频率：interval_minutes + 上次采集时间 + 当前数据保鲜期。"""
        cfg = get_snmp_cfg()
        cfg["fresh_minutes"] = max(1, snmp_fresh_seconds() // 60)
        return ok(cfg)

    @extend_schema(summary="保存SNMP采集频率", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def set_collect_config(self, request):
        """保存 SNMP 采集间隔（1~1440 分钟）；保存后下一个整分钟滴答即生效。"""
        try:
            interval = int(request.data.get("interval_minutes") or default_interval())
        except (TypeError, ValueError):
            interval = default_interval()
        interval = set_snmp_cfg(interval)
        fresh_minutes = max(1, snmp_fresh_seconds() // 60)
        write_operation_log(request, module="设备巡检",
                            message=f"修改 SNMP 采集设置：每 {interval} 分钟一轮")
        return ok({"interval_minutes": interval, "fresh_minutes": fresh_minutes},
                  msg=f"SNMP 采集已设为每 {interval} 分钟一轮")


# SNMP 告警状态：ICMP 巡检可达时不覆盖这两个状态，由采集任务按最新指标清除
ALARM_STATUSES = ("告警", "不正常")


def probe_assets(queryset, results=None):
    """对给定 DeviceCheck 查询集并发 ping，回写状态并留历史快照。

    results 可传入已探测好的 {ip: (reachable, delay)}（定时探测时与设备管理共用一轮 ping）。
    返回 {total, online}；没有可探测目标返回 None。
    手动「批量巡检」按钮与定时 probe_tick 共用。

    状态判定规则：
    - ping 不通                → 不可达（设备不可达）
    - ping 通 + SNMP 告警中    → 保留「告警 / 不正常」，由采集任务清除
    - ping 通 + SNMP 数据新鲜  → 正常
    - ping 通但无 SNMP 数据    → 无数据（未采集到指标，不返回「正常」）
    每轮都对不可达/可达设备调用告警插件的 emit/resolve；重复推送由 notify 的
    「未恢复抑制 + 冷却」两层降噪处理，未安装告警插件则静默跳过。
    """
    targets = {obj.id: obj.asset.mgmt_ip for obj in queryset
               if obj.asset_id and obj.asset.mgmt_ip}
    if not targets:
        return None

    if results is None:
        results = ping_many(sorted(set(targets.values())))
    now = timezone.now()
    # 保鲜期随采集间隔走（下限 30 分钟）：间隔调大后不会把刚采到的数据判成过期
    fresh_seconds = snmp_fresh_seconds()
    changed, logs = [], []
    reachable_map = {}
    skipped_ids = set()                        # 非在用资产（临停/闲置/报废），本轮不探测
    offline_events = []                      # (ip, asset_name) 离线告警钩子
    recover_targets = {}                      # ip -> (name, {kind,...}) 每轮可达就闭环
    snmp_broken = []                          # SNMP 从「正常」→「无数据」的变化沿
    for obj in queryset:
        state = getattr(obj.asset, "asset_state", "in_use")
        if state != "in_use":
            # 资产还在账上但已停用：状态如实标「临停/闲置/报废」，不 ping、不告警、不写历史
            obj.delay = "-"
            obj.status = obj.asset.get_asset_state_display()
            obj.remark = f"资产已标记「{obj.status}」，不参与自动巡检"
            changed.append(obj)
            skipped_ids.add(obj.id)
            continue
        ip = targets.get(obj.id)
        if not ip or ip not in results:
            continue
        reachable, delay = results[ip]
        reachable_map[obj.id] = reachable
        obj.delay = f"{delay}ms" if reachable else "-"
        old_status = obj.status
        fresh = bool(obj.snmp_time and (now - obj.snmp_time).total_seconds() < fresh_seconds)
        has_metrics = bool(obj.cpu or obj.memory or obj.temp)
        remark = ""
        if reachable:
            if obj.status in ALARM_STATUSES:
                pass  # 保留 SNMP 告警状态，由下一轮采集按最新指标恢复
            elif fresh and has_metrics:
                obj.status = "正常"
            else:
                # ping 通但 SNMP 没数据 / 数据过期：绝不返回「正常」
                obj.status = "无数据"
                remark = "SNMP数据过期" if has_metrics else "SNMP无数据"
                if old_status == "正常":
                    snmp_broken.append((ip, obj.asset.name))
        else:
            obj.status = "不可达"
            remark = "ICMP 不可达"
        obj.remark = remark
        changed.append(obj)
        logs.append(DeviceCheckLog(
            time=now, asset_name=obj.asset.name, ip=ip, hostname=obj.asset.hostname,
            delay=obj.delay, uptime=obj.uptime, cpu=obj.cpu, memory=obj.memory,
            temp=obj.temp, disk=obj.disk, power=obj.power, fan=obj.fan,
            compare=obj.compare, status=obj.status, remark=remark,
        ))
        # 告警钩子：每轮都尝试 emit；notify 内部按「未恢复」和冷却去重，
        # 不依赖状态变化沿——否则设备在告警功能上线前就已离线时永远不会告警
        if obj.status == "不可达":
            offline_events.append((ip, obj.asset.name))
        elif reachable:
            # 不再依赖「上一条状态刚好是不可达」这条变化沿：.collect_snmp 可能已经
            # 把状态改成无数据/告警，导致离线告警永远留下。只要本轮 ping 通就闭环，
            # 有没有未恢复记录由 notify.resolve 自己判断（没有记录时不会重复通知）
            kinds = {"offline"}
            if obj.status != "无数据":
                kinds.add("snmp")
            if obj.status == "正常":
                kinds.add("threshold")
            if ip in recover_targets:
                recover_targets[ip][1].update(kinds)
            else:
                recover_targets[ip] = (obj.asset.name, kinds)

    DeviceCheck.objects.bulk_update(changed, ["delay", "status", "remark", "update_datetime"])
    DeviceCheckLog.objects.bulk_create(logs, batch_size=500)

    from plugins.assets.models import Asset

    online_ids = [o.asset_id for o in changed
                  if o.id not in skipped_ids and reachable_map.get(o.id)]
    offline_ids = [o.asset_id for o in changed
                   if o.id not in skipped_ids and not reachable_map.get(o.id)]
    if online_ids:
        Asset.objects.filter(id__in=online_ids).update(
            online="online", last_seen=now.strftime("%Y-%m-%d %H:%M:%S"))
    if offline_ids:
        Asset.objects.filter(id__in=offline_ids).update(online="offline")

    # 告警通知（alerts 插件可选，未迁移/异常时忽略，不阻塞巡检）
    try:
        from plugins.alerts import notify

        # 离线告警统一走批量入口：推送前对每台设备并发复检两轮，
        # 确认真的不可达才发飞书/邮件，压掉 ICMP 单轮抖动的误报
        if offline_events:
            notify.emit_offline_batch(offline_events)
        for ip, (name, kinds) in recover_targets.items():
            for kind in kinds:
                notify.resolve(kind, ip, name)
        if snmp_broken:
            # ICMP 巡检发现 SNMP 数据过期：同样走二次确认，不当场告警
            from plugins.device_monitor import tasks as snmp_confirm

            for ip, name in snmp_broken:
                if snmp_confirm.pending_mark_snmp(ip, name, "SNMP数据过期"):
                    notify.emit("snmp", ip, name, "SNMP无数据",
                                f"连续{snmp_confirm.CONFIRM_ROUNDS}次采不到数据"
                                "（每 1 分钟复检）")
    except Exception:  # noqa: BLE001
        pass

    checked = len(changed) - len(skipped_ids)
    return {"total": checked, "online": len(online_ids), "skipped": len(skipped_ids)}


@register(key="device_check_log", name="巡检记录", model=DeviceCheckLog, group="设备监控",
          icon="Tickets", order=6)
class DeviceCheckLogViewSet(ResourceViewSet):
    queryset = DeviceCheckLog.objects.all()
    serializer_class = DeviceCheckLogSerializer
    search_fields = ["ip", "hostname", "asset_name", "status"]
    ordering_fields = ["id", "time"]
    excel_fields = ("time", "asset_name", "ip", "hostname", "delay", "status", "remark")
    excel_filename = "巡检记录.xlsx"
    http_method_names = ["get", "delete", "post", "head", "options"]

    @extend_schema(summary="按巡检轮次汇总", responses={200: dict})
    @action(methods=["get"], detail=False)
    def rounds(self, request):
        """每轮巡检一行：同一时刻批量写入的记录视为一轮。

        历史数据逐条入库时间差几毫秒，因此按分钟截断分组
        （探测间隔最小 5 分钟，正常不会有两轮落在同一分钟）。
        返回该轮的 总数/正常/告警/不正常/不可达/无数据 计数，按时间倒序分页。
        """
        from django.db.models import Count, Q
        from django.db.models.functions import TruncMinute

        try:
            page = max(int(request.query_params.get("page", 1) or 1), 1)
            limit = int(request.query_params.get("limit", 20) or 20)
        except (TypeError, ValueError):
            page, limit = 1, 20
        limit = min(max(limit, 1), 200)
        known = ["正常", "告警", "不正常", "不可达"]
        base = (DeviceCheckLog.objects.annotate(rt=TruncMinute("time"))
                .values("rt").annotate(
                    total=Count("id"),
                    ok=Count("id", filter=Q(status="正常")),
                    warn=Count("id", filter=Q(status="告警")),
                    bad=Count("id", filter=Q(status="不正常")),
                    offline=Count("id", filter=Q(status="不可达")),
                    nodata=Count("id", filter=~Q(status__in=known)),
                ).order_by("-rt"))
        total = base.count()
        rows = list(base[(page - 1) * limit: page * limit])
        for row in rows:
            row["time"] = row["rt"].strftime("%Y-%m-%d %H:%M")
        return ok(page_data(page, limit, total, rows))

    @extend_schema(summary="某轮巡检的异常明细", responses={200: dict})
    @action(methods=["get"], detail=False)
    def round_detail(self, request):
        """按巡检时间取该轮异常/无数据设备清单，逐台给出具体原因。

        time 传轮次汇总返回的时间（分钟）；type 过滤：all=全部异常（默认）
        / offline=设备不可达 / nodata=SNMP无数据 / error=指标告警。
        另附「未配置管理IP」而未参与巡检的设备。
        """
        t = request.query_params.get("time", "").strip()
        detail_type = request.query_params.get("type", "all")
        if not t:
            return ok({"items": [], "total": 0}, msg="缺少 time 参数")
        from datetime import datetime

        from django.db.models.functions import TruncMinute

        try:
            minute = (datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
                      if len(t) > 16 else datetime.strptime(t, "%Y-%m-%d %H:%M"))
        except ValueError:
            return ok({"items": [], "total": 0}, msg="time 格式应为 YYYY-MM-DD HH:MM")
        logs = list(DeviceCheckLog.objects.annotate(rt=TruncMinute("time"))
                    .filter(rt=minute.replace(second=0, microsecond=0)))
        items = []
        for log in logs:
            reason = _log_reason(log)
            if reason == "正常":
                continue
            cat = _reason_category(log)
            if detail_type in ("offline", "nodata", "error") and cat != detail_type:
                continue
            items.append({
                "ip": log.ip, "asset_name": log.asset_name, "hostname": log.hostname,
                "delay": log.delay, "cpu": log.cpu, "memory": log.memory, "temp": log.temp,
                "status": log.status, "reason": reason,
            })
        # 本轮没出现的设备：多数是没填管理 IP，巡检轮次直接跳过
        if detail_type in ("all", "nodata"):
            from django.db.models import Q

            skip_qs = (DeviceCheck.objects.select_related("asset")
                       .filter(Q(asset__mgmt_ip__isnull=True) | Q(asset__mgmt_ip="")))
            for check in skip_qs:
                if not check.asset:
                    continue
                items.append({
                    "ip": "-", "asset_name": check.asset.name,
                    "hostname": check.asset.hostname, "delay": "-",
                    "cpu": check.cpu, "memory": check.memory, "temp": check.temp,
                    "status": "未巡检", "reason": "未配置管理IP，未参与本轮巡检",
                })
        return ok({"total": len(items), "items": items})


def _log_reason(log):
    """把一条巡检记录翻译成具体的异常原因文案。"""
    if log.status == "不可达":
        return log.remark or "ICMP 不可达"
    if log.status == "不正常":
        return log.remark or "SNMP指标达严重阈值"
    if log.status == "告警":
        return log.remark or "SNMP指标达告警阈值"
    if log.status == "无数据" or not (log.cpu or log.memory or log.temp):
        return log.remark or "SNMP 无数据"
    return "正常"


def _reason_category(log):
    """原因归类：offline=不可达 / nodata=无数据 / error=指标告警。"""
    if log.status == "不可达":
        return "offline"
    if log.status in ("告警", "不正常"):
        return "error"
    return "nodata"
