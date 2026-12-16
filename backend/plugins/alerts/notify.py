"""告警发送实现：首页横幅（记录）+ 飞书机器人 + 邮件。

emit() 由探测/采集任务在状态变化时调用，降噪分三层：
- 发送前复检（离线专用）：真要推送飞书/邮件前，对该 IP 再连续探测两轮，
  任意一轮有应答就判定为瞬时抖动，不写记录、不推送。ICMP 单轮丢包、
  交换机 CPU 抖动、无线漫游都会让「在线设备」短暂不可达。
- 未恢复抑制（主）：同一 (类型, IP) 只要还有未恢复记录，无论过了多久都不再发送。
  「一次故障只提醒一次」，只有 resolve() 把它闭环后才会重新告警。
- 冷却抑制（辅）：同一 (类型, IP) 在冷却期内最多推送一次，用于压住「刚恢复又抖动」。
  被冷却压住的告警仍写入告警记录（首页横幅可见），只是不推飞书/邮件。
- 渠道相互独立，单个渠道失败不影响其它渠道，也不影响探测主流程
- resolve() 在恢复时闭环未恢复记录，只对真正推送过的渠道发恢复通知

告警后跟踪（watch）：离线告警一旦发出，就把该 IP 放进跟踪名单。beat 每分钟
滴答，按页面配置的「跟踪间隔」（默认 2 分钟）单独 ping，连续两次可达即闭环并
发恢复通知——不用等下一轮定时巡检，恢复感知从「一个巡检周期」缩短到几分钟。
"""
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import requests
from django.core.cache import cache
from django.core.mail import EmailMessage, get_connection
from django.utils import timezone

from core.exceptions import BizError
from plugins.alerts.models import AlertConfig, AlertRecord

logger = logging.getLogger(__name__)

DEDUP_PREFIX = "alert_dedup"
WATCH_KEY = "alert_watch"          # 告警后跟踪名单：{ip: {name,since,next,hits}}
WATCH_LOCK_KEY = "alert_watch_lock"  # 名单读改写互斥（整份 dict 存一个 key，必须串行）
WATCH_LOCK_TTL = 20                # 临界区只有几十毫秒，20 秒是兜底（进程被杀也不会永久锁死）
WATCH_LOCK_WAIT = 3.0              # 等锁上限，超时由调用方决定跳过还是降级
WATCH_MAX_HOURS = 24               # 跟踪上限：超过一天还没恢复就停止跟踪（告警记录仍在）
WATCH_CONFIRM_HITS = 2             # 连续几次探测可达才判定恢复，避开抖动
# 发送前复检参数：比常规巡检更严格（4 个包 × 2 轮），单轮丢包不会误判
VERIFY_TIMEOUT = 1.5
VERIFY_COUNT = 4
VERIFY_ROUNDS = 2
VERIFY_GAP = 0.8
KIND_DISPLAY = {"offline": "设备离线", "threshold": "指标超阈值", "snmp": "SNMP无数据"}


def _cfg():
    try:
        return AlertConfig.load()
    except Exception:  # noqa: BLE001  迁移未跑等场景不阻塞探测
        return None


def _is_ignored(ip, name=None, kind=None):
    """按配置里的规则判断是否忽略该设备的**某类告警**。

    每行/逗号分隔一条，支持类型前缀：
      snmp:192.0.2.53   → 只忽略这台设备的 SNMP 告警
      threshold:SW-01    → 只忽略这台设备的阈值告警
      192.0.2.*          → 忽略该网段所有类型（但离线告警除外）
    ICMP 离线是最高优先级：除非显式写了 offline:xxx，否则任何规则都不忽略它。
    """
    cfg = _cfg()
    rules = (cfg.ignore_rules or "") if cfg else ""
    for raw in rules.replace("\n", ",").split(","):
        token = raw.strip()
        rule_kind = None
        if ":" in token:
            prefix, rest = token.split(":", 1)
            if prefix in KIND_DISPLAY:
                rule_kind, token = prefix, rest.strip()
        if not token:
            continue
        # 离线告警最高优先级：只有专门针对 offline 的规则才能压掉它
        if kind == "offline" and rule_kind != "offline":
            continue
        if rule_kind and kind and rule_kind != kind:
            continue
        if token.endswith("*"):
            prefix = token[:-1]
            if (ip or "").startswith(prefix) or (name or "").startswith(prefix):
                return True
        elif token == ip or (name and token in name):
            return True
    return False


