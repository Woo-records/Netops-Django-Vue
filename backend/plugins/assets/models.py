"""统一资产模型。

原先把"同一台设备"拆成四张表（设备信息 / 地址对象 / 网络设备台账 / 物联网设备）
再加一张物联网台账，同一台交换机要在 2~3 个页面重复登记，且巡检、监控、备份各挂一张表，
导致"改一个 IP 要改三处"。

这里收敛成一张 net_asset：
- 资产主数据（类型 / 区域 / 厂商 / 型号 / SN / 管理 IP）
- 接入信息（MAC / 交换机 / 端口 / AP）——原物联网台账字段
- 运行状态（在线、时延、最近在线）——巡检与监控回写
巡检 / 性能监控 / 配置备份 只保留"结果表"，通过外键指向资产，不再各自维护设备清单。

注意：sn / mgmt_ip 均不设唯一约束——堆叠设备是"一个管理 IP、N 个成员序列号"，
两行可以填同一个管理 IP；导入查重按序列号做（见 AssetViewSet.import_dedup_fields）。
"""
from django.db import models

from core.models import AuditModel

ASSET_TYPE_CHOICES = (
    ("switch", "交换机"),
    ("router", "路由器"),
    ("firewall", "防火墙"),
    ("ac", "无线控制器"),
    ("ap", "无线AP"),
    ("camera", "监控摄像头"),
    ("door", "门禁"),
    ("iot", "物联网设备"),
    ("server", "服务器"),
    ("other", "其他"),
)

ONLINE_CHOICES = (
    ("unknown", "未知"),
    ("online", "在线"),
    ("offline", "离线"),
)

# 资产使用状态：资产还在账上，但可能暂时下线（临停）或不再投入使用（闲置/报废）。
# 非「在用」的资产照常保留台账，但不再参与自动巡检 / SNMP 采集 / 离线告警。
ASSET_STATE_CHOICES = (
    ("in_use", "在用"),
    ("suspended", "临停"),
    ("idle", "闲置"),
    ("scrapped", "报废"),
)


class Asset(AuditModel):
    name = models.CharField(max_length=128, verbose_name="资产名称")
    hostname = models.CharField(max_length=128, blank=True, null=True, verbose_name="主机名")
    asset_type = models.CharField(max_length=20, choices=ASSET_TYPE_CHOICES, default="switch",
                                 db_index=True, verbose_name="资产类型")
    area = models.CharField(max_length=128, blank=True, null=True, db_index=True, verbose_name="所属区域")
    # 使用状态：临停 / 闲置 / 报废的设备留在台账里，但不参与巡检、采集与离线告警
    asset_state = models.CharField(max_length=16, choices=ASSET_STATE_CHOICES, default="in_use",
                                   db_index=True, verbose_name="资产状态")
    location = models.CharField(max_length=255, blank=True, null=True, verbose_name="物理位置")
    vendor = models.CharField(max_length=128, blank=True, null=True, verbose_name="厂商")
    model = models.CharField(max_length=128, blank=True, null=True, verbose_name="型号")
    sn = models.CharField(max_length=128, blank=True, null=True, verbose_name="序列号")
    mgmt_ip = models.CharField(max_length=64, blank=True, null=True, db_index=True,
                               verbose_name="管理IP")

    # 接入位置（合并原「物联网台账」）
    mac = models.CharField(max_length=32, blank=True, null=True, verbose_name="MAC地址")
    switch_ip = models.CharField(max_length=64, blank=True, null=True, verbose_name="接入交换机IP")
    switch_port = models.CharField(max_length=64, blank=True, null=True, verbose_name="接入端口")
    ap_name = models.CharField(max_length=128, blank=True, null=True, verbose_name="关联AP")

    # 运行状态（由探测/巡检回写）
    status = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="设备状态")
    online = models.CharField(max_length=16, choices=ONLINE_CHOICES, default="unknown",
                              db_index=True, verbose_name="在线状态")
    delay = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="时延")
    last_seen = models.CharField(max_length=32, blank=True, null=True, default="-", verbose_name="最近在线")

    owner = models.CharField(max_length=64, blank=True, null=True, verbose_name="负责人")
    # 免备份标签：勾选后配置备份（批量/定时/单台）都会跳过该设备
    backup_exempt = models.BooleanField(default=False, db_index=True, verbose_name="免配置备份")
    remark = models.CharField(max_length=255, blank=True, null=True, verbose_name="备注")

    class Meta:
        db_table = "net_asset"
        verbose_name = "设备资产"
        ordering = ("asset_type", "name")
        indexes = [
            models.Index(fields=["asset_type", "area"], name="idx_asset_type_area"),
            models.Index(fields=["area", "online"], name="idx_asset_area_online"),
        ]

    def __str__(self):
        return f"{self.name}({self.mgmt_ip or self.sn or '-'})"
