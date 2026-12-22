"""FastAPI routes for the Policy Box, Guardrails, Playbooks, Sandbox & Audit Logs."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings

from app.auth import get_current_user, require_roles
from app.deps import get_async_client, get_session
from app.models import ChatPolicy, PolicyAuditLog, PolicyVersion, SalesPlaybook
from app.policy.engine import (
    DEFAULT_TOOL_PERMISSIONS,
    log_policy_audit,
    policy_to_snapshot,
)

router = APIRouter(tags=["policies"])


class PolicyIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    channel: str = Field(default="all", max_length=32)
    language: str = Field(default="all", max_length=16)
    brand_name: str = Field(default="Truck Dede", max_length=160)
    system_instructions: str = Field(default="", max_length=8000)
    tone: str = Field(default="helpful_professional", max_length=80)
    max_discount_pct: float = Field(default=5.0, ge=0.0, le=100.0)
    max_reply_chars: int = Field(default=1200, ge=100, le=4096)
    forbidden_terms: list[str] = Field(default_factory=list)
    escalation_keywords: list[str] = Field(default_factory=list)
    tool_permissions: dict[str, bool] = Field(default_factory=lambda: dict(DEFAULT_TOOL_PERMISSIONS))
    working_hours: dict[str, Any] = Field(default_factory=dict)


class PolicyPatch(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    channel: str | None = None
    language: str | None = None
    brand_name: str | None = None
    system_instructions: str | None = Field(default=None, max_length=8000)
    tone: str | None = None
    max_discount_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    max_reply_chars: int | None = Field(default=None, ge=100, le=4096)
    forbidden_terms: list[str] | None = None
    escalation_keywords: list[str] | None = None
    tool_permissions: dict[str, bool] | None = None
    working_hours: dict[str, Any] | None = None


class PlaybookIn(BaseModel):
    language: str = Field(min_length=2, max_length=16)
    name: str = Field(min_length=1, max_length=160)
    currency: str = Field(default="INR", max_length=8)
    greeting_style: str = Field(min_length=1, max_length=1000)
    strategy_prompt: str = Field(min_length=1, max_length=4000)
    objection_handlers: dict[str, str] = Field(default_factory=dict)
    closing_cta: str = Field(min_length=1, max_length=500)
    active: bool = True


class SandboxRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    channel: str = Field(default="whatsapp")
    policy_id: str | None = None
    draft_override: PolicyPatch | None = None


def _policy_out(p: ChatPolicy) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "name": p.name,
        "channel": p.channel,
        "language": p.language,
        "brand_name": p.brand_name,
        "system_instructions": p.system_instructions,
        "tone": p.tone,
        "max_discount_pct": float(p.max_discount_pct or 0),
        "max_reply_chars": p.max_reply_chars,
        "forbidden_terms": p.forbidden_terms or [],
        "escalation_keywords": p.escalation_keywords or [],
        "tool_permissions": p.tool_permissions or dict(DEFAULT_TOOL_PERMISSIONS),
        "working_hours": p.working_hours or {},
        "version": p.version,
        "status": p.status,
        "is_active": p.is_active,
        "updated_by": p.updated_by,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
        "published_at": p.published_at,
    }


def _playbook_out(pb: SalesPlaybook) -> dict[str, Any]:
    return {
        "id": str(pb.id),
        "language": pb.language,
        "name": pb.name,
        "currency": pb.currency,
        "greeting_style": pb.greeting_style,
        "strategy_prompt": pb.strategy_prompt,
        "objection_handlers": pb.objection_handlers or {},
        "closing_cta": pb.closing_cta,
        "active": pb.active,
        "created_at": pb.created_at,
        "updated_at": pb.updated_at,
    }


@router.get("/policies")
def list_policies(
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    rows = session.scalars(select(ChatPolicy).order_by(ChatPolicy.is_active.desc(), ChatPolicy.updated_at.desc())).all()
    return [_policy_out(p) for p in rows]


@router.post("/policies", status_code=201)
def create_policy(
    payload: PolicyIn,
    user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    policy = ChatPolicy(
        **payload.model_dump(),
        version=1,
        status="draft",
        is_active=False,
        updated_by=user["email"],
    )
    session.add(policy)
    session.flush()
    session.add(
        PolicyVersion(
            policy_id=policy.id,
            version=1,
            snapshot=policy_to_snapshot(policy),
            created_by=user["email"],
        )
    )
    session.commit()
    session.refresh(policy)
    return _policy_out(policy)


@router.patch("/policies/{policy_id}")
def update_policy(
    policy_id: str,
    payload: PolicyPatch,
    user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    try:
        pid = uuid.UUID(policy_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid policy_id") from exc
    policy = session.get(ChatPolicy, pid)
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found")
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(policy, k, v)
    policy.version = (policy.version or 1) + 1
    policy.updated_by = user["email"]
    policy.updated_at = datetime.now(UTC)
    session.add(
        PolicyVersion(
            policy_id=policy.id,
            version=policy.version,
            snapshot=policy_to_snapshot(policy),
            created_by=user["email"],
        )
    )
    session.commit()
    session.refresh(policy)
    return _policy_out(policy)


@router.post("/policies/{policy_id}/publish")
def publish_policy(
    policy_id: str,
    user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    try:
        pid = uuid.UUID(policy_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid policy_id") from exc
    policy = session.get(ChatPolicy, pid)
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found")
    # Deactivate competing policies matching the same (channel, language) scope.
    others = session.scalars(
        select(ChatPolicy).where(
            ChatPolicy.channel == policy.channel,
            ChatPolicy.language == policy.language,
            ChatPolicy.id != policy.id,
            ChatPolicy.is_active.is_(True),
        )
    ).all()
    for other in others:
        other.is_active = False
    policy.status = "published"
    policy.is_active = True
    policy.published_at = datetime.now(UTC)
    policy.updated_by = user["email"]
    session.commit()
    session.refresh(policy)
    log_policy_audit(
        session,
        action="publish",
        policy_id=policy.id,
        channel=policy.channel,
        language=policy.language,
        reason=f"Published v{policy.version} by {user['email']}",
    )
    return _policy_out(policy)


@router.get("/policies/{policy_id}/versions")
def list_policy_versions(
    policy_id: str,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    try:
        pid = uuid.UUID(policy_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid policy_id") from exc
    rows = session.scalars(
        select(PolicyVersion)
        .where(PolicyVersion.policy_id == pid)
        .order_by(PolicyVersion.version.desc())
    ).all()
    return [
        {
            "id": str(v.id),
            "version": v.version,
            "snapshot": v.snapshot,
            "created_by": v.created_by,
            "created_at": v.created_at,
        }
        for v in rows
    ]


@router.post("/policies/{policy_id}/rollback/{version}")
def rollback_policy(
    policy_id: str,
    version: int,
    user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    try:
        pid = uuid.UUID(policy_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid policy_id") from exc
    policy = session.get(ChatPolicy, pid)
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found")
    target = session.execute(
        select(PolicyVersion).where(
            PolicyVersion.policy_id == pid, PolicyVersion.version == version
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail=f"Version {version} not found")
    for k, v in target.snapshot.items():
        if hasattr(policy, k):
            setattr(policy, k, v)
    policy.version = (policy.version or 1) + 1
    policy.updated_by = user["email"]
    policy.updated_at = datetime.now(UTC)
    session.add(
        PolicyVersion(
            policy_id=policy.id,
            version=policy.version,
            snapshot=policy_to_snapshot(policy),
            created_by=user["email"],
        )
    )
    session.commit()
    session.refresh(policy)
    log_policy_audit(
        session,
        action="rollback",
        policy_id=policy.id,
        channel=policy.channel,
        language=policy.language,
        reason=f"Rolled back to v{version} (now v{policy.version}) by {user['email']}",
    )
    return _policy_out(policy)


@router.get("/policies/audit")
def list_policy_audit(
    limit: int = Query(default=100, ge=1, le=500),
    action: str | None = None,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    stmt = select(PolicyAuditLog)
    if action:
        stmt = stmt.where(PolicyAuditLog.action == action)
    rows = session.scalars(stmt.order_by(PolicyAuditLog.created_at.desc()).limit(limit)).all()
    return [
        {
            "id": str(r.id),
            "conversation_id": str(r.conversation_id) if r.conversation_id else None,
            "policy_id": str(r.policy_id) if r.policy_id else None,
            "channel": r.channel,
            "language": r.language,
            "strategy": r.strategy,
            "action": r.action,
            "reason": r.reason,
            "triggered_rules": r.triggered_rules or [],
            "input_excerpt": r.input_excerpt,
            "output_excerpt": r.output_excerpt,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/policies/sandbox")
async def sandbox_test(
    payload: SandboxRequest,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    """Preview how the AI Sales Agent replies under the active (or draft) policy."""
    from app.agent.orchestrator import SalesAgentOrchestrator

    override_policy: ChatPolicy | None = None
    if payload.policy_id:
        try:
            pid = uuid.UUID(payload.policy_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid policy_id") from exc
        override_policy = session.get(ChatPolicy, pid)
    if payload.draft_override and override_policy is not None:
        # Build a transient non-persisted copy so draft edits are safely previewed.
        snap = policy_to_snapshot(override_policy)
        snap.update(payload.draft_override.model_dump(exclude_unset=True))
        override_policy = ChatPolicy(id=override_policy.id, version=override_policy.version, status="draft", **snap)

    orchestrator = SalesAgentOrchestrator(get_settings(), get_async_client())
    result = await orchestrator.run_turn(
        session=session,
        user_text=payload.message,
        phone_whatsapp="sandbox-preview",
        channel=payload.channel,
        sandbox=True,
        override_policy=override_policy,
    )
    return result


@router.get("/playbooks")
def list_playbooks(
    language: str | None = None,
    _user: dict[str, Any] = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[dict[str, Any]]:
    stmt = select(SalesPlaybook)
    if language:
        stmt = stmt.where(SalesPlaybook.language == language)
    rows = session.scalars(stmt.order_by(SalesPlaybook.language.asc(), SalesPlaybook.name.asc())).all()
    return [_playbook_out(pb) for pb in rows]


@router.post("/playbooks", status_code=201)
def create_playbook(
    payload: PlaybookIn,
    _user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    pb = SalesPlaybook(**payload.model_dump())
    session.add(pb)
    session.commit()
    session.refresh(pb)
    return _playbook_out(pb)


@router.put("/playbooks/{playbook_id}")
def update_playbook(
    playbook_id: str,
    payload: PlaybookIn,
    _user: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    try:
        pid = uuid.UUID(playbook_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid playbook_id") from exc
    pb = session.get(SalesPlaybook, pid)
    if pb is None:
        raise HTTPException(status_code=404, detail="Playbook not found")
    for k, v in payload.model_dump().items():
        setattr(pb, k, v)
    pb.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(pb)
    return _playbook_out(pb)
