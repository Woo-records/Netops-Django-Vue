from urllib.parse import urlsplit

from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action

from core.netops import ping_many
from core.registry import register
from core.response import ok
from core.serializers import AuditSerializer
from core.viewsets import ResourceViewSet
from plugins.system_link.models import SystemLink


class SystemLinkSerializer(AuditSerializer):
    class Meta:
        model = SystemLink
        fields = "__all__"


@register(key="system_link", name="系统链接", model=SystemLink, group="资产管理",
          icon="Link", order=3)
class SystemLinkViewSet(ResourceViewSet):
    queryset = SystemLink.objects.all()

    required_fields = ('system', 'type')
    serializer_class = SystemLinkSerializer
    filterset_fields = ["area", "type", "status"]
    search_fields = ["area", "type", "system", "link"]
    ordering_fields = ["id", "area", "system"]
    excel_fields = ("area", "type", "system", "link")
    excel_filename = "系统链接.xlsx"

    @extend_schema(summary="批量刷新系统可达状态", request=dict, responses={200: dict})
    @action(methods=["put"], detail=False)
    def refresh_status(self, request):
        """原实现为每个对象丢一个 celery 任务（N 个任务探测 N 个域名）。
        这里一次性并发探测所有 host，再批量回写，任务数从 N 降到 1。"""
        queryset = self.get_queryset()
        ids = request.data.get("ids")
        if ids and ids != "all":
            queryset = queryset.filter(pk__in=ids)

        host_map = {}
        for obj in queryset:
            host = urlsplit(obj.link or "").hostname
            if host:
                host_map[obj.id] = host
        if not host_map:
            return ok({"total": 0}, msg="没有可探测的链接")

        results = ping_many(sorted(set(host_map.values())))
        changed = []
        for obj in queryset.filter(id__in=host_map.keys()):
            reachable = results.get(host_map[obj.id], (False, None))[0]
            obj.status = "正常" if reachable else "异常"
            changed.append(obj)
        SystemLink.objects.bulk_update(changed, ["status", "update_datetime"])
        return ok({"total": len(results)}, msg="状态已刷新")
