import logging

from django.db.models import CharField
from django_filters import rest_framework as filters
from rest_framework import serializers
from rest_framework.decorators import action

from core.mixins import BatchPingMixin
from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.assets.models import ASSET_TYPE_CHOICES, Asset

logger = logging.getLogger(__name__)


def _resolve_open_alerts(asset, send=True):
    """资产转为非在用（临停 / 闲置 / 报废）或被删除时，闭环该 IP 未恢复的离线 / SNMP 告警。

    否则设备标记临停后，之前那条「设备离线」会一直挂在首页横幅上。
    删除资产时用 send=False：告警要收掉，但不能给群里发一条「设备已恢复」——
    设备其实是被删了，不是恢复在线。
    """
    if not asset.mgmt_ip:
        return
    try:
        from plugins.alerts import notify

        for kind in ("offline", "snmp"):
            notify.resolve(kind, asset.mgmt_ip, asset.name, send=send)
    except Exception:  # noqa: BLE001  告警插件异常不影响资产保存
        pass


def _probe_now(asset):
    """恢复「在用」后立即补测一次，列表上的在线状态不用等下一轮定时巡检。"""
    try:
        from core.mixins import run_batch_ping

        view = AssetViewSet()
        pinged = run_batch_ping(view, Asset.objects.filter(pk=asset.pk),
                                include_results=True)
        # 与手动/自动探测走同一条收尾逻辑：回写巡检状态、触发离线/恢复告警
        view.after_batch_ping([asset.pk], pinged.get("results") or {},
                              pinged.get("before_online") or {})
    except Exception:  # noqa: BLE001  探测失败不影响保存
        logger.warning("资产恢复在用后的补测失败：%s", asset.pk, exc_info=True)


class AssetFilter(filters.FilterSet):
    """支持 asset_type=ap,camera,door 这种多值写法（「全部类型」聚合视图用）。"""

    asset_type = filters.CharFilter(method="filter_asset_type")

    class Meta:
        model = Asset
        fields = ["asset_type", "area", "online", "vendor", "asset_state", "backup_exempt"]

    def filter_asset_type(self, qs, name, value):
        codes = [item.strip() for item in str(value).split(",") if item.strip()]
        return qs.filter(asset_type__in=codes) if codes else qs


class AssetSerializer(AuditSerializer):
    asset_type_display = serializers.CharField(source="get_asset_type_display", read_only=True)
    asset_state_display = serializers.CharField(source="get_asset_state_display", read_only=True)
    online_display = serializers.CharField(source="get_online_display", read_only=True)

    class Meta:
        model = Asset
        fields = "__all__"

    def update(self, instance, validated_data):
        before = instance.asset_state
        asset = super().update(instance, validated_data)
        # 「免备份」标签变化时同步配置备份状态行，列表上立刻能看出来
        if "backup_exempt" in validated_data:
            from django.utils import timezone

            from plugins.config_backup.models import ConfigBackup

            for backup in ConfigBackup.objects.filter(asset_id=asset.pk):
                # 取消免备份时保留历史成功状态，不把「上次成功」清成未备份
                backup.status = "免备份" if asset.backup_exempt else ("成功" if backup.filename else "")
                backup.save(update_fields=["status", "update_datetime"])
        if before == asset.asset_state:
            return asset
        if asset.asset_state != "in_use":
            # 停止监控后不再保留「在线/离线」结论，避免列表上显示一个过期的在线状态
            if asset.online != "unknown":
                asset.online = "unknown"
                asset.save(update_fields=["online", "update_datetime"])
            _resolve_open_alerts(asset)
        else:
            # 恢复在用：立即补测一次，在线状态与巡检结论立刻同步（否则要等下一轮定时巡检）
            _probe_now(asset)
            asset.refresh_from_db(fields=["online", "status", "delay", "last_seen"])
        return asset


@register(key="assets", name="设备管理", model=Asset, group="资产管理",
          icon="Box", order=1)
class AssetViewSet(BatchPingMixin, ResourceViewSet):
    """所有资产统一入口：交换机 / 防火墙 / AP / 物联网 / 服务器 都在这一张表里。"""

    queryset = Asset.objects.all()
    serializer_class = AssetSerializer
    # 业务必填：三者同步驱动表单星号、接口校验、导入模板标红
    required_fields = ("name", "asset_type", "area")
    filterset_class = AssetFilter
    filterset_fields = ["asset_type", "area", "online", "vendor", "asset_state"]
    search_fields = ["name", "hostname", "mgmt_ip", "sn", "vendor", "model", "mac", "location", "area"]
    # 排序白名单：覆盖列表上全部可点排序列
    # delay_num/online_num/type_order 是 get_queryset 里注解出来的"语义正确"的排序列：
    # 时延按数值而不是文本（9.9ms < 10ms），在线按 在线→离线→未知，类型按下拉顺序
    ordering_fields = ["id", "name", "asset_type", "asset_state", "area", "mgmt_ip", "vendor",
                       "model", "sn", "online", "delay", "last_seen",
                       "online_num", "offline_first", "delay_num", "type_order", "state_order"]
    excel_fields = ("name", "hostname", "asset_type", "asset_state", "area", "location", "vendor",
                    "model", "sn", "mgmt_ip", "mac", "switch_ip", "switch_port", "status",
                    "online", "owner")
    excel_filename = "设备资产.xlsx"
    # 导入按序列号查重：堆叠设备一个管理IP对应多个成员序列号，
    # 同 IP 不同 SN 的两行都能导入；SN 留空或填"-"的行不查重
    import_dedup_fields = ("sn",)
    ping_field = "mgmt_ip"
    status_field = "status"
    # 列表上的「在线」列读的是 online（unknown/online/offline），
    # 不写这个字段的话探测完看起来"没生效"——状态只更新到了不展示的「设备状态」列
    online_field = "online"
    delay_field = "delay"
    online_time_field = "last_seen"

    def perform_destroy(self, instance):
        """删除资产：只删资产本身与自动生成的巡检/备份状态行。

        以前这里以「有巡检/监控/备份记录」为由拒绝删除，但那些行是打开页面或
        自动巡检时由 sync_assets 自动补出来的**状态行**，并不代表真有历史；
        结果几乎所有网络设备都删不掉（连刚录错的资产也删不了）。
        真正的历史是 DeviceCheckLog / ConfigBackupLog，它们按 IP/名称独立留存，
        不随资产删除。这里恢复成正常删除，并在删前静默闭环该 IP 的未恢复告警。

        ResourceViewSet.destroy / multiple_delete 可能传 QuerySet，统一按列表处理。
        """
        from django.db.models import QuerySet

        targets = list(instance) if isinstance(instance, QuerySet) else [instance]
        for item in targets:
            _resolve_open_alerts(item, send=False)
            item.delete()

    # ---- 探测后的收尾：巡检状态 + 告警 ----
    def after_batch_ping(self, ids, results, before_online):
        """手动「批量探测」与定时自动探测共用：回写巡检状态并触发告警。

        网络设备（交换机/路由器/防火墙/AC）交给巡检的 probe_assets：
        它会写巡检快照、更新状态，并在状态变成「不可达」时发离线告警。
        AP / 摄像头 / 门禁等没有巡检行的资产，在这里直接按在线状态变化发告警，
        否则这些设备 ping 不通永远不会有提醒。
        """
        if not ids:
            return
        results = results or {}

        assets = list(Asset.objects.filter(id__in=ids))
        self._emit_offline_alerts(assets, results, before_online or {})

        try:
            from django.db.models import Q

            from plugins.device_check.api import DeviceCheckViewSet, probe_assets
            from plugins.device_check.models import DeviceCheck

            check_view = DeviceCheckViewSet()
            check_view.sync_assets()
            # 本轮探测到的资产 + 所有非在用资产：
            # 后者不 ping，但要把巡检状态刷成「临停/闲置/报废」，否则会一直停在旧结论
            check_qs = (DeviceCheck.objects.select_related("asset")
                        .filter(Q(asset_id__in=ids) | ~Q(asset__asset_state="in_use")))
            probe_assets(check_qs, results=results)
        except Exception:  # noqa: BLE001  巡检/告警异常不影响探测结果返回
            logger.warning("探测后同步巡检状态失败", exc_info=True)

    @staticmethod
    def _emit_offline_alerts(assets, results, before_online):
        """非网络资产的离线/恢复告警。

        离线不依赖「上一轮在线、这一轮离线」的变化沿：设备可能在新代码上线前
        就已经是离线状态，靠变化沿会永远不告警。每轮都调 emit，由 notify 内部的
        未恢复抑制与冷却去重；恢复只在「上一轮确实离线」时调 resolve，避免每轮
        对几百台在线设备做无意义的告警表查询。
        """
        try:
            from plugins.alerts import notify
            from plugins.device_check.api import DeviceCheckViewSet
        except Exception:  # noqa: BLE001  告警插件未安装时静默跳过
            return

        network_types = set(DeviceCheckViewSet.asset_types)
        offline = []
        for asset in assets:
            ip = asset.mgmt_ip
            if not ip or ip in ("-",) or ip not in results:
                continue
            if asset.asset_state != "in_use":
                continue
            if asset.asset_type in network_types:
                continue  # 网络设备由 probe_assets 统一处理，避免同一 IP 重复告警

            reachable = results[ip][0]
            if reachable:
                if before_online.get(asset.id) == "offline":
                    notify.resolve("offline", ip, asset.name)
            else:
                offline.append((ip, asset.name))
        if offline:
            # 与网络设备同一口径：推送前并发复检，确认真的不可达才告警
            notify.emit_offline_batch(offline)

    def probe_queryset(self):
        """自动探测只打「在用」资产。

        临停 / 闲置 / 报废 的资产照常留在台账里（设备还在，不建议删），
        但不再自动 ping、不产生离线告警；手动「批量探测」仍可对它们单独测。
        """
        return self.get_queryset().filter(asset_state="in_use")

    def batch_update(self, request, *args, **kwargs):
        """批量改资产状态时，同样要把变为非在用的设备告警闭环。"""
        state = (request.data.get("values") or {}).get("asset_state")
        keys = request.data.get("keys") or request.data.get("ids") or []
        if state and state != "in_use" and keys:
            for asset in Asset.objects.filter(pk__in=keys):
                _resolve_open_alerts(asset)
        response = super().batch_update(request, *args, **kwargs)
        if state and state != "in_use" and keys:
            # 不再监控的设备清掉在线结论，避免看到过期的「在线」
            Asset.objects.filter(pk__in=keys).update(online="unknown")
        elif state == "in_use" and keys:
            # 恢复在用：异步补测，避免批量操作把请求拖住
            try:
                from plugins.device_check.tasks import probe_asset

                for asset_id in Asset.objects.filter(pk__in=keys).values_list("id", flat=True):
                    probe_asset.delay(asset_id)
            except Exception:  # noqa: BLE001  队列不可用时不阻塞保存
                pass
        return response

    @action(methods=["get"], detail=False)
    def options(self, request):
        """模型 choices + 厂商标的去重列表（搜索区「厂商」下拉用）。"""
        response = super().options(request)
        payload = dict(response.data.get("data") or {})
        vendors = (Asset.objects.exclude(vendor__isnull=True).exclude(vendor="")
                   .values_list("vendor", flat=True).distinct().order_by("vendor"))
        payload["vendor"] = [{"label": value, "value": value} for value in vendors]
        return ok(payload)

    def get_queryset(self):
        """注解三列"语义正确"的排序键（列表排序用，见 ordering_fields）。

        - delay_num：REPLACE 掉 ms 后转数值，"9.9ms"按 9.9 排，"-" 沉底；
        - online_num：在线(0)→离线(1)→未知(2)，升序即"在线在前"；
        - type_order：按 ASSET_TYPE_CHOICES 的下拉顺序排，而不是按代码字母序。
        """
        from django.db.models import Case, FloatField, F, Func, IntegerField, Value, When
        from django.db.models.functions import Cast, Coalesce

        delay_clean = Func(
            Func(F("delay"), Value("ms"), Value(""), function="REPLACE"),
            Value("-"), Value("999999"),
            function="REPLACE",
            output_field=CharField(),
        )
        qs = super().get_queryset().annotate(
            delay_num=Coalesce(Cast(delay_clean, output_field=FloatField()), Value(999999.0)),
            online_num=Case(
                When(online="online", then=Value(0)),
                When(online="offline", then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
            # 默认视图用：离线(0) → 未知(1) → 在线(2)，升序即离线置顶
            offline_first=Case(
                When(online="offline", then=Value(0)),
                When(online="unknown", then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
            type_order=Case(
                *[When(asset_type=code, then=Value(index))
                  for index, (code, _) in enumerate(ASSET_TYPE_CHOICES)],
                default=Value(99),
                output_field=IntegerField(),
            ),
            # 资产状态按「在用→临停→闲置→报废」排，而不是按代码字母序
            state_order=Case(
                When(asset_state="in_use", then=Value(0)),
                When(asset_state="suspended", then=Value(1)),
                When(asset_state="idle", then=Value(2)),
                When(asset_state="scrapped", then=Value(3)),
                default=Value(9),
                output_field=IntegerField(),
            ),
        )
        return qs

    @action(methods=["get"], detail=False)
    def stats(self, request):
        """按类型 / 按区域统计总量与在线数（数据量小，直接在内存汇总，避免数据库方言差异）。

        可选查询参数：asset_types=ap,camera,door、asset_state=in_use。
        AP 监控页用它把卡片口径与下方明细保持一致；首页不传＝全量口径。
        """
        labels = dict(ASSET_TYPE_CHOICES)
        base = Asset.objects.all()
        types = [item.strip() for item in str(request.query_params.get("asset_types") or "")
                 .split(",") if item.strip()]
        if types:
            base = base.filter(asset_type__in=types)
        state = str(request.query_params.get("asset_state") or "").strip()
        if state:
            base = base.filter(asset_state=state)
        type_bucket = {}
        for row in base.values("asset_type", "online", "area", "asset_state"):
            item = type_bucket.setdefault(
                row["asset_type"], {"total": 0, "online": 0, "offline": 0, "inactive": 0})
            item["total"] += 1
            if row["asset_state"] != "in_use":
                # 临停 / 闲置 / 报废：资产还在账上，但不算离线，单独计数
                item["inactive"] += 1
            elif row["online"] == "online":
                item["online"] += 1
            elif row["online"] == "offline":
                item["offline"] += 1

        def shape(value, **extra):
            return {
                **extra,
                "total": value["total"],
                "online": value["online"],
                "offline": value["offline"],
                "inactive": value["inactive"],
                "unknown": value["total"] - value["online"] - value["offline"] - value["inactive"],
            }

        payload = [
            shape(value, type=key, label=labels.get(key, key))
            for key, value in type_bucket.items()
        ]
        total = sum(item["total"] for item in payload)
        online = sum(item["online"] for item in payload)
        offline = sum(item["offline"] for item in payload)
        inactive = sum(item["inactive"] for item in payload)
        return ok({
            "total": total,
            "online": online,
            "offline": offline,
            "inactive": inactive,
            "unknown": total - online - offline - inactive,
            "by_type": sorted(payload, key=lambda item: -item["total"]),
            "by_area": self._by_area(base),
            "by_floor": self._by_floor(base),
        })

    # 区域多重匹配规则：资产「所属区域」字段缺失时，
    # 先按管理 IP 的第二段网段（如 10.180.x.x）推断，再按主机名/名称里的站点关键词推断。
    # 示例规则仅作演示，请按实际网络替换为所在组织的区域与网段。
    AREA_RULES = [
        # (区域名, 管理 IP 第二段网段集合, 主机名关键词列表)
        ("办公区 A", {"180"}, ["SITE-A"]),
        ("办公区 B", {"181"}, ["SITE-B"]),
        ("办公区 C", {"182"}, ["SITE-C"]),
    ]

    @classmethod
    def match_area(cls, row):
        """区域归类的统一入口：area 字段 → IP 网段 → 主机名关键词 → 未识别区域。"""
        if row.get("area"):
            return row["area"]
        parts = (row.get("mgmt_ip") or "").split(".")
        if len(parts) == 4 and parts[0] == "10" and parts[1].isdigit():
            for name, nets, _keywords in cls.AREA_RULES:
                if parts[1] in nets:
                    return name
        host = f"{row.get('hostname') or ''}{row.get('name') or ''}".upper()
        for name, _nets, keywords in cls.AREA_RULES:
            if any(keyword in host for keyword in keywords):
                return name
        return "未识别区域"

    @classmethod
    def _by_area(cls, queryset=None):
        """按区域统计 AP / 监控 / 门禁 数量（区域字段缺失时多重匹配推断）。"""
        source = queryset if queryset is not None else Asset.objects.all()
        bucket = {}
        for row in (source
                    .filter(asset_type__in=["ap", "camera", "door"])
                    .values("asset_type", "area", "hostname", "name", "mgmt_ip")):
            area = cls.match_area(row)
            item = bucket.setdefault(area, {"ap": 0, "camera": 0, "door": 0})
            item[row["asset_type"]] = item.get(row["asset_type"], 0) + 1

        def sort_key(kv):
            name, counts = kv
            # 数量多的在前，未识别区域垫底
            return (-sum(counts.values()), name == "未识别区域")

        return [{"area": name, **counts}
                for name, counts in sorted(bucket.items(), key=sort_key)]

    @staticmethod
    def _by_floor(queryset=None):
        """按楼层（名称/位置里的 *F）统计 AP / 监控 / 门禁 数量。

        楼层从资产名称或物理位置里提取（如 HQ-A-3F-Core-SW-01 → 3F），
        提取不到的归入「未识别楼层」；按楼层数字升序。
        """
        import re

        floor_re = re.compile(r"(\d+F)(?![\w])", re.IGNORECASE)
        source = queryset if queryset is not None else Asset.objects.all()
        bucket = {}
        for row in (source
                    .filter(asset_type__in=["ap", "camera", "door"])
                    .values("asset_type", "name", "location")):
            haystack = f"{row['name'] or ''} {row['location'] or ''}"
            match = floor_re.search(haystack)
            floor = match.group(1).upper() if match else "未识别楼层"
            item = bucket.setdefault(floor, {"ap": 0, "camera": 0, "door": 0})
            item[row["asset_type"]] = item.get(row["asset_type"], 0) + 1

        def sort_key(floor):
            if floor == "未识别楼层":
                return (1, 0)
            return (0, -int(floor[:-1]))  # 楼层号大的在前（8F → 1F）

        return [
            {"floor": floor, **counts}
            for floor, counts in sorted(bucket.items(), key=lambda kv: sort_key(kv[0]))
        ]
