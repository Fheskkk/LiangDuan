"""服务层共用的类型。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Actor:
    kind: str  # human | agent | system
    id: str | None = None
    name: str = "你"


HUMAN = Actor("human", None, "你")
SYSTEM = Actor("system", None, "系统")
