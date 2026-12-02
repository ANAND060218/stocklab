"""Provider URL and credential handling for the single-operator AI settings."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from backend.app.core.config import settings


def validate_provider_url(value: str) -> str:
    url = value.strip().rstrip("/")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        parsed.port
    except ValueError as exc:
        raise ValueError("Provider URL contains an invalid host or port.") from exc
    if parsed.scheme not in {"http", "https"} or not hostname:
        raise ValueError("Provider URL must be an absolute HTTP(S) URL.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Provider URL cannot contain credentials, a query, or a fragment.")
    host = hostname.lower()
    local = host in {"localhost", "127.0.0.1", "::1"}
    try:
        local = local or ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    if not local and parsed.scheme != "https":
        raise ValueError("Remote provider URLs must use HTTPS.")
    return url


def _fernet() -> Fernet:
    secret = settings.AI_ENCRYPTION_KEY
    if not secret:
        raise RuntimeError("Set AI_ENCRYPTION_KEY in the StockLab .env file before saving an API key.")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_api_key(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_api_key(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise RuntimeError("Could not decrypt the saved provider key; verify AI_ENCRYPTION_KEY.") from exc


def redact_secrets(value: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[redacted]")
    return value
