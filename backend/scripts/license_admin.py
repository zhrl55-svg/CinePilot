"""Offline key generation and device-bound license issuance utility."""
from __future__ import annotations

import argparse
import base64
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PRODUCT_ID = "cinepilot-local"


def b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def parse_time(value: str | None, default: datetime | None = None) -> str:
    if value is None:
        if default is None:
            raise ValueError("missing time")
        parsed = default
    else:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("日期必须包含时区，如 2027-12-31T23:59:59Z")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def cmd_init(args: argparse.Namespace) -> None:
    output = Path(args.out_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    private = Ed25519PrivateKey.generate()
    private_pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    public_raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    private_path = output / "cinepilot-license-private.pem"
    public_path = output / "cinepilot-license-public.txt"
    if private_path.exists() or public_path.exists():
        raise SystemExit(f"拒绝覆盖已存在的签名密钥：{output}")
    private_path.write_bytes(private_pem)
    public_path.write_text(b64(public_raw) + "\n", encoding="ascii")
    try:
        os.chmod(private_path, 0o600)
    except OSError:
        pass
    print(f"私钥（离线保管，绝不随应用分发）：{private_path}")
    print(f"发行公钥：{public_path}")
    print("把公钥内容配置到发行版的 LICENSE_PUBLIC_KEY 环境变量，然后重新构建应用。")


def cmd_issue(args: argparse.Namespace) -> None:
    if not args.customer.strip() or not args.tier.strip():
        raise SystemExit("customer 和 tier 不能为空。")
    fingerprint = args.device.strip().lower()
    if len(fingerprint) != 64 or any(c not in "0123456789abcdef" for c in fingerprint):
        raise SystemExit("设备指纹必须是界面显示的 64 位十六进制字符串。")
    private = serialization.load_pem_private_key(Path(args.private_key).expanduser().read_bytes(), password=None)
    if not isinstance(private, Ed25519PrivateKey):
        raise SystemExit("签名私钥不是 Ed25519 PEM。")
    starts_at = parse_time(args.starts_at, datetime.now(UTC))
    expires_at = parse_time(args.expires_at) if args.expires_at else None
    if expires_at and datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= datetime.fromisoformat(starts_at.replace("Z", "+00:00")):
        raise SystemExit("到期时间必须晚于生效时间。")
    payload = {
        "schema": 1,
        "product": PRODUCT_ID,
        "license_id": str(uuid.uuid4()),
        "customer": args.customer.strip(),
        "tier": args.tier.strip(),
        "device_fingerprint": fingerprint,
        "issued_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "starts_at": starts_at,
        "expires_at": expires_at,
    }
    token = f"CPL1.{b64(canonical(payload))}.{b64(private.sign(canonical(payload)))}"
    if args.out:
        Path(args.out).expanduser().write_text(token + "\n", encoding="utf-8")
        print(f"许可证已写入：{Path(args.out).expanduser().resolve()}")
    else:
        print(token)


def main() -> None:
    parser = argparse.ArgumentParser(description="CinePilot 离线许可证签发工具")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-key", help="生成发行方 Ed25519 密钥对")
    init.add_argument("--out-dir", default="data/license-issuer")
    init.set_defaults(func=cmd_init)
    issue = sub.add_parser("issue", help="签发绑定单台设备的许可证")
    issue.add_argument("--private-key", required=True)
    issue.add_argument("--device", required=True, help="界面展示的设备指纹")
    issue.add_argument("--customer", required=True)
    issue.add_argument("--tier", default="commercial")
    issue.add_argument("--starts-at", help="ISO 8601；默认立即生效")
    issue.add_argument("--expires-at", help="ISO 8601；留空表示不设到期时间")
    issue.add_argument("--out", help="可选，许可证输出文件路径")
    issue.set_defaults(func=cmd_issue)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
