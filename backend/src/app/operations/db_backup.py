"""Logical database backup to S3-compatible storage, and restore (operator tool).

Backup: one consistent snapshot (REPEATABLE READ, read-only) of every table in
``public`` as gzip'd COPY text in primary-key order, plus ``manifest.json``
(Alembic revision, columns and types, row counts, the SHA-256 of each table's
full COPY stream, sequence values and a SHA-256 for each archive member), in one
``.tar``. It is uploaded to ``BACKUP_S3_BUCKET`` as
``<prefix>alphatrade-<environment>-<UTC time>.tar``; only the newest ``--keep``
archives of the same environment are kept, never the one just uploaded.

Restore (``--restore latest`` or a key): into an EMPTY database, or ``--resume`` a
restore this tool left in progress. It uses the move tool's loader
(``app.operations.db_move.load``), so ordering, cyclic foreign keys, triggers,
sequences, Data API privileges and full-hash verification work as for a move.

The archive holds every row, including user emails and password hashes: keep the
bucket private and the keys only in the Render dashboard.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.operations import db_move
from app.operations.s3_client import S3Client, S3Config, S3Error

FORMAT = "alphatrade-db-backup/2"
MANIFEST = "manifest.json"
_KEY = re.compile(r"^alphatrade-(?P<env>[a-z]+)-(?P<stamp>\d{8}T\d{6}Z)\.tar$")
_STAMP = "%Y%m%dT%H%M%SZ"
_CHUNK = 1024 * 1024


class BackupError(RuntimeError):
    """Backup or restore refused or failed. Never carries a URL or secret."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def create_archive(
    source_url: str, destination: Path, *, log: db_move.Log = print
) -> dict[str, Any]:
    """Write the archive to ``destination``; return its manifest."""
    with db_move.connect(source_url, autocommit=False) as source:
        data = db_move.connection_source(source)
        if not data.revision:
            raise BackupError("source has no alembic_version; refusing")
        manifest: dict[str, Any] = {
            "format": FORMAT,
            "created_at": datetime.now(UTC).isoformat(),
            "revision": list(data.revision),
            "server_version": str((source.execute("SHOW server_version").fetchone() or ["?"])[0]),
            "sequences": dict(data.sequences),
            "tables": {},
        }
        with tarfile.open(destination, "w") as archive, tempfile.TemporaryDirectory() as tmp:
            for group in data.catalog.groups():
                for table in group:
                    member = Path(tmp) / f"{table}.copy.gz"
                    with gzip.open(member, "wb", compresslevel=6) as handle:
                        for chunk in data.stream(table):
                            handle.write(chunk)
                    manifest["tables"][table] = {
                        "columns": list(data.catalog.columns[table]),
                        "types": dict(data.catalog.types[table]),
                        "primary_key": list(data.catalog.primary_keys.get(table, ())),
                        "rows": data.counts[table],
                        "hash": data.hashes[table],
                        "member": f"data/{table}.copy.gz",
                        "sha256": _sha256(member),
                    }
                    archive.add(member, arcname=f"data/{table}.copy.gz")
                    member.unlink()
                    log(f"backup table={table} rows={data.counts[table]}")
            body = json.dumps(manifest, indent=1, sort_keys=True).encode()
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
        source.rollback()
    return manifest


def read_manifest(archive: tarfile.TarFile) -> dict[str, Any]:
    handle = archive.extractfile(MANIFEST)
    if handle is None:
        raise BackupError("archive has no manifest")
    manifest: dict[str, Any] = json.loads(handle.read())
    if manifest.get("format") != FORMAT:
        raise BackupError(f"unknown archive format {manifest.get('format')!r}")
    return manifest


def check_members(archive: tarfile.TarFile, manifest: dict[str, Any]) -> None:
    for table, entry in manifest["tables"].items():
        handle = archive.extractfile(entry["member"])
        if handle is None:
            raise BackupError(f"archive is missing {table}")
        digest = hashlib.sha256()
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
        if digest.hexdigest() != entry["sha256"]:
            raise BackupError(f"archive member for {table} is corrupt")


def archive_source(archive: tarfile.TarFile, manifest: dict[str, Any]) -> db_move.DataSource:
    """The archive as a loader data source (hashes come from the manifest)."""
    tables: dict[str, Any] = manifest["tables"]

    def stream(table: str) -> Iterator[bytes]:
        member = archive.extractfile(tables[table]["member"])
        if member is None:
            raise BackupError(f"archive is missing {table}")
        with gzip.open(member, "rb") as handle:
            while chunk := handle.read(_CHUNK):
                yield chunk

    catalog = db_move.Catalog(
        tables=tuple(sorted(tables)),
        columns={table: tuple(entry["columns"]) for table, entry in tables.items()},
        types={table: dict(entry["types"]) for table, entry in tables.items()},
        primary_keys={table: tuple(entry["primary_key"]) for table, entry in tables.items()},
    )
    return db_move.DataSource(
        revision=tuple(manifest["revision"]),
        catalog=catalog,
        counts={table: int(entry["rows"]) for table, entry in tables.items()},
        sequences={name: int(value) for name, value in manifest.get("sequences", {}).items()},
        stream=stream,
        hashes={table: str(entry["hash"]) for table, entry in tables.items()},
    )


