import os

import pytest
from app.storage import LocalStorage, build_storage


def test_local_storage_upload_get_bytes(tmp_path):
    storage = LocalStorage(str(tmp_path / "uploads"))
    url = storage.upload(b"hello world", "uploads/abc/x.png", "image/png")
    assert url == "/uploads/uploads/abc/x.png"
    assert storage.get_bytes("uploads/abc/x.png") == b"hello world"
    with pytest.raises(FileNotFoundError):
        storage.get_bytes("uploads/missing/y.png")


def test_build_storage_local(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    s = build_storage()
    assert isinstance(s, LocalStorage)
