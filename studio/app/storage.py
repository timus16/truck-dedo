"""Storage backends: local disk and R2/S3-compatible object storage."""

import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import UploadFile


class StorageClient:
    def upload(self, data: bytes, key: str, content_type: str) -> str:
        raise NotImplementedError

    def get_bytes(self, key: str) -> bytes:
        raise NotImplementedError

    async def upload_file(self, upload_file: UploadFile) -> tuple[str, str]:
        content_type = upload_file.content_type or "application/octet-stream"
        filename = upload_file.filename or "upload"
        data = await upload_file.read()
        key = f"uploads/{uuid.uuid4().hex}/{filename}"
        url = self.upload(data, key, content_type)
        return key, url


class LocalStorage(StorageClient):
    def __init__(self, upload_dir: str | Path = "/app/data/uploads") -> None:
        self.upload_dir = Path(upload_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def upload(self, data: bytes, key: str, content_type: str) -> str:
        path = self.upload_dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f"/uploads/{key}"

    def get_bytes(self, key: str) -> bytes:
        path = self.upload_dir / key
        if not path.exists():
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
        self._client: Any = None

    def _client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.client import Config

            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key_id,
                aws_secret_access_key=self.secret_access_key,
                config=Config(signature_version="s3v4"),
            )
        return self._client

    def upload(self, data: bytes, key: str, content_type: str) -> str:
        client = self._client()
        client.put_object(Bucket=self.bucket_name, Key=key, Body=data, ContentType=content_type)
        if self.public_base_url:
            return f"{self.public_base_url.rstrip('/')}/{key}"
        return client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket_name, "Key": key}, ExpiresIn=3600
        )

    def get_bytes(self, key: str) -> bytes:
        resp = self._client().get_object(Bucket=self.bucket_name, Key=key)
        return resp["Body"].read()


def build_storage() -> StorageClient:
    backend = os.environ.get("STORAGE_BACKEND", "local").lower()
    if backend == "r2":
        return R2Storage(
            endpoint_url=os.environ.get("R2_ENDPOINT_URL", ""),
            access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
            secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
            bucket_name=os.environ.get("R2_BUCKET_NAME", ""),
            public_base_url=os.environ.get("R2_PUBLIC_BASE_URL"),
        )
    return LocalStorage(os.environ.get("UPLOAD_DIR", "/app/data/uploads"))