def _asset_info(ip):
    """设备类型/区域：从资产台账按管理 IP 取（堆叠设备一个 IP 多行，取第一条有值的）。"""
    if not ip:
        return "", ""
    try:
        from plugins.assets.models import Asset

        for row in Asset.objects.filter(mgmt_ip=ip).only("asset_type", "area", "name"):
            if row.area or row.asset_type:
                return row.get_asset_type_display() or "", row.area or ""
    except Exception:  # noqa: BLE001  资产表异常不影响告警
        logger.debug("取资产类型/区域失败", exc_info=True)
    return "", ""


def _feishu_text(title, name, ip, content, level="告警", recover=False):
    """飞书文本消息：每行一个「字段：值」，一眼能看出哪台设备、什么问题。

    告警：告警时间 / 告警设备 / 设备名称 / 设备类型 / 设备区域 / 告警内容
    恢复：恢复时间 / 恢复设备 / 设备名称 / 设备类型 / 设备区域 / 恢复内容
    """
    now = timezone.now().strftime("%Y-%m-%d %H:%M:%S")
    asset_type, area = _asset_info(ip)
    prefix = "恢复" if recover else "告警"
    lines = [
        f"【{level if not recover else '已恢复'}】{title}",
        f"{prefix}时间：{now}",
        f"{prefix}设备：{ip or '-'}",
        f"设备名称：{name or '-'}",
        f"设备类型：{asset_type or '-'}",
        f"设备区域：{area or '-'}",
        f"{prefix}内容：{content or '-'}",
    ]
    return "\n".join(lines)


def _post_feishu(cfg, text):
    """真正发一条飞书消息，返回 (是否成功, 失败原因)。

    飞书机器人出错时 HTTP 仍是 200，错误在响应体的 code 里
    （19001 webhook 无效、19021 签名校验失败等），所以必须看业务码，
    否则「测试发送成功」但群里什么都没收到。
    """
    if not (cfg.feishu_enabled and cfg.feishu_webhook):
        return False, "飞书通知未启用或 Webhook 未填写"
    try:
        resp = requests.post(cfg.feishu_webhook,
                             json={"msg_type": "text", "content": {"text": text}}, timeout=6)
    except Exception as exc:  # noqa: BLE001
        logger.warning("飞书告警发送失败", exc_info=True)
        return False, f"请求失败：{exc}"
    code, msg = None, ""
    try:
        body = resp.json() or {}
        code = body.get("code", body.get("StatusCode"))
        msg = body.get("msg") or body.get("StatusMessage") or ""
    except ValueError:
        logger.debug("忽略非关键异常", exc_info=True)
    if resp.ok and code in (0, None):
        return True, ""
    logger.warning("飞书告警发送失败：HTTP %s %s", resp.status_code, (resp.text or "")[:200])
    return False, f"HTTP {resp.status_code}，code={code} {msg}".strip()


def _send_feishu(cfg, text):
    ok, _ = _post_feishu(cfg, text)
    return ok


def _send_email(cfg, subject, body):
    # P2-10：库里存的是密文，登录前先解密（历史明文行原样返回）
    from core.crypto import decrypt
    _pwd = decrypt(cfg.email_password)
    if not (cfg.email_enabled and cfg.email_host and cfg.email_user
            and _pwd and cfg.email_recipients):
        return False
    to = [r.strip() for r in cfg.email_recipients.split(",") if r.strip()]
    if not to:
        return False
    try:
        conn = get_connection(host=cfg.email_host, port=cfg.email_port or 465,
                              username=cfg.email_user, password=_pwd,
                              use_ssl=cfg.email_use_ssl, use_tls=not cfg.email_use_ssl,
                              timeout=10)
        msg = EmailMessage(subject=subject, body=body, from_email=cfg.email_user,
                           to=to, connection=conn)
        msg.send(fail_silently=False)
        return True
    except Exception:  # noqa: BLE001
        logger.warning("邮件告警发送失败", exc_info=True)
        return False