def restore_archive(
    path: Path,
    target_url: str,
    settings: Settings,
    *,
    resume: bool = False,
    log: db_move.Log = print,
    roles: Sequence[str] = db_move.PUBLIC_API_ROLES,
) -> db_move.MoveReport:
    """Load an archive into an empty database (or resume an interrupted restore)."""
    refusals = db_move.settings_refusals(settings)
    if refusals:
        raise BackupError("; ".join(refusals))
    log(f"target_host={db_move.host_label(target_url)}")
    with tarfile.open(path, "r") as archive:
        manifest = read_manifest(archive)
        check_members(archive, manifest)
        data = archive_source(archive, manifest)
        with db_move.connect(target_url) as target, db_move.target_lock(target):
            return db_move.load(
                target, target_url, data, kind="restore", resume=resume, log=log, roles=roles
            )


def archive_key(config: S3Config, environment: str, now: datetime) -> str:
    return f"{config.prefix}alphatrade-{environment}-{now.strftime(_STAMP)}.tar"


def backup_keys(client: S3Client, environment: str) -> list[str]:
    """This environment's archive keys under the prefix, oldest first by their time."""
    prefix = client.config.prefix
    found: list[tuple[datetime, str]] = []
    for item in client.list_objects(prefix):
        match = _KEY.fullmatch(item.key[len(prefix) :])
        if match and match["env"] == environment:
            stamp = datetime.strptime(match["stamp"], _STAMP).replace(tzinfo=UTC)
            found.append((stamp, item.key))
    return [key for _, key in sorted(found)]


def prune(
    client: S3Client,
    keep: int,
    environment: str,
    *,
    protect: str = "",
    log: db_move.Log = print,
) -> list[str]:
    """Delete all but the newest ``keep`` archives of ``environment``. Never deletes
    ``protect`` (the archive this run uploaded) or any other object."""
    if keep < 1:
        raise BackupError("--keep must be at least 1")
    keys = backup_keys(client, environment)
    doomed = [key for key in keys[: max(len(keys) - keep, 0)] if key != protect]
    for key in doomed:
        client.delete(key)
        log(f"deleted old archive {key}")
    return doomed


def run_backup(
    source_url: str,
    client: S3Client,
    settings: Settings,
    *,
    keep: int,
    workdir: Path,
    log: db_move.Log = print,
) -> str:
    log(f"source_host={db_move.host_label(source_url)} bucket_prefix={client.config.prefix}")
    environment = str(settings.environment)
    key = archive_key(client.config, environment, datetime.now(UTC))
    path = workdir / Path(key).name
    manifest = create_archive(source_url, path, log=log)
    client.put_file(key, path, _sha256(path))
    log(
        f"uploaded {key} bytes={path.stat().st_size} tables={len(manifest['tables'])} "
        f"revision={','.join(manifest['revision'])}"
    )
    path.unlink()
    prune(client, keep, environment, protect=key, log=log)
    return key


def run_restore(
    key: str,
    target_url: str,
    client: S3Client,
    settings: Settings,
    *,
    resume: bool,
    workdir: Path,
    environment: str | None = None,
    log: db_move.Log = print,
    roles: Sequence[str] = db_move.PUBLIC_API_ROLES,
) -> db_move.MoveReport:
    if key == "latest":
        keys = backup_keys(client, environment or str(settings.environment))
        if not keys:
            raise BackupError("no archives for that environment under the prefix")
        key = keys[-1]
    log(f"restoring {key}")
    path = workdir / "restore.tar"
    client.get_file(key, path)
    try:
        return restore_archive(path, target_url, settings, resume=resume, log=log, roles=roles)
    finally:
        path.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--keep", type=int, default=7, help="archives to keep (default 7)")
    parser.add_argument("--list", action="store_true", help="list archives and exit")
    parser.add_argument("--restore", metavar="KEY", help="restore KEY (or 'latest')")
    parser.add_argument("--resume", action="store_true", help="continue an interrupted restore")
    parser.add_argument("--environment", help="archives of this environment (default: ENVIRONMENT)")
    parser.add_argument("--source-env", default="DATABASE_URL")
    parser.add_argument("--target-env", default=db_move.TARGET_ENV)
    args = parser.parse_args(argv)

    from app.core.config import get_settings

    settings = get_settings()
    environment = args.environment or str(settings.environment)
    try:
        client = S3Client(S3Config.from_env())
        with tempfile.TemporaryDirectory() as tmp:
            if args.list:
                for key in backup_keys(client, environment):
                    print(key)
                return 0
            if args.restore:
                report = run_restore(
                    args.restore,
                    db_move.read_url(args.target_env),
                    client,
                    settings,
                    resume=args.resume,
                    workdir=Path(tmp),
                    environment=environment,
                )
                for problem in report.problems:
                    print(f"problem: {problem}")
                return 0 if report.ok else 1
            run_backup(
                db_move.read_url(args.source_env),
                client,
                settings,
                keep=args.keep,
                workdir=Path(os.environ.get("BACKUP_WORKDIR", tmp)),
            )
            return 0
    except (BackupError, S3Error, db_move.MoveRefusedError) as exc:
        print(f"refused: {exc}")
        return 2
    except Exception as exc:
        # psycopg, SQLAlchemy (Alembic) and httpx errors can carry hosts, project
        # refs, endpoints or bucket names: class and SQLSTATE only.
        print(f"failed: {db_move.describe_error(exc)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
