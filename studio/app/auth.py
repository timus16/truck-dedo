"""Authentication & RBAC helpers (stdlib scrypt + signed JWT session cookies)."""

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from truckde_shared.config import get_settings

from app.deps import get_session
from app.models import User

VALID_ROLES = ("admin", "sales_manager", "sales_rep", "support_agent")
_EPHEMERAL_SECRET = secrets.token_urlsafe(48)


def _signing_secret() -> str:
    settings = get_settings()
    if settings.secret_key:
        return settings.secret_key
    return _EPHEMERAL_SECRET


def hash_password(password: str) -> str:
    """Hash a password with stdlib scrypt (salted, constant-time verifiable)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt_b64, dk_b64 = stored_hash.split("$", 2)
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:  # noqa: BLE001
        return False


def create_access_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=max(1, settings.session_ttl_hours))).timestamp()),
    }
    return jwt.encode(payload, _signing_secret(), algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, _signing_secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def bootstrap_admin_user(session: Session) -> None:
    """Ensure at least one admin exists when ADMIN_PASSWORD is provided."""
    settings = get_settings()
    if not settings.admin_password:
        return
    email = settings.admin_email.strip().lower()
    existing = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing is not None:
        return
    session.add(
        User(
            email=email,
            name="Admin",
            role="admin",
            password_hash=hash_password(settings.admin_password),
            active=True,
        )
    )
    session.commit()


def _extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    cookie_name = get_settings().session_cookie_name
    return request.cookies.get(cookie_name)


def _dev_bypass_user() -> dict[str, Any]:
    return {
        "id": "00000000-0000-0000-0000-000000000000",
        "email": "dev@truckdede.local",
        "name": "Dev Operator",
        "role": "admin",
    }


def get_optional_user(
    request: Request, session: Session = Depends(get_session)  # noqa: B008
) -> dict[str, Any] | None:
    settings = get_settings()
    token = _extract_token(request)
    if token:
        payload = decode_access_token(token)
        if payload and payload.get("sub"):
            try:
                user_id = uuid.UUID(str(payload["sub"]))
            except ValueError:
                return None
            user = session.get(User, user_id)
            if user and user.active:
                return {
                    "id": str(user.id),
                    "email": user.email,
                    "name": user.name,
                    "role": user.role,
                }
    if not settings.auth_required:
        return _dev_bypass_user()
    return None


def get_current_user(
    user: dict[str, Any] | None = Depends(get_optional_user),  # noqa: B008
) -> dict[str, Any]:
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user


def require_roles(*roles: str):
    def _checker(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:  # noqa: B008
        if user.get("role") not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return user

    return _checker


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=255)


class UserCreateRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    name: str = Field(min_length=1, max_length=160)
    role: str = Field(default="sales_rep")
    password: str = Field(min_length=8, max_length=255)


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    role: str
    active: bool
    created_at: datetime | None = None
    last_login_at: datetime | None = None


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def login(
    payload: LoginRequest,
    response: Response,
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    email = payload.email.strip().lower()
    user = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None or not user.active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    user.last_login_at = datetime.now(UTC)
    session.commit()
    token = create_access_token(user)
    settings = get_settings()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        max_age=settings.session_ttl_hours * 3600,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "role": user.role,
        },
    }


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(get_settings().session_cookie_name)
    return {"ok": True}


@router.get("/me")
def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:  # noqa: B008
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(
    _admin: dict[str, Any] = Depends(require_roles("admin", "sales_manager")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> list[UserOut]:
    users = session.scalars(select(User).order_by(User.created_at.desc())).all()
    return [
        UserOut(
            id=str(u.id),
            email=u.email,
            name=u.name,
            role=u.role,
            active=u.active,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
        )
        for u in users
    ]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreateRequest,
    _admin: dict[str, Any] = Depends(require_roles("admin")),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> UserOut:
    if payload.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role; must be one of {VALID_ROLES}")
    email = payload.email.strip().lower()
    if session.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(
        email=email,
        name=payload.name.strip(),
        role=payload.role,
        password_hash=hash_password(payload.password),
        active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return UserOut(
        id=str(user.id),
        email=user.email,
        name=user.name,
        role=user.role,
        active=user.active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )
