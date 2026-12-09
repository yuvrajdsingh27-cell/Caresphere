"""Password hashing (PBKDF2-SHA256) and input validation."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets

from core_config import PBKDF2_ITERATIONS

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9 ()-]{7,18}$")


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, expected = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, AttributeError):
        return False


def password_issues(password: str) -> list[str]:
    issues = []
    if len(password) < 8:
        issues.append("at least 8 characters")
    if not re.search(r"[A-Z]", password):
        issues.append("an uppercase letter")
    if not re.search(r"[a-z]", password):
        issues.append("a lowercase letter")
    if not re.search(r"\d", password):
        issues.append("a number")
    if not re.search(r"[^A-Za-z0-9]", password):
        issues.append("a symbol")
    return issues


def password_strength(password: str) -> tuple[int, str]:
    """Return (score 0-4, label)."""
    score = 5 - len(password_issues(password))
    if len(password) >= 12:
        score += 1
    score = max(0, min(score - 2, 4)) if password else 0
    labels = ["Very weak", "Weak", "Fair", "Strong", "Excellent"]
    return score, labels[score]


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email.strip()))


def valid_phone(phone: str) -> bool:
    return not phone or bool(PHONE_RE.match(phone.strip()))


def new_token(n: int = 8) -> str:
    return secrets.token_urlsafe(n)
