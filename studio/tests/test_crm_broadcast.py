"""CRM broadcast endpoint tests.

WhatsAppClient runs in dry-run mode (no WHATSAPP_TOKEN), so broadcasts are
recorded without a real send.
"""

import uuid

from sqlalchemy import select
from truckde_shared.models import Broadcast, BroadcastRecipient, Contact


def _seed_contact(session, phone, name, tags=None):
    contact = Contact(
        phone_whatsapp=phone,
        name=name,
        tags=list(tags or []),
        owner_id="sales",
        lead_status="lead",
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return contact


def test_broadcast_all_contacts(client, session_factory):
    with session_factory() as s:
        _seed_contact(s, "+15550100901", "Amina")
        _seed_contact(s, "+15550100902", "Carlos")
        _seed_contact(s, "+15550100903", "Wei")
    resp = client.post("/crm/broadcast", json={"message": "Hi everyone"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert body["sent"] == 0
    assert body["failed"] == 0
    assert len(body["recipients"]) == 3
    bid = uuid.UUID(body["broadcast_id"])
    with session_factory() as s:
        broadcast = s.get(Broadcast, bid)
        assert broadcast is not None
        assert broadcast.message == "Hi everyone"
        assert broadcast.total == 3
        recipients = s.execute(
            select(BroadcastRecipient).where(BroadcastRecipient.broadcast_id == bid)
        ).scalars().all()
        assert len(recipients) == 3


def test_broadcast_by_tag(client, session_factory):
    with session_factory() as s:
        a = _seed_contact(s, "+15550100904", "Amina", ["vip"])
        _seed_contact(s, "+15550100905", "Carlos", ["lead"])
        w = _seed_contact(s, "+15550100906", "Wei", ["vip"])
        vip_ids = {str(a.id), str(w.id)}
    resp = client.post("/crm/broadcast", json={"message": "VIP offer", "tag": "vip"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert body["sent"] == 0
    assert body["failed"] == 0
    assert {r["contact_id"] for r in body["recipients"]} == vip_ids


def test_broadcast_recipients_list(client, session_factory):
    with session_factory() as s:
        _seed_contact(s, "+15550100907", "Amina")
        _seed_contact(s, "+15550100908", "Carlos")
    resp = client.post("/crm/broadcast", json={"message": "Hi"})
    assert resp.status_code == 200
    bid = resp.json()["broadcast_id"]
    resp = client.get(f"/crm/broadcast/{bid}/recipients")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 2
    assert {r["status"] for r in body} == {"pending"}