def has_open_alert(kind, ip, name=""):
    """同一设备同一类型是否还有未恢复告警（告警降噪的判据）。

    正常按 IP 匹配；极少数没填管理 IP 的设备退化成按设备名匹配，避免把所有
    「无 IP」的告警当成同一台设备。
    """
    qs = AlertRecord.objects.filter(kind=kind, resolved=False)
    if ip:
        return qs.filter(source_ip=ip[:64]).exists()
    return qs.filter(source_ip="", asset_name=(name or "")[:128]).exists()


# ---------------- 发送前复检（告警误报的第一道闸门） ----------------

def _still_offline(host):
    """连续探测两轮，任意一轮有应答即判定在线（本轮不可达只是抖动）。

    比常规巡检更严格：每轮 4 个包、单包等 1.5 秒。只在真的要推送时执行，
    所以多花这几秒很值——半分钟内自愈的闪断不该惊动整个群。
    """
    from core.netops import ping_host

    for idx in range(VERIFY_ROUNDS):
        if idx:
            time.sleep(VERIFY_GAP)
        try:
            reachable, _ = ping_host(host, timeout=VERIFY_TIMEOUT, count=VERIFY_COUNT)
        except Exception:  # noqa: BLE001  探测异常按「仍不可达」处理
            logger.debug("告警前复检异常：%s", host, exc_info=True)
            reachable = False
        if reachable:
            return False
    return True


def verify_offline(hosts, workers=8, limit=30):
    """并发复检一批 IP，返回**确认仍不可达**的集合（可达的视为误报）。

    limit：大面积同时不可达（出口/核心故障）本身就是真的，逐台复检只会拖慢告警，
    只复检前 limit 台，其余直接按确认离线处理。
    """
    targets = [host for host in dict.fromkeys(hosts or []) if host]
    if not targets:
        return set()
    checked, rest = targets[:limit], targets[limit:]
    with ThreadPoolExecutor(max_workers=min(workers, max(len(checked), 1))) as pool:
        verdict = dict(zip(checked, pool.map(_still_offline, checked)))
    return {ip for ip, offline in verdict.items() if offline} | set(rest)


# ---------------- 告警后跟踪探测（恢复感知，不等下一轮巡检） ----------------

def _watch_load():
    try:
        return dict(cache.get(WATCH_KEY) or {})
    except Exception:  # noqa: BLE001  Redis 不可用时不阻塞主流程
        logger.debug("读取告警跟踪名单失败", exc_info=True)
        return {}


def _watch_save(data):
    try:
        cache.set(WATCH_KEY, data, None)
    except Exception:  # noqa: BLE001
        logger.debug("保存告警跟踪名单失败", exc_info=True)


@contextmanager
def _watch_guard(wait=None):
    """跟踪名单的读改写临界区。

    名单是整份 dict 存一个 key，watch_add（发告警时入名单）、watch_remove
    （恢复/手动确认）和 watch_tick（每分钟改 hits/next）并发时，后写的会把
    先写的整份覆盖掉。典型后果：刚告警的设备在 tick 的「读」和「写」之间被
    watch_add 加进去，这次更新就丢了 → 设备不在名单里 → 恢复了也不发恢复
    通知，只能等 5 分钟对账兜底。

    用 cache.add 做互斥（Redis SET NX，原子）。yield True 表示拿到锁；
    False 表示等不到，由调用方决定跳过还是降级写入。
    """
    token = uuid.uuid4().hex
    deadline = time.time() + (WATCH_LOCK_WAIT if wait is None else max(wait, 0))
    acquired = False
    while True:
        try:
            if cache.add(WATCH_LOCK_KEY, token, timeout=WATCH_LOCK_TTL):
                acquired = True
                break
        except Exception:  # noqa: BLE001  Redis 不可用时退化为无锁，不能让告警主流程挂掉
            logger.debug("获取告警跟踪锁失败", exc_info=True)
            break
        if time.time() >= deadline:
            break
        time.sleep(0.05)
    try:
        yield acquired
    finally:
        if acquired:
            try:
                # 只删自己的锁：万一 TTL 过期后被别人拿到，不能误删
                if cache.get(WATCH_LOCK_KEY) == token:
                    cache.delete(WATCH_LOCK_KEY)
            except Exception:  # noqa: BLE001
                logger.debug("释放告警跟踪锁失败", exc_info=True)


