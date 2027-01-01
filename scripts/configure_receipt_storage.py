"""Interactive server setup. Writes only a new, Git-ignored .env.receipts."""
import base64
from getpass import getpass
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PushShoppingList.services import private_receipt_r2 as r2


def main():
    if r2.CONFIG_PATH.exists():
        raise SystemExit(".env.receipts already exists. Keep its encryption key when rotating credentials.")
    print("Use a dedicated private R2 bucket with public access disabled and its own scoped token.")
    account = input("Cloudflare account ID: ").strip()
    bucket = input("Private bucket [ai-pantry-private-receipts]: ").strip() or "ai-pantry-private-receipts"
    access = getpass("Receipt Access Key ID (hidden): ").strip()
    secret = getpass("Receipt Secret Access Key (hidden): ").strip()
    if not all(re.fullmatch(r"[a-zA-Z0-9_+/=-]+", value) for value in (access, secret)):
        raise SystemExit("Invalid S3 credentials.")
    values = dict(RECEIPT_R2_ACCOUNT_ID=account, RECEIPT_R2_BUCKET_NAME=bucket,
                  RECEIPT_R2_ACCESS_KEY_ID=access, RECEIPT_R2_SECRET_ACCESS_KEY=secret,
                  RECEIPT_R2_ENCRYPTION_KEY=base64.b64encode(os.urandom(32)).decode())
    settings = r2.config(values)
    if not settings:
        raise SystemExit("Check the account ID, private bucket and dedicated credentials.")
    vault = r2.Vault("configuration-check", settings=settings)
    rid = uuid4().hex
    try:
        try:
            vault.write(rid, 1, os.urandom(64))
        finally:
            vault.delete(rid, 1)
    except r2.StorageError:
        raise SystemExit("Could not verify write, read and delete access. No settings saved.") from None
    fd = os.open(r2.CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf8") as stream:
        for name, value in values.items():
            stream.write(f"{name}={value}\n")
    print("Verified. Back up .env.receipts securely, restrict its permissions and restart AI Pantry.")
    print("Losing the encryption key will make stored cloud originals unreadable.")


if __name__ == "__main__":
    main()
