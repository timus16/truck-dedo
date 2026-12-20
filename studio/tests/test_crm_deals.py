"""CRM deal and pipeline endpoint tests."""

import uuid

from sqlalchemy import select
from truckde_shared.models import Contact, Deal, DealStage


def _seed_stage(session, name, sort_order):
    stage = DealStage(id=uuid.uuid4(), name=name, sort_order=sort_order)
    session.add(stage)
    session.commit()
    return stage


def _seed_contact(session, phone, name):
    contact = Contact(
        phone_whatsapp=phone, name=name, owner_id="sales", lead_status="lead"
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return contact


def test_create_deal(client, session_factory):
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100601", "Amina Diallo")
    resp = client.post(
        "/crm/deals",
        json={
            "contact_id": str(contact.id),
            "title": "Fleet renewal",
            "value_usd": 420000.0,
            "stage": "Negotiation",
            "status": "open",
            "owner_id": "sales",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "Fleet renewal"
    assert body["value_usd"] == 420000.0
    assert body["stage"] == "Negotiation"
    assert body["contact_id"] == str(contact.id)
    with session_factory() as s:
        deal = s.execute(select(Deal).where(Deal.title == "Fleet renewal")).scalar_one()
        assert deal.contact_id == contact.id


def test_list_deals(client, session_factory):
    with session_factory() as s:
        _seed_stage(s, "New Lead", 1)
        _seed_stage(s, "Contacted", 2)
        c1 = _seed_contact(s, "+15550100602", "Amina")
        c2 = _seed_contact(s, "+15550100603", "Carlos")
        s.add_all(
            [
                Deal(
                    contact_id=c1.id,
                    title="Deal A",
                    value_usd=100,
                    stage="New Lead",
                    status="open",
                    owner_id="sales",
                ),
                Deal(
                    contact_id=c2.id,
                    title="Deal B",
                    value_usd=200,
                    stage="Contacted",
                    status="open",
                    owner_id="regional",
                ),
                Deal(
                    contact_id=c1.id,
                    title="Deal C",
                    value_usd=300,
                    stage="New Lead",
                    status="won",
                    owner_id="sales",
                ),
            ]
        )
        s.commit()
    resp = client.get(
        "/crm/deals",
        params={"stage": "New Lead", "status": "open", "owner": "sales"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["title"] == "Deal A"


def test_pipeline_endpoint(client, session_factory):
    with session_factory() as s:
        for name, sort_order in [
            ("New Lead", 1),
            ("Contacted", 2),
            ("Qualified", 3),
            ("Negotiation", 4),
            ("Won", 5),
            ("Lost", 6),
        ]:
            _seed_stage(s, name, sort_order)
        contact = _seed_contact(s, "+15550100604", "Amina")
        s.add(
            Deal(
                contact_id=contact.id,
                title="Negotiating",
                value_usd=100,
                stage="Negotiation",
                status="open",
                owner_id="sales",
            )
        )
        s.add(
            Deal(
                contact_id=contact.id,
                title="Closed",
                value_usd=200,
                stage="Won",
                status="won",
                owner_id="sales",
            )
        )
        s.commit()
    # pipeline route is mounted under the /crm/deals router prefix
    resp = client.get("/crm/deals/pipeline")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [e["stage"]["name"] for e in body] == [
        "New Lead",
        "Contacted",
        "Qualified",
        "Negotiation",
        "Won",
        "Lost",
    ]
    negotiation = next(e for e in body if e["stage"]["name"] == "Negotiation")
    assert len(negotiation["deals"]) == 1
    assert negotiation["deals"][0]["title"] == "Negotiating"
    won = next(e for e in body if e["stage"]["name"] == "Won")
    assert won["deals"][0]["title"] == "Closed"


def test_update_deal_stage(client, session_factory):
    with session_factory() as s:
        contact = _seed_contact(s, "+15550100605", "Amina")
        deal = Deal(
            contact_id=contact.id,
            title="Deal X",
            value_usd=100,
            stage="New Lead",
            status="open",
            owner_id="sales",
        )
        s.add(deal)
        s.commit()
        did = deal.id
        before = deal.updated_at
    resp = client.put(
        f"/crm/deals/{did}",
        json={
            "title": "Deal X",
            "value_usd": 100,
            "stage": "Contacted",
            "status": "open",
            "owner_id": "sales",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["stage"] == "Contacted"
    with session_factory() as s:
        deal = s.get(Deal, did)
        assert deal.updated_at >= before
