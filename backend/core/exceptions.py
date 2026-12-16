"""全局异常与统一异常处理。

原项目里每个视图各自 raise / return 不同结构，导致前端必须写多套判断。
这里把 DRF、Django、业务异常全部收敛成一个响应体。
"""
import logging

from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotAuthenticated,
    PermissionDenied,
    ValidationError,
)
from rest_framework.views import exception_handler as drf_exception_handler

from core.response import (
    CODE_BIZ_ERROR,
    CODE_FORBIDDEN,
    CODE_NOT_FOUND,
    CODE_SERVER_ERROR,
    CODE_TOKEN_INVALID,
    ApiResponse,
)

logger = logging.getLogger("netops")


class BizError(APIException):
    """业务异常：可预期的失败，直接展示给用户。"""

    status_code = status.HTTP_200_OK
    default_detail = "操作失败"

    def __init__(self, message=None, code=CODE_BIZ_ERROR, data=None):
        self.detail = message or self.default_detail
        self.code = code
        self.data = data


def _flatten(errors):
    """把 DRF 的嵌套错误压成一句人话，前端直接 toast。"""
    if isinstance(errors, dict):
        for field, value in errors.items():
            text = _flatten(value)
            if field in ("non_field_errors", "detail"):
                return text
            return f"{field}: {text}"
    if isinstance(errors, (list, tuple)):
        return _flatten(errors[0]) if errors else "参数错误"
    return str(errors)


def custom_exception_handler(exc, context):
    if isinstance(exc, BizError):
        return ApiResponse(data=exc.data, msg=str(exc.detail), code=exc.code)

    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)):
        # P2-7：未认证返回真实 HTTP 401（此前一律 200，代理/网关无法据此判定）。
        # body 仍保留业务码 4001，前端对 4001 与 401 两种分支都已实现，行为不变。
        return ApiResponse(msg="登录已失效，请重新登录", code=CODE_TOKEN_INVALID,
                           http_status_code=status.HTTP_401_UNAUTHORIZED)

    if isinstance(exc, PermissionDenied):
        return ApiResponse(msg="没有权限执行此操作", code=CODE_FORBIDDEN,
                           http_status_code=status.HTTP_403_FORBIDDEN)

    if isinstance(exc, (Http404, ObjectDoesNotExist)):
        return ApiResponse(msg="数据不存在或已被删除", code=CODE_NOT_FOUND)

    if isinstance(exc, ValidationError):
        return ApiResponse(msg=_flatten(exc.detail), code=CODE_BIZ_ERROR, data=exc.detail)

    if isinstance(exc, IntegrityError):
        logger.warning("integrity error (%s; view=%s)", type(exc).__name__,
                       type(context.get("view")).__name__)
        text = str(exc)
        if "Duplicate" in text or "UNIQUE" in text:
            return ApiResponse(msg="数据重复，请检查唯一字段", code=CODE_BIZ_ERROR)
        return ApiResponse(msg="数据关联校验失败，请检查关联数据", code=CODE_BIZ_ERROR)

    response = drf_exception_handler(exc, context)
    if response is not None:
        detail = response.data.get("detail") if isinstance(response.data, dict) else response.data
        return ApiResponse(msg=_flatten(detail) or "请求失败", code=response.status_code)

    logger.error("unhandled exception (%s; view=%s)", type(exc).__name__,
                 type(context.get("view")).__name__)
    return ApiResponse(msg="服务器开小差了，请稍后再试", code=CODE_SERVER_ERROR, http_status_code=500)
