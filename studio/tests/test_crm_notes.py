"""CRM note endpoint tests."""

from datetime import UTC, datetime, timedelta

from truckde_shared.models import Contact, Note


def _seed_contact(session, phone, name):
    contact = Contact(
        phone_whatsapp=phone, name=name, owner_id="sales", lead_status="lead"
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return contact


def test_create_note(client, session_factory):
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100801", "Amina")
    resp = client.post(
        f"/crm/notes/{contact.id}",
        json={"body": "Met at expo", "author": "sales"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["body"] == "Met at expo"
    assert body["contact_id"] == str(contact.id)


def test_list_notes(client, session_factory):
    base = datetime(2027, 2, 1, 10, 0, 0, tzinfo=UTC)
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100802", "Amina")
        s.add(Note(contact_id=contact.id, body="First note", author="sales", created_at=base))
        s.add(Note(contact_id=contact.id, body="Second note", author="sales", created_at=base + timedelta(minutes=1)))
        s.commit()
    resp = client.get(f"/crm/notes/{contact.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 2
    assert body[0]["body"] == "Second note"
    assert body[1]["body"] == "First note"
