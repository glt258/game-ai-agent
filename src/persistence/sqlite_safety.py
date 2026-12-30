"""Verified SQLite online backups and external database watermarks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, RLock
from typing import Iterator, Mapping
from uuid import uuid4

from runtime_paths import RuntimePathError, fingerprint_path, physical_file_identity

WATERMARK_VERSION = 1
_WATERMARK_PURPOSES = {"ACTIVE", "ISOLATED_TEST", "RECOVERY_BASELINE"}
# Keep every backup from the last 24h, then the newest per earlier UTC day,
# plus the oldest managed backup as the baseline archive. See
# prune_immutable_online_backups for the complete contract.
BACKUP_RETENTION_WINDOW = timedelta(hours=24)
_MANAGED_BACKUP_PATTERN = re.compile(r"^studio-(\d{8}T\d{6}Z)-[0-9a-f]{32}\.sqlite3$")
_LOCAL_LOCKS: dict[str, RLock] = {}
_LOCAL_LOCKS_GUARD = Lock()


class SQLiteSafetyError(RuntimeError):
    """Raised when a database cannot be safely identified, copied, or recovered."""


@dataclass(frozen=True)
class SQLiteDatabaseState:
    """Logical identity and integrity evidence for one SQLite snapshot."""

    database_path: str
    path_fingerprint: str
    physical_file_identity: str
    schema_version: int | None
    logical_sha256: str
    integrity_check: str
    foreign_key_violations: int
    table_row_counts: dict[str, int]
    revision_watermarks: dict[str, int]


@dataclass(frozen=True)
class OnlineBackupResult:
    """Evidence for a newly created SQLite backup file."""

    database_path: Path
    file_sha256: str
    state: SQLiteDatabaseState


@dataclass(frozen=True)
class BackupRetentionResult:
    """Files kept, deleted, and failed while pruning one backup directory."""

    kept: tuple[str, ...]
    deleted: tuple[str, ...]
    errors: tuple[str, ...]


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _encode_cell(value: object) -> list[object]:
    if value is None:
        return ["null"]
    if isinstance(value, bytes):
        return ["blob", hashlib.sha256(value).hexdigest(), len(value)]
    if isinstance(value, bool):
        return ["integer", int(value)]
    if isinstance(value, int):
        return ["integer", value]
    if isinstance(value, float):
        return ["real", value.hex()]
    if isinstance(value, str):
        return ["text", value]
    raise SQLiteSafetyError(f"Unsupported SQLite value type: {type(value).__name__}")


def _schema_version(connection: sqlite3.Connection) -> int | None:
    try:
        row = connection.execute(
            "SELECT value FROM persistence_meta WHERE key = ?", ("schema_version",)
        ).fetchone()
        return int(row[0]) if row is not None else None
    except (sqlite3.Error, TypeError, ValueError):
        return None


def inspect_database_connection(connection: sqlite3.Connection) -> SQLiteDatabaseState:
    """Check integrity and hash schema plus every table row through this connection."""

    main_database = next(
        (entry for entry in connection.execute("PRAGMA database_list") if entry[1] == "main"),
        None,
    )
    if main_database is None or not main_database[2]:
        raise SQLiteSafetyError("SQLite main database does not resolve to a physical file.")
    database_path = Path(main_database[2]).resolve(strict=True)
    try:
        identity = physical_file_identity(database_path)
    except (OSError, RuntimePathError) as error:
        raise SQLiteSafetyError("SQLite main database has no stable physical identity.") from error

    integrity_row = connection.execute("PRAGMA integrity_check").fetchone()
    integrity_check = str(integrity_row[0]) if integrity_row else "missing result"
    if integrity_check.lower() != "ok":
        raise SQLiteSafetyError(f"SQLite integrity_check failed: {integrity_check}")
    foreign_key_violations = sum(1 for _ in connection.execute("PRAGMA foreign_key_check"))
    if foreign_key_violations:
        raise SQLiteSafetyError(
            f"SQLite foreign_key_check found {foreign_key_violations} violation(s)."
        )

    schema_rows = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name, tbl_name"
    ).fetchall()
    logical_hash = hashlib.sha256()
    table_row_counts: dict[str, int] = {}
    revision_watermarks: dict[str, int] = {}
    tables = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
    ).fetchone():
        tables.append("sqlite_sequence")
    schema_payload = json.dumps(
        [[_encode_cell(value) for value in row] for row in schema_rows],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    logical_hash.update(len(schema_payload).to_bytes(8, "big"))
    logical_hash.update(schema_payload)

    for table in tables:
        quoted_table = _quote_identifier(table)
        columns = [
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({quoted_table})")
        ]
        if not columns:
            raise SQLiteSafetyError(f"SQLite table has no readable columns: {table}")
        quoted_columns = ", ".join(_quote_identifier(column) for column in columns)
        order_by = ", ".join(_quote_identifier(column) for column in columns)
        rows = connection.execute(
            f"SELECT {quoted_columns} FROM {quoted_table} ORDER BY {order_by}"
        )
        row_count = 0
        for row in rows:
            encoded = json.dumps(
                [_encode_cell(value) for value in row],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            logical_hash.update(len(encoded).to_bytes(8, "big"))
            logical_hash.update(encoded)
            row_count += 1
        table_row_counts[table] = row_count

        for column in columns:
            if column not in {"revision", "revision_sequence"}:
                continue
            maximum = connection.execute(
                f"SELECT MAX({_quote_identifier(column)}) FROM {quoted_table}"
            ).fetchone()[0]
            if maximum is not None:
                try:
                    revision_watermarks[f"{table}.{column}"] = int(maximum)
                except (TypeError, ValueError):
                    raise SQLiteSafetyError(
                        f"Revision watermark is not an integer: {table}.{column}"
                    )

    return SQLiteDatabaseState(
        database_path=str(database_path),
        path_fingerprint=fingerprint_path(database_path),
        physical_file_identity=identity,
        schema_version=_schema_version(connection),
        logical_sha256=logical_hash.hexdigest(),
        integrity_check=integrity_check,
        foreign_key_violations=foreign_key_violations,
        table_row_counts=table_row_counts,
        revision_watermarks=revision_watermarks,
    )


def _open_read_only(database_path: str | Path) -> sqlite3.Connection:
    path = Path(database_path)
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_file():
            raise SQLiteSafetyError("Configured SQLite path is not a regular file.")
        return sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True, timeout=5.0)
    except SQLiteSafetyError:
        raise
    except (OSError, sqlite3.Error) as error:
        raise SQLiteSafetyError("SQLite file could not be opened read-only.") from error


def inspect_database(database_path: str | Path) -> SQLiteDatabaseState:
    """Inspect an existing database without allowing SQLite to create it."""

    connection = _open_read_only(database_path)
    try:
        return inspect_database_connection(connection)
    except sqlite3.Error as error:
        raise SQLiteSafetyError("SQLite integrity or content inspection failed.") from error
    finally:
        connection.close()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _publish_new_file(staged_path: Path, target_path: Path) -> None:
    """Publish atomically without replacing any existing target."""

    if target_path.exists():
        raise FileExistsError(target_path)
    if os.name == "nt":
        # Windows rename refuses an existing destination and is atomic within a volume.
        os.rename(staged_path, target_path)
        return
    os.link(staged_path, target_path)
    staged_path.unlink()


def create_online_backup(
    source_database_path: str | Path,
    target_database_path: str | Path,
) -> OnlineBackupResult:
    """Create a verified, never-overwriting SQLite Online Backup API copy."""

    source_path = Path(source_database_path).resolve(strict=True)
    target_path = Path(target_database_path).absolute()
    if source_path == target_path.resolve(strict=False):
        raise SQLiteSafetyError("Online backup source and destination must be different files.")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists():
        raise FileExistsError(target_path)
    staged_path = target_path.with_name(f".{target_path.name}.staging-{uuid4().hex}")
    source = _open_read_only(source_path)
    destination: sqlite3.Connection | None = None
    try:
        source.execute("BEGIN")
        source_state = inspect_database_connection(source)
        destination = sqlite3.connect(str(staged_path), timeout=5.0)
        source.backup(destination, pages=128, sleep=0.05)
        destination.commit()
        destination_state = inspect_database_connection(destination)
        if destination_state.logical_sha256 != source_state.logical_sha256:
            raise SQLiteSafetyError("Online backup logical content differs from its source snapshot.")
        destination.close()
        destination = None
        source.close()
        source = None  # type: ignore[assignment]
        with staged_path.open("r+b") as stream:
            os.fsync(stream.fileno())
        _publish_new_file(staged_path, target_path)
        final_state = inspect_database(target_path)
        if final_state.logical_sha256 != source_state.logical_sha256:
            raise SQLiteSafetyError("Published backup changed after its integrity check.")
        return OnlineBackupResult(
            database_path=target_path,
            file_sha256=_sha256_file(target_path),
            state=final_state,
        )
    except (OSError, sqlite3.Error) as error:
        raise SQLiteSafetyError("SQLite Online Backup API operation failed.") from error
    finally:
        if destination is not None:
            destination.close()
        if source is not None:
            source.close()
        if staged_path.exists():
            staged_path.unlink()


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_immutable_online_backup(
    source_database_path: str | Path,
    backup_directory: str | Path,
) -> tuple[OnlineBackupResult, Path]:
    """Create a timestamped immutable backup, manifest, and prune older managed backups."""

    directory = Path(backup_directory)
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = directory / f"studio-{timestamp}-{uuid4().hex}.sqlite3"
    manifest_path = Path(str(backup_path) + ".manifest.json")
    result = create_online_backup(source_database_path, backup_path)
    manifest = {
        "manifest_version": 1,
        "created_at_utc": _now_utc(),
        "backup_file": backup_path.name,
        "backup_file_sha256": result.file_sha256,
        "source_path_fingerprint": fingerprint_path(source_database_path),
        "logical_sha256": result.state.logical_sha256,
        "schema_version": result.state.schema_version,
        "table_row_counts": result.state.table_row_counts,
        "revision_watermarks": result.state.revision_watermarks,
        "integrity_check": result.state.integrity_check,
        "foreign_key_violations": result.state.foreign_key_violations,
    }
    _write_json(manifest_path, manifest, exclusive=True)
    retention = prune_immutable_online_backups(directory)
    if retention.errors:
        # WHY: retention is maintenance, not part of the fresh backup's
        # integrity. A locked old file must not fail or stop the required
        # backup that Studio depends on, but it must never fail silently.
        print(
            "Warning: Studio backup retention could not remove every old backup: "
            + "; ".join(retention.errors),
            file=sys.stderr,
        )
    return result, manifest_path


def _parse_managed_backup_timestamp(name: str) -> datetime | None:
    match = _MANAGED_BACKUP_PATTERN.match(name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None


def prune_immutable_online_backups(
    backup_directory: str | Path,
    *,
    now: datetime | None = None,
) -> BackupRetentionResult:
    """Delete managed Studio backups beyond the retention policy.

    Managed backups are exactly the files named by
    ``create_immutable_online_backup``: ``studio-<UTC timestamp>-<32 hex>.sqlite3``.
    Any other file, directory or symlink in ``backup_directory`` is ignored.

    Retention keeps every managed backup created within the last 24 hours, the
    newest managed backup for each earlier UTC calendar day, and the oldest
    managed backup as the baseline archive. A deleted backup takes its sidecar
    ``.manifest.json`` with it. Per-file deletion failures are returned in
    ``errors`` instead of raising, so a prune problem cannot break the fresh
    backup that triggered it.
    """

    directory = Path(backup_directory)
    current = datetime.now(timezone.utc) if now is None else now
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)

    managed: list[tuple[datetime, Path]] = []
    for entry in directory.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        timestamp = _parse_managed_backup_timestamp(entry.name)
        if timestamp is not None:
            managed.append((timestamp, entry))
    managed.sort(key=lambda item: (item[0], item[1].name))

    cutoff = current - BACKUP_RETENTION_WINDOW
    kept: set[str] = set()
    older: list[tuple[datetime, Path]] = []
    for timestamp, entry in managed:
        if timestamp >= cutoff:
            kept.add(entry.name)
        else:
            older.append((timestamp, entry))
    newest_per_day: dict[date, str] = {}
    for timestamp, entry in older:
        # ``older`` is chronological, so the last assignment per UTC day wins.
        newest_per_day[timestamp.date()] = entry.name
    kept.update(newest_per_day.values())
    if managed:
        kept.add(managed[0][1].name)

    deleted: list[str] = []
    errors: list[str] = []
    for _, entry in managed:
        if entry.name in kept:
            continue
        try:
            entry.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{entry.name}: {error}")
            continue
        manifest_path = entry.with_name(entry.name + ".manifest.json")
        try:
            manifest_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{manifest_path.name}: {error}")
        deleted.append(entry.name)
    return BackupRetentionResult(
        kept=tuple(sorted(kept)),
        deleted=tuple(sorted(deleted)),
        errors=tuple(errors),
    )


def create_watermarked_online_backup(
    source_database_path: str | Path,
    watermark_path: str | Path,
    backup_directory: str | Path,
    *,
    require_production_eligible: bool = True,
) -> tuple[OnlineBackupResult, Path]:
    """Verify an approved watermark and snapshot under its commit lock.

    The default permits production backups only. Isolated durability tests may
    pass ``require_production_eligible=False`` for an ``ISOLATED_TEST`` watermark.
    """

    with database_watermark_lock(watermark_path):
        verify_database_watermark(
            source_database_path,
            watermark_path,
            require_production_eligible=require_production_eligible,
            lock_held=True,
        )
        return create_immutable_online_backup(source_database_path, backup_directory)


def verify_backup_manifest(
    backup_database_path: str | Path,
    manifest_path: str | Path | None = None,
) -> tuple[SQLiteDatabaseState, dict[str, object]]:
    """Verify backup file bytes, logical content, schema and revision vector."""

    backup_path = Path(backup_database_path)
    metadata_path = Path(manifest_path) if manifest_path else Path(str(backup_path) + ".manifest.json")
    try:
        manifest = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SQLiteSafetyError("Backup manifest is unavailable or invalid.") from error
    if not isinstance(manifest, dict) or manifest.get("manifest_version") != 1:
        raise SQLiteSafetyError("Backup manifest version is unsupported.")
    if manifest.get("backup_file") != backup_path.name:
        raise SQLiteSafetyError("Backup manifest names a different SQLite file.")
    state = inspect_database(backup_path)
    if _sha256_file(backup_path) != manifest.get("backup_file_sha256"):
        raise SQLiteSafetyError("Backup file SHA-256 does not match its manifest.")
    if state.logical_sha256 != manifest.get("logical_sha256"):
        raise SQLiteSafetyError("Backup logical content does not match its manifest.")
    if state.schema_version != manifest.get("schema_version"):
        raise SQLiteSafetyError("Backup schema version does not match its manifest.")
    if state.revision_watermarks != manifest.get("revision_watermarks"):
        raise SQLiteSafetyError("Backup revision watermarks do not match its manifest.")
    if state.integrity_check != "ok" or state.foreign_key_violations:
        raise SQLiteSafetyError("Backup database integrity checks failed.")
    return state, manifest


def restore_verified_backup(
    backup_database_path: str | Path,
    target_database_path: str | Path,
    *,
    trusted_watermark_path: str | Path,
) -> OnlineBackupResult:
    """Restore only the exact checkpoint named by an independent watermark."""

    backup_state, manifest = verify_backup_manifest(backup_database_path)
    with database_watermark_lock(trusted_watermark_path):
        trusted = _read_watermark(trusted_watermark_path)
        if trusted.get("purpose") not in _WATERMARK_PURPOSES:
            raise SQLiteSafetyError("Trusted restore watermark purpose is unsupported.")
        if manifest.get("source_path_fingerprint") != trusted.get("path_fingerprint"):
            raise SQLiteSafetyError("Backup source path differs from the trusted restore watermark.")
        if backup_state.logical_sha256 != trusted.get("logical_sha256"):
            raise SQLiteSafetyError("Backup content is older or different from the trusted checkpoint.")
        if backup_state.schema_version != trusted.get("schema_version"):
            raise SQLiteSafetyError("Backup schema version differs from the trusted checkpoint.")
        if backup_state.revision_watermarks != trusted.get("revision_watermarks"):
            raise SQLiteSafetyError("Backup revision watermarks differ from the trusted checkpoint.")
        if backup_state.table_row_counts != trusted.get("table_row_counts"):
            raise SQLiteSafetyError("Backup table counts differ from the trusted checkpoint.")
    restored = create_online_backup(backup_database_path, target_database_path)
    if restored.state.logical_sha256 != backup_state.logical_sha256:
        raise SQLiteSafetyError("Restored database content differs from the verified backup.")
    return restored


def create_recovery_only_marker(
    database_path: str | Path,
    marker_path: str | Path | None = None,
) -> Path:
    """Mark a verified fallback copy so the Studio launcher cannot select it."""

    state = inspect_database(database_path)
    target = (
        Path(marker_path)
        if marker_path is not None
        else Path(str(Path(database_path).absolute()) + ".recovery-only.json")
    )
    _write_json(
        target,
        {
            "marker_version": 1,
            "purpose": "RECOVERY_BASELINE",
            "production_eligible": False,
            "database_path_fingerprint": state.path_fingerprint,
            "physical_file_identity": state.physical_file_identity,
            "logical_sha256": state.logical_sha256,
            "revision_watermarks": state.revision_watermarks,
            "created_at_utc": _now_utc(),
        },
        exclusive=True,
    )
    return target


def reject_recovery_only_database(database_path: str | Path) -> None:
    """Block service startup whenever the selected database carries a recovery marker."""

    marker_path = Path(str(Path(database_path).absolute()) + ".recovery-only.json")
    if marker_path.exists():
        raise SQLiteSafetyError(
            "Selected database is marked RECOVERY_BASELINE and cannot be used for Studio startup."
        )


@contextmanager
def database_watermark_lock(watermark_path: str | Path) -> Iterator[None]:
    """Serialize managed database commits and watermark updates across processes."""

    key = os.path.normcase(str(Path(watermark_path).resolve(strict=False)))
    with _LOCAL_LOCKS_GUARD:
        local_lock = _LOCAL_LOCKS.setdefault(key, RLock())
    lock_path = Path(str(watermark_path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with local_lock:
        with lock_path.open("a+b") as handle:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _write_json(path: Path, payload: Mapping[str, object], *, exclusive: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged_path = path.with_name(f".{path.name}.staging-{uuid4().hex}")
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    try:
        with staged_path.open("xb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            _publish_new_file(staged_path, path)
        else:
            os.replace(staged_path, path)
    finally:
        if staged_path.exists():
            staged_path.unlink()


def _read_watermark(watermark_path: str | Path) -> dict[str, object]:
    try:
        value = json.loads(Path(watermark_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SQLiteSafetyError("Database recovery watermark is unavailable or invalid.") from error
    if not isinstance(value, dict) or value.get("watermark_version") != WATERMARK_VERSION:
        raise SQLiteSafetyError("Database recovery watermark version is unsupported.")
    return value


def create_database_watermark(
    database_path: str | Path,
    watermark_path: str | Path,
    *,
    purpose: str,
    production_eligible: bool = False,
) -> dict[str, object]:
    """Create a no-overwrite watermark for an existing database file."""

    if purpose not in _WATERMARK_PURPOSES:
        raise ValueError(f"Unsupported watermark purpose: {purpose}")
    if production_eligible and purpose != "ACTIVE":
        raise ValueError("Only an ACTIVE database watermark can be production eligible.")
    with database_watermark_lock(watermark_path):
        state = inspect_database(database_path)
        payload: dict[str, object] = {
            "watermark_version": WATERMARK_VERSION,
            "purpose": purpose,
            "production_eligible": production_eligible,
            "generation": 0,
            "created_at_utc": _now_utc(),
            "updated_at_utc": _now_utc(),
            **asdict(state),
        }
        _write_json(Path(watermark_path), payload, exclusive=True)
        return payload


def verify_database_watermark(
    database_path: str | Path,
    watermark_path: str | Path,
    *,
    require_production_eligible: bool = False,
    verify_content: bool = True,
    lock_held: bool = False,
) -> dict[str, object]:
    """Fail closed on a changed path, file identity, schema, content, or revision floor."""

    lock = nullcontext() if lock_held else database_watermark_lock(watermark_path)
    with lock:
        watermark = _read_watermark(watermark_path)
        purpose = watermark.get("purpose")
        if purpose not in {"ACTIVE", "ISOLATED_TEST"}:
            raise SQLiteSafetyError("This recovery-only database is not writable or production eligible.")
        if require_production_eligible and (
            purpose != "ACTIVE" or watermark.get("production_eligible") is not True
        ):
            raise SQLiteSafetyError("Database watermark is not approved for production startup.")
        state = inspect_database(database_path) if verify_content else None
        try:
            resolved_path = Path(database_path).resolve(strict=True)
        except OSError as error:
            raise SQLiteSafetyError("Configured database path is missing or unavailable.") from error
        try:
            current_identity = physical_file_identity(resolved_path)
        except (OSError, RuntimePathError) as error:
            raise SQLiteSafetyError("Configured database no longer has a physical file identity.") from error
        if watermark.get("path_fingerprint") != fingerprint_path(resolved_path):
            raise SQLiteSafetyError("Configured database path differs from its recovery watermark.")
        if watermark.get("physical_file_identity") != current_identity:
            raise SQLiteSafetyError("Configured database physical file differs from its recovery watermark.")
        if watermark.get("schema_version") != _schema_version_at_path(resolved_path):
            raise SQLiteSafetyError("Configured database schema version differs from its recovery watermark.")
        if state is not None:
            if state.logical_sha256 != watermark.get("logical_sha256"):
                raise SQLiteSafetyError("Database content differs from its last verified recovery watermark.")
            if state.revision_watermarks != watermark.get("revision_watermarks"):
                raise SQLiteSafetyError("Database revision watermarks differ from their verified high-water marks.")
        return watermark


def _schema_version_at_path(database_path: Path) -> int | None:
    connection = _open_read_only(database_path)
    try:
        return _schema_version(connection)
    finally:
        connection.close()


def write_database_watermark_after_commit(
    watermark_path: str | Path,
    state: SQLiteDatabaseState,
    *,
    expected_generation: int,
    lock_held: bool = False,
) -> dict[str, object]:
    """Advance the external watermark after a successful SQLite commit."""

    lock = nullcontext() if lock_held else database_watermark_lock(watermark_path)
    with lock:
        watermark = _read_watermark(watermark_path)
        if watermark.get("generation") != expected_generation:
            raise SQLiteSafetyError("Database watermark generation changed during a commit.")
        if watermark.get("purpose") not in {"ACTIVE", "ISOLATED_TEST"}:
            raise SQLiteSafetyError("Recovery-only database watermark cannot advance.")
        if state.path_fingerprint != watermark.get("path_fingerprint"):
            raise SQLiteSafetyError("Committed database path differs from its recovery watermark.")
        if state.physical_file_identity != watermark.get("physical_file_identity"):
            raise SQLiteSafetyError("Committed database file differs from its recovery watermark.")
        if state.schema_version != watermark.get("schema_version"):
            raise SQLiteSafetyError("Committed database schema differs from its recovery watermark.")
        old_revisions = watermark.get("revision_watermarks")
        if not isinstance(old_revisions, dict):
            raise SQLiteSafetyError("Database recovery watermark has no revision vector.")
        for key, old_value in old_revisions.items():
            if state.revision_watermarks.get(str(key), 0) < int(old_value):
                raise SQLiteSafetyError(f"Committed database regressed revision watermark {key}.")
        updated = dict(watermark)
        updated.update(asdict(state))
        updated["generation"] = expected_generation + 1
        updated["updated_at_utc"] = _now_utc()
        _write_json(Path(watermark_path), updated, exclusive=False)
        return updated


__all__ = [
    "BACKUP_RETENTION_WINDOW",
    "BackupRetentionResult",
    "OnlineBackupResult",
    "SQLiteDatabaseState",
    "SQLiteSafetyError",
    "create_database_watermark",
    "create_immutable_online_backup",
    "create_online_backup",
    "create_recovery_only_marker",
    "create_watermarked_online_backup",
    "database_watermark_lock",
    "inspect_database",
    "inspect_database_connection",
    "prune_immutable_online_backups",
    "restore_verified_backup",
    "reject_recovery_only_database",
    "verify_backup_manifest",
    "verify_database_watermark",
    "write_database_watermark_after_commit",
]
