"""Storage backends: hardened local disk and R2/S3-compatible object storage."""

import os
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile

ALLOWED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".mp4",
    ".mov",
    ".webm",
    ".pdf",
}
ALLOWED_MIME_PREFIXES = ("image/", "video/", "application/pdf")
MAX_UPLOAD_BYTES_DEFAULT = 25 * 1024 * 1024  # 25 MB
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def sanitize_filename(filename: str | None) -> str:
    """Strip directory traversal components and unsafe characters."""
    base = os.path.basename((filename or "upload").replace("\\", "/")).strip()
    if not base or base in (".", ".."):
        base = "upload"
    cleaned = _SAFE_NAME_RE.sub("_", base).lstrip(".")
    return cleaned[:120] or "upload"


def validate_upload(
    filename: str, content_type: str, size_bytes: int, max_bytes: int = MAX_UPLOAD_BYTES_DEFAULT
) -> None:
    """Validate upload size, file extension, and MIME type."""
    if size_bytes > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large (max {max_bytes // (1024 * 1024)} MB)",
        )
    ext = Path(filename).suffix.lower()
    if ext and ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file extension: {ext}")
    if (
        content_type
        and not any(content_type.startswith(p) for p in ALLOWED_MIME_PREFIXES)
        and content_type != "application/octet-stream"
    ):
        raise HTTPException(status_code=400, detail=f"Unsupported content type: {content_type}")


class StorageClient:
    def upload(self, data: bytes, key: str, content_type: str) -> str:
        raise NotImplementedError

    def get_bytes(self, key: str) -> bytes:
        raise NotImplementedError

    async def upload_file(self, upload_file: UploadFile) -> tuple[str, str]:
        content_type = (upload_file.content_type or "application/octet-stream").lower()
        safe_name = sanitize_filename(upload_file.filename)
        max_mb = int(os.environ.get("MAX_UPLOAD_MB", "25"))
        max_bytes = max(1, max_mb) * 1024 * 1024
        data = await upload_file.read(max_bytes + 1)
        validate_upload(safe_name, content_type, len(data), max_bytes=max_bytes)
        key = f"{uuid.uuid4().hex}/{safe_name}"
        url = self.upload(data, key, content_type)
        return key, url


class LocalStorage(StorageClient):
    def __init__(self, upload_dir: str | Path = "/app/data/uploads") -> None:
        self.upload_dir = Path(upload_dir).resolve()
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        if not key or "\x00" in key:
            raise ValueError("Invalid storage key")
        cleaned = key.lstrip("/").replace("\\", "/")
        candidate = (self.upload_dir / cleaned).resolve()
        if not candidate.is_relative_to(self.upload_dir):
            raise ValueError("Path traversal detected")
        return candidate

    def upload(self, data: bytes, key: str, content_type: str) -> str:
        path = self._safe_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        normalized = key.lstrip("/").replace("\\", "/")
        if normalized.startswith("uploads/"):
            return f"/{normalized}"
        return f"/uploads/{normalized}"

    def get_bytes(self, key: str) -> bytes:
        path = self._safe_path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        return path.read_bytes()


class R2Storage(StorageClient):
    def __init__(
        self,
        endpoint_url: str,
        access_key_id: str,
        secret_access_key: str,
        bucket_name: str,
        public_base_url: str | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key
        self.bucket_name = bucket_name
        self.public_base_url = public_base_url
        self._s3_client: Any = None

    def _get_client(self) -> Any:
        if self._s3_client is None:
            import boto3
            from botocore.client import Config

            self._s3_client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key_id,
                aws_secret_access_key=self.secret_access_key,
                config=Config(signature_version="s3v4"),
            )
        return self._s3_client

    def upload(self, data: bytes, key: str, content_type: str) -> str:
        client = self._get_client()
        normalized = key.lstrip("/")
        client.put_object(
            Bucket=self.bucket_name, Key=normalized, Body=data, ContentType=content_type
        )
        if self.public_base_url:
            return f"{self.public_base_url.rstrip('/')}/{normalized}"
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket_name, "Key": normalized},
            ExpiresIn=3600,
        )

    def get_bytes(self, key: str) -> bytes:
        resp = self._get_client().get_object(Bucket=self.bucket_name, Key=key.lstrip("/"))
        return resp["Body"].read()


def build_storage() -> StorageClient:
    backend = os.environ.get("STORAGE_BACKEND", "local").lower()
    if backend == "r2":
        return R2Storage(
            endpoint_url=os.environ.get("R2_ENDPOINT_URL", ""),
            access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
            secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
            bucket_name=os.environ.get("R2_BUCKET_NAME", ""),
            public_base_url=os.environ.get("R2_PUBLIC_BASE_URL") or None,
        )
    return LocalStorage(os.environ.get("UPLOAD_DIR", "/app/data/uploads"))
