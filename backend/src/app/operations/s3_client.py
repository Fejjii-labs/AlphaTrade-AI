"""Minimal S3-compatible client (PUT, GET, LIST, DELETE) for database backups.

AWS Signature Version 4 over httpx, path-style URLs, so it works with Cloudflare
R2 (region ``auto``), AWS S3 and MinIO without adding boto3 to the image.
Credentials come from the environment and are never logged or put in errors.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_ENV = {
    "endpoint": "BACKUP_S3_ENDPOINT",
    "bucket": "BACKUP_S3_BUCKET",
    "access_key_id": "BACKUP_S3_ACCESS_KEY_ID",
    "secret_access_key": "BACKUP_S3_SECRET_ACCESS_KEY",
}
_CHUNK = 1024 * 1024


class S3Error(RuntimeError):
    """An S3 call failed. Carries the operation, HTTP status and S3 error code only."""


def endpoint_allowed(endpoint: str) -> bool:
    """https with a host and no credentials, path, query or fragment; plain http only
    for a local test server (exact host 127.0.0.1 or localhost)."""
    try:
        parts = urlsplit(endpoint)
        port = parts.port  # raises on a malformed port
    except ValueError:
        return False
    del port
    if not parts.hostname or parts.username or parts.password:
        return False
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost"}


@dataclass(frozen=True, slots=True)
class S3Config:
    endpoint: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    region: str = "auto"
    prefix: str = "alphatrade-db/"

    def __repr__(self) -> str:  # never show credentials
        return f"S3Config(bucket={self.bucket!r}, region={self.region!r}, prefix={self.prefix!r})"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> S3Config:
        source = os.environ if env is None else env
        values = {field: source.get(name, "").strip() for field, name in _ENV.items()}
        missing = [_ENV[field] for field, value in values.items() if not value]
        if missing:
            raise S3Error(f"missing settings: {', '.join(missing)}")
        endpoint = values["endpoint"].rstrip("/")
        if not endpoint_allowed(endpoint):
            raise S3Error("BACKUP_S3_ENDPOINT must be an https:// URL")
        return cls(
            endpoint=endpoint,
            bucket=values["bucket"],
            access_key_id=values["access_key_id"],
            secret_access_key=values["secret_access_key"],
            region=source.get("BACKUP_S3_REGION", "").strip() or "auto",
            prefix=source.get("BACKUP_S3_PREFIX", "").strip() or "alphatrade-db/",
        )


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    key: str
    size: int


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def _encode(value: str, *, safe: str = "-_.~") -> str:
    return quote(value, safe=safe)


def sign_v4(
    method: str,
    url: str,
    headers: Mapping[str, str],
    *,
    payload_hash: str,
    access_key_id: str,
    secret_access_key: str,
    region: str,
    now: datetime,
    service: str = "s3",
) -> dict[str, str]:
    """Return ``headers`` plus ``x-amz-date``, ``x-amz-content-sha256`` and
    ``Authorization`` for one request (AWS Signature Version 4)."""
    parts = urlsplit(url)
    amz_date = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    signed = {key.lower(): str(value).strip() for key, value in headers.items()}
    signed["host"] = parts.netloc
    signed["x-amz-date"] = amz_date
    signed["x-amz-content-sha256"] = payload_hash
    names = sorted(signed)
    query_pairs = []
    for item in filter(None, parts.query.split("&")):
        name, _, value = item.partition("=")
        query_pairs.append((_encode(unquote(name)), _encode(unquote(value))))
    canonical = "\n".join(
        [
            method.upper(),
            _encode(unquote(parts.path or "/"), safe="-_.~/"),
            "&".join(f"{name}={value}" for name, value in sorted(query_pairs)),
            "".join(f"{name}:{signed[name]}\n" for name in names),
            ";".join(names),
            payload_hash,
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()]
    )
    key = _hmac(f"AWS4{secret_access_key}".encode(), day)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    result = dict(headers)
    result["x-amz-date"] = amz_date
    result["x-amz-content-sha256"] = payload_hash
    result["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
        f"SignedHeaders={';'.join(names)}, Signature={signature}"
    )
    return result


def _file_chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            yield chunk


class S3Client:
    def __init__(self, config: S3Config, client: httpx.Client | None = None) -> None:
        self.config = config
        self._client = client or httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0))

    def _url(self, key: str = "", query: str = "") -> str:
        path = f"/{_encode(self.config.bucket)}"
        if key:
            path += "/" + _encode(key, safe="-_.~/")
        return f"{self.config.endpoint}{path}" + (f"?{query}" if query else "")

    def _headers(
        self, method: str, url: str, payload_hash: str, extra: Mapping[str, str] | None = None
    ) -> dict[str, str]:
        return sign_v4(
            method,
            url,
            dict(extra or {}),
            payload_hash=payload_hash,
            access_key_id=self.config.access_key_id,
            secret_access_key=self.config.secret_access_key,
            region=self.config.region,
            now=datetime.now(UTC),
        )

    @staticmethod
    def _check(response: httpx.Response, operation: str) -> None:
        if response.status_code < 300:
            return
        code = ""
        try:
            from defusedxml import ElementTree

            root = ElementTree.fromstring(response.read())
            code = next((el.text or "" for el in root.iter() if el.tag.endswith("Code")), "")
        except Exception:
            code = ""
        raise S3Error(f"{operation} failed: HTTP {response.status_code} {code}".strip())

    def put_file(self, key: str, path: Path, sha256_hex: str) -> None:
        url = self._url(key)
        size = path.stat().st_size
        extra = {"content-length": str(size), "content-type": "application/x-tar"}
        headers = self._headers("PUT", url, sha256_hex, extra)
        response = self._client.put(url, headers=headers, content=_file_chunks(path))
        self._check(response, "upload")

    def get_file(self, key: str, destination: Path) -> None:
        url = self._url(key)
        headers = self._headers("GET", url, EMPTY_SHA256)
        with self._client.stream("GET", url, headers=headers) as response:
            self._check(response, "download")
            with destination.open("wb") as handle:
                for chunk in response.iter_bytes(_CHUNK):
                    handle.write(chunk)

    def delete(self, key: str) -> None:
        url = self._url(key)
        response = self._client.delete(url, headers=self._headers("DELETE", url, EMPTY_SHA256))
        self._check(response, "delete")

    def list_objects(self, prefix: str) -> list[ObjectInfo]:
        from defusedxml import ElementTree

        objects: list[ObjectInfo] = []
        token = ""
        while True:
            query = f"list-type=2&prefix={_encode(prefix)}"
            if token:
                query += f"&continuation-token={_encode(token)}"
            url = self._url(query=query)
            response = self._client.get(url, headers=self._headers("GET", url, EMPTY_SHA256))
            self._check(response, "list")
            root = ElementTree.fromstring(response.content)
            token = ""
            for element in root:
                tag = element.tag.rsplit("}", 1)[-1]
                if tag == "Contents":
                    fields = {child.tag.rsplit("}", 1)[-1]: child.text or "" for child in element}
                    objects.append(ObjectInfo(fields.get("Key", ""), int(fields.get("Size") or 0)))
                elif tag == "NextContinuationToken":
                    token = element.text or ""
            if not token:
                return sorted(objects, key=lambda item: item.key)
