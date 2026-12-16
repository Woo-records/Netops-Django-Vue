"""分页：沿用原项目 page/limit/total 结构，前端无需改字段名。

limit<=0 表示「全部」：一次返回全量（受 max_page_size 约束）。
前端每页条数下拉里的「全部」传 -1，避免为了看全量还要手动翻十几次。
"""
from rest_framework.pagination import PageNumberPagination

from core.response import ApiResponse, page_data


class ApiPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = "limit"
    page_query_param = "page"
    # 放宽上限：账号管理等下拉选项需要一次拉全量（1500+ 条）
    max_page_size = 3000

    all_mode = False
    all_total = 0
    all_items = None

    def paginate_queryset(self, queryset, request, view=None):
        raw = request.query_params.get(self.page_size_query_param, "")
        try:
            wants_all = int(raw) <= 0
        except (TypeError, ValueError):
            wants_all = False
        if not wants_all:
            self.all_mode = False
            return super().paginate_queryset(queryset, request, view)

        # 全部模式：不切片；超出上限时按上限截断，total 同步取截断后的值，
        # 避免前端出现「共 N 条却只有一页」的错觉。
        self.all_mode = True
        self.all_total = min(queryset.count(), self.max_page_size)
        self.all_items = list(queryset[: self.max_page_size])
        return self.all_items

    def page_meta(self, request=None):
        """(页码, 每页条数, 总数)：全部模式下页码恒为 1。"""
        if self.all_mode:
            return 1, max(self.all_total, 1), self.all_total
        return self.page.number, self.get_page_size(request), self.page.paginator.count

    def get_paginated_response(self, data):
        page, limit, total = self.page_meta(self.request)
        return ApiResponse(data=page_data(page=page, limit=limit, total=total, items=data))

    def get_paginated_response_schema(self, schema):
        return {
            "type": "object",
            "properties": {
                "code": {"type": "integer", "example": 2000},
                "msg": {"type": "string"},
                "data": {
                    "type": "object",
                    "properties": {
                        "page": {"type": "integer"},
                        "limit": {"type": "integer"},
                        "total": {"type": "integer"},
                        "data": schema,
                    },
                },
            },
        }
