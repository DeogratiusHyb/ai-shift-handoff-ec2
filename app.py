"""AI Shift Handoff Assistant - FastAPI application.

Public:  GET /  (web UI), POST /api/login
Signed in: /api/me, /api/logout, /api/handoff, /api/reports...
Admin only: /api/admin/users...

The vLLM server and the SQLite database are reachable only from this process
(vLLM listens on 127.0.0.1; the database is a local file).
"""
import hashlib
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import config
import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("handoff")

STATIC_DIR = Path(__file__).parent / "static"
COOKIE_NAME = "handoff_session"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")

SYSTEM_PROMPT = (
    "You turn a store worker's rough end-of-shift notes into a handoff report.\n"
    "Rules:\n"
    "- Use ONLY facts written in the notes. Never add details, numbers, reasons, causes or "
    "people that are not in the notes.\n"
    "- Keep each bullet short. Restate the note; do not explain it.\n"
    "- Plain text only. No Markdown: no #, no **, no bold.\n"
    "- Put each note in the section where it fits. For each issue, add one action item to "
    "follow up on it, without inventing new details.\n"
    "- If a section has nothing, write '- None reported'.\n"
    "Use exactly these three headings:\n"
    "Completed Tasks:\nIssues / Alerts:\nAction Items for Next Shift:"
)

