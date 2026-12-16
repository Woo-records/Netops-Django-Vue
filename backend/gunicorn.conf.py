"""gunicorn 配置。

workers 说明（原问题）：旧实现是 cpu_count()*2+1，而 backend 容器没有设 CPU
limit，cpu_count() 拿到的是宿主机 8 核 → 17 个 worker × 4 线程 = 68 并发。
实测 backend 常驻 1.18GB、MySQL Threads_connected=22，纯属浪费，还把宿主
（16GB / Swap=0 / 无 mem_limit）的 OOM 风险推高。

现在：workers 可由环境变量覆盖，默认 min(8, cpu*2)（8 核 → 8 个 worker ×
4 线程 = 32 并发）。gthread 下 4~8 个 worker 足以撑住内部平台，再加只会放大
内存占用与数据库连接数（每个 worker 各自持有一个连接池）。
"""
import multiprocessing
import os


def _int_env(name, default):
    raw = os.getenv(name, "")
    try:
        return int(str(raw).strip() or default)
    except (TypeError, ValueError):
        return int(default)


def _bool_env(name, default=False):
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _default_workers():
    cpus = multiprocessing.cpu_count() or 1
    return max(2, min(8, cpus * 2))


bind = os.getenv("GUNICORN_BIND", "0.0.0.0:8000")
workers = _int_env("GUNICORN_WORKERS", _default_workers())
worker_class = "gthread"
threads = _int_env("GUNICORN_THREADS", 4)
timeout = _int_env("GUNICORN_TIMEOUT", 120)
graceful_timeout = 30
keepalive = 5
max_requests = 2000          # 防止内存缓慢增长
max_requests_jitter = 200
# preload_app：开启后 worker 从父进程 fork 复用已导入的内存（省内存、启动快），
# 但要求导入阶段不建立数据库/网络连接。默认关闭，确认无副作用后再用
# GUNICORN_PRELOAD=1 打开。
preload_app = _bool_env("GUNICORN_PRELOAD", False)
accesslog = "-"
errorlog = "-"
loglevel = os.getenv("GUNICORN_LOG_LEVEL", "info")
