"""Locust load script for the live Truck Dede stack.

Base URL comes from --host (locust convention). User classes map onto the
expected production traffic mix and the capacity model in load/README.md:

  WhatsappReplyUser (weight 40)  POST /webhooks/whatsapp  - inbound Meta
      webhook -> gateway -> Rasa. 10,000 replies/month is ~0.0038 rps average
      (~120/day in active hours); weights are sized for the 10 rps burst
      design headroom, not the average rate.
  PhotoRequestUser  (weight 30)  POST /select_image       - image-service,
      called by rasa's action_vehicle_search on every buy/photo turn.
  RagAskUser        (weight 20)  POST /ask                - rag-service,
      called by rasa's action_answer_question.
  LlmGenerateUser   (weight 10)  POST /generate           - llm-service,
      the rag pipeline's answering backend plus direct callers.

Every class waits 100-1000 ms between tasks (wait_time between(0.1, 1.0)),
so ~10 users generate roughly 10-100 rps combined; scale -u to probe the
burst headroom. See load/README.md for per-service runs and interpretation.
"""

import logging
import random

from locust import HttpUser, between, task

logger = logging.getLogger(__name__)

# Traffic weights follow the marketplace mix: replies dominate, photo
# requests are the next hottest path, RAG answers and raw LLM calls trail.
WEIGHT_REPLY = 40
WEIGHT_PHOTO = 30
WEIGHT_RAG = 20
WEIGHT_LLM = 10


def _meta_payload(phone: str) -> dict:
    """Synthetic Meta Cloud API webhook payload for one inbound text message.

    Mirrors the structure the gateway's _extract_messages() walks:
    entry[].changes[].value.messages[].{from,text.body,type}.
    """
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "LOAD_TEST_PHONE_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "phone_number_id": "LOAD_TEST_PHONE_ID",
                                "display_phone_number": "15550000000",
                            },
                            "contacts": [
                                {"profile": {"name": "Load User"}, "wa_id": phone}
                            ],
                            "messages": [
                                {
                                    "from": phone,
                                    "id": f"wamid.LOAD{random.randint(1, 10**9)}",
                                    "timestamp": "1700000000",
                                    "text": {"body": "I want to buy a truck"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }


class _BaseUser(HttpUser):
    """Common wait time (100-1000 ms) and stop logging for all user classes."""

    wait_time = between(0.1, 1.0)

    def on_stop(self):
        logger.info("%s stopped", self.__class__.__name__)


class WhatsappReplyUser(_BaseUser):
    """Inbound WhatsApp webhook traffic - the highest-volume endpoint."""

    weight = WEIGHT_REPLY

    @task
    def reply_webhook(self):
        phone = f"1555{random.randint(10000000, 99999999)}"
        self.client.post("/webhooks/whatsapp", json=_meta_payload(phone))


class PhotoRequestUser(_BaseUser):
    """image-service /select_image traffic from rasa vehicle-search actions."""

    weight = WEIGHT_PHOTO

    @task
    def select_image(self):
        self.client.post("/select_image", json={"query": "truck", "count": 3})


class RagAskUser(_BaseUser):
    """rag-service /ask traffic from rasa question-answering actions."""

    weight = WEIGHT_RAG

    @task
    def ask(self):
        self.client.post(
            "/ask", json={"question": "how much is a Volvo FH16", "top_k": 4}
        )


class LlmGenerateUser(_BaseUser):
    """llm-service /generate traffic (rag pipeline backend + direct calls)."""

    weight = WEIGHT_LLM

    @task
    def generate(self):
        self.client.post(
            "/generate",
            json={
                "prompt": "tell me about trucks",
                "max_tokens": 128,
                "temperature": 0.2,
            },
        )