def _watch_interval(cfg):
    try:
        return max(1, int(getattr(cfg, "watch_interval_minutes", 2) or 2))
    except (TypeError, ValueError):
        return 2


def watch_add(ip, name=""):
    """把刚告警的设备放进跟踪名单，下一次探测时间从现在起算。"""
    if not ip:
        return
    cfg = _cfg()
    now = time.time()
    with _watch_guard() as ok:
        if not ok:
            # 极端情况（tick 正在写）也宁可降级写：整条不入名单的代价是
            # 恢复通知彻底丢失，而降级写最多和别的更新撞一次
            logger.warning("告警跟踪锁繁忙，%s 降级写入跟踪名单", ip)
        data = _watch_load()
        item = data.get(ip) or {"since": now, "hits": 0}
        item["name"] = (name or item.get("name") or "")[:128]
        item["next"] = now + _watch_interval(cfg) * 60
        data[ip] = item
        _watch_save(data)


def watch_remove(ip):
    if not ip:
        return
    with _watch_guard() as ok:
        if not ok:
            logger.warning("告警跟踪锁繁忙，%s 降级移出跟踪名单", ip)
        data = _watch_load()
        if ip in data:
            data.pop(ip, None)
            _watch_save(data)


def watch_list():
    """跟踪中的 {ip: item}，供告警页展示「正在跟踪恢复」的条数。"""
    return _watch_load()


def watch_tick():
    """对已告警、尚未恢复的设备做短周期探测；连续可达即闭环并发恢复通知。

    returns {checked, recovered, watching}

    锁只包住「读名单 → 改 → 写名单」，ping 在外面跑：一批设备探测要几秒，
    持锁探测会把 watch_add/watch_remove 全堵死。
    """
    cfg = _cfg()
    now = time.time()
    interval = _watch_interval(cfg)
    max_age = WATCH_MAX_HOURS * 3600

    # 阶段一：持锁取到期名单，顺手清掉超期项
    with _watch_guard() as ok:
        if not ok:
            logger.warning("告警跟踪锁繁忙，本轮跟踪探测跳过")
            return {"checked": 0, "recovered": 0, "watching": 0, "skipped": "locked"}
        data = _watch_load()
        if not data:
            return {"checked": 0, "recovered": 0, "watching": 0}

        due = []
        for ip, item in list(data.items()):
            try:
                since = float(item.get("since") or now)
                next_at = float(item.get("next") or 0)
            except (TypeError, ValueError):
                data.pop(ip, None)
                continue
            if now - since > max_age:
                data.pop(ip, None)
            elif now >= next_at:
                due.append(ip)
        _watch_save(data)

    if not due:
        return {"checked": 0, "recovered": 0, "watching": len(data)}

    # 阶段二：不持锁探测
    from core.netops import ping_host

    def probe(host):
        try:
            return host, ping_host(host, timeout=1.5, count=4)[0]
        except Exception:  # noqa: BLE001
            return host, False

    with ThreadPoolExecutor(max_workers=min(8, len(due))) as pool:
        results = dict(pool.map(probe, due))

    # 阶段三：持锁把结果合并进「最新」名单（重新读，不用阶段一的快照），
    # 探测期间被 watch_add 新增的设备不会被整份覆盖掉
    recovered = []
    with _watch_guard() as ok:
        if not ok:
            # 结果丢了不要紧：next 还在过去，下一分钟 tick 会重新到期重探
            logger.warning("告警跟踪锁繁忙，本轮探测结果丢弃，下轮重试")
            return {"checked": len(due), "recovered": 0, "watching": 0, "skipped": "locked"}
        data = _watch_load()
        for ip in due:
            item = data.get(ip)
            if not item:
                continue
            if results.get(ip):
                item["hits"] = int(item.get("hits") or 0) + 1
                if item["hits"] >= WATCH_CONFIRM_HITS:
                    recovered.append((ip, item.get("name") or ""))
                    data.pop(ip, None)
                    continue
                # 第一次可达：30 秒后再确认一次，避免「通一下又断」
                item["next"] = now + 30
            else:
                item["hits"] = 0
                item["next"] = now + interval * 60
        watching = len(data)
        _watch_save(data)

    for ip, name in recovered:
        if _is_ignored(ip, name, "offline"):
            continue
        resolve("offline", ip, name, send=True)
    return {"checked": len(due), "recovered": len(recovered), "watching": watching}


