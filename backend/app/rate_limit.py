import os
from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def _rate_limit_key(request: Request) -> str:
    """Resolve client IP behind reverse proxies without trusting spoofed leftmost XFF entries."""
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        parts = [part.strip() for part in forwarded_for.split(",") if part.strip()]
        if parts:
            return parts[-1]
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    return get_remote_address(request)


storage_uri = os.getenv("RATE_LIMIT_STORAGE_URI", "").strip() or "memory://"
limiter = Limiter(key_func=_rate_limit_key, storage_uri=storage_uri)
