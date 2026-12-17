"""Provision the first administrator from environment secrets.

Run from ``backend`` after applying database migrations:
``python -m app.bootstrap_admin``.
"""

import os
import re
import sys

from sqlalchemy import text

from .db import SessionLocal
from .models import User
from .security import hash_password


def bootstrap_admin() -> str:
    email = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
    password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")
    full_name = os.getenv("BOOTSTRAP_ADMIN_FULL_NAME", "System Administrator").strip()

    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Set BOOTSTRAP_ADMIN_EMAIL to a valid email address.")
    if len(password) < 12:
        raise ValueError("Set BOOTSTRAP_ADMIN_PASSWORD to a secret of at least 12 characters.")
    if len(full_name) < 2 or len(full_name) > 120:
        raise ValueError("BOOTSTRAP_ADMIN_FULL_NAME must be between 2 and 120 characters.")

    db = SessionLocal()
    try:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT set_config('app.super_admin', 'true', true)"))

        account = db.query(User).filter(User.email == email).first()
        if account:
            if account.role != "admin":
                raise ValueError("That email is already assigned to a non-administrator account.")
            account.full_name = full_name
            account.password_hash = hash_password(password)
            account.is_active = True
            result = f"Updated administrator account for {email}."
        else:
            if db.query(User.id).filter(User.role == "admin").first():
                raise ValueError("An administrator already exists. Create additional administrators from the admin UI.")
            db.add(User(
                email=email,
                full_name=full_name,
                password_hash=hash_password(password),
                role="admin",
                business_id=None,
                is_active=True,
            ))
            result = f"Created administrator account for {email}."

        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    try:
        print(bootstrap_admin())
    except Exception as exc:
        print(f"Administrator provisioning failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
