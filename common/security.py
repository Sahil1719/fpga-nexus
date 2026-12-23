"""Security helpers: scrypt password hashing, secure token hashing, TLS cert generation.

Uses Python stdlib ``hashlib.scrypt``, ``hmac``, and ``secrets`` for authentication
primitives. Optional self-signed TLS certificate generation uses the system-installed
``cryptography`` package (intended for local integration testing and dev environments).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    """Hash ``password`` with a random 16-byte salt using ``scrypt``."""
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${dk_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify ``password`` against an encoded ``scrypt`` hash in constant time."""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        # Bound scrypt cost parameters to prevent CPU/RAM DoS from malformed/tampered hashes.
        if n < 1024 or n > (1 << 17) or (n & (n - 1)) != 0:
            return False
        if r < 1 or r > 16 or p < 1 or p > 8:
            return False
        salt = base64.b64decode(parts[4].encode("ascii"), validate=True)
        expected = base64.b64decode(parts[5].encode("ascii"), validate=True)
        if len(salt) < 16 or len(expected) not in (32, 64):
            return False
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


# Dummy hash used on unknown-username login paths to equalize scrypt timing.
_DUMMY_SCRYPT_HASH = hash_password(secrets.token_urlsafe(24))


def dummy_verify_password(password: str) -> None:
    """Execute a constant-cost scrypt verification for non-existent usernames."""
    verify_password(password if isinstance(password, str) else "", _DUMMY_SCRYPT_HASH)


def generate_token(nbytes: int = 32) -> str:
    """Generate a high-entropy URL-safe bearer/session token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    """Return SHA-256 hex digest of ``token`` for storage (never store raw tokens)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token_hash(token: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), expected_hash)


def redact_secret(text: str, secret: str) -> str:
    """Replace occurrences of ``secret`` in diagnostic text with ``[REDACTED]``."""
    if not text or not secret or len(secret) < 6:
        return text
    return text.replace(secret, "[REDACTED]")


def is_loopback_host(host: str) -> bool:
    """Return True iff ``host`` resolves syntactically to localhost or loopback IP."""
    h = (host or "").strip().lower().strip("[]")
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def load_secret_file(
    path: Path,
    *,
    label: str = "token",
    max_bytes: int = 4096,
    allow_group_read: bool = True,
) -> str:
    """Load a secret from a strictly permissioned regular file (never symlinks/world-readable)."""
    p = Path(path)
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        raise FileNotFoundError(f"{label} file not found: {p}") from None
    if stat.S_ISLNK(st.st_mode):
        raise PermissionError(f"{label} file must not be a symlink: {p}")
    if not stat.S_ISREG(st.st_mode):
        raise PermissionError(f"{label} path is not a regular file: {p}")
    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o007:
        raise PermissionError(
            f"{label} file '{p}' permissions ({oct(mode)}) are world-accessible; expected 0600, 0400, or 0640"
        )
    if mode & 0o020:
        raise PermissionError(
            f"{label} file '{p}' permissions ({oct(mode)}) are group-writable; expected 0600, 0400, or 0640"
        )
    if not allow_group_read and (mode & 0o040):
        raise PermissionError(
            f"{label} file '{p}' permissions ({oct(mode)}) are group-readable; expected 0600 or 0400"
        )
    if st.st_size <= 0 or st.st_size > max_bytes:
        raise ValueError(f"{label} file '{p}' size ({st.st_size} B) must be between 1 and {max_bytes} B")
    raw = p.read_bytes()
    if b"\x00" in raw:
        raise ValueError(f"{label} file '{p}' contains NUL bytes")
    secret = raw.decode("utf-8").strip()
    if not secret:
        raise ValueError(f"{label} file '{p}' is empty")
    return secret


def write_secret_file(path: Path, secret: str) -> None:
    """Exclusively create ``path`` with mode ``0600`` (never overwrites existing files)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, (secret + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def check_private_key_permissions(key_path: Path) -> None:
    """Validate TLS private key file permissions WITHOUT reading key contents."""
    p = Path(key_path)
    st = os.lstat(p)
    if not stat.S_ISREG(st.st_mode):
        raise PermissionError(f"TLS private key path is not a regular file: {p}")
    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o007 or mode & 0o020:
        raise PermissionError(
            f"TLS private key '{p}' permissions ({oct(mode)}) are too permissive; require 0600 or 0640"
        )


def inspect_cert_expiry(cert_path: Path, *, warn_days: int = 30) -> Dict[str, object]:
    """Parse public X.509 certificate metadata (never touches private keys)."""
    from cryptography import x509

    cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    now = datetime.now(timezone.utc)
    not_after = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after.replace(tzinfo=timezone.utc)
    days_left = round((not_after - now).total_seconds() / 86400.0, 1)
    return {
        "subject": cert.subject.rfc4514_string(),
        "issuer": cert.issuer.rfc4514_string(),
        "not_after": not_after.isoformat(),
        "days_remaining": days_left,
        "expired": days_left <= 0,
        "expiring_soon": days_left < warn_days,
    }


def generate_self_signed_tls_cert(
    cert_path: Path,
    key_path: Path,
    *,
    hostname: str = "127.0.0.1",
    valid_days: int = 30,
) -> None:
    """Generate a self-signed X.509 cert + private key for local TLS dev/testing."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "FPGA Nexus Local Dev"),
            x509.NameAttribute(NameOID.COMMON_NAME, hostname),
        ]
    )
    san_entries = [x509.DNSName("localhost")]
    try:
        san_entries.append(x509.IPAddress(ipaddress.ip_address(hostname)))
    except ValueError:
        if hostname != "localhost":
            san_entries.append(x509.DNSName(hostname))

    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=valid_days))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(key, hashes.SHA256())
    )

    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    # Create/truncate private key atomically with mode 0600 (eliminates brief 0644 window).
    fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, key_bytes)
    finally:
        os.close(fd)
    key_path.chmod(0o600)
