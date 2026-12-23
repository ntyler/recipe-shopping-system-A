import json
import os
import re
import secrets
import tempfile
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = PACKAGE_DIR.parent
EXTRACTOR_DATA_DIR = PACKAGE_DIR / "services" / "recipe-extractor" / "data"
PDF_DIR = EXTRACTOR_DATA_DIR / "pdf"
PDF_SHARE_LINKS_FILE = EXTRACTOR_DATA_DIR / "pdf_share_links.json"
DEFAULT_SHARE_DAYS = 30
# Scoped links use the existing token store. Old links always resolve in the legacy folder.
WORKSPACE_PREFIX = "workspace/recipe-extractor/data/pdf/"
PDF_SHARE_BACKEND_ENV = "SHOPPING_APP_PDF_SHARE_BACKEND"
PDF_SHARE_BACKEND_MODES = frozenset({"json", "shadow", "db_preferred", "db_only"})
PDF_SHARE_DB_PATH = None


class PdfShareStorageError(RuntimeError):
    """Raised when an authoritative PDF-share backend cannot be used safely."""


def utc_now():
    return datetime.utcnow().replace(microsecond=0)


def now_iso():
    return utc_now().isoformat() + "Z"


def iso_from_datetime(value):
    return value.replace(microsecond=0).isoformat() + "Z"


def parse_iso_datetime(value):
    try:
        text = str(value or "")
        parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    except (TypeError, ValueError):
        return None


def path_value(path_like):
    return Path(os.fspath(path_like))


def pdf_storage_dir():
    path = path_value(PDF_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def pdf_share_links_file(create_parent=False):
    path = path_value(PDF_SHARE_LINKS_FILE)
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def pdf_share_backend_mode(environment=None):
    environment = environment if environment is not None else os.environ
    mode = str(environment.get(PDF_SHARE_BACKEND_ENV, "json") or "json").strip().lower()
    if mode not in PDF_SHARE_BACKEND_MODES:
        raise PdfShareStorageError("PDF-share backend mode is invalid.")
    return mode


def pdf_share_db_path():
    if PDF_SHARE_DB_PATH is not None:
        return Path(PDF_SHARE_DB_PATH)
    from PushShoppingList.services.application_data_service import application_data_db_path

    return application_data_db_path()


def pdf_share_encryptor():
    from PushShoppingList.services.data_encryption_service import AesGcmDataEncryptor

    return AesGcmDataEncryptor.from_environment()


def _database_is_authoritative(mode):
    if mode not in {"db_preferred", "db_only"}:
        return False
    try:
        from PushShoppingList.services import application_data_service

        status = application_data_service.application_schema_status(pdf_share_db_path())
        if status.get("exists") and not status.get("compatible"):
            raise PdfShareStorageError("PDF-share database schema is incompatible.")
        if not status.get("available"):
            if mode == "db_only":
                raise PdfShareStorageError("PDF-share database schema is unavailable.")
            if (
                status.get("current_version") is not None
                or "application_source_coverage" not in status.get("missing_tables", ())
            ):
                raise PdfShareStorageError("PDF-share database schema is unavailable.")
            return False
        from PushShoppingList.services.pdf_share_migration_service import (
            database_share_records_are_authoritative,
        )

        authoritative = database_share_records_are_authoritative(pdf_share_db_path())
        if not authoritative:
            if mode == "db_only":
                raise PdfShareStorageError(
                    "PDF-share database migration coverage is unavailable."
                )
            return False
        return True
    except PdfShareStorageError:
        raise
    except Exception as exc:
        raise PdfShareStorageError("PDF-share database coverage could not be read.") from exc


def _load_json_share_links():
    path = pdf_share_links_file()

    if not path.exists():
        return {"links": []}

    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {"links": []}

    if isinstance(payload, list):
        links = payload
    elif isinstance(payload, dict):
        links = payload.get("links", [])
    else:
        links = []

    return {
        "links": [
            normalize_share_record(record)
            for record in links
            if isinstance(record, dict) and record.get("token")
        ],
    }


def load_share_links(include_tokens=True):
    mode = pdf_share_backend_mode()
    if not _database_is_authoritative(mode):
        payload = _load_json_share_links()
        if include_tokens:
            return payload
        return {
            "links": [
                {**record, "token": ""}
                for record in payload.get("links", [])
            ]
        }
    try:
        from PushShoppingList.services.pdf_share_migration_service import database_share_records

        encryptor = pdf_share_encryptor() if include_tokens else None
        return database_share_records(
            pdf_share_db_path(),
            include_tokens=bool(include_tokens),
            encryptor=encryptor,
            require_authoritative=True,
        )
    except Exception as exc:
        if isinstance(exc, PdfShareStorageError):
            raise
        raise PdfShareStorageError("PDF-share database records could not be read.") from exc


def _atomic_save_json_share_links(payload):
    normalized = {
        "links": [
            normalize_share_record(record)
            for record in payload.get("links", [])
            if isinstance(record, dict) and record.get("token")
        ],
    }
    destination = pdf_share_links_file(create_parent=True)
    serialized = json.dumps(normalized, indent=2, ensure_ascii=False) + "\n"
    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=str(destination.parent),
        prefix=".%s." % destination.name,
        suffix=".tmp",
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temporary_path), str(destination))
    except BaseException:
        try:
            temporary_path.unlink()
        except OSError:
            pass
        raise
    return normalized


