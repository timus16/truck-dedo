"""Tests for WhatsAppClient."""

import httpx
import pytest
from truckde_shared.whatsapp import WhatsAppClient, WhatsAppError


def test_dry_run_without_token():
    client = WhatsAppClient(token="", phone_number_id="123")
    assert client.dry_run is True
    result = client.send_text("+15550000001", "hello")
    assert result == {"dry_run": True, "to": "+15550000001"}
    result2 = client.send_image("+15550000001", "https://example.com/img.jpg", caption="hi")
    assert result2 == {"dry_run": True, "to": "+15550000001"}


def test_send_text_connect_error(monkeypatch):
    client = WhatsAppClient(token="tok", phone_number_id="123")

    def fake_post(*args, **kwargs):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    with pytest.raises(WhatsAppError):
        client.send_text("+15550000001", "hello")


def test_send_text_success(monkeypatch):
    client = WhatsAppClient(token="tok", phone_number_id="123")

    class FakeResponse:
        status_code = 200
        text = '{"messages": [{"id": "wamid.xxx"}]}'

        def json(self):
            return {"messages": [{"id": "wamid.xxx"}]}

    def fake_post(*args, **kwargs):
        return FakeResponse()

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    result = client.send_text("+15550000001", "hello")
    assert result["messages"][0]["id"] == "wamid.xxx"


def test_send_text_non_2xx(monkeypatch):
    client = WhatsAppClient(token="tok", phone_number_id="123")

    class FakeResponse:
        status_code = 400
        text = '{"error": {"message": "invalid token"}}'

    def fake_post(*args, **kwargs):
        return FakeResponse()

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    with pytest.raises(WhatsAppError, match="400"):
        client.send_text("+15550000001", "hello")
