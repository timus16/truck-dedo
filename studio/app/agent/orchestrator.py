"""NVIDIA NIM multilingual tool-calling sales agent orchestrator."""

import json
import logging
from typing import Any

import httpx
from sqlalchemy.orm import Session
from truckde_shared.models import Conversation

from app.agent.language import detect_language
from app.agent.tools import TOOL_DEFINITIONS, execute_tool
from app.models import ChatPolicy
from app.policy.engine import (
    build_system_prompt,
    get_active_policy,
    get_playbook_for_language,
    is_within_working_hours,
    log_policy_audit,
    should_escalate_input,
    validate_output,
)

logger = logging.getLogger(__name__)
MAX_TOOL_ROUNDS = 3


class SalesAgentOrchestrator:
    """Runs one conversational turn through policy guardrails + NVIDIA NIM tool calling."""

    def __init__(self, settings, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = http_client

    @property
    def has_remote_llm(self) -> bool:
        return bool(self.settings.llm_api_key and self.settings.llm_backend.lower() != "stub")

    async def run_turn(
        self,
        *,
        session: Session,
        user_text: str,
        phone_whatsapp: str,
        channel: str = "whatsapp",
        history: list[dict[str, str]] | None = None,
        conversation: Conversation | None = None,
        sandbox: bool = False,
        override_policy: ChatPolicy | None = None,
    ) -> dict[str, Any]:
        language = detect_language(user_text, fallback=self.settings.default_language)
        policy = override_policy or get_active_policy(session, channel=channel, language=language)
        playbook = get_playbook_for_language(session, language)
        strategy_name = playbook.name if playbook else "default"
        currency = playbook.currency if playbook else self.settings.default_currency

        if conversation is not None and not sandbox:
            conversation.detected_language = language
            conversation.active_strategy = strategy_name

        # 1. Working hours gate
        in_hours, after_hours_msg = is_within_working_hours(policy)
        if not in_hours and after_hours_msg:
            if not sandbox:
                log_policy_audit(
                    session,
                    action="allow",
                    conversation_id=conversation.id if conversation else None,
                    policy_id=policy.id if policy else None,
                    channel=channel,
                    language=language,
                    strategy=strategy_name,
                    reason="outside_working_hours",
                    triggered_rules=["after_hours"],
                    input_excerpt=user_text,
                    output_excerpt=after_hours_msg,
                )
            return {
                "reply": after_hours_msg,
                "language": language,
                "strategy": strategy_name,
                "policy_name": policy.name if policy else None,
                "policy_version": policy.version if policy else None,
                "action": "after_hours",
                "triggered_rules": ["after_hours"],
                "tool_calls": [],
                "media": [],
                "backend": "policy_rule",
                "escalated": False,
            }

        # 2. Hard escalation keyword check
        esc_hits = should_escalate_input(user_text, policy)
        if esc_hits:
            if conversation is not None and not sandbox:
                conversation.ai_paused = True
                session.commit()
            esc_reply = self._escalation_reply(language)
            if not sandbox:
                log_policy_audit(
                    session,
                    action="escalate",
                    conversation_id=conversation.id if conversation else None,
                    policy_id=policy.id if policy else None,
                    channel=channel,
                    language=language,
                    strategy=strategy_name,
                    reason="Escalation keyword triggered",
                    triggered_rules=esc_hits,
                    input_excerpt=user_text,
                    output_excerpt=esc_reply,
                )
            return {
                "reply": esc_reply,
                "language": language,
                "strategy": strategy_name,
                "policy_name": policy.name if policy else None,
                "policy_version": policy.version if policy else None,
                "action": "escalate",
                "triggered_rules": esc_hits,
                "tool_calls": [],
                "media": [],
                "backend": "policy_rule",
                "escalated": True,
            }

        system_prompt = build_system_prompt(policy, playbook, language, channel)
        executed_tools: list[dict[str, Any]] = []
        media_to_send: list[dict[str, Any]] = []
        raw_reply = ""
        backend = "stub"

        # 3. Call NVIDIA NIM (OpenAI-compatible tool-calling) or smart offline fallback
        if self.has_remote_llm:
            try:
                raw_reply, executed_tools, media_to_send = await self._run_nim_loop(
                    system_prompt=system_prompt,
                    user_text=user_text,
                    history=history or [],
                    session=session,
                    policy=policy,
                    phone_whatsapp=phone_whatsapp,
                    conversation=conversation,
                    currency=currency,
                    sandbox=sandbox,
                )
                backend = f"nvidia_nim:{self.settings.llm_model}"
            except Exception as exc:  # noqa: BLE001 - graceful fallback
                logger.warning("NVIDIA NIM orchestrator fallback triggered: %s", exc)
                raw_reply, executed_tools, media_to_send = self._run_deterministic_fallback(
                    user_text=user_text,
                    language=language,
                    playbook=playbook,
                    session=session,
                    policy=policy,
                    phone_whatsapp=phone_whatsapp,
                    conversation=conversation,
                    currency=currency,
                    sandbox=sandbox,
                )
                backend = "stub(fallback)"
        else:
            raw_reply, executed_tools, media_to_send = self._run_deterministic_fallback(
                user_text=user_text,
                language=language,
                playbook=playbook,
                session=session,
                policy=policy,
                phone_whatsapp=phone_whatsapp,
                conversation=conversation,
                currency=currency,
                sandbox=sandbox,
            )

        # 4. Deterministic pre-send guardrail validation
        validation = validate_output(raw_reply, policy, language=language)
        if not sandbox:
            log_policy_audit(
                session,
                action=validation.action,
                conversation_id=conversation.id if conversation else None,
                policy_id=policy.id if policy else None,
                channel=channel,
                language=language,
                strategy=strategy_name,
                reason=validation.reason,
                triggered_rules=validation.triggered_rules,
                input_excerpt=user_text,
                output_excerpt=validation.text,
            )

        escalated = any(t.get("name") == "escalate_to_human" for t in executed_tools)
        return {
            "reply": validation.text,
            "language": language,
            "strategy": strategy_name,
            "policy_name": policy.name if policy else None,
            "policy_version": policy.version if policy else None,
            "action": validation.action,
            "triggered_rules": validation.triggered_rules,
            "tool_calls": executed_tools,
            "media": media_to_send,
            "backend": backend,
            "escalated": escalated,
        }

    async def _run_nim_loop(
        self,
        *,
        system_prompt: str,
        user_text: str,
        history: list[dict[str, str]],
        session: Session,
        policy: ChatPolicy | None,
        phone_whatsapp: str,
        conversation: Conversation | None,
        currency: str,
        sandbox: bool,
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for turn in history[-8:]:
            role = turn.get("role", "user")
            if role in ("user", "assistant"):
                messages.append({"role": role, "content": str(turn.get("content", ""))[:1000]})
        messages.append(
            {
                "role": "user",
                "content": f"<customer_message>\n{user_text[:2000]}\n</customer_message>",
            }
        )

        url = f"{self.settings.llm_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        executed: list[dict[str, Any]] = []
        media: list[dict[str, Any]] = []

        owns_client = self._client is None or self._client.is_closed
        client = httpx.AsyncClient(timeout=45.0) if owns_client else self._client
        try:
            for _ in range(MAX_TOOL_ROUNDS):
                body = {
                    "model": self.settings.llm_model,
                    "messages": messages,
                    "tools": TOOL_DEFINITIONS,
                    "tool_choice": "auto",
                    "temperature": 0.4,
                    "max_tokens": 500,
                }
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                tool_calls = msg.get("tool_calls") or []
                if not tool_calls:
                    return str(msg.get("content") or "").strip(), executed, media

                messages.append(msg)
                for tc in tool_calls[:4]:
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "")
                    try:
                        t_args = json.loads(fn.get("arguments") or "{}")
                        if not isinstance(t_args, dict):
                            t_args = {}
                    except ValueError:
                        t_args = {}
                    output, attachments = execute_tool(
                        t_name,
                        t_args,
                        session=session,
                        policy=policy,
                        phone_whatsapp=phone_whatsapp,
                        conversation=conversation,
                        currency=currency,
                        sandbox=sandbox,
                    )
                    executed.append({"name": t_name, "args": t_args, "ok": output.get("ok", False)})
                    media.extend(attachments)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id", t_name),
                            "content": json.dumps(output, default=str)[:2500],
                        }
                    )
            return "Let me share the details and connect you with our team shortly.", executed, media
        finally:
            if owns_client and client is not None:
                await client.aclose()

    def _run_deterministic_fallback(
        self,
        *,
        user_text: str,
        language: str,
        playbook,
        session: Session,
        policy: ChatPolicy | None,
        phone_whatsapp: str,
        conversation: Conversation | None,
        currency: str,
        sandbox: bool,
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
        lowered = user_text.lower()
        executed: list[dict[str, Any]] = []
        media: list[dict[str, Any]] = []
        wants_media = any(w in lowered for w in ("photo", "pic", "video", "reel", "dikhao", "bhejo", "image"))
        wants_support = any(w in lowered for w in ("warranty", "delivery", "rc", "document", "service", "issue", "problem"))

        if wants_support:
            res, _ = execute_tool(
                "create_support_ticket",
                {"category": "service", "subject": user_text[:100]},
                session=session,
                policy=policy,
                phone_whatsapp=phone_whatsapp,
                conversation=conversation,
                currency=currency,
                sandbox=sandbox,
            )
            executed.append({"name": "create_support_ticket", "args": {"category": "service"}, "ok": res.get("ok", False)})
            if language == "hi":
                return "हमारी आफ्टर-सेल्स सपोर्ट टीम ने आपका अनुरोध दर्ज कर लिया है। हम जल्द ही आपसे संपर्क करेंगे।", executed, media
            if language == "hi-en":
                return "Sir, humari after-sales support team ne aapka ticket note kar liya hai. Jaldi hi aapko WhatsApp par update milega.", executed, media
            return "Our after-sales support team has logged your request and will follow up with an update shortly.", executed, media

        # Search matching vehicles (and attach photos/reels if requested)
        query = user_text.strip()
        search_res, _ = execute_tool(
            "search_vehicles",
            {"query": "" if wants_media and len(query.split()) <= 3 else query, "limit": 2},
            session=session,
            policy=policy,
            phone_whatsapp=phone_whatsapp,
            conversation=conversation,
            currency=currency,
            sandbox=sandbox,
        )
        executed.append({"name": "search_vehicles", "args": {"query": query}, "ok": search_res.get("ok", False)})
        vehicles = search_res.get("vehicles") or []

        if wants_media or vehicles:
            media_args = {"media_type": "reel" if "reel" in lowered else ("video" if "video" in lowered else "all")}
            if vehicles:
                media_args["vehicle_id"] = vehicles[0]["id"]
            mres, attachments = execute_tool(
                "get_vehicle_media",
                media_args,
                session=session,
                policy=policy,
                phone_whatsapp=phone_whatsapp,
                conversation=conversation,
                currency=currency,
                sandbox=sandbox,
            )
            executed.append({"name": "get_vehicle_media", "args": media_args, "ok": mres.get("ok", False)})
            media.extend(attachments)

        cta = playbook.closing_cta if playbook else "Would you like photos, a walkaround reel, or a callback?"
        if vehicles:
            lines = [f"• {v['name']} — {v['price']} ({v.get('location') or 'Available'})" for v in vehicles]
            if language == "hi":
                header = "नमस्ते जी! ये गाड़ियाँ उपलब्ध हैं:\n"
            elif language == "hi-en":
                header = "Namaste sir! Yeh trucks available hain:\n"
            else:
                header = "Here are matching trucks available right now:\n"
            media_note = f"\nI've also attached {len(media)} photo/video/reel item(s)." if media else ""
            return f"{header}" + "\n".join(lines) + media_note + f"\n\n{cta}", executed, media

        if language == "hi":
            return f"नमस्ते जी! कृपया अपना बजट और शहर बताएं ताकि मैं सही ट्रक के फोटो और रील भेज सकूँ। {cta}", executed, media
        if language == "hi-en":
            return f"Namaste sir! Apna budget aur city bata dijiye, main best trucks ke photos aur Reels bhej deta hoon. {cta}", executed, media
        return f"Welcome! Tell me your preferred truck model, city, or budget and I'll share photos, videos, and Reels. {cta}", executed, media

    @staticmethod
    def _escalation_reply(language: str) -> str:
        if language == "hi":
            return "मैं समझ गया जी। मैं यह बातचीत तुरंत हमारे सीनियर सेल्स/सपोर्ट मैनेजर को भेज रहा हूँ — वे जल्द ही आपसे संपर्क करेंगे।"
        if language == "hi-en":
            return "Samajh gaya sir! Main yeh chat turant humare senior manager ko transfer kar raha hoon — woh jaldi reply karenge."
        return "I understand. I'm connecting you directly with a senior team member now, and AI auto-replies are paused."