# One worked example. Small models follow an example far better than rules alone.
EXAMPLE_NOTES = (
    "Shift: Overnight Cashier\nRaw notes:\n"
    "mopped floors, pump 2 printer out of paper, restocked milk, drawer over by $5, "
    "coca-cola delivery expected 7am"
)
EXAMPLE_REPORT = (
    "Completed Tasks:\n- Mopped the floors\n- Restocked milk\n"
    "Issues / Alerts:\n- Pump 2 printer is out of paper\n- Cash drawer was over by $5\n"
    "Action Items for Next Shift:\n- Refill the paper in the pump 2 printer\n"
    "- Check the $5 drawer overage\n- Receive the Coca-Cola delivery expected at 7 AM"
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    log.info("Database ready at %s; vLLM endpoint %s (model %s)", config.DB_PATH, config.VLLM_BASE_URL, config.VLLM_MODEL)
    yield


app = FastAPI(title="AI Shift Handoff Assistant", lifespan=lifespan)


# ---------------------------------------------------------------- sessions

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def current_user(request: Request) -> dict:
    """Return the signed-in user, or 401. Looked up in the database on every
    request, so logout, expiry and account deletion take effect immediately."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Sign in required")
    with db.get_conn() as conn:
        row = conn.execute(
            """SELECT u.id, u.username, u.role, s.expires_at
                 FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?""",
            (_hash_token(token),),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=401, detail="Session is not valid; sign in again")
        if datetime.fromisoformat(row["expires_at"]) < _now():
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))
            raise HTTPException(status_code=401, detail="Session expired; sign in again")
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        log.warning("Denied admin action for user '%s' (role=%s)", user["username"], user["role"])
        raise HTTPException(status_code=403, detail="Administrator role required")
    return user


# ---------------------------------------------------------------- pages

@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---------------------------------------------------------------- auth

class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(body: LoginIn, response: Response):
    with db.get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, role, password_hash FROM users WHERE username = ?",
            (body.username.strip(),),
        ).fetchone()
        if user is None or not db.verify_password(body.password, user["password_hash"]):
            log.info("Failed login for username '%s'", body.username.strip())
            raise HTTPException(status_code=401, detail="Invalid username or password")
        token = secrets.token_urlsafe(32)
        expires = _now() + timedelta(hours=config.SESSION_HOURS)
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (_hash_token(token), user["id"], expires.isoformat()),
        )
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, samesite="strict",
        secure=config.COOKIE_SECURE, max_age=config.SESSION_HOURS * 3600,
    )
    log.info("User '%s' signed in", user["username"])
    return {"username": user["username"], "role": user["role"]}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        with db.get_conn() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@app.get("/api/me")
def me(user: dict = Depends(current_user)):
    return user


# ---------------------------------------------------------------- admin

class NewUserIn(BaseModel):
    username: str
    password: str


@app.get("/api/admin/users")
def list_users(admin: dict = Depends(require_admin)):
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, username, role, created_at FROM users ORDER BY id").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/admin/users", status_code=201)
def create_user(body: NewUserIn, admin: dict = Depends(require_admin)):
    username = body.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="Username must be 3-32 characters: letters, digits, '_', '.', '-'")
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    with db.get_conn() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise HTTPException(status_code=409, detail="That username is taken")
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, 'user')",
            (username, db.hash_password(body.password)),
        )
        new_id = cur.lastrowid
    log.info("Admin '%s' created user '%s'", admin["username"], username)
    return {"id": new_id, "username": username, "role": "user"}


@app.delete("/api/admin/users/{user_id}")
def delete_user(user_id: int, admin: dict = Depends(require_admin)):
    with db.get_conn() as conn:
        target = conn.execute("SELECT username, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="No such user")
        if target["role"] != "user":
            raise HTTPException(status_code=400, detail="Only regular user accounts can be deleted here")
        # Explicit deletes (the foreign keys also cascade) so the effect is obvious:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM reports WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    log.info("Admin '%s' deleted user '%s' and all their sessions", admin["username"], target["username"])
    return {"ok": True}


# ---------------------------------------------------------------- model

class ShiftIn(BaseModel):
    shift_name: str = Field(min_length=1, max_length=200)
    raw_notes: str = Field(min_length=1, max_length=6000)


async def call_vllm(shift_name: str, raw_notes: str) -> dict:
    """Send one chat request to the private vLLM OpenAI-compatible endpoint."""
    headers = {"Authorization": f"Bearer {config.VLLM_API_KEY}"} if config.VLLM_API_KEY else {}
    payload = {
        "model": config.VLLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": EXAMPLE_NOTES},
            {"role": "assistant", "content": EXAMPLE_REPORT},
            {"role": "user", "content": f"Shift: {shift_name}\nRaw notes:\n{raw_notes}"},
        ],
        "temperature": 0.0,
        "max_tokens": config.VLLM_MAX_TOKENS,
    }
    async with httpx.AsyncClient(timeout=config.VLLM_TIMEOUT_SECONDS) as client:
        resp = await client.post(f"{config.VLLM_BASE_URL}/chat/completions", json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()


@app.post("/api/handoff")
async def generate_handoff(body: ShiftIn, user: dict = Depends(current_user)):
    start = time.perf_counter()
    try:
        data = await call_vllm(body.shift_name, body.raw_notes)
    except httpx.HTTPError as e:
        log.error("vLLM request failed for user '%s': %r", user["username"], e)
        raise HTTPException(status_code=502, detail="The model server is unavailable. Try again shortly.")
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    usage = data.get("usage") or {}
    # This log line is the request trace used in the README's measurement section.
    log.info(
        "vLLM trace: user=%s model=%s request_id=%s prompt_tokens=%s completion_tokens=%s elapsed_ms=%d",
        user["username"], data.get("model"), data.get("id"),
        usage.get("prompt_tokens"), usage.get("completion_tokens"), elapsed_ms,
    )
    return {
        "summary": data["choices"][0]["message"]["content"],
        "model": data.get("model", config.VLLM_MODEL),
        "elapsed_ms": elapsed_ms,
        "usage": usage,
    }


# ---------------------------------------------------------------- reports

class ReportIn(BaseModel):
    shift_name: str = Field(min_length=1, max_length=200)
    raw_notes: str = Field(min_length=1, max_length=6000)
    summary: str = Field(min_length=1, max_length=20000)
    model: str = Field(default=config.VLLM_MODEL, max_length=200)
    elapsed_ms: int | None = None


@app.post("/api/reports", status_code=201)
def save_report(body: ReportIn, user: dict = Depends(current_user)):
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO reports (user_id, shift_name, raw_notes, summary, model, elapsed_ms)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user["id"], body.shift_name, body.raw_notes, body.summary, body.model, body.elapsed_ms),
        )
        report_id = cur.lastrowid
    log.info("User '%s' saved report %d", user["username"], report_id)
    return {"id": report_id}


@app.get("/api/reports")
def list_reports(user: dict = Depends(current_user)):
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, shift_name, created_at FROM reports WHERE user_id = ? ORDER BY id DESC",
            (user["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/reports/{report_id}")
def get_report(report_id: int, user: dict = Depends(current_user)):
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    # Ownership check on the server: someone else's report looks the same as a missing one.
    if row is None or row["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Report not found")
    return dict(row)
