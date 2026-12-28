"""统一错误。REST 返回 HTTP 状态码 + JSON；MCP 把它转成 {ok: false, error: {...}}。"""
from typing import Any


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "error": {"code": self.code, "message": self.message, **self.extra}}


def not_found(what: str = "对象") -> ApiError:
    return ApiError(404, "not_found", f"{what}不存在，或不在授权范围内")


def invalid_state(status: str, action: str) -> ApiError:
    return ApiError(409, "invalid_state", f"当前状态 {status} 不允许「{action}」", {"status": status})


def forbidden(action: str = "这个动作") -> ApiError:
    return ApiError(403, "forbidden", f"权限不够，不能执行{action}")


def validation(message: str) -> ApiError:
    return ApiError(422, "validation", message)
