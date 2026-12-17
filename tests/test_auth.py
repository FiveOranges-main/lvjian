"""本地账号认证工具测试。"""
from app.core import auth


def test_password_hash_and_verify():
    stored = auth.hash_password("pass1234")
    assert stored.startswith("pbkdf2_sha256$")
    assert auth.verify_password("pass1234", stored)
    assert not auth.verify_password("wrong", stored)
    assert not auth.verify_password("pass1234", "broken")


def test_token_round_trip_and_tamper():
    token = auth.create_token("user-1")
    assert auth.parse_token(token) == "user-1"
    assert auth.parse_token(token + "x") is None
    assert auth.parse_token("not-a-token") is None
    assert auth.parse_token(None) is None
