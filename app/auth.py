import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import current_app, g, jsonify, request

from .models import Membership, User, Venue


def issue_token(user):
    payload = {
        "sub": str(user.id),
        "exp": datetime.now(timezone.utc)
        + timedelta(days=current_app.config["JWT_EXPIRY_DAYS"]),
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, current_app.config["JWT_SECRET"], algorithm="HS256")


def _load_user_from_header():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    token = header[7:]
    try:
        payload = jwt.decode(token, current_app.config["JWT_SECRET"], algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return User.query.get(uuid.UUID(payload["sub"]))


def auth_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = _load_user_from_header()
        if user is None:
            return jsonify({"error": "Authentication required"}), 401
        g.user = user
        return fn(*args, **kwargs)

    return wrapper


def user_is_admin_for_venue(user, venue_id):
    for m in user.memberships:
        if m.role == "org_admin":
            venue = Venue.query.get(venue_id)
            if venue and venue.organisation_id == m.organisation_id:
                return True
        elif m.role == "venue_admin" and m.venue_id == venue_id:
            return True
    return False


def admin_required(fn):
    """Requires auth + at least one admin membership. Per-venue checks in handlers."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = _load_user_from_header()
        if user is None:
            return jsonify({"error": "Authentication required"}), 401
        if not user.memberships:
            return jsonify({"error": "Admin access required"}), 403
        g.user = user
        return fn(*args, **kwargs)

    return wrapper


def require_venue_access(venue_id):
    """Call inside admin handlers; returns an error response or None."""
    if not user_is_admin_for_venue(g.user, venue_id):
        return jsonify({"error": "No admin access to this venue"}), 403
    return None
