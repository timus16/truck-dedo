"""CRM contact endpoint tests.

Conftest pattern: in-memory SQLite (StaticPool) + create_all, TestClient with
overridden get_session, and a shared session_factory so test-seeded rows are
visible to the app and vice versa.
"""

import uuid
from datetime import UTC, datetime, timedelta

from truckde_shared.models import (
    Contact,
    Conversation,
    MessageEvent,
    Note,
    Task,
)


def _seed_contact(session, phone="+15550100501", name="Amina Diallo", tags=None):
    contact = Contact(
        phone_whatsapp=phone,
        name=name,
        email="amina@example.com",
        company="Dakar Logistics",
        tags=list(tags or []),
        owner_id="sales",
        lead_status="prospect",
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return contact.id


def test_create_contact(client, session_factory):
    resp = client.post(
        "/crm/contacts",
        json={
            "phone_whatsapp": "+15550100502",
            "name": "Carlos Mendez",
            "email": "carlos@example.com",
            "company": "Andes Hauling",
            "tags": ["lead"],
            "owner_id": "sales",
            "lead_status": "lead",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["phone_whatsapp"] == "+15550100502"
    assert body["name"] == "Carlos Mendez"
    assert body["tags"] == ["lead"]
    cid = uuid.UUID(body["id"])
    with session_factory() as s:
        assert s.get(Contact, cid) is not None


def test_list_contacts(client, session_factory):
    with session_factory() as s:
        _seed_contact(s, "+15550100501", "Amina Diallo", ["prospect", "fleet"])
        _seed_contact(s, "+15550100503", "Carlos Mendez", ["lead"])
    resp = client.get("/crm/contacts")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 2
    assert {c["name"] for c in body} == {"Amina Diallo", "Carlos Mendez"}


def test_get_contact_not_found(client):
    resp = client.get(f"/crm/contacts/{uuid.uuid4()}")
    assert resp.status_code == 404


def test_update_contact(client, session_factory):
    cid = _seed_contact(session_factory(), "+15550100504", "Old Name")
    resp = client.put(
        f"/crm/contacts/{cid}",
        json={"phone_whatsapp": "+15550100504", "name": "New Name", "company": "New Co"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "New Name"
    assert resp.json()["company"] == "New Co"
    with session_factory() as s:
        assert s.get(Contact, cid).name == "New Name"


def test_delete_contact(client, session_factory):
    cid = _seed_contact(session_factory(), "+15550100505", "To Delete")
    resp = client.delete(f"/crm/contacts/{cid}")
    assert resp.status_code == 204
    resp = client.get(f"/crm/contacts/{cid}")
    assert resp.status_code == 404
    with session_factory() as s:
        assert s.get(Contact, cid) is None


def test_search_contacts(client, session_factory):
    with session_factory() as s:
        _seed_contact(s, "+15550100506", "Amina Diallo")
        _seed_contact(s, "+15550100507", "Carlos Mendez")
    resp = client.get("/crm/contacts", params={"q": "Amina"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["name"] == "Amina Diallo"


def test_filter_contacts_by_tag(client, session_factory):
    with session_factory() as s:
        _seed_contact(s, "+15550100508", "Amina Diallo", ["fleet"])
        _seed_contact(s, "+15550100509", "Carlos Mendez", ["lead"])
    resp = client.get("/crm/contacts", params={"tag": "fleet"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["name"] == "Amina Diallo"


def test_contact_activity(client, session_factory):
    base = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
    with session_factory() as s:
        contact = Contact(
            phone_whatsapp="+15550100510",
            name="Amina Diallo",
            owner_id="sales",
            lead_status="prospect",
        )
        s.add(contact)
        s.flush()
        cid = contact.id
        conv = Conversation(phone_whatsapp="+15550100510", state={})
        s.add(conv)
        s.flush()
        s.add(
            MessageEvent(
                conversation_id=conv.id, direction="in", text="Hi", created_at=base
            )
        )
        s.add(
            MessageEvent(
                conversation_id=conv.id,
                direction="out",
                text="Hello",
                created_at=base + timedelta(minutes=1),
            )
        )
        s.add(
            Task(
                contact_id=cid,
                title="Follow up",
                created_at=base + timedelta(minutes=2),
            )
        )
        s.add(
            Note(
                contact_id=cid,
                body="Met at expo",
                created_at=base + timedelta(minutes=3),
            )
        )
        s.commit()
    resp = client.get(f"/crm/contacts/{cid}/activity")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 4
    types = [it["type"] for it in body]
    assert set(types) == {"message", "task", "note"}
    # newest first
    assert body[0]["type"] == "note"
    assert body[1]["type"] == "task"
    assert body[2]["type"] == "message"
    assert body[3]["type"] == "message"
