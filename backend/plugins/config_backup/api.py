import os
import re
from datetime import datetime
from collections import Counter

import django_filters
from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from core.exceptions import BizError
from core.oplog import write_operation_log
from core.mixins import AssetLinkedMixin
from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.config_backup.models import ConfigBackup, ConfigBackupLog, ConfigBackupSchedule

BACKUP_DIR = os.path.join(settings.MEDIA_ROOT, "backups")


def _read_backup(filename):
    """读取备份文件内容；文件名必须是不含路径分隔符的 .txt，防目录穿越。"""
    name = os.path.basename(str(filename or ""))
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+\.txt", name):
        return None, "文件名不合法"
    path = os.path.join(BACKUP_DIR, name)
    if not os.path.isfile(path):
        return None, "备份文件不存在（可能已按保留天数清理）"
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fp:
            return {"filename": name, "content": fp.read()[:200000]}, ""
    except OSError as exc:
        return None, str(exc)


def _backup_one(ip, timeout=None, vendor=None):
    """通过获授权的厂商配置只读抓取配置；认证错误不更换密码重试。"""
    from core.netops import _check_target
    from plugins.config_backup.storage import atomic_backup_write, connection_profile

    connect_timeout = int(getattr(settings, "CONFIG_BACKUP_TIMEOUT", 45) or 45)
    read_default = int(getattr(settings, "CONFIG_BACKUP_READ_TIMEOUT", 90) or 90)
    timeout = int(timeout or connect_timeout)
    try:
        ip = _check_target(ip)
    except BizError:
        return None, "protocol: 管理IP不合法，无法备份"
    profile, error = connection_profile(
        ip, vendor, settings.NETMIKO_USERNAME, settings.NETMIKO_PASSWORD,
        getattr(settings, "CONFIG_BACKUP_PROFILES_FILE", "") or os.environ.get("CONFIG_BACKUP_PROFILES_FILE", ""))
    if error:
        return None, error
    command = profile.pop("command")
    try:
        from netmiko import ConnectHandler
    except ImportError:
        return None, "protocol: 未安装netmiko"
    try:
        # Original defaults remain unless a reviewed per-target profile overrides them.
        # netmiko 4.x 的 timeout 只管底层 paramiko，连接/认证/握手各有独立参数；
        # 这里显式给出默认值（可被 profile 覆盖），避免仍走 netmiko 的 10/15 秒默认值。
        profile.setdefault("conn_timeout", timeout)
        profile.setdefault("auth_timeout", timeout)
        profile.setdefault("banner_timeout", timeout)
        read_timeout = profile.pop("read_timeout", read_default)
        with ConnectHandler(host=ip, timeout=timeout, **profile) as conn:
            content = conn.send_command(command, read_timeout=read_timeout)
    except Exception as exc:  # noqa: BLE001
        from plugins.config_backup.storage import error_class
        category = error_class(str(exc))
        reasons = {"authentication": "设备认证失败，需核对授权账号（未自动换密重试）",
                   "connection": "TCP连接失败，请核对管理地址/SSH端口/网络策略",
                   "session": "SSH会话未建立，需检查握手或设备会话限制",
                   "timeout": "SSH操作超时"}
        return None, category + ": " + reasons.get(category, "设备SSH备份异常（" + type(exc).__name__ + "）")
    from uuid import uuid4
    filename = f"{ip}_{datetime.now():%Y%m%d%H%M%S}_{uuid4().hex[:8]}.txt"
    try:
        atomic_backup_write(BACKUP_DIR, filename, content)
    except ValueError:
        return None, "content: 配置为空或设备拒绝只读命令，未保存成功文件"
    except OSError:
        return None, "storage: 无法安全保存0600备份文件"
    return filename, "成功"


def _backup_with_retry(ip, attempts=3, vendor=None):
    """最多三次同凭据瞬时错误重试；认证/配置/落盘错误直接返回。"""
    from plugins.config_backup.storage import error_class
    message = ""
    for _index in range(max(1, min(3, attempts))):
        filename, message = _backup_one(ip, vendor=vendor)
        if filename or error_class(message) not in ("session", "timeout", "connection"):
            return filename, message
    return None, message


