"""两端 · 配置与小工具。所有可变项都来自环境变量。"""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path


class Settings:
    def __init__(self) -> None:
        self.admin_token = os.environ.get("ADMIN_TOKEN", "")
        self.database_url = os.environ.get("DATABASE_URL", "")
        self.data_dir = Path(os.environ.get("DATA_DIR", "data"))
        self.public_url = os.environ.get("PUBLIC_URL", "").rstrip("/")  # 浏览器访问地址，用于展示 MCP 端点
        self.material_max_bytes = 10 * 1024 * 1024


settings = Settings()


def gen_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(24)}"


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _file_key() -> bytes:
    return hashlib.sha256(("files:" + settings.admin_token).encode()).digest()


def sign_material(material_id: str, exp: int) -> str:
    return hmac.new(_file_key(), f"{material_id}:{exp}".encode(), hashlib.sha256).hexdigest()


def verify_material_sig(material_id: str, exp: int, sig: str) -> bool:
    if exp < time.time():
        return False
    return hmac.compare_digest(sign_material(material_id, exp), sig)
