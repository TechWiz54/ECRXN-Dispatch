import hmac
from functools import wraps
from typing import Optional

from lib.system_talkgroups import pick_systems
from flask import redirect, url_for, session, request, jsonify, current_app, render_template, flash, abort, g


# ---------------------------------------------------------------------
# CSRF protection
# ---------------------------------------------------------------------

def _extract_csrf_token() -> Optional[str]:
    """
    Best-effort extraction of a CSRF token from the incoming request.

    Accepts token from:
      - form body ('_csrf_token')
      - headers ('X-CSRFToken' / 'X-CSRF-Token')
      - JSON body ('_csrf_token' / 'csrf_token')
      - query string ('_csrf_token')
    """
    token = request.form.get("_csrf_token")
    if token:
        return token

    token = request.headers.get("X-CSRFToken") or request.headers.get("X-CSRF-Token")
    if token:
        return token

    if request.is_json:
        data = request.get_json(silent=True) or {}
        token = data.get("_csrf_token") or data.get("csrf_token")
        if token:
            return token

    token = request.args.get("_csrf_token")
    if token:
        return token

    return None


def csrf_protect(func):
    """
    CSRF protection decorator for form posts and JSON/XHR.

    Validates on unsafe methods (POST/PUT/PATCH/DELETE). If invalid:
      - For API/JSON requests, returns 403 JSON.
      - For browser flows, flashes an error and redirects back.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        if request.method in ("POST","PUT","PATCH","DELETE"):
            session_token = session.get("_csrf_token")
            sent_token    = _extract_csrf_token()
            ok = (session_token and sent_token and
                  hmac.compare_digest(str(session_token), str(sent_token)))
            if not ok:

                current_app.config["logger"].debug(
                    "CSRF fail: session_token=%s sent_token=%s cookie=%s path=%s",
                    'present' if session_token else 'missing',
                    'present' if sent_token else 'missing',
                    bool(request.cookies),
                    request.path,
                )
                wants_json = (
                        request.path.startswith("/api/")
                        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
                        or "application/json" in (request.headers.get("Accept",""))
                )
                msg = "CSRF token missing or invalid."
                return (jsonify(success=False, message=msg), 403) if wants_json \
                    else redirect(request.referrer or "/")
        return func(*args, **kwargs)
    return wrapper

def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        authenticated = session.get('authenticated')
        if not authenticated:
            wants_json = (request.path.startswith("/api/")
                          or request.headers.get("X-Requested-With") == "XMLHttpRequest"
                          or "application/json" in request.headers.get("Accept", ""))
            if wants_json and request.method != "GET":
                return jsonify(success=False, message="Please log in again."), 401
            # Send them to log in, then back to the page they asked for
            next_page = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for('base_site.base_site_login', next=next_page))
        return func(*args, **kwargs)

    return wrapper

def api_error(status: int, message: str, *, code: str | None = None, extra: dict | None = None):
    payload = {
        "success": False,
        "error": {
            "status": status,
            "message": message,
        }
    }
    if code:
        payload["error"]["code"] = code
    if extra:
        payload["error"].update(extra)
    return jsonify(payload), status

def token_required(fn):
    """
    Enforce system-scoped API-token authentication.

    • Token sources
        1.  HTTP  Authorization: Bearer <token>
        2.  form / query field  key=<token>

    • System identifier sources   (all map to *system_decimal*)
        - form / query field  system=<id>  | system_id=<id>
        - HTTP header         X-System-ID: <id>

    The decorator:
        1.  Retrieves   the systems with the given system_decimal (several may share one)
        2.  Picks       those whose api_key matches the token, then by talkgroup: every one listing the call's
                        talkgroup, else every one with no list (g.radio_system_ids; the upload goes to each)
        3.  Injects     g.radio_system_id   (PK)
                        g.system_decimal    (public id)
                        g.api_token
                        g.radio_system      (entire row dict)
    """

    # ──────────────────────────────────────────────────────────────
    # helpers
    # ──────────────────────────────────────────────────────────────
    def _extract_token() -> str | None:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return request.form.get("key") or request.values.get("key")

    def _extract_system_decimal() -> int | None:
        sid = (
                request.form.get("system")         or
                request.values.get("system")       or
                request.values.get("system_id")    or
                request.headers.get("X-System-ID")
        )
        try:
            return int(sid) if sid is not None else None
        except (TypeError, ValueError):
            return None

    # ──────────────────────────────────────────────────────────────
    # wrapper
    # ──────────────────────────────────────────────────────────────
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token      = _extract_token()
        sys_dec_id = _extract_system_decimal()

        if not token:
            return api_error(
                401,
                "Missing API token (Authorization header or key field).",
                code="missing_token",
                extra={"hint": "Send Authorization: Bearer <token> or form field key=<token>."},
            )

        if sys_dec_id is None:
            return api_error(
                400,
                "Missing or invalid system id (system / system_id / X-System-ID).",
                code="missing_system_id",
                extra={"hint": "Send system=<decimal> (form/query) or X-System-ID header."},
            )

        db = current_app.config["db"]
        rows = db.execute_query(
            "SELECT radio_system_id, system_decimal, api_key, system_name, system_talkgroups "
            "FROM   radio_systems "
            "WHERE  system_decimal = ?",
            (sys_dec_id,),
            fetch_mode="all"
        )

        if not rows.get("success"):
            return api_error(500, rows.get("message") or "Database error.", code="db_error")

        if not rows.get("result"):
            # You can keep 404 if you want “don’t leak existence”, but now it’s JSON.
            return api_error(404, "System not found.", code="system_not_found", extra={"system_decimal": sys_dec_id})

        # several systems can share a System ID: the API key picks them, then the talkgroup picks one
        keyed = [r for r in rows["result"] if hmac.compare_digest(str(token), str(r["api_key"] or ""))]
        if not keyed:
            return api_error(403, "Invalid token for this system.", code="invalid_token", extra={"system_decimal": sys_dec_id})
        is_conn_test = (str(request.values.get("test", "")).strip().lower() in ("1", "true", "yes", "on")
                        and "audio" not in request.files)
        talkgroup = request.values.get("talkgroup")
        targets = keyed[:1] if is_conn_test else pick_systems(keyed, talkgroup)
        if not targets:
            return api_error(404, f"Talkgroup {talkgroup} isn't in the talkgroup list of any system with this System ID "
                                  f"and API key.", code="talkgroup_not_assigned",
                             extra={"system_decimal": sys_dec_id, "talkgroup": talkgroup,
                                    "hint": "Add it to a system's Talkgroups (General tab), or leave a system's "
                                            "list empty to take every talkgroup nobody lists."})

        match = targets[0]

        # ── expose for downstream handlers ───────────────────────
        g.radio_system_ids = [t["radio_system_id"] for t in targets]   # every system taking this call
        g.radio_system_id = match["radio_system_id"]   # internal PK
        g.system_decimal  = match["system_decimal"]    # public id
        g.api_token       = token
        g.radio_system    = match

        return fn(*args, **kwargs)

    return wrapper