class ConfigBackupFilter(django_filters.FilterSet):
    """状态筛选按前缀匹配：库里存的是「失败：原因」，不能精确等于「失败」。"""

    status = django_filters.CharFilter(method="filter_status")
    asset_type = django_filters.CharFilter(field_name="asset__asset_type")
    vendor = django_filters.CharFilter(field_name="asset__vendor", lookup_expr="icontains")

    class Meta:
        model = ConfigBackup
        fields = []

    def filter_status(self, queryset, name, value):
        value = str(value or "").strip()
        if not value:
            return queryset
        return queryset.filter(status__startswith=value)


class ConfigBackupLogFilter(django_filters.FilterSet):
    """备份记录筛选：状态前缀 + 日期范围（time_from / time_to，含首尾两天）。"""

    status = django_filters.CharFilter(method="filter_status")
    time_from = django_filters.DateFilter(field_name="time", lookup_expr="date__gte")
    time_to = django_filters.DateFilter(field_name="time", lookup_expr="date__lte")

    class Meta:
        model = ConfigBackupLog
        fields = []

    def filter_status(self, queryset, name, value):
        value = str(value or "").strip()
        if not value:
            return queryset
        return queryset.filter(status__startswith=value)


class ConfigBackupSerializer(AuditSerializer):
    asset_name = serializers.CharField(source="asset.name", read_only=True, default=None)
    ip = serializers.CharField(source="asset.mgmt_ip", read_only=True, default=None)
    hostname = serializers.CharField(source="asset.hostname", read_only=True, default=None)
    vendor = serializers.CharField(source="asset.vendor", read_only=True, default=None)
    backup_exempt = serializers.BooleanField(source="asset.backup_exempt", read_only=True, default=False)

    class Meta:
        model = ConfigBackup
        fields = "__all__"


class ConfigBackupLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfigBackupLog
        fields = "__all__"


@register(key="config_backup", name="配置备份", model=ConfigBackup, group="设备监控",
          icon="FolderChecked", order=8)
