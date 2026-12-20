import os

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.deps import get_settings
from app.storage import LocalStorage
from app.agents.publisher import Publisher
from truckde_shared.models import Conversation, KpiEvent, MessageEvent
from truckde_shared.whatsapp import WhatsAppClient

PHONE = "+15550000002"


class _StubResponse:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"text": "Thanks for your interest! This truck is available. Would you like more details?", "backend": "stub"}


async def _fake_post(self, url, **kwargs):
    return _StubResponse()


def test_conversation_draft_and_send(app_client, session_factory, monkeypatch):
    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    with app_client({}) as c:
        resp = c.post(f"/conversations/{PHONE}/draft", json={})
        assert resp.status_code == 200
        assert resp.json()["draft"]

        # Sanity check: the shared engine has the conversations table.
        with session_factory() as dbg:
            rows = dbg.execute(select(Conversation)).all()
            print("DEBUG engine conversation rows:", rows)

        resp = c.post(f"/conversations/{PHONE}/send", json={"text": "Hello customer"})
    assert resp.status_code == 200
    assert resp.json()["sent"] is True

    with session_factory() as s:
        outs = s.execute(
            select(MessageEvent).where(MessageEvent.direction == "out", MessageEvent.text == "Hello customer")
        ).scalars().all()
        assert len(outs) >= 1
        kpis = s.execute(select(KpiEvent).where(KpiEvent.event_type == "reply")).scalars().all()
        assert len(kpis) >= 1
