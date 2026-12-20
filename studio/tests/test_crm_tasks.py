"""CRM task endpoint tests."""

import uuid
from datetime import UTC, datetime, timedelta

from truckde_shared.models import Contact, Task


def _seed_contact(session, phone, name):
    contact = Contact(
        phone_whatsapp=phone, name=name, owner_id="sales", lead_status="lead"
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return contact


def test_create_task(client, session_factory):
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100701", "Amina")
    resp = client.post(
        "/crm/tasks",
        json={
            "contact_id": str(contact.id),
            "type": "call",
            "title": "Follow up",
            "description": "Send quote",
            "due_at": "2027-02-01T10:00:00+00:00",
            "status": "open",
            "owner_id": "sales",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "Follow up"
    assert body["status"] == "open"
    assert body["completed_at"] is None
    with session_factory() as s:
        task = s.get(Task, uuid.UUID(body["id"]))
        assert task is not None
        assert task.title == "Follow up"


def test_list_tasks_filters(client, session_factory):
    now = datetime.now(UTC)
    with session_factory() as s:
        c1 = _seed_contact(s, "+15550100702", "Amina")
        c2 = _seed_contact(s, "+15550100703", "Carlos")
        s.add_all(
            [
                Task(
                    contact_id=c1.id,
                    title="Open task",
                    due_at=now + timedelta(days=1),
                    status="open",
                    owner_id="sales",
                ),
                Task(
                    contact_id=c2.id,
                    title="Done task",
                    due_at=now + timedelta(days=2),
                    status="done",
                    owner_id="sales",
                ),
                Task(
                    contact_id=c1.id,
                    title="Regional task",
                    due_at=now + timedelta(days=3),
                    status="open",
                    owner_id="regional",
                ),
                Task(
                    contact_id=c1.id,
                    title="Overdue",
                    due_at=now - timedelta(days=1),
                    status="open",
                    owner_id="sales",
                ),
            ]
        )
        s.commit()
    resp = client.get("/crm/tasks", params={"status": "open", "owner": "sales"})
    assert resp.status_code == 200
    assert {t["title"] for t in resp.json()} == {"Open task", "Overdue"}
    resp = client.get("/crm/tasks", params={"status": "done"})
    assert resp.status_code == 200
    assert resp.json()[0]["title"] == "Done task"
    resp = client.get("/crm/tasks", params={"owner": "regional"})
    assert resp.status_code == 200
    assert resp.json()[0]["title"] == "Regional task"


def test_complete_task(client, session_factory):
    now = datetime.now(UTC)
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100704", "Amina")
        task = Task(
            contact_id=contact.id,
            title="To complete",
            due_at=now + timedelta(days=1),
            status="open",
            owner_id="sales",
        )
        s.add(task)
        s.commit()
        tid = task.id
    due_iso = (now + timedelta(days=1)).isoformat()
    resp = client.put(
        f"/crm/tasks/{tid}",
        json={
            "contact_id": str(contact.id),
            "type": "call",
            "title": "To complete",
            "description": None,
            "due_at": due_iso,
            "status": "done",
            "owner_id": "sales",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "done"
    assert resp.json()["completed_at"] is not None
    with session_factory() as s:
        assert s.get(Task, tid).completed_at is not None


def test_overdue_filter(client, session_factory):
    now = datetime.now(UTC)
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100705", "Amina")
        s.add_all(
            [
                Task(
                    contact_id=contact.id,
                    title="Past due",
                    due_at=now - timedelta(hours=5),
                    status="open",
                    owner_id="sales",
                ),
                Task(
                    contact_id=contact.id,
                    title="Future",
                    due_at=now + timedelta(days=1),
                    status="open",
                    owner_id="sales",
                ),
            ]
        )
        s.commit()
    resp = client.get("/crm/tasks", params={"overdue": "true"})
    assert resp.status_code == 200
    assert {t["title"] for t in resp.json()} == {"Past due"}
