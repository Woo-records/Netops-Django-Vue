"""告警通知接口：配置（单行读写 + 测试发送）、记录、首页横幅数据。"""
from django.core.cache import cache
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from core.exceptions import BizError
from core.oplog import write_operation_log
from core.registry import register
from core.response import ok
from core.viewsets import ResourceViewSet
from plugins.alerts.models import AlertConfig, AlertRecord
from plugins.alerts import notify


class AlertConfigSerializer(serializers.ModelSerializer):
    email_password = serializers.SerializerMethodField()

    class Meta:
        model = AlertConfig
        fields = "__all__"

    def get_email_password(self, obj):
        # 密码不下发明文，只回是否已配置（保存时"******"视为不修改）
        return "******" if obj.email_password else ""


class AlertRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = AlertRecord
        fields = "__all__"


@register(key="alert_config", name="告警配置", model=AlertConfig, group="设备监控",
          icon="Bell", order=7)
class AlertConfigViewSet(ResourceViewSet):
    queryset = AlertConfig.objects.all()
    serializer_class = AlertConfigSerializer
    # 单行配置：只提供读写，不提供行级增删
    http_method_names = ["get", "post", "head", "options"]

    def list(self, request, *args, **kwargs):
        return ok(AlertConfigSerializer(AlertConfig.load()).data)

    def retrieve(self, request, *args, **kwargs):
        return ok(AlertConfigSerializer(AlertConfig.load()).data)

    @extend_schema(summary="保存告警配置", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def set_config(self, request):
        cfg = AlertConfig.load()
        # 限制为飞书官方机器人域名：否则有配置权限的人可以把 webhook 指向内网任意地址，
        # 「测试发送」就变成一个 SSRF 通道
        if "feishu_webhook" in request.data:
            hook = str(request.data.get("feishu_webhook") or "").strip()
            if hook and not hook.startswith("https://open.feishu.cn/open-apis/bot/v2/hook/"):
                raise BizError("飞书 Webhook 必须是 https://open.feishu.cn/open-apis/bot/v2/hook/ 开头的地址")
        bool_fields = ("offline_enabled", "threshold_enabled", "homepage_enabled",
                       "feishu_enabled", "email_enabled", "email_use_ssl",
                       "verify_before_send")
        str_fields = ("feishu_webhook", "email_host", "email_user", "email_recipients",
                      "ignore_rules")
        for key in bool_fields:
            if key in request.data:
                setattr(cfg, key, bool(request.data.get(key)))
        for key in str_fields:
            if key in request.data:
                setattr(cfg, key, str(request.data.get(key) or "").strip() or None)
        if "cooldown_minutes" in request.data:
            try:
                minutes = int(request.data.get("cooldown_minutes") or 30)
            except (TypeError, ValueError):
                minutes = 30
            cfg.cooldown_minutes = max(1, min(minutes, 1440))
        if "watch_interval_minutes" in request.data:
            try:
                minutes = int(request.data.get("watch_interval_minutes") or 2)
            except (TypeError, ValueError):
                minutes = 2
            # 跟踪间隔决定恢复感知速度：最短 1 分钟，最长 30 分钟
            cfg.watch_interval_minutes = max(1, min(minutes, 30))
        if "email_port" in request.data:
            try:
                port = int(request.data.get("email_port") or 465)
            except (TypeError, ValueError):
                port = 465
            cfg.email_port = max(1, min(port, 65535))
        # 密码留空 / 掩码视为不修改
        pwd = str(request.data.get("email_password") or "")
        if pwd and pwd != "******":
            # P2-10：邮箱口令加密后落库
            from core.crypto import encrypt
            cfg.email_password = encrypt(pwd.strip())
        cfg.save()
        write_operation_log(request, module="告警通知",
                            message=(f"保存告警配置：离线={'开' if cfg.offline_enabled else '关'}，"
                                     f"指标/SNMP={'开' if cfg.threshold_enabled else '关'}，"
                                     f"首页={'开' if cfg.homepage_enabled else '关'}，"
                                     f"飞书={'开' if cfg.feishu_enabled else '关'}，"
                                     f"邮件={'开' if cfg.email_enabled else '关'}，"
                                     f"冷却={cfg.cooldown_minutes}分钟"))
        return ok(AlertConfigSerializer(cfg).data, msg="告警配置已保存")

    @extend_schema(summary="测试告警渠道", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def test(self, request):
        channel = request.data.get("channel", "feishu")
        msg = notify.send_test(channel)
        write_operation_log(request, module="告警通知", message=f"测试告警渠道：{channel}（{msg}）")
        return ok(msg=msg)


@register(key="alert_record", name="告警记录", model=AlertRecord, group="设备监控",
          icon="BellFilled", order=8)
class AlertRecordViewSet(ResourceViewSet):
    queryset = AlertRecord.objects.all()
    serializer_class = AlertRecordSerializer
    filterset_fields = ["kind", "level", "resolved"]
    search_fields = ["source_ip", "asset_name", "title"]
    ordering_fields = ["id", "time", "level"]
    excel_fields = ("time", "kind_display", "level", "source_ip", "asset_name", "title",
                    "channels", "resolved")
    excel_filename = "告警记录.xlsx"
    # 只读 + 删除：不提供新增/编辑
    # resolve/ignore 用 PUT、clear 用 POST，必须放行，否则自定义动作一律 405
    http_method_names = ["get", "post", "put", "delete", "head", "options"]

    @extend_schema(summary="手动标记恢复", request=dict, responses={200: dict})
    @action(methods=["put"], detail=False)
    def resolve(self, request):
        """手动闭环（如阈值告警一直未恢复但运维已确认处理）并发送恢复通知。

        以前这里只改数据库，飞书群里只有告警、没有恢复，看起来像问题一直挂着。
        现在按「类型 + IP」归并后走 notify.resolve（只对真正收到过告警的渠道发恢复）：
        3 项以内逐条发，超过 3 项发一条汇总，避免批量清理时刷屏。
        """
        ids = request.data.get("ids") or []
        scope = str(request.data.get("scope") or "").lower()
        if not ids and scope != "all":
            return ok(msg="未指定要恢复的告警")
        from django.utils import timezone

        queryset = AlertRecord.objects.filter(resolved=False)
        if scope != "all":
            queryset = queryset.filter(pk__in=ids)
        rows = list(queryset)
        if not rows:
            return ok({"count": 0}, msg="没有未恢复的告警")

        # 同一设备同一类型可能有多条未恢复记录，归并后只发一条恢复通知
        targets = {}
        for row in rows:
            targets.setdefault((row.kind, row.source_ip or ""), row)

        if len(targets) <= 3:
            for (kind, ip), row in targets.items():
                notify.resolve(kind, ip, row.asset_name, send=True, manual=True)
        else:
            for (kind, ip), row in targets.items():
                notify.resolve(kind, ip, row.asset_name, send=False)
            now = timezone.now().strftime("%Y-%m-%d %H:%M:%S")
            detail = "、".join(
                f"{ip or row.asset_name or '-'}（{row.kind_display or row.kind}）"
                for (kind, ip), row in list(targets.items())[:10])
            more = f" 等 {len(targets)} 项" if len(targets) > 10 else ""
            notify.broadcast(
                f"【已手动确认恢复】告警批量处理\n"
                f"恢复时间：{now}\n"
                f"恢复数量：{len(targets)} 项\n"
                f"恢复设备：{detail}{more}")

        # 兜底：notify.resolve 只处理仍存在的未恢复记录，这里按原选中范围计数
        updated = len(rows)
        # 顺手清掉冷却占位：设备真的再出问题时能立刻重新告警，而不是等冷却结束
        for row in rows:
            cache.delete(f"alert_dedup:{row.kind}:{row.source_ip}")
        write_operation_log(request, module="告警通知",
                            message=f"手动恢复告警：{updated} 条（已发恢复通知）")
        return ok({"count": updated}, msg=f"已标记 {updated} 条告警为已恢复，并发送恢复通知")

    @extend_schema(summary="按类型忽略告警", request=dict, responses={200: dict})
    @action(methods=["put"], detail=False)
    def ignore(self, request):
        """忽略选中的告警**类型**，而不是整台设备。

        例如只忽略 SNMP 无数据告警，ICMP 离线告警仍是最高优先级、照常推送。
        """
        ids = request.data.get("ids") or []
        ips = request.data.get("ips") or []
        kinds_req = request.data.get("kinds") or []
        rows = list(AlertRecord.objects.filter(pk__in=ids, resolved=False)) if ids else []

        targets = {}
        for row in rows:
            if row.source_ip:
                targets.setdefault(row.source_ip, set()).add(row.kind)
        for ip in ips:
            ip = str(ip).strip()
            if not ip:
                continue
            kinds = [str(kind) for kind in kinds_req if str(kind) in ("offline", "snmp", "threshold")]
            targets.setdefault(ip, set()).update(kinds or ("snmp", "threshold"))
        if not targets:
            raise BizError("未指定要忽略的告警类型")

        cfg = AlertConfig.load()
        rules = [item.strip() for item in (cfg.ignore_rules or "").replace("\n", ",").split(",")
                 if item.strip()]
        for ip, kinds in targets.items():
            for kind in kinds:
                token = f"{kind}:{ip}"
                if token not in rules:
                    rules.append(token)
        cfg.ignore_rules = ",".join(rules)
        cfg.save(update_fields=["ignore_rules"])

        done = 0
        for ip, kinds in targets.items():
            for kind in kinds:
                if AlertRecord.objects.filter(kind=kind, source_ip=ip, resolved=False).exists():
                    notify.resolve(kind, ip, None, send=False)
                    done += 1
        write_operation_log(request, module="告警通知",
                            message=(f"按类型忽略告警：{'; '.join(f'{k}:{ip}' for ip, ks in targets.items() for k in ks)}，"
                                     f"闭环 {done} 条历史记录"))
        return ok({"count": done, "rules": cfg.ignore_rules},
                  msg=f"已忽略 {sum(len(v) for v in targets.values())} 类告警，闭环 {done} 条历史记录")

    @extend_schema(summary="清空告警记录", request=dict, responses={200: dict})
    @action(methods=["post"], detail=False)
    def clear(self, request):
        """清空记录：默认只清已恢复，scope=all 时连未恢复一起清。"""
        scope = str(request.data.get("scope") or "resolved").lower()
        queryset = AlertRecord.objects.all()
        if scope == "resolved":
            queryset = queryset.filter(resolved=True)
        elif scope == "unresolved":
            queryset = queryset.filter(resolved=False)
        count = queryset.delete()[0]
        write_operation_log(request, module="告警通知",
                            message=f"清空告警记录：{count} 条（范围={scope}）")
        return ok({"count": count}, msg=f"已清空 {count} 条告警记录")


class AlertActiveView(APIView):
    """首页横幅：未恢复告警概要。登录即可读（所有角色都应能看到告警提示）。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="首页未恢复告警", responses={200: dict})
    def get(self, request):
        records = AlertRecord.objects.filter(resolved=False)
        items = list(records[:20])
        return ok({
            "count": records.count(),
            "items": AlertRecordSerializer(items, many=True).data,
        })


urlpatterns = [
    # 首页横幅专用：登录即可读，无需菜单按钮授权（与 /api/alert_record/ 的 RBAC 无关）
    path("alerts/active/", AlertActiveView.as_view()),
]
