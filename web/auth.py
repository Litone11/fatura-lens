"""Accounts, sign-in sessions and form protection for the website."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db.models import User

MIN_PASSWORD_LENGTH = 10
_N, _R, _P = 2**14, 8, 1  # scrypt cost: ~16 MB, ~50 ms per hash


# ------------------------------------------------------------------ passwords


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, n, r, p, salt, digest = stored.split("$")
        if algorithm != "scrypt":
            return False
        expected = base64.b64decode(digest)
        candidate = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def password_problem(password: str, confirm: str | None = None) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"A palavra-passe tem de ter pelo menos {MIN_PASSWORD_LENGTH} caracteres."
    if confirm is not None and password != confirm:
        return "As duas palavras-passe não são iguais."
    return None


# ------------------------------------------------------------------ users


def normalize_email(email: str) -> str:
    return email.strip().lower()


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def find_user(db: Session, email: str) -> User | None:
    return db.scalars(select(User).where(User.email == normalize_email(email))).first()


def create_user(db: Session, email: str, name: str, password: str) -> User:
    user = User(
        email=normalize_email(email), name=name.strip(), password_hash=hash_password(password)
    )
    db.add(user)
    db.flush()
    return user


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = find_user(db, email)
    if user is None:
        # same work as a real check, so response time does not reveal which e-mails exist
        verify_password(password, hash_password("timing-equaliser"))
        return None
    if not user.is_active or not verify_password(password, user.password_hash):
        return None
    user.last_login_at = datetime.now(UTC)
    return user


# ------------------------------------------------------------------ sign-in throttling

_WINDOW_S = 15 * 60
_MAX_FAILURES = 5
_failures: dict[str, list[float]] = defaultdict(list)


def throttled(key: str) -> bool:
    now = time.monotonic()
    _failures[key] = [t for t in _failures[key] if now - t < _WINDOW_S]
    return len(_failures[key]) >= _MAX_FAILURES


def record_failure(key: str) -> None:
    _failures[key].append(time.monotonic())


def clear_failures(key: str) -> None:
    _failures.pop(key, None)


# ------------------------------------------------------------------ session


class LoginRequired(Exception):  # noqa: N818 - a control-flow signal, not an error
    def __init__(self, next_url: str) -> None:
        super().__init__(next_url)
        self.next_url = next_url


class FormExpired(Exception):  # noqa: N818
    pass


def start_session(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)


def end_session(request: Request) -> None:
    request.session.clear()


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return str(token)


def check_csrf(request: Request, token: str | None) -> None:
    expected = request.session.get("csrf")
    if not expected or not token or not hmac.compare_digest(str(expected), token):
        raise FormExpired


def flash(request: Request, text: str, tone: str = "ok") -> None:
    request.session["flash"] = [*request.session.get("flash", []), [tone, text]]


def pop_flashes(request: Request) -> list[list[str]]:
    return list(request.session.pop("flash", []))


def current_user(request: Request, db: Session) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if isinstance(uid, int) else None
    if user is None or not user.is_active:
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise LoginRequired(target)
    return user


def safe_next(url: str | None) -> str:
    """Only same-site paths are followed after sign-in (no open redirect)."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return "/painel"
