"""路由总表。

原项目这里是 200 行手写 import + include，每加一个业务模块要改三处。
现在业务 URL 由插件注册表自动生成，这份文件只剩系统级路由。
"""
import os

from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from plugins.urls import urlpatterns as plugin_urls

urlpatterns = [
    # 系统管理：用户 / 角色 / 菜单 / 部门 / 字典 / 日志
    path("api/system/", include("system.urls")),
    # 认证：登录 / 刷新 / 验证码 / 当前用户
    path("api/auth/", include("system.auth_urls")),
    # 业务插件（自动发现，无需在此登记）
    path("api/", include(plugin_urls)),
]

# 接口文档：生产环境默认关闭（等于把整套 API 清单交给未登录访客），
# 需要时必须显式设置 API_DOCS_ENABLED=true 且 DEBUG 打开，或走内网临时开启。
if settings.DEBUG or os.getenv("API_DOCS_ENABLED", "").lower() in ("1", "true", "yes"):
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
        path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    ]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
