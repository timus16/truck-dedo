"""Template dictionary tests: completeness, non-emptiness, fallback behavior."""

from datetime import datetime, timedelta, timezone

from truckde_shared.db import make_engine, session_scope
from truckde_shared.models import FollowUp, create_all

import scheduler.tasks as tasks_mod

EXPECTED_TEMPLATES = {
    "photo_request_24h",
    "seller_followup_48h",
    "user_request_followup",
    "general_72h",
}


def test_all_templates_present_and_non_empty():
    assert EXPECTED_TEMPLATES.issubset(set(tasks_mod.TEMPLATES))
    for name, text in tasks_mod.TEMPLATES.items():
        assert isinstance(text, str), f"{name} is not a string"
        assert text.strip(), f"{name} is empty"


def test_resolve_template_unknown_falls_back():
    assert tasks_mod.resolve_template("mystery_template") == tasks_mod.TEMPLATES["general_72h"]
    assert tasks_mod.resolve_template(None) == tasks_mod.TEMPLATES["general_72h"]
    assert tasks_mod.resolve_template("photo_request_24h") == tasks_mod.TEMPLATES["photo_request_24h"]


def test_scan_uses_fallback_for_unknown_template(tmp_path, monkeypatch):
    db_path = tmp_path / "fallback.db"
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    create_all(engine)
    monkeypatch.setattr(tasks_mod, "get_engine", lambda: engine)
    sent = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def send_text(self, to, body):
            sent.append((to, body))

    monkeypatch.setattr(tasks_mod, "WhatsAppClient", Client)
    now = datetime.now(timezone.utc)
    with session_scope(engine) as s:
        s.add(
            FollowUp(
                phone_whatsapp="+15550005555",
                template="legacy_template",
                scheduled_at=now - timedelta(hours=2),
                status="pending",
                attempts=0,
            )
        )

    result = tasks_mod.scan_follow_ups()

    assert result == {"scanned": 1, "sent": 1, "failed": 0}
    assert sent == [("+15550005555", tasks_mod.TEMPLATES["general_72h"])]
    engine.dispose()