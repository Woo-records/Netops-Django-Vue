from django.urls import path
from rest_framework.routers import SimpleRouter

from system.views import (
    DeptsViewSet,
    DictionariesViewSet,
    LoginLogsViewSet,
    MenusViewSet,
    ModuleVisitView,
    OperationLogsViewSet,
    RolesViewSet,
    UsersViewSet,
)

router = SimpleRouter()
router.register("dept", DeptsViewSet, basename="dept")
router.register("role", RolesViewSet, basename="role")
router.register("menu", MenusViewSet, basename="menu")
router.register("dict", DictionariesViewSet, basename="dict")
router.register("user", UsersViewSet, basename="user")
router.register("operation-log", OperationLogsViewSet, basename="operation-log")
router.register("login-log", LoginLogsViewSet, basename="login-log")

urlpatterns = router.urls + [
    path("visit-stats/", ModuleVisitView.as_view(), name="system-visit-stats"),
]
