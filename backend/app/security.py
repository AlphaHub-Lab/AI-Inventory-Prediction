from datetime import datetime, timedelta, timezone
import secrets
import bcrypt
import jwt
from .config import get_settings

ALGORITHM = "HS256"
MAX_BCRYPT_BYTES = 72
InvalidTokenError = jwt.InvalidTokenError


def hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > MAX_BCRYPT_BYTES:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed or not isinstance(plain, str) or not isinstance(hashed, str):
        return False
    encoded = plain.encode("utf-8")
    if len(encoded) > MAX_BCRYPT_BYTES:
        return False
    try:
        return bcrypt.checkpw(encoded, hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_token(subject: str, role: str, session_id: str, token_type: str = "access") -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    lifetime = timedelta(minutes=settings.access_token_minutes) if token_type == "access" else timedelta(days=settings.refresh_token_days)
    payload = {
        "sub": subject,
        "role": role,
        "sid": session_id,
        "type": token_type,
        "iat": now,
        "jti": secrets.token_urlsafe(12),
        "exp": now + lifetime,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_token(token: str, secret_key: str, *, verify_exp: bool = True) -> dict:
    return jwt.decode(
        token,
        secret_key,
        algorithms=[ALGORITHM],
        options={"verify_exp": verify_exp},
    )
