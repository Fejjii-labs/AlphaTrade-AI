"""Logical database backup to S3-compatible storage, and restore (operator tool).

Backup: one consistent snapshot (REPEATABLE READ, read-only) of every table in
``public`` as gzip'd COPY text, plus ``manifest.json`` (Alembic revision, column
lists, row counts, checksum samples, sequence values and a SHA-256 for each
member), in one ``.tar``. It is uploaded to ``BACKUP_S3_BUCKET`` and only the
newest ``--keep`` archives under ``BACKUP_S3_PREFIX`` are kept. No pg_dump needed.

Restore (``--restore latest`` or a key): into an EMPTY database only. The schema is
created by Alembic at the archive's revision, then rows are loaded with the move
tool's loader (``app.operations.db_move``), so ordering, cyclic foreign keys,
triggers, sequences and verification work exactly as for a move.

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
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from app.core.config import Settings
from app.operations import db_move
from app.operations.s3_client import S3Client, S3Config, S3Error

FORMAT = "alphatrade-db-backup/1"
MANIFEST = "manifest.json"
_KEY = re.compile(r"^alphatrade-[a-z]+-\d{8}T\d{6}Z\.tar$")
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
    source_url: str,
    destination: Path,
    *,
    checksum_sample: int = 500,
    log: db_move.Log = print,
) -> dict[str, Any]:
    """Write the archive to ``destination``; return its manifest."""
    with db_move.connect(source_url, autocommit=False) as source:
        catalog = db_move.read_catalog(source)
        manifest: dict[str, Any] = {
            "format": FORMAT,
            "created_at": datetime.now(UTC).isoformat(),
            "revision": list(db_move.read_revisions(source)),
            "server_version": str((source.execute("SHOW server_version").fetchone() or ["?"])[0]),
            "sequences": db_move.sequence_values(source),
            "tables": {},
        }
        if not manifest["revision"]:
            raise BackupError("source has no alembic_version; refusing")
        with tarfile.open(destination, "w") as archive, tempfile.TemporaryDirectory() as tmp:
            for group in catalog.groups():
                for table in group:
                    columns = catalog.columns[table]
                    member = Path(tmp) / f"{table}.copy.gz"
                    with gzip.open(member, "wb", compresslevel=6) as handle:
                        for chunk in db_move.copy_out(source, table, columns):
                            handle.write(chunk)
                    rows = db_move.count_rows(source, table)
                    key = catalog.primary_keys.get(table, ())
                    manifest["tables"][table] = {
                        "columns": list(columns),
                        "rows": rows,
                        "checksum": db_move.sample_checksum(
                            source, table, columns, key, checksum_sample
                        ),
                        "member": f"data/{table}.copy.gz",
                        "sha256": _sha256(member),
                    }
                    archive.add(member, arcname=f"data/{table}.copy.gz")
                    member.unlink()
                    log(f"backup table={table} rows={rows}")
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


def restore_archive(
    path: Path,
    target_url: str,
    settings: Settings,
    *,
    resume: bool = False,
    checksum_sample: int = 500,
    log: db_move.Log = print,
) -> db_move.MoveReport:
    """Load an archive into an empty database (or resume an interrupted restore)."""
    refusals = db_move.settings_refusals(settings)
    if refusals:
        raise BackupError("; ".join(refusals))
    log(f"target_host={db_move.host_label(target_url)}")
    report = db_move.MoveReport()
    with tarfile.open(path, "r") as archive:
        manifest = read_manifest(archive)
        check_members(archive, manifest)
        report.revision = tuple(manifest["revision"])
        tables: dict[str, Any] = manifest["tables"]
        expected = {table: int(entry["rows"]) for table, entry in tables.items()}

        def feed(table: str, columns: Sequence[str]) -> Iterator[bytes]:
            del columns  # the archive's column order is the catalog's below
            member = archive.extractfile(tables[table]["member"])
            if member is None:
                raise BackupError(f"archive is missing {table}")
            with gzip.open(member, "rb") as handle:
                while chunk := handle.read(_CHUNK):
                    yield chunk

        with db_move.connect(target_url) as target, db_move.target_lock(target):
            db_move.prepare_target(target, target_url, report.revision, resume=resume)
            live = db_move.read_catalog(target)
            source_view = replace(
                live,
                tables=tuple(sorted(tables)),
                columns={table: tuple(entry["columns"]) for table, entry in tables.items()},
            )
            report.problems.extend(db_move.schema_problems(source_view, live))
            if report.problems:
                return report
            catalog = replace(live, columns=source_view.columns)
            for group in catalog.groups():
                outcome = db_move.load_group(target, group, catalog, feed, expected, resume=resume)
                report.copied.update(outcome)
                for table, state in outcome.items():
                    log(f"restore table={table} state={state} rows={expected[table]}")
            report.sequences = db_move.reset_sequences(target, manifest.get("sequences", {}))
            report.checks = db_move.verify(
                None,
                target,
                catalog,
                expected,
                sample=checksum_sample,
                source_checksums={table: entry["checksum"] for table, entry in tables.items()},
            )
    for check in report.checks:
        if not check.ok:
            log(
                f"verify_failed table={check.table} expected_rows={check.source_rows} "
                f"target_rows={check.target_rows} checksum_match={check.checksum_match}"
            )
    log(f"verified_tables={len(report.checks)} ok={report.ok}")
    return report


def archive_key(config: S3Config, environment: str, now: datetime) -> str:
    return f"{config.prefix}alphatrade-{environment}-{now.strftime('%Y%m%dT%H%M%SZ')}.tar"


def backup_keys(client: S3Client) -> list[str]:
    """Archive keys under the prefix, oldest first (names sort by time)."""
    prefix = client.config.prefix
    return [
        item.key for item in client.list_objects(prefix) if _KEY.fullmatch(item.key[len(prefix) :])
    ]


def prune(client: S3Client, keep: int, log: db_move.Log = print) -> list[str]:
    """Delete all but the newest ``keep`` archives. Other objects are never touched."""
    if keep < 1:
        raise BackupError("--keep must be at least 1")
    keys = backup_keys(client)
    doomed = keys[:-keep] if len(keys) > keep else []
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
    now = datetime.now(UTC)
    key = archive_key(client.config, settings.environment.value, now)
    path = workdir / Path(key).name
    manifest = create_archive(source_url, path, log=log)
    client.put_file(key, path, _sha256(path))
    log(
        f"uploaded {key} bytes={path.stat().st_size} tables={len(manifest['tables'])} "
        f"revision={','.join(manifest['revision'])}"
    )
    path.unlink()
    prune(client, keep, log)
    return key


def run_restore(
    key: str,
    target_url: str,
    client: S3Client,
    settings: Settings,
    *,
    resume: bool,
    workdir: Path,
    log: db_move.Log = print,
) -> db_move.MoveReport:
    if key == "latest":
        keys = backup_keys(client)
        if not keys:
            raise BackupError("no archives under the prefix")
        key = keys[-1]
    log(f"restoring {key}")
    path = workdir / "restore.tar"
    client.get_file(key, path)
    try:
        return restore_archive(path, target_url, settings, resume=resume, log=log)
    finally:
        path.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--keep", type=int, default=7, help="archives to keep (default 7)")
    parser.add_argument("--list", action="store_true", help="list archives and exit")
    parser.add_argument("--restore", metavar="KEY", help="restore KEY (or 'latest')")
    parser.add_argument("--resume", action="store_true", help="continue an interrupted restore")
    parser.add_argument("--source-env", default="DATABASE_URL")
    parser.add_argument("--target-env", default=db_move.TARGET_ENV)
    args = parser.parse_args(argv)

    from app.core.config import get_settings

    settings = get_settings()
    try:
        client = S3Client(S3Config.from_env())
        with tempfile.TemporaryDirectory() as tmp:
            if args.list:
                for key in backup_keys(client):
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
    except psycopg.Error as exc:
        print(f"failed: {db_move.describe_error(exc)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
