"""AES-256-GCM authenticated encryption for local IMAP secrets at rest."""

from __future__ import annotations

import base64
import binascii
import os
import secrets
import stat
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_FILENAME = ".secret.key"
KEY_SIZE_BYTES = 32
NONCE_SIZE_BYTES = 12
TAG_SIZE_BYTES = 16
PAYLOAD_VERSION = "v1"


class CryptoError(Exception):
    """Raised on encryption key corruption or authenticated decryption failure."""


def _resolve_key_path(
    data_dir: Path | str | None = None,
    *,
    key_path: Path | str | None = None,
) -> Path:
    if key_path is not None:
        return Path(key_path)
    if data_dir is None:
        raise ValueError("Either data_dir or key_path must be provided")
    return Path(data_dir) / KEY_FILENAME


def _enforce_key_permissions(path: Path) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode != 0o600:
        os.chmod(path, 0o600)


def _read_and_validate_key(path: Path) -> bytes:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CryptoError("無法讀取加密金鑰檔案") from exc
    if len(raw) != KEY_SIZE_BYTES:
        raise CryptoError("加密金鑰長度無效")
    _enforce_key_permissions(path)
    return raw


def load_or_create_key(
    data_dir: Path | str | None = None,
    *,
    key_path: Path | str | None = None,
) -> bytes:
    """Load the 32-byte AES-256 key, creating it atomically with 0600 mode if absent."""
    target = _resolve_key_path(data_dir, key_path=key_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    if target.exists():
        return _read_and_validate_key(target)

    key = os.urandom(KEY_SIZE_BYTES)
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp"

    fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        try:
            written = os.write(fd, key)
            if written != KEY_SIZE_BYTES:
                raise CryptoError("加密金鑰寫入不完整")
            os.fsync(fd)
        finally:
            os.close(fd)

        os.chmod(tmp_path, 0o600)
        try:
            os.link(tmp_path, target)
        except FileExistsError:
            # Concurrent process won the race; read the winning key file.
            return _read_and_validate_key(target)
    finally:
        try:
            os.unlink(tmp_path)
        except FileNotFoundError:
            pass

    _enforce_key_permissions(target)
    return key


class SecretBox:
    """AES-256-GCM secret encryptor/decryptor backed by a 0600 local key file."""

    def __init__(
        self,
        data_dir: Path | str | None = None,
        *,
        key_path: Path | str | None = None,
    ) -> None:
        self._key_path = _resolve_key_path(data_dir, key_path=key_path)
        self._key = load_or_create_key(key_path=self._key_path)
        self._aesgcm = AESGCM(self._key)

    @property
    def key_path(self) -> Path:
        return self._key_path

    def encrypt(self, plaintext: str) -> str:
        """Encrypt UTF-8 plaintext into ``v1:<nonce_b64>:<tag_b64>:<ciphertext_b64>``."""
        if not isinstance(plaintext, str):
            raise CryptoError("加密內容必須為字串")
        nonce = os.urandom(NONCE_SIZE_BYTES)
        raw = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
        ciphertext = raw[:-TAG_SIZE_BYTES]
        tag = raw[-TAG_SIZE_BYTES:]
        nonce_b64 = base64.b64encode(nonce).decode("ascii")
        tag_b64 = base64.b64encode(tag).decode("ascii")
        ct_b64 = base64.b64encode(ciphertext).decode("ascii")
        return f"{PAYLOAD_VERSION}:{nonce_b64}:{tag_b64}:{ct_b64}"

    def decrypt(self, token: str) -> str:
        """Verify GCM tag and decrypt a versioned token back to UTF-8 plaintext."""
        if not isinstance(token, str):
            raise CryptoError("憑證解密失敗")
        parts = token.split(":")
        if len(parts) != 4 or parts[0] != PAYLOAD_VERSION:
            raise CryptoError("憑證解密失敗")

        _, nonce_b64, tag_b64, ct_b64 = parts
        try:
            nonce = base64.b64decode(nonce_b64, validate=True)
            tag = base64.b64decode(tag_b64, validate=True)
            ciphertext = base64.b64decode(ct_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise CryptoError("憑證解密失敗") from exc

        if len(nonce) != NONCE_SIZE_BYTES or len(tag) != TAG_SIZE_BYTES:
            raise CryptoError("憑證解密失敗")

        try:
            plaintext_bytes = self._aesgcm.decrypt(nonce, ciphertext + tag, None)
            return plaintext_bytes.decode("utf-8")
        except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
            raise CryptoError("憑證解密失敗") from exc

    def __repr__(self) -> str:
        return f"SecretBox(key_path={self._key_path!s})"


def encrypt_secret(
    plaintext: str,
    data_dir: Path | str | None = None,
    *,
    key_path: Path | str | None = None,
) -> str:
    """Convenience wrapper to encrypt a secret string using the key in data_dir."""
    return SecretBox(data_dir=data_dir, key_path=key_path).encrypt(plaintext)


def decrypt_secret(
    token: str,
    data_dir: Path | str | None = None,
    *,
    key_path: Path | str | None = None,
) -> str:
    """Convenience wrapper to decrypt a secret token using the key in data_dir."""
    return SecretBox(data_dir=data_dir, key_path=key_path).decrypt(token)


def mask_secret(value: str | None) -> str:
    """Mask any non-empty secret value for display."""
    return "••••••••" if value else ""
