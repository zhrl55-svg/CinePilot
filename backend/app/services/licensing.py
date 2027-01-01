"""Offline, device-bound license verification for local CinePilot installs."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.api.errors import ApiError
from app.settings import settings

PRODUCT_ID = "cinepilot-local"
TOKEN_PREFIX = "CPL1"


def _data_dir() -> Path:
    path = Path(settings.license_data_dir).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _canonical_json(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _install_secret() -> str:
    path = _data_dir() / "install_id"
    try:
        value = path.read_text(encoding="ascii").strip()
        if len(value) >= 32:
            return value
    except OSError:
        pass
    value = secrets.token_hex(32)
    path.write_text(value, encoding="ascii")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value


def _os_machine_id() -> str | None:
    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                return str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except (OSError, ImportError):
            return None
    for candidate in (Path("/etc/machine-id"), Path("/var/lib/dbus/machine-id")):
        try:
            value = candidate.read_text(encoding="ascii").strip()
            if value:
                return value
        except OSError:
            continue
    return None


def device_fingerprint() -> str:
    machine_id = _os_machine_id() or _install_secret()
    digest = hashlib.sha256(f"{PRODUCT_ID}\0{machine_id}".encode("utf-8")).hexdigest()
    return digest


def _public_key() -> Ed25519PublicKey:
    value = (settings.license_public_key or "").strip()
    if not value:
        raise ApiError(503, "LICENSE_NOT_CONFIGURED", "此版本尚未配置发行方授权公钥，请联系 CinePilot 支持人员。")
    try:
        raw = _b64decode(value)
        if len(raw) != 32:
            raise ValueError("invalid public key size")
        return Ed25519PublicKey.from_public_bytes(raw)
    except (ValueError, TypeError) as exc:
        raise ApiError(503, "LICENSE_CONFIG_INVALID", "本机授权公钥配置无效，请联系 CinePilot 支持人员。") from exc


def _parse_time(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"缺少 {field}")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"{field} 必须包含时区")
    return parsed.astimezone(UTC)


def verify_token(token: str, *, require_current_device: bool = True) -> dict:
    try:
        prefix, payload_text, signature_text = token.strip().split(".", 2)
        if prefix != TOKEN_PREFIX:
            raise ValueError("token version")
        payload = json.loads(_b64decode(payload_text))
        if not isinstance(payload, dict) or payload.get("schema") != 1 or payload.get("product") != PRODUCT_ID:
            raise ValueError("product")
        _public_key().verify(_b64decode(signature_text), _canonical_json(payload))
        if not payload.get("license_id") or not payload.get("customer") or not payload.get("tier"):
            raise ValueError("missing fields")
        _parse_time(payload.get("starts_at"), "starts_at")
        expires_at = payload.get("expires_at")
        if expires_at is not None:
            _parse_time(expires_at, "expires_at")
        if require_current_device and payload.get("device_fingerprint") != device_fingerprint():
            raise ApiError(403, "LICENSE_DEVICE_MISMATCH", "此许可证签发给另一台设备。请把当前设备指纹交给支持人员办理设备迁移。")
        now = datetime.now(UTC)
        if now < _parse_time(payload["starts_at"], "starts_at"):
            raise ApiError(403, "LICENSE_NOT_STARTED", "许可证尚未到生效日期。")
        if expires_at is not None and now > _parse_time(expires_at, "expires_at"):
            raise ApiError(403, "LICENSE_EXPIRED", "许可证已到期。续期后输入新的许可证即可。")
        return payload
    except ApiError:
        raise
    except (ValueError, TypeError, KeyError, json.JSONDecodeError, InvalidSignature) as exc:
        raise ApiError(422, "LICENSE_INVALID", "许可证无效或签名验证失败。请确认复制完整，并联系购买渠道核对。") from exc


def license_status() -> dict:
    base = {
        "product": PRODUCT_ID,
        "device_fingerprint": device_fingerprint(),
        "verification_ready": bool((settings.license_public_key or "").strip()),
        "support_email": settings.support_email.strip(),
    }
    path = _data_dir() / "license.token"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        return {**base, "status": "community", "license": None}
    try:
        payload = verify_token(token)
        return {**base, "status": "active", "license": payload}
    except ApiError as exc:
        status = "expired" if exc.code == "LICENSE_EXPIRED" else "invalid"
        try:
            prefix, payload_text, _ = token.split(".", 2)
            saved_payload = json.loads(_b64decode(payload_text)) if prefix == TOKEN_PREFIX else None
        except (ValueError, json.JSONDecodeError):
            saved_payload = None
        return {**base, "status": status, "license": saved_payload if isinstance(saved_payload, dict) else None, "message": exc.message}


def activate(token: str) -> dict:
    if len(token) > 12000:
        raise ApiError(413, "LICENSE_TOO_LARGE", "许可证内容过长，请重新复制签发邮件中的完整许可证。")
    payload = verify_token(token)
    path = _data_dir() / "license.token"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(token.strip(), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(path)
    return {"status": "active", "license": payload}


def deactivate() -> dict:
    try:
        (_data_dir() / "license.token").unlink(missing_ok=True)
    except OSError as exc:
        raise ApiError(500, "LICENSE_STORAGE_ERROR", "无法移除本机许可证文件，请检查本机数据目录权限。") from exc
    return {"status": "community", "license": None}


def new_license_id() -> str:
    return str(uuid.uuid4())
