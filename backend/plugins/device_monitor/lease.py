"""SNMP Redis 租约：唯一持有者、有限 TTL、CAS 续租/释放，不抢同 UUID 的旧锁。

使用现场固定的 Django 5.1 RedisCache 客户端和序列化器，以便沿用旧锁键。
旧版本的整数锁同样阻止新任务；升级/回滚必须先排空旧执行进程。
"""
import logging
import math
import threading
import time
import uuid

from django.core.cache import caches
from django.core.cache.backends.redis import RedisCache

logger = logging.getLogger(__name__)

_CAS_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""
_CAS_RENEW = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


class CollectionBusy(Exception):
    """其他持有者仍占有租约；Celery 必须重试，不应返回 SUCCESS。"""


class CollectionLeaseLost(Exception):
    """租约已丢失，当前执行者必须停止持久化。"""


class RedisLease:
    def __init__(self, key, ttl=120, task_id=None, source="celery", backend=None,
                 max_runtime=1200):
        self.backend = backend if backend is not None else caches["default"]
        if not isinstance(self.backend, RedisCache):
            raise RuntimeError("SNMP leases require Django RedisCache")
        self.key = self.backend.make_and_validate_key(key)
        self.client = self.backend._cache.get_client(self.key, write=True)
        self.serializer = self.backend._cache._serializer
        self.ttl = int(ttl)
        if self.ttl < 3:
            raise ValueError("lease TTL must be at least 3 seconds")
        self.max_runtime = int(max_runtime)
        if self.max_runtime < 1:
            raise ValueError("lease max_runtime must be positive")
        self.task_id = task_id or str(uuid.uuid4())
        self.owner = uuid.uuid4().hex
        self.value = self.serializer.dumps({
            "owner": self.owner, "task_id": self.task_id, "source": source,
            "started_at": time.time(), "ttl_seconds": self.ttl,
        })
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = None
        self._acquired = False
        self._deadline = None

    def acquire(self):
        self._acquired = bool(self.client.set(self.key, self.value, nx=True, ex=self.ttl))
        if self._acquired:
            # 同步按钮线程没有 Celery 硬超时，也不能无期限续租。
            self._deadline = time.monotonic() + self.max_runtime
        return self._acquired

    def busy_result(self):
        # 原始值仅用于解码任务 ID，绝不把 owner/Redis 地址/凭据写入日志或 API。
        raw = self.client.get(self.key)
        ttl_ms = self.client.pttl(self.key)
        if ttl_ms == -1:
            raise RuntimeError("SNMP lease has no expiry; operator review required")
        holder = self.serializer.loads(raw) if raw is not None else None
        task_id = holder.get("task_id") if isinstance(holder, dict) else None
        return {"status": "deferred", "reason": "lock_busy",
                "holder_task_id": task_id,
                "lease_remaining_seconds": math.ceil(max(ttl_ms, 0) / 1000),
                "retry_after_seconds": max(1, min(60, math.ceil(max(ttl_ms, 0) / 1000)))}

    def renew(self):
        if self._deadline is not None and time.monotonic() >= self._deadline:
            self._lost.set()
            return False
        renewed = bool(self.client.eval(_CAS_RENEW, 1, self.key, self.value, self.ttl))
        if not renewed:
            self._lost.set()
        return renewed

    def start_renewal(self):
        if not self._acquired:
            raise CollectionLeaseLost("SNMP lease was not acquired")
        if self._thread is not None:
            raise RuntimeError("SNMP lease renewal already started")

        def heartbeat():
            while not self._stop.wait(max(1, self.ttl // 4)):
                try:
                    if not self.renew():
                        return
                except Exception as exc:
                    self._lost.set()
                    logger.error("SNMP lease renewal failed task_id=%s type=%s",
                                 self.task_id, type(exc).__name__)
                    return

        self._thread = threading.Thread(target=heartbeat, name="snmp-lease", daemon=True)
        self._thread.start()

    def assert_owned(self):
        raw = self.client.get(self.key)
        # I/O 恢复后再检查失租标志和期限，不能沿用阻塞前的判断。
        if (self._lost.is_set()
                or (self._deadline is not None and time.monotonic() >= self._deadline)
                or raw != self.value):
            self._lost.set()
            raise CollectionLeaseLost("SNMP lease ownership was lost")

    def release(self):
        self._stop.set()
        # 不阻塞等待 I/O 中的续租线程：即使它随后恢复，CAS 也不能续租新持有者。
        if not self._acquired:
            return False
        self._acquired = False
        try:
            return bool(self.client.eval(_CAS_RELEASE, 1, self.key, self.value))
        except Exception as exc:
            logger.error("SNMP lease release failed task_id=%s type=%s",
                         self.task_id, type(exc).__name__)
            return False

    @classmethod
    def renew_task_ticket(cls, key, task_id, ttl):
        """仅给同 UUID 的排队票据续期；主采集锁绝不能按 UUID 认领。"""
        if not task_id:
            return False
        backend = caches["default"]
        if not isinstance(backend, RedisCache):
            raise RuntimeError("SNMP leases require Django RedisCache")
        native_key = backend.make_and_validate_key(key)
        client = backend._cache.get_client(native_key, write=True)
        raw = client.get(native_key)
        value = backend._cache._serializer.loads(raw) if raw is not None else None
        if not isinstance(value, dict) or value.get("task_id") != task_id:
            return False
        return bool(client.eval(_CAS_RENEW, 1, native_key, raw, int(ttl)))

    @classmethod
    def release_task_ticket(cls, key, task_id):
        if not task_id:
            return False
        backend = caches["default"]
        if not isinstance(backend, RedisCache):
            raise RuntimeError("SNMP leases require Django RedisCache")
        native_key = backend.make_and_validate_key(key)
        client = backend._cache.get_client(native_key, write=True)
        raw = client.get(native_key)
        value = backend._cache._serializer.loads(raw) if raw is not None else None
        if not isinstance(value, dict) or value.get("task_id") != task_id:
            return False
        return bool(client.eval(_CAS_RELEASE, 1, native_key, raw))
