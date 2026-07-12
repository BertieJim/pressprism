"""Owner-only management surface (`/api/admin/*` + the `/admin` page).

There is no separate admin login: an admin is a normally signed-in user whose
email is on the ADMIN_EMAILS allow-list (env or keeees.ke — see auth.py).
Nothing in the API can grant admin, so a compromised session can't escalate
itself. The static page shell is data-free; every number on it comes from
this router (admin-gated) or /api/stats (public anyway).
"""

import json

from fastapi import APIRouter, Depends, HTTPException, Request

from . import auth, db, ratelimit

router = APIRouter(prefix="/api/admin")


def require_admin(request: Request) -> dict:
    user = auth.current_user(request)
    if not user:
        raise HTTPException(401, "sign in first")
    if not auth.user_is_admin(user):
        raise HTTPException(403, "admin only")
    return user


def _json_list(raw) -> list:
    try:
        return json.loads(raw) or []
    except (TypeError, ValueError):
        return []


@router.get("/overview")
def overview(admin: dict = Depends(require_admin)):
    """Everything the management page shows: the accounts (with favorites)
    and admin-only backend state. Global content stats (headline counts,
    scheduler, relay) stay on /api/stats — the page fetches both."""
    users = [{
        "id": u["id"],
        "email": u["email"],
        "created": u["created"],
        "email_verified": bool(u["email_verified"]),
        "is_subscribed": bool(u["is_subscribed"]),
        "has_password": bool(u["has_password"]),
        "preferred_lang": u["preferred_lang"] or "en",
        "favorites": _json_list(u["favorite_countries"]),
        "trend_scopes": _json_list(u["trend_scopes"]),
    } for u in db.list_users()]
    try:
        db_size = db.DB_FILE.stat().st_size
    except OSError:
        db_size = None
    return {
        "users": users,
        "user_count": len(users),
        "backend": {
            "db_size_bytes": db_size,
            "rate_limit": ratelimit.status(),
        },
    }