class ConfigBackupViewSet(AssetLinkedMixin, ResourceViewSet):
    queryset = ConfigBackup.objects.select_related("asset")
    serializer_class = ConfigBackupSerializer
    filterset_class = ConfigBackupFilter
    search_fields = ["asset__name", "asset__hostname", "asset__mgmt_ip", "filename", "status"]
    select_related_fields = ("asset",)
    excel_fields = ("path", "filename", "status")
    excel_filename = "配置备份.xlsx"
    # 备份对象与巡检一致：设备管理里的交换机/路由器/防火墙/无线AC 自动带出，
    # 不需要再单独登记一遍设备清单（老系统是从地址对象导入的）
    asset_types = ("switch", "router", "firewall", "ac")

    def sync_assets(self):
        added = super().sync_assets()
        # 与资产上的「免备份」标签保持同步：标记后状态显示免备份，取消后回到待备份
        ConfigBackup.objects.filter(asset__backup_exempt=True).exclude(
            status="免备份").update(status="免备份")
        ConfigBackup.objects.filter(asset__backup_exempt=False, status="免备份").update(status="")
        return added

    def list(self, request, *args, **kwargs):
        self.sync_assets()
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="备份状态总览（成功/失败/排队/备份中）", responses={200: dict})
    @action(methods=["get"], detail=False, permission_classes=[IsAuthenticated])
    def summary(self, request):
        """首页式统计：一次返回各状态台数、失败原因分布与失败设备清单。"""
        self.sync_assets()
        qs = self.get_queryset()
        rows = list(qs.values("pk", "status", "asset__name", "asset__mgmt_ip",
                              "asset__vendor", "asset__backup_exempt",
                              "update_datetime").order_by("pk"))
        buckets = {"成功": 0, "失败": 0, "排队中": 0, "备份中": 0, "未备份": 0, "免备份": 0}
        failed_items, reasons = [], Counter()
        for row in rows:
            if row.get("asset__backup_exempt"):
                buckets["免备份"] += 1
                continue
            status = str(row.get("status") or "")
            if not status:
                buckets["未备份"] += 1
                continue
            key = next((k for k in ("成功", "失败", "排队中", "备份中") if status.startswith(k)), "未备份")
            buckets[key] += 1
            if key == "失败":
                reason = status.split("：", 1)[-1].strip()
                short = reason.split(":", 1)[0].strip() if ":" in reason else reason
                reasons[short[:40]] += 1
                failed_items.append({
                    "id": row["pk"],
                    "asset_name": row.get("asset__name") or "-",
                    "ip": row.get("asset__mgmt_ip") or "-",
                    "vendor": row.get("asset__vendor") or "-",
                    "reason": reason,
                    "update_datetime": row.get("update_datetime"),
                })
        return ok({
            "total": len(rows),
            **buckets,
            "failed_reasons": [{"reason": name, "count": count}
                               for name, count in reasons.most_common(8)],
            "failed_items": failed_items,
        })

    @extend_schema(summary="批量备份配置", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def batch_backup(self, request):
        self.sync_assets()
        queryset = self.get_queryset()
        ids = request.data.get("ids")
        if ids and ids != "all":
            queryset = queryset.filter(pk__in=ids)
        candidates = list(queryset)
        exempt_rows = [obj for obj in candidates if obj.asset_id and obj.asset.backup_exempt]
        rows = [(obj, obj.asset.mgmt_ip) for obj in candidates
                if obj.asset_id and obj.asset.mgmt_ip and not obj.asset.backup_exempt]
        if not rows:
            if exempt_rows:
                return ok({"total": 0, "skipped_exempt": len(exempt_rows)},
                          msg=f"所选 {len(exempt_rows)} 台设备均已标记「免备份」，已跳过，不执行备份")
            return ok({"total": 0}, msg="没有可备份的设备（请先在设备管理里填写管理IP）")

        # 单台要 SSH 抓配置、失败重试 3 次，几百台放请求里必然超时：
        # 接口只标「排队中」并投递任务，worker 跑完页面自动刷新就能看到结果
        target_ids = [obj.pk for obj, _ip in rows]
        ConfigBackup.objects.filter(pk__in=target_ids).update(status="排队中")
        from plugins.config_backup.tasks import backup_configs

        try:
            backup_configs.delay(target_ids)
        except Exception as exc:  # noqa: BLE001  broker 不可用时给出明确提示
            # 状态不能停在「排队中」：否则页面永远等不到结果、也无法再次备份
            ConfigBackup.objects.filter(pk__in=target_ids).update(
                status=f"失败：任务投递失败：{exc}"[:250])
            raise BizError(f"备份任务投递失败：{exc}")
        write_operation_log(request, module="配置备份",
                            message=f"提交批量配置备份：{len(target_ids)} 台（后台执行）")
        return ok({"total": len(target_ids), "queued": len(target_ids)},
                  msg=f"已提交后台备份：{len(target_ids)} 台，稍后自动刷新查看结果")


    @extend_schema(summary="查看备份文件内容", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def content(self, request):
        pk = request.data.get("id")
        row = self.get_queryset().filter(pk=pk).first()
        if not row or not row.filename:
            raise BizError("该设备还没有备份文件")
        data, error = _read_backup(row.filename)
        if error:
            raise BizError(error)
        return ok(data)

    @extend_schema(summary="查看备份定时设置", responses={200: dict})
    @action(methods=["get"], detail=False)
    def backup_config(self, request):
        cfg = ConfigBackupSchedule.load()
        return ok({"enabled": cfg.enabled, "mode": cfg.mode,
                   "interval_days": cfg.interval_days, "weekdays": cfg.weekdays,
                   "hour": cfg.hour, "minute": cfg.minute,
                   "scope": cfg.scope, "retention_days": cfg.retention_days,
                   "last_run": cfg.last_run, "last_result": self._last_result()})

    @staticmethod
    def _last_result():
        from django.core.cache import cache
        from plugins.config_backup.tasks import LAST_RESULT_KEY
        return cache.get(LAST_RESULT_KEY)

    @extend_schema(summary="保存备份定时设置", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def set_backup_config(self, request):
        cfg = ConfigBackupSchedule.load()
        try:
            hour = int(request.data.get("hour", cfg.hour))
            minute = int(request.data.get("minute", cfg.minute))
            retention = int(request.data.get("retention_days", cfg.retention_days))
        except (TypeError, ValueError):
            raise BizError("时间或保留天数格式不正确")
        if not 0 <= hour <= 23 or not 0 <= minute <= 59:
            raise BizError("时间需在 00:00 ~ 23:59 之间")
        mode = str(request.data.get("mode", cfg.mode) or "daily")
        if mode not in ("daily", "interval", "weekly"):
            raise BizError("执行方式只能是 每天 / 每隔N天 / 每周指定星期")
        try:
            interval = int(request.data.get("interval_days", cfg.interval_days))
        except (TypeError, ValueError):
            interval = 3
        weekdays = str(request.data.get("weekdays", cfg.weekdays) or "1")
        if any(not str(day).strip().isdigit() or not 1 <= int(day) <= 7
               for day in weekdays.split(",") if day.strip()):
            raise BizError("星期只能是 1~7（1=周一，7=周日），多个用逗号分隔")
        raw_enabled = request.data.get("enabled", cfg.enabled)
        if isinstance(raw_enabled, str):
            cfg.enabled = raw_enabled.strip().lower() in ("1", "true", "yes", "on")
        else:
            cfg.enabled = bool(raw_enabled)
        cfg.mode = mode
        cfg.interval_days = max(1, min(interval, 365))
        cfg.weekdays = weekdays
        cfg.hour, cfg.minute = hour, minute
        cfg.scope = "all" if request.data.get("scope") == "all" else "in_use"
        cfg.retention_days = max(1, min(retention, 365))
        cfg.save()
        when = f"{hour:02d}:{minute:02d}"
        label = {"daily": f"每天 {when}", "interval": f"每 {cfg.interval_days} 天 {when}",
                 "weekly": f"每周 {cfg.weekdays} {when}"}[mode]
        msg = (f"已开启定时备份：{label} 备份{'全部设备' if cfg.scope == 'all' else '在用设备'}"
               if cfg.enabled else "定时备份已关闭")
        write_operation_log(request, module="配置备份", message=f"保存备份定时设置：{msg}")
        return ok({"enabled": cfg.enabled, "mode": cfg.mode,
                   "interval_days": cfg.interval_days, "weekdays": cfg.weekdays,
                   "hour": cfg.hour, "minute": cfg.minute,
                   "scope": cfg.scope, "retention_days": cfg.retention_days}, msg=msg)

    @extend_schema(summary="批量标记/取消免备份标签", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def batch_set_exempt(self, request):
        """顶部工具条批量操作：选中的设备统一打上或取消「免备份」标签。"""
        from django.utils import timezone

        ids = request.data.get("ids") or []
        if isinstance(ids, str):
            ids = [ids]
        if not ids:
            raise BizError("请先勾选要操作的设备")
        exempt = request.data.get("exempt", True)
        if isinstance(exempt, str):
            exempt = exempt.strip().lower() in ("1", "true", "yes", "on")
        else:
            exempt = bool(exempt)
        rows = list(self.get_queryset().select_related("asset").filter(pk__in=ids))
        if not rows:
            raise BizError("未找到选中的设备")
        asset_ids = [row.asset_id for row in rows if row.asset_id]
        from plugins.assets.models import Asset

        now = timezone.now()
        Asset.objects.filter(pk__in=asset_ids).update(backup_exempt=exempt, update_datetime=now)
        for row in rows:
            if exempt:
                status = "免备份"
            else:
                # 取消标签时恢复已有配置文件的「成功」状态，避免清成未备份
                status = "成功" if row.filename else ""
            ConfigBackup.objects.filter(pk=row.pk).update(status=status, update_datetime=now)
        label = "标记" if exempt else "取消"
        msg = (f"已{label}「免备份」标签：{len(rows)} 台，"
               + ("定时/批量/单台备份都会跳过这些设备" if exempt else "下次备份将重新纳入"))
        write_operation_log(request, module="配置备份", message=msg)
        return ok({"updated": len(rows), "exempt": exempt}, msg=msg)

    @extend_schema(summary="标记/取消免备份标签", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def set_exempt(self, request):
        """给设备打上/取消「免备份」标签；带此标签的设备批量与定时备份都会跳过。"""
        from django.utils import timezone

        pk = request.data.get("id")
        row = self.get_queryset().filter(pk=pk).first()
        if not row or not row.asset_id:
            raise BizError("未找到该设备")
        exempt = request.data.get("exempt", True)
        if isinstance(exempt, str):
            exempt = exempt.strip().lower() in ("1", "true", "yes", "on")
        else:
            exempt = bool(exempt)
        row.asset.backup_exempt = exempt
        row.asset.save(update_fields=["backup_exempt", "update_datetime"])
        row.status = "免备份" if exempt else ("成功" if row.filename else "")
        row.update_datetime = timezone.now()
        row.save(update_fields=["status", "update_datetime"])
        write_operation_log(
            request, module="配置备份",
            message=f"{'标记' if exempt else '取消'}免备份标签："
                    f"{row.asset.name}（{row.asset.mgmt_ip or '-'}）")
        return ok({"id": row.pk, "exempt": exempt},
                  msg="已标记「免备份」，批量/定时/单台备份都会跳过该设备" if exempt
                  else "已取消「免备份」标签，下次备份将重新纳入")

    @extend_schema(summary="立即备份单台设备", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def backup_one(self, request):
        pk = request.data.get("id")
        row = self.get_queryset().filter(pk=pk).first()
        if not row or not row.asset_id or not row.asset.mgmt_ip:
            raise BizError("未找到该设备或设备未配置管理IP")
        if row.asset.backup_exempt:
            raise BizError("该设备已标记「免备份」标签，已跳过配置备份；如需备份请先取消标签")
        from plugins.config_backup.tasks import backup_configs

        row.status = "排队中"
        row.save(update_fields=["status", "update_datetime"])
        try:
            backup_configs.delay([row.pk])
        except Exception as exc:  # noqa: BLE001
            row.status = f"失败：任务投递失败：{exc}"[:250]
            row.save(update_fields=["status", "update_datetime"])
            raise BizError(f"备份任务投递失败：{exc}")
        write_operation_log(request, module="配置备份",
                            message=f"提交单台配置备份：{row.asset.name}（{row.asset.mgmt_ip}）")
        return ok({"id": row.pk, "total": 1}, msg=f"已提交「{row.asset.mgmt_ip}」的备份任务")


@register(key="config_backup_log", name="备份记录", model=ConfigBackupLog, group="设备监控",
          icon="Files", order=8)
class ConfigBackupLogViewSet(ResourceViewSet):
    queryset = ConfigBackupLog.objects.all()
    serializer_class = ConfigBackupLogSerializer
    filterset_class = ConfigBackupLogFilter
    search_fields = ["ip", "hostname", "asset_name", "filename", "status"]
    ordering_fields = ["id", "time"]
    excel_fields = ("time", "asset_name", "ip", "hostname", "filename", "status")
    excel_filename = "配置备份记录.xlsx"
    http_method_names = ["get", "delete", "post", "head", "options"]

    @extend_schema(summary="按天汇总备份记录", responses={200: dict})
    @action(methods=["get"], detail=False, permission_classes=[IsAuthenticated])
    def daily_summary(self, request):
        """近 N 天每天的成功/失败条数，供页面按天快速查看。"""
        from datetime import date, timedelta

        from django.db.models import Count, Q
        from django.db.models.functions import TruncDate

        try:
            days = max(1, min(int(request.query_params.get("days", 14)), 90))
        except (TypeError, ValueError):
            days = 14
        since = date.today() - timedelta(days=days - 1)
        rows = (self.filter_queryset(self.get_queryset())
                .filter(time__date__gte=since)
                .annotate(day=TruncDate("time"))
                .values("day")
                .annotate(total=Count("id"),
                          success=Count("id", filter=Q(status__startswith="成功")),
                          failed=Count("id", filter=Q(status__startswith="失败")))
                .order_by("-day"))
        return ok({"days": [
            {"date": str(row["day"]), "total": row["total"],
             "success": row["success"], "failed": row["failed"]}
            for row in rows
        ]})

    @extend_schema(summary="查看历史备份文件内容", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def content(self, request):
        pk = request.data.get("id")
        row = self.get_queryset().filter(pk=pk).first()
        if not row or not row.filename:
            raise BizError("该记录没有备份文件")
        data, error = _read_backup(row.filename)
        if error:
            raise BizError(error)
        return ok(data)