def save_share_links(payload):
    """Compatibility save; JSON remains authoritative in json/shadow modes."""

    mode = pdf_share_backend_mode()
    if _database_is_authoritative(mode):
        raise PdfShareStorageError(
            "Authoritative database share records require a token-scoped operation."
        )
    normalized = _atomic_save_json_share_links(payload)
    if mode == "shadow":
        try:
            from PushShoppingList.services.pdf_share_migration_service import database_upsert_share_record

            encryptor = pdf_share_encryptor()
            mirrored_at = now_iso()
            for record in normalized["links"]:
                database_upsert_share_record(
                    record,
                    pdf_share_db_path(),
                    encryptor,
                    updated_at=mirrored_at,
                )
        except Exception as exc:
            raise PdfShareStorageError("PDF-share shadow write failed.") from exc
    return normalized


def normalize_share_record(record):
    record = record if isinstance(record, dict) else {}
    return {
        "token": str(record.get("token") or "").strip(),
        "pdf_filename": Path(str(record.get("pdf_filename") or "")).name,
        "pdf_path": str(record.get("pdf_path") or ""),
        "original_filename": Path(str(record.get("original_filename") or record.get("pdf_filename") or "")).name,
        "created_at": str(record.get("created_at") or ""),
        "expires_at": str(record.get("expires_at") or ""),
        "created_by_user_id": str(record.get("created_by_user_id") or ""),
        "created_by_email": str(record.get("created_by_email") or ""),
        "allow_download": bool(record.get("allow_download", True)),
        "revoked": bool(record.get("revoked", False)),
        "access_count": int(record.get("access_count") or 0),
        "last_accessed_at": record.get("last_accessed_at") or None,
    }


def pdf_path_for_metadata(path):
    try:
        return path.resolve().relative_to(REPO_DIR.resolve()).as_posix()
    except ValueError:
        return path.name


def workspace_pdf_dir(user_id):
    from PushShoppingList.services import storage_service
    if not user_id or storage_service.safe_user_id(user_id) != user_id:
        return None
    return storage_service.USER_DATA_DIR / user_id / "recipe-extractor" / "data" / "pdf"


def safe_resolve_pdf_path(pdf_filename, *, workspace_user_id=None):
    filename = Path(str(pdf_filename or "")).name

    if not filename or filename != str(pdf_filename or "").strip():
        return None

    if Path(filename).suffix.lower() != ".pdf":
        return None

    root = pdf_storage_dir() if workspace_user_id is None else workspace_pdf_dir(workspace_user_id)
    if not root:
        return None
    pdf_dir = root.resolve()
    candidate = (pdf_dir / filename).resolve()

    try:
        candidate.relative_to(pdf_dir)
    except ValueError:
        return None

    return candidate


