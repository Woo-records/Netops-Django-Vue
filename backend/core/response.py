"""统一响应体。

约定（与原项目保持一致，降低前端改造成本）：
    {"code": 2000, "msg": "success", "data": {...}}

分页时 data 为 {"page": 1, "limit": 10, "total": 100, "data": [...]}。
业务失败用 4000，鉴权失败用 4001，无权限 4003，未找到 4004，服务异常 5000。
"""
from rest_framework.response import Response
from rest_framework import status as http_status

CODE_OK = 2000
CODE_BIZ_ERROR = 4000
CODE_TOKEN_INVALID = 4001
CODE_FORBIDDEN = 4003
CODE_NOT_FOUND = 4004
CODE_SERVER_ERROR = 5000


class ApiResponse(Response):
    """所有接口的统一出口，禁止在视图里手写 dict 返回。"""

    def __init__(self, data=None, msg="success", code=CODE_OK, http_status_code=None, **kwargs):
        body = {"code": code, "msg": msg, "data": data}
        super().__init__(body, status=http_status_code or http_status.HTTP_200_OK, **kwargs)


def ok(data=None, msg="success"):
    return ApiResponse(data=data, msg=msg)


def fail(msg="操作失败", code=CODE_BIZ_ERROR):
    return ApiResponse(data=None, msg=msg, code=code)


def page_data(page, limit, total, items):
    return {"page": page, "limit": limit, "total": total, "data": items}
