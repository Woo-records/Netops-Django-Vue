"""业务插件路由与菜单的自动装配。

新增一个业务模块只需要：
    plugins/<key>/models.py
    plugins/<key>/api.py      # 在文件里 @register(...)
无需改 settings、urls、菜单表。

容错约定：单个插件加载失败（缺第三方依赖、语法错误、循环 import、注册冲突……）
只跳过该插件并记 error 日志，不允许它把整站启动拖垮。原实现只吞
ModuleNotFoundError，插件里任何 ImportError/SyntaxError 都会让后端整个起不来，
而 8 个容器都是 restart: always，实际表现是整站无限重启。
"""
import importlib
import logging

from django.apps import apps
from rest_framework.routers import SimpleRouter

from core.registry import REGISTRY

logger = logging.getLogger(__name__)

router = SimpleRouter()
extra_urlpatterns = []

# 加载/注册失败的插件名，供 /api/health/（认证后）与运维排查使用
failed_plugins = []


def _import_plugin_api(app_name):
    """导入 plugins.<key>.api；返回 None 表示该插件不提供 api（正常情况）。"""
    try:
        return importlib.import_module(f"{app_name}.api")
    except ImportError as exc:
        missing = getattr(exc, "name", "") or ""
        # 插件本身没有 api.py 是最常见的情况（只有 models/tasks），不算故障
        if missing in (f"{app_name}.api", "api"):
            logger.debug("插件 %s 没有 api 模块，跳过", app_name)
            return None
        logger.exception("插件 %s 的 api 依赖缺失（%s），已跳过该插件",
                         app_name, missing or "未知模块")
        failed_plugins.append(app_name)
        return None
    except Exception:  # noqa: BLE001  语法错误/循环导入/装配期异常
        logger.exception("插件 %s 加载失败，已跳过（不影响其他插件与整站启动）", app_name)
        failed_plugins.append(app_name)
        return None


for app_config in apps.get_app_configs():
    if not app_config.name.startswith("plugins."):
        continue
    module = _import_plugin_api(app_config.name)
    if module is None:
        continue
    # 少部分插件（如服务器监控）只有自定义路径，没有标准 CRUD
    extra_urlpatterns.extend(getattr(module, "urlpatterns", []))

for meta in sorted(REGISTRY.values(), key=lambda m: m.key):
    try:
        router.register(meta.key, meta.viewset, basename=meta.key)
    except Exception:  # noqa: BLE001  单个插件注册失败不影响其他路由
        logger.exception("插件 %s 的 CRUD 路由注册失败，已跳过", meta.key)
        failed_plugins.append(meta.key)

urlpatterns = list(router.urls) + extra_urlpatterns
