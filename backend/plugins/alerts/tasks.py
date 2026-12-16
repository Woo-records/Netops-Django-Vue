"""告警相关定时任务。

1. alert_watch_tick：告警后跟踪探测。定时巡检间隔可能是 6 分钟甚至 60 分钟，
   靠下一轮巡检发现「设备已恢复」太慢（飞书群里只有告警、半天没有恢复）。
   这里对已发出离线告警、尚未闭环的设备按页面配置的间隔单独 ping，
   连续两次可达即闭环并发送恢复通知。
2. reconcile_alerts：每 5 分钟按设备当前状态对账，把漏掉恢复钩子的记录收掉。
"""
from celery import shared_task

from plugins.alerts import notify
from plugins.alerts.models import AlertRecord


@shared_task
def alert_watch_tick():
    """告警后跟踪探测（每分钟滴答，到期才真正 ping）。"""
    return notify.watch_tick()


@shared_task
def reconcile_alerts():
    from plugins.assets.models import Asset
    from plugins.device_check.models import DeviceCheck

    recovered = []
    ignored = 0
    for record in AlertRecord.objects.filter(resolved=False).select_related():
        ip = record.source_ip or ""
        name = record.asset_name or ""
        if notify._is_ignored(ip, name, record.kind):
            # 忽略列表里的设备不再发恢复通知，直接闭环历史记录
            notify.resolve(record.kind, ip, name, send=False)
            ignored += 1
            continue

        if record.kind == "offline":
            is_online = Asset.objects.filter(mgmt_ip=ip, online="online").exists()
            if is_online:
                recovered.append((record.kind, ip, name))
        elif record.kind == "snmp":
            has_snmp = (DeviceCheck.objects
                        .filter(asset__mgmt_ip=ip, snmp_time__isnull=False,
                                status__in=("正常", "告警", "不正常"))
                        .exists())
            if has_snmp:
                recovered.append((record.kind, ip, name))
        elif record.kind == "threshold":
            # 必须真的回到「正常」才算恢复：采不到数据变成「无数据」时不能把阈值告警洗掉，
            # 否则设备失联会掩盖住之前的指标告警
            statuses = list(DeviceCheck.objects
                            .filter(asset__mgmt_ip=ip)
                            .values_list("status", flat=True))
            if statuses and "正常" in statuses and not any(
                    value in ("告警", "不正常") for value in statuses):
                recovered.append((record.kind, ip, name))

    done = 0
    for kind, ip, name in recovered:
        # 同一台设备同一类型可能有多条未恢复记录，resolve 一次就能全部收掉，
        # 后面的重复项会被 filter(resolved=False) 过滤掉，不计入
        if AlertRecord.objects.filter(kind=kind, source_ip=ip, resolved=False).exists():
            notify.resolve(kind, ip, name)
            done += 1
    return {"recovered": done, "ignored": ignored}