def emit_offline_batch(events):
    """离线告警统一入口：先并发复检，确认仍不可达的才真正告警。

    events 允许重复（堆叠设备一个管理 IP 多行），同 IP 只处理一次。
    自动巡检、手动批量探测、AP/摄像头等非网络资产都走这里，保证口径一致。
    返回 {ip: emit 结果}。
    """
    uniq = {}
    for ip, name in events or []:
        if ip:
            uniq.setdefault(ip, name)
    if not uniq:
        return {}

    cfg = _cfg()
    if cfg is not None and getattr(cfg, "verify_before_send", True):
        confirmed = verify_offline(list(uniq))
        dropped = [ip for ip in uniq if ip not in confirmed]
        if dropped:
            logger.info("告警前复检：%s 判定为瞬时抖动，本轮不告警", ", ".join(dropped))
    else:
        confirmed = set(uniq)

    result = {}
    for ip in confirmed:
        result[ip] = emit("offline", ip, uniq[ip], "设备离线", "不可达",
                          level="严重", verified=True)
    return result


def emit(kind, ip, name, title, content, level="告警", verified=False):
    """发出一条告警；返回发送结果描述。任何异常都不向上抛。

    verified=True 表示调用方已经做过发送前复检（emit_offline_batch 会传），
    避免同一台设备在短时间内被连 ping 两遍。
    """
    cfg = _cfg()
    if not cfg:
        return "告警未配置"
    enabled = cfg.offline_enabled if kind == "offline" else cfg.threshold_enabled
    if not enabled:
        return "告警已关闭"
    if _is_ignored(ip, name, kind):
        return "该类型告警已在忽略列表"

    source_ip = (ip or "")[:64]
    # 第一层降噪：这条告警还没恢复过 → 直接跳过，不再写记录、不再推送。
    # 只有 resolve() 闭环后才允许下一次告警，因此「6 点告警、7 点仍异常」不会重发。
    if has_open_alert(kind, source_ip, name):
        return "该告警尚未恢复，已降噪不重复发送"

    # 第二层降噪之前先复检：真要推送了才确认，误报不落记录也不占冷却
    if (kind == "offline" and not verified and ip
            and getattr(cfg, "verify_before_send", True)):
        if not _still_offline(ip):
            logger.info("告警前复检：%s（%s）实际可达，判定误报不告警", ip, name)
            return "发送前复检可达，判定误报未告警"

    # 第二层降噪：同一设备同一类型的最小推送间隔，压住「刚恢复又抖动」的场景
    cooldown = max(1, int(cfg.cooldown_minutes or 30)) * 60
    dedup_key = f"{DEDUP_PREFIX}:{kind}:{ip or name or ''}"
    can_push = cache.add(dedup_key, 1, timeout=cooldown)

    channels = []
    failures = []
    if can_push:
        if cfg.homepage_enabled:
            channels.append("首页")
        text = _feishu_text(title, name, ip, content, level)
        if cfg.feishu_enabled:
            sent, reason = _post_feishu(cfg, text)
            if sent:
                channels.append("飞书")
            else:
                # 把失败原因写进「通知渠道」列，下次不用猜为什么群里没收到
                failures.append(f"飞书发送失败({reason})")
        if _send_email(cfg, f"NetOps告警：{title}", text):
            channels.append("邮件")
        elif cfg.email_enabled:
            failures.append("邮件发送失败")
        channels_text = ",".join(channels + failures)[:200] or "发送失败"
    else:
        # 冷却期内：不推送，但仍然落一条记录，保证首页横幅/告警列表不漏掉这次异常
        channels_text = "冷却期内未推送（仅记录）"

    AlertRecord.objects.create(
        kind=kind, kind_display=KIND_DISPLAY.get(kind, kind), level=level,
        source_ip=source_ip, asset_name=(name or "")[:128],
        title=(f"{title}：{content}" if content else title)[:200],
        channels=channels_text,
    )
    # 离线告警：拉进跟踪名单，按短周期探测到恢复为止
    if kind == "offline":
        watch_add(ip, name)
    if not can_push:
        return "冷却期内不重复推送（已记入告警记录）"
    return f"已通知：{'/'.join(channels) or '无可用渠道'}"


