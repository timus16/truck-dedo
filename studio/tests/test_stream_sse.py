import threading
import time
import uuid

import pytest

from app.repo import create_pitch

VEHICLE_ID = uuid.UUID("c1000000-0000-4000-8000-000000000001")


def test_stream_sse_receives_publish_event(client, session_factory):
    with session_factory() as s:
        pitch = create_pitch(s, VEHICLE_ID, "whatsapp", "T", "Body")
        pitch_id = str(pitch.id)

    received = []

    def read_sse():
        with client.stream("GET", "/stream") as resp:
            for line in resp.iter_lines():
                if line and line.strip():
                    received.append(line)
                    if "publish" in received[-1]:
                        break

    t = threading.Thread(target=read_sse, daemon=True)
    t.start()
    time.sleep(0.8)

    # Trigger publish through the HTTP route so bus.publish runs inside the event loop.
    client.post(f"/publish/{pitch_id}", json={})

    t.join(timeout=8)
    assert any("publish" in line for line in received), received
