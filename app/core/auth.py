"""本地账号认证：密码加盐哈希与基于 HMAC 的签名 Cookie 令牌。

不依赖第三方库，方便离线演示；生产环境应通过环境变量覆盖 AUTH_SECRET 并启用 HTTPS。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

from app.config import settings

_ITERATIONS = 120_000
_ALGO = "pbkdf2_sha256"
COOKIE_NAME = "lvjian_session"


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"{_ALGO}${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_hex, digest_hex = stored.split("$")
        if algo != _ALGO:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            int(iterations),
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _sign(raw: str) -> str:
    return hmac.new(
        settings.AUTH_SECRET.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def create_token(user_id: str) -> str:
    payload = {"uid": user_id, "exp": int(time.time()) + settings.AUTH_MAX_AGE}
    raw = (
        base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    return f"{raw}.{_sign(raw)}"


def parse_token(token: str | None) -> str | None:
    """校验签名与有效期，返回 user_id；无效返回 None。"""
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(raw)):
        return None
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return str(payload.get("uid")) if payload.get("uid") else None
    except (ValueError, json.JSONDecodeError, TypeError):
        return None