def resolve(kind, ip, name=None, send=True, manual=False):
    """恢复闭环：标记未恢复记录为已恢复，并按实际推送过的渠道发恢复通知。

    manual=True 表示运维在页面上主动「标记恢复」，恢复文案会明确是人工确认，
    避免群里误以为设备真的自己回来了。

    冷却占位**不在这里清**：刚恢复又抖动时靠冷却继续降噪；只有人工「标记恢复」
    才清冷却（人确认过的问题再出现，应该立刻提醒）。
    """
    qs = AlertRecord.objects.filter(kind=kind, resolved=False, source_ip=ip or "")
    rec = qs.first()
    if not rec:
        # 已经没有未恢复记录（可能刚被巡检/跟踪任务闭环），顺手清掉跟踪名单
        if kind == "offline":
            watch_remove(ip)
        return
    now = timezone.now()
    display = KIND_DISPLAY.get(kind, kind)
    # update 返回实际闭环条数：巡检、跟踪任务、对账任务可能同时判恢复，
    # 只有真正把记录从「未恢复」改成「已恢复」的那一次才发通知，避免重复
    if not qs.update(resolved=True, resolved_at=now):
        return
    if kind == "offline":
        watch_remove(ip)

    if not send:
        return
    cfg = _cfg()
    if not cfg:
        return
    # 只给真的收到过告警的渠道发「已恢复」，避免给没收到告警的人发一条莫名其妙的恢复
    notified = {item.strip() for item in (rec.channels or "").split(",") if item.strip()}
    content = {
        "offline": "设备告警已手动确认恢复" if manual else "设备已恢复在线",
        "snmp": "SNMP 采集恢复正常",
        "threshold": "指标已回到正常范围",
    }.get(kind, "设备已恢复正常")
    text = _feishu_text(display, name or rec.asset_name, ip, content, recover=True)
    if cfg.feishu_enabled and "飞书" in notified:
        _send_feishu(cfg, text)
    if cfg.email_enabled and "邮件" in notified:
        _send_email(cfg, f"NetOps恢复：{display}已恢复", text)


def broadcast(text, subject="NetOps告警恢复汇总"):
    """给所有已启用渠道发一条纯文本（批量手动恢复的汇总通知用）。"""
    cfg = _cfg()
    if not cfg:
        return []
    channels = []
    if cfg.feishu_enabled:
        sent, _ = _post_feishu(cfg, text)
        if sent:
            channels.append("飞书")
    if _send_email(cfg, subject, text):
        channels.append("邮件")
    return channels


def send_test(channel):
    """配置页「测试发送」：向指定渠道发一条测试消息（格式与真实告警一致，便于预览）。"""
    cfg = AlertConfig.load()
    now = timezone.now().strftime("%Y-%m-%d %H:%M:%S")
    if channel == "feishu":
        if not (cfg.feishu_enabled and cfg.feishu_webhook):
            raise BizError("飞书通知未启用或 Webhook 未填写")
        text = _feishu_text("告警通道测试", "测试设备", "",
                            "这是一条测试消息，收到说明飞书通道正常", level="测试")
        sent, reason = _post_feishu(cfg, text)
        if not sent:
            raise BizError(f"飞书发送失败：{reason}")
        return "飞书测试消息已发送"
    if channel == "email":
        if not _send_email(cfg, f"NetOps 告警通道测试 {now}",
                           f"【测试】NetOps 邮件告警通道测试消息 {now}"):
            raise BizError("邮件发送失败，请检查 SMTP 配置与收件人")
        return "测试邮件已发送"
    raise BizError("channel 只支持 feishu / email")