def format_file_size(size):
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = 0

    units = ["B", "KB", "MB", "GB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value = value / 1024

    return f"{size} B"


def active_share_for_pdf(pdf_filename, payload=None):
    payload = payload if payload is not None else load_share_links(include_tokens=True)
    filename = Path(str(pdf_filename or "")).name

    for record in reversed(payload.get("links", [])):
        if Path(record.get("pdf_filename") or "") != Path(filename):
            continue
        if is_share_active(record):
            return record

    return None


def cloudflare_pdf_metadata_rows():
    try:
        from PushShoppingList.services.recipe_edit_service import list_recipe_pdf_storage_metadata
    except Exception:
        return []

    try:
        return list_recipe_pdf_storage_metadata()
    except Exception:
        return []


def cloudflare_pdf_metadata_by_filename():
    rows = {}

    for row in cloudflare_pdf_metadata_rows():
        filename = Path(str(row.get("pdf_filename") or "")).name
        public_url = str(row.get("public_url") or "").strip()

        if filename and public_url:
            rows[filename] = row

    return rows


def workspace_link(record):
    return str(record.get("pdf_path") or "").startswith(WORKSPACE_PREFIX)


def share_owned_by(record, user):
    from PushShoppingList.services.user_account_service import is_owner_admin_user
    owner = record.get("created_by_user_id")
    if owner:
        return owner == user.get("user_id")
    email = record.get("created_by_email")
    return email.casefold() == user.get("email", "").casefold() if email else is_owner_admin_user(user)


def legacy_allowed(user, links):
    from PushShoppingList.services.user_account_service import is_owner_admin_user
    # Unassigned legacy files belong to the original owner administration role.
    return all(share_owned_by(record, user) for record in links) if links else is_owner_admin_user(user)


def managed_pdf_path(filename, user, storage="legacy", payload=None):
    if storage == "workspace":
        return safe_resolve_pdf_path(filename, workspace_user_id=user.get("user_id") or "")
    if storage != "legacy":
        return None
    links = (payload or load_share_links())["links"]
    related = [r for r in links if not workspace_link(r) and Path(r["pdf_filename"]) == Path(filename)]
    return safe_resolve_pdf_path(filename) if legacy_allowed(user, related) else None


def pdf_title(filename, metadata):
    title = str(metadata.get("recipe_title") or "").strip()
    if title:
        return title
    stem = re.sub(r"_generated_recipe$", "", Path(filename).stem, flags=re.I)
    stem = re.sub(r"^[a-z0-9.-]+_(?:com|org|net)_(?:shorts_)?", "", stem, flags=re.I)
    stem = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    stem = re.sub(r"[_-]+", " ", stem).strip()
    return stem.title() if stem and not re.fullmatch(r"[a-f0-9]{20,}", stem, re.I) else "Untitled Recipe PDF"


def list_available_pdfs(current_user=None):
    """Combine recipe metadata, owned local files and share state once per library request."""
    from PushShoppingList.services.recipe_edit_service import list_recipe_pdf_storage_metadata
    by_file = {}
    for record in load_share_links(include_tokens=True)["links"]:
        scope = "workspace" if workspace_link(record) else "legacy"
        if scope == "workspace" and (not current_user or not share_owned_by(record, current_user)):
            continue
        by_file.setdefault((scope, Path(record["pdf_filename"])), []).append(record)

    metadata = ({r["pdf_filename"]: r for r in list_recipe_pdf_storage_metadata(include_local=True)}
                if current_user else cloudflare_pdf_metadata_by_filename())
    # Standalone callers initialize legacy storage. Workspace reports must stay read-only.
    roots = {"legacy": path_value(PDF_DIR) if current_user else pdf_storage_dir()}
    if current_user:
        roots = {"workspace": workspace_pdf_dir(current_user.get("user_id")), **roots}
    rows = []
    for storage, root in roots.items():
        if root is None:
            continue
        for path in sorted(root.glob("*.pdf"), key=lambda item: item.name.lower()):
            if not path.is_file() or path.is_symlink() or path.name.startswith("."):
                continue
            links = by_file.get((storage, Path(path.name)), [])
            if current_user and storage == "legacy" and not legacy_allowed(current_user, links):
                continue
            stat = path.stat()
            modified = datetime.utcfromtimestamp(stat.st_mtime).replace(microsecond=0)
            info = metadata.pop(path.name, {})
            row = {
                "pdf_filename": path.name, "original_filename": path.name,
                "size": stat.st_size, "size_label": format_file_size(stat.st_size),
                "modified_at": iso_from_datetime(modified), "modified_label": modified.strftime("%Y-%m-%d %H:%M UTC"),
                "active_share": active_share_for_pdf(path.name, {"links": links}),
                "local_available": True, "recipe_url": info.get("source_url", ""),
                "r2_object_key": info.get("object_key", ""), "r2_public_url": info.get("public_url", ""),
                "r2_uploaded_at": info.get("uploaded_at", ""),
            }
            if current_user:
                created = getattr(stat, "st_birthtime", stat.st_ctime if os.name == "nt" else None)
                row["created_at"] = iso_from_datetime(datetime.utcfromtimestamp(created)) if created else None
                row.update(storage=storage, title=pdf_title(path.name, info), info=info,
                           mtime=stat.st_mtime_ns, last_link=links[-1] if links else None,
                           expired=bool(links and not links[-1]["revoked"] and is_share_expired(links[-1])))
            rows.append(row)

    if current_user:
        # A disappeared local file can still have a public app link to revoke.
        for (scope, path), links in by_file.items():
            if scope == "legacy" and not legacy_allowed(current_user, links):
                continue
            if roots[scope] and not (roots[scope] / path).exists() and is_share_active(links[-1]):
                if not any(r["storage"] == scope and Path(r["pdf_filename"]) == path for r in rows):
                    metadata.setdefault(path.name, {}).setdefault("missing_scope", scope)
    for filename, info in metadata.items():
        scope = info.get("missing_scope", "workspace")
        links = by_file.get((scope, Path(filename)), [])
        cloud = info.get("public_url", "")
        expected = bool(info.get("missing_scope") or info.get("local_expected") or
                        (info.get("local_path") and not cloud and info.get("local_expected") is not False))
        if not cloud and not (current_user and (expected or info.get("object_key"))):
            continue
        uploaded_at = str(info.get("uploaded_at") or "").strip()
        size = info.get("size_bytes") or 0
        row = {
            "pdf_filename": filename, "original_filename": filename, "size": size,
            "size_label": format_file_size(size) if size else "Cloudflare R2",
            "modified_at": uploaded_at, "modified_label": uploaded_at or "Uploaded to Cloudflare R2",
            "active_share": None, "local_available": False, "recipe_url": info.get("source_url", ""),
            "r2_object_key": info.get("object_key", ""), "r2_public_url": cloud,
            "r2_uploaded_at": uploaded_at,
        }
        if current_user:
            row.update(storage="cloud" if cloud else scope, title=pdf_title(filename, info), info=info,
                       active_share=active_share_for_pdf(filename, {"links": links}),
                       last_link=links[-1] if links else None, local_expected=expected, scope=scope,
                       expired=bool(links and not links[-1]["revoked"] and is_share_expired(links[-1])))
        rows.append(row)
    return rows


def generate_share_token(payload=None):
    payload = payload if payload is not None else load_share_links(include_tokens=True)
    existing_tokens = {
        str(record.get("token") or "")
        for record in payload.get("links", [])
    }

    for _ in range(10):
        token = secrets.token_urlsafe(32)
        if token not in existing_tokens:
            return token

    raise RuntimeError("Unable to create a unique PDF share token.")


def create_pdf_share_link(pdf_filename, current_user=None, expires_days=DEFAULT_SHARE_DAYS,
                          allow_download=True, *, storage=None):
    payload = load_share_links(include_tokens=True)
    pdf_path = (managed_pdf_path(pdf_filename, current_user, storage, payload)
                if storage is not None else safe_resolve_pdf_path(pdf_filename))

    if not pdf_path or not pdf_path.is_file():
        return {
            "ok": False,
            "error": "PDF file was not found.",
        }

    links = [r for r in payload["links"] if workspace_link(r) == (storage == "workspace")
             and (storage != "workspace" or share_owned_by(r, current_user))]
    existing = active_share_for_pdf(pdf_path.name, {"links": links})

    if existing:
        return {
            "ok": True,
            "record": existing,
            "created": False,
        }

    created_at = utc_now()
    expires_at = created_at + timedelta(days=int(expires_days or DEFAULT_SHARE_DAYS))
    current_user = current_user if isinstance(current_user, dict) else {}
    record = {
        "token": generate_share_token(payload),
        "pdf_filename": pdf_path.name,
        "pdf_path": WORKSPACE_PREFIX + pdf_path.name if storage == "workspace" else pdf_path_for_metadata(pdf_path),
        "original_filename": pdf_path.name,
        "created_at": iso_from_datetime(created_at),
        "expires_at": iso_from_datetime(expires_at),
        "created_by_user_id": str(current_user.get("user_id") or ""),
        "created_by_email": str(current_user.get("email") or ""),
        "allow_download": bool(allow_download),
        "revoked": False,
        "access_count": 0,
        "last_accessed_at": None,
    }
    mode = pdf_share_backend_mode()
    if _database_is_authoritative(mode):
        try:
            from PushShoppingList.services.pdf_share_migration_service import database_upsert_share_record

            record = database_upsert_share_record(
                record,
                pdf_share_db_path(),
                pdf_share_encryptor(),
                register_artifact=True,
                artifact_path=pdf_path,
                require_authoritative=True,
            )
        except Exception as exc:
            raise PdfShareStorageError("PDF-share database create failed.") from exc
    else:
        payload["links"].append(record)
        save_share_links(payload)

    return {
        "ok": True,
        "record": record,
        "created": True,
    }


def find_share_record(token, payload=None):
    token = str(token or "").strip()

    if not token:
        return None

    if payload is None:
        mode = pdf_share_backend_mode()
        if _database_is_authoritative(mode):
            try:
                from PushShoppingList.services.pdf_share_migration_service import database_find_share_record

                return database_find_share_record(
                    token,
                    pdf_share_db_path(),
                    require_authoritative=True,
                )
            except Exception as exc:
                raise PdfShareStorageError("PDF-share database lookup failed.") from exc
        payload = _load_json_share_links()

    for record in payload.get("links", []):
        if record.get("token") == token:
            return record

    return None


def is_share_expired(record):
    expires_at = parse_iso_datetime(record.get("expires_at"))
    return True if not expires_at else expires_at <= utc_now()


def is_share_active(record):
    return bool(record and not record.get("revoked") and not is_share_expired(record))


def resolve_share_token(token):
    record = find_share_record(token)

    if not record:
        return {
            "ok": False,
            "status": 404,
            "error": "PDF share link was not found.",
        }

    if record.get("revoked"):
        return {
            "ok": False,
            "status": 410,
            "error": "PDF share link has been revoked.",
        }

    if is_share_expired(record):
        return {
            "ok": False,
            "status": 410,
            "error": "PDF share link has expired.",
        }

    owner = (record.get("created_by_user_id") or "") if workspace_link(record) else None
    pdf_path = safe_resolve_pdf_path(record.get("pdf_filename"), workspace_user_id=owner)

    if not pdf_path or not pdf_path.is_file():
        return {
            "ok": False,
            "status": 404,
            "error": "The shared PDF file is no longer available.",
        }

    return {
        "ok": True,
        "record": record,
        "pdf_path": pdf_path,
    }


def revoke_share_token(token):
    token = str(token or "").strip()
    mode = pdf_share_backend_mode()
    if _database_is_authoritative(mode):
        try:
            from PushShoppingList.services.pdf_share_migration_service import database_revoke_share_token

            record = database_revoke_share_token(
                token,
                pdf_share_db_path(),
                updated_at=now_iso(),
                require_authoritative=True,
            )
        except Exception as exc:
            raise PdfShareStorageError("PDF-share database revoke failed.") from exc
        if not record:
            return {
                "ok": False,
                "error": "PDF share link was not found.",
            }
        return {"ok": True, "record": record}

    payload = _load_json_share_links()
    record = find_share_record(token, payload)

    if not record:
        return {
            "ok": False,
            "error": "PDF share link was not found.",
        }

    record["revoked"] = True
    save_share_links(payload)

    return {
        "ok": True,
        "record": record,
    }


def record_share_access(token):
    token = str(token or "").strip()
    mode = pdf_share_backend_mode()
    if _database_is_authoritative(mode):
        try:
            from PushShoppingList.services.pdf_share_migration_service import database_record_share_access

            return database_record_share_access(
                token,
                pdf_share_db_path(),
                accessed_at=now_iso(),
                require_authoritative=True,
            )
        except Exception as exc:
            raise PdfShareStorageError("PDF-share database access update failed.") from exc

    payload = _load_json_share_links()
    record = find_share_record(token, payload)

    if not record:
        return None

    record["access_count"] = int(record.get("access_count") or 0) + 1
    record["last_accessed_at"] = now_iso()
    save_share_links(payload)
    return record
