"""Private receipt objects. Never use the PDF publication client, URLs or credentials."""
import base64
from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from dotenv import dotenv_values

CONFIG_PATH = Path(__file__).resolve().parents[2] / ".env.receipts"
# A generated PDF can contain the full photo batch. Individual uploads are
# still checked against the smaller FILE_LIMIT before reaching the vault.
LIMIT = 40 * 1024 * 1024
ERROR = "Private cloud storage is unavailable. Check the receipt bucket settings and try again."


class StorageError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    account: str
    bucket: str
    access: str = field(repr=False)
    secret: str = field(repr=False)
    key: bytes = field(repr=False)

    @property
    def identity(self):
        # Detect a change of bucket or encryption key before reading or removing anything.
        return sha256(f"{self.account}/{self.bucket}/".encode() + self.key).hexdigest()


def config(values=None):
    if values is None:
        values = {**dotenv_values(CONFIG_PATH, interpolate=False), **os.environ}
    def get(name):
        return (values.get("RECEIPT_R2_" + name) or "").strip()
    account, bucket = get("ACCOUNT_ID"), get("BUCKET_NAME")
    access, secret = get("ACCESS_KEY_ID"), get("SECRET_ACCESS_KEY")
    try:
        key = base64.b64decode(get("ENCRYPTION_KEY"), validate=True)
    except ValueError:
        return None
    if (not re.fullmatch("[a-f0-9]{32}", account)
            or not re.fullmatch("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket)
            or bucket == os.getenv("R2_BUCKET_NAME", "").strip()
            or not access or not secret or len(key) != 32
            or access == os.getenv("R2_ACCESS_KEY_ID", "").strip()
            or secret == os.getenv("R2_SECRET_ACCESS_KEY", "").strip()):
        return None
    return Config(account, bucket, access, secret, key)


def client(settings):
    import boto3
    from botocore.config import Config as Options
    return boto3.client(
        "s3", endpoint_url=f"https://{settings.account}.r2.cloudflarestorage.com",
        region_name="auto", aws_access_key_id=settings.access, aws_secret_access_key=settings.secret,
        config=Options(signature_version="s3v4", connect_timeout=5, read_timeout=20,
                       retries={"total_max_attempts": 2}, s3={"addressing_style": "path"}),
    )


class Vault:
    """Owner is supplied by the validated workspace. Object names never come from the browser."""
    def __init__(self, owner, identity=None, settings=None):
        cfg = settings or config()
        if not owner or not cfg or (identity is not None and cfg.identity != identity):
            raise StorageError(ERROR)
        self.identity = cfg.identity
        self.bucket = cfg.bucket
        self.prefix = "receipts/v1/" + sha256(owner.encode()).hexdigest() + "/"
        self.cipher = AESGCM(cfg.key)
        try:
            self.client = client(cfg)
        except Exception:
            raise StorageError(ERROR) from None

    def _key(self, rid, number):
        return self.prefix + sha256(rid.encode()).hexdigest() + f"/{number}"

    def read(self, rid, number):
        key = self._key(rid, number)
        try:
            body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
            try:
                content = body.read(LIMIT + 29)
            finally:
                body.close()
            if not 28 < len(content) <= LIMIT + 28:
                raise StorageError(ERROR)
            return self.cipher.decrypt(content[:12], content[12:], key.encode())
        except Exception:
            raise StorageError(ERROR) from None

    def write(self, rid, number, data):
        key = self._key(rid, number)
        nonce = os.urandom(12)
        content = nonce + self.cipher.encrypt(nonce, data, key.encode())
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=content,
                                   ContentType="application/octet-stream", CacheControl="private, no-store")
        except Exception:
            raise StorageError(ERROR) from None
        if self.read(rid, number) != data:
            raise StorageError(ERROR)

    def delete(self, rid, number):
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self._key(rid, number))
        except Exception:
            raise StorageError(ERROR) from None
