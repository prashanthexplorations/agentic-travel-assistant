from collections import defaultdict, deque
import os
import secrets
import time
import traceback
import uuid
from datetime import date
from typing import Literal
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastmcp import FastMCP
from langchain_core.messages import HumanMessage, SystemMessage
import msal
from pydantic import BaseModel, Field

load_dotenv()  # Must run BEFORE importing local modules that read os.getenv()

from core.audit import _hash_text, log_audit_event
from core.guardrails import check_input_guardrails, check_output_guardrails
from mcp_servers.invoice_client import dispatch_invoice_via_mcp
from mcp_servers.jira_client import escalate_rejection_via_mcp
from orchestration.maf_graph import build_app
from telemetry import init_telemetry
from tools.booking_tools import (
    BOOKINGS_PATH,
    PENDING_PATH,
    _load_json_list,
    _save_json_list,
    execute_approved_booking,
    reset_current_user_id,
    set_current_user_id,
)
from tools.enterprise_tools import (
    create_servicenow_ticket,
    get_employee_profile,
    list_servicenow_tickets,
    post_erp_pre_encumbrance,
    update_servicenow_ticket,
)
from tools.policy_rag_tools import search_travel_policy
from tools.speech_tools import rephrase_spoken_prompt, transcribe_indian_audio

tracer = init_telemetry("travel-leisure-concierge")

TENANT_ID = os.getenv("ENTRA_TENANT_ID", "")
CLIENT_ID = os.getenv("ENTRA_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("ENTRA_CLIENT_SECRET", "")
REDIRECT_URI = os.getenv("ENTRA_REDIRECT_URI", "http://localhost:8000/auth/callback")
STREAMLIT_URL = os.getenv("STREAMLIT_APP_URL", "http://localhost:8501")
IDLE_TIMEOUT_SECONDS = int(os.getenv("SESSION_IDLE_TIMEOUT_SECONDS", "900"))

ENV = os.getenv("APP_ENV", "dev").lower()
IS_PROD = ENV == "prod"
COOKIE_SECURE = IS_PROD or os.getenv("COOKIE_SECURE", "false").lower() == "true"
ENFORCE_CSRF = IS_PROD or os.getenv("ENFORCE_CSRF", "false").lower() == "true"

# Scoped demo identity for anonymous Copilot Studio MCP PoC calls
MCP_DEMO_USER_OID = os.getenv("MCP_DEMO_USER_OID", "copilot-studio-demo")
MCP_DEMO_USER_EMAIL = os.getenv("MCP_DEMO_USER_EMAIL", "demo.user@example.com")

# Sliding-window rate limit for /chat (prevents runaway LLM cost / abuse)
RATE_LIMIT_MAX_REQUESTS = int(os.getenv("CHAT_RATE_LIMIT_MAX", "20"))
RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("CHAT_RATE_LIMIT_WINDOW_SECONDS", "60"))
_CHAT_TIMESTAMPS: dict[str, deque[float]] = defaultdict(deque)

# Daily per-user prompt character budget (cost / denial-of-wallet guardrail)
DAILY_CHAR_BUDGET = int(os.getenv("CHAT_DAILY_CHAR_BUDGET", "50000"))
_DAILY_CHAR_USAGE: dict[tuple[str, str], int] = defaultdict(int)

# Max uploaded audio clip size (2 MB ~ 30–60s WAV)
MAX_AUDIO_BYTES = 2 * 1024 * 1024

mcp = FastMCP("BusinessTravelMCP")
mcp_app = mcp.http_app(path="/", stateless_http=True)

app = FastAPI(
    title="Travel Concierge API (Entra ID BFF)",
    docs_url=None if IS_PROD else "/docs",
    redoc_url=None if IS_PROD else "/redoc",
    openapi_url=None if IS_PROD else "/openapi.json",
    lifespan=mcp_app.lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[STREAMLIT_URL],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token", "X-Front-Door-Channel"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if IS_PROD:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


graph = build_app()

AUTHORITY = f"https://login.microsoftonline.com/{TENANT_ID}"
SCOPES = ["User.Read", "Mail.Send"]

msal_app = msal.ConfidentialClientApplication(
    CLIENT_ID,
    authority=AUTHORITY,
    client_credential=CLIENT_SECRET,
)

# Server-side stores (swap for Redis/DB in prod)
_SESSIONS: dict[str, dict] = {}
_PENDING_BY_USER: dict[str, list[dict]] = {}
_OAUTH_STATES: set[str] = set()


def _client_ip(request: Request | None) -> str:
    if not request:
        return ""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else ""


def _get_session_user(request: Request, touch: bool = True) -> dict:
    session_id = request.cookies.get("session_id")
    if not session_id or session_id not in _SESSIONS:
        raise HTTPException(status_code=401, detail="Not authenticated. Please sign in.")

    user = _SESSIONS[session_id]
    now = time.time()
    last_active = user.get("last_active", now)

    if user.get("active_requests", 0) == 0 and (now - last_active > IDLE_TIMEOUT_SECONDS):
        _SESSIONS.pop(session_id, None)
        log_audit_event(
            event_type="auth.session.expired",
            outcome="denied",
            actor_oid=user.get("oid", "unknown"),
            actor_email=user.get("email", ""),
            request_ip=_client_ip(request),
        )
        raise HTTPException(
            status_code=401,
            detail="Session expired due to inactivity. Please sign in again.",
        )

    if touch:
        user["last_active"] = now

    return user


def _verify_csrf(request: Request, user: dict) -> None:
    """Require matching X-CSRF-Token header on state-changing requests."""
    if not ENFORCE_CSRF:
        return
    header_token = request.headers.get("X-CSRF-Token", "")
    session_token = user.get("csrf_token", "")
    if not session_token or not secrets.compare_digest(header_token, session_token):
        log_audit_event(
            event_type="csrf.denied",
            outcome="denied",
            actor_oid=user.get("oid", "unknown"),
            actor_email=user.get("email", ""),
            request_ip=_client_ip(request),
            details={"path": request.url.path},
        )
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")


def _check_rate_limit(request: Request, user: dict) -> None:
    """Enforce a per-user sliding-window rate limit on /chat."""
    user_oid = user["oid"]
    now = time.time()
    bucket = _CHAT_TIMESTAMPS[user_oid]
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX_REQUESTS:
        retry_after = max(1, int(RATE_LIMIT_WINDOW_SECONDS - (now - bucket[0])))
        log_audit_event(
            event_type="rate_limit.exceeded",
            outcome="denied",
            actor_oid=user_oid,
            actor_email=user.get("email", ""),
            request_ip=_client_ip(request),
            details={"path": request.url.path, "retry_after_seconds": retry_after},
        )
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded. Try again in {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )
    bucket.append(now)


def _check_daily_char_budget(request: Request, user: dict, prompt_len: int) -> None:
    """Enforce a simple per-user daily prompt character budget."""
    key = (user["oid"], date.today().isoformat())
    used = _DAILY_CHAR_USAGE[key]
    if used + prompt_len > DAILY_CHAR_BUDGET:
        log_audit_event(
            event_type="quota.exceeded",
            outcome="denied",
            actor_oid=user["oid"],
            actor_email=user.get("email", ""),
            request_ip=_client_ip(request),
            details={"used_chars": used, "budget_chars": DAILY_CHAR_BUDGET},
        )
        raise HTTPException(
            status_code=429,
            detail="Daily usage budget exceeded. Please try again tomorrow.",
        )
    _DAILY_CHAR_USAGE[key] = used + prompt_len


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/auth/login")
def login():
    state = secrets.token_urlsafe(16)
    _OAUTH_STATES.add(state)
    auth_url = msal_app.get_authorization_request_url(
        scopes=SCOPES,
        state=state,
        redirect_uri=REDIRECT_URI,
    )
    return RedirectResponse(auth_url)


@app.get("/auth/callback")
def auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
):
    ip = _client_ip(request)
    if error or not code:
        log_audit_event(
            event_type="auth.login.failed",
            outcome="denied",
            request_ip=ip,
            details={"reason": error or "missing_code"},
        )
        raise HTTPException(status_code=400, detail="Authentication failed or was cancelled.")
    if not state or state not in _OAUTH_STATES:
        log_audit_event(
            event_type="auth.login.failed",
            outcome="denied",
            request_ip=ip,
            details={"reason": "invalid_oauth_state"},
        )
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state.")
    _OAUTH_STATES.discard(state)

    result = msal_app.acquire_token_by_authorization_code(
        code,
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
    )
    if "id_token_claims" not in result:
        log_audit_event(
            event_type="auth.login.failed",
            outcome="denied",
            request_ip=ip,
            details={"reason": result.get("error", "token_exchange_failed")},
        )
        raise HTTPException(status_code=401, detail="Login failed.")

    claims = result["id_token_claims"]
    session_id = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    oid = claims.get("oid", "unknown")
    email = claims.get("preferred_username", "")
    roles = claims.get("roles", [])

    _SESSIONS[session_id] = {
        "oid": oid,
        "name": claims.get("name", "User"),
        "email": email,
        "roles": roles,
        # JWT stays strictly server-side here:
        "access_token": result.get("access_token"),
        "csrf_token": csrf_token,
        "last_active": time.time(),
        "active_requests": 0,
    }

    log_audit_event(
        event_type="auth.login.success",
        outcome="success",
        actor_oid=oid,
        actor_email=email,
        request_ip=ip,
        details={"roles": roles},
    )

    # Keep ?sid= in dev for Streamlit cross-port local sessions; drop it in prod
    redirect_url = STREAMLIT_URL if IS_PROD else f"{STREAMLIT_URL}?sid={session_id}"
    redirect = RedirectResponse(url=redirect_url)
    redirect.set_cookie(
        key="session_id",
        value=session_id,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    # Non-HttpOnly cookie so the frontend can read and echo it in the X-CSRF-Token header
    redirect.set_cookie(
        key="csrf_token",
        value=csrf_token,
        httponly=False,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    return redirect


@app.get("/auth/me")
def me(request: Request):
    # Do not extend idle timer on passive polling calls to /auth/me
    user = _get_session_user(request, touch=False)
    if user.get("active_requests", 0) > 0:
        remaining = IDLE_TIMEOUT_SECONDS
    else:
        elapsed = time.time() - user.get("last_active", time.time())
        remaining = max(0, int(IDLE_TIMEOUT_SECONDS - elapsed))

    # Never return access_token to the UI
    return {
        "oid": user["oid"],
        "name": user["name"],
        "email": user["email"],
        "roles": user["roles"],
        "expires_in_seconds": remaining,
    }


@app.post("/auth/logout")
def logout(request: Request):
    session_id = request.cookies.get("session_id")
    if session_id and session_id in _SESSIONS:
        user = _SESSIONS[session_id]
        _verify_csrf(request, user)
        _SESSIONS.pop(session_id, None)
        log_audit_event(
            event_type="auth.logout",
            outcome="success",
            actor_oid=user.get("oid", "unknown"),
            actor_email=user.get("email", ""),
            request_ip=_client_ip(request),
        )
    resp = JSONResponse({"status": "logged_out"})
    resp.delete_cookie("session_id")
    resp.delete_cookie("csrf_token")
    return resp


@app.post("/auth/keepalive")
def keepalive(request: Request):
    """Explicitly extend the server-side idle session on user activity or 'Stay signed in'."""
    user = _get_session_user(request, touch=True)
    _verify_csrf(request, user)
    return {
        "status": "extended",
        "expires_in_seconds": IDLE_TIMEOUT_SECONDS,
        "oid": user["oid"],
    }


class ChatRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000)
    thread_id: str | None = None


class DecisionRequest(BaseModel):
    action: str
    reason: str | None = None


class TravelPlanRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    thread_id: str | None = None
    channel: Literal["copilot_studio", "moveworks", "streamlit"] = "copilot_studio"


class TravelDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str | None = None
    channel: Literal["copilot_studio", "moveworks", "streamlit"] = "copilot_studio"


@app.post("/chat")
def chat(req: ChatRequest, request: Request):
    ip = _client_ip(request)
    user = _get_session_user(request)
    _verify_csrf(request, user)

    thread_suffix = req.thread_id or uuid.uuid4().hex[:8]
    thread_id = f"{user['oid']}-{thread_suffix}"

    with tracer.start_as_current_span("chat.request") as chat_span:
        chat_span.set_attribute("session.thread_id", thread_id)
        chat_span.set_attribute("auth.oid", user["oid"])
        chat_span.set_attribute("auth.roles", ",".join(user.get("roles", [])))
        chat_span.set_attribute("prompt.char_count", len(req.prompt))

        if not any(r in user["roles"] for r in ("Traveler", "Approver")):
            chat_span.set_attribute("auth.status", 403)
            log_audit_event(
                event_type="authz.denied",
                outcome="denied",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={"path": "/chat", "role_required": ["Traveler", "Approver"]},
            )
            raise HTTPException(status_code=403, detail="Requires Traveler or Approver role.")

        _check_rate_limit(request, user)
        _check_daily_char_budget(request, user, len(req.prompt))

        with tracer.start_as_current_span("guardrails.input") as in_span:
            guard = check_input_guardrails(req.prompt)
            in_span.set_attribute("guardrail.passed", bool(guard.passed))
            in_span.set_attribute("guardrail.injection_blocked", not guard.passed)
            in_span.set_attribute("prompt_sha256", _hash_text(req.prompt))
            if not guard.passed:
                in_span.set_attribute("guardrail.reason", str(guard.reason or ""))
                in_span.add_event("guardrail.blocked", {"reason": str(guard.reason or "")})
                chat_span.set_attribute("guardrail.blocked", True)
                log_audit_event(
                    event_type="guardrail.blocked",
                    outcome="blocked",
                    actor_oid=user["oid"],
                    actor_email=user["email"],
                    request_ip=ip,
                    details={
                        "reason": guard.reason,
                        "prompt_sha256": _hash_text(req.prompt),
                    },
                )
                return {"blocked": True, "reason": guard.reason, "answer": "", "pending_bookings": []}

        today_str = date.today().strftime("%B %d, %Y")
        runtime_context = SystemMessage(
            content=(
                f"Today's date is {today_str}. "
                "When a user gives a day/month without a year (e.g., '10th Jan'), "
                "always assume the next upcoming occurrence of that date. "
                "Do NOT call book_transport unless the user has explicitly stated their departure/origin city. "
                "If the origin city is missing, stop and ask the user which city they are departing from. "
                "Once the origin city AND destination (city or state/region) are provided, do NOT stall "
                "with clarifying questions—complete BOTH the plan and the pending booking proposals in one turn:\n"
                "1. If no start date is given, default to ~30 days from today and note it as an assumption.\n"
                "2. If a state/region is given without specific cities, propose a standard multi-city "
                "circuit and note it as a recommended draft.\n"
                "3. If guests/adults are given without a room count, default to ceil(guests / 2) rooms.\n"
                "4. If no budget tier is given, default to a mid-range affordable tier.\n"
                "5. Booking coverage (works for any single-city or multi-city trip):\n"
                "   - Call book_hotel once for EACH city stay in the itinerary (default to ceil(guests / 2) rooms if unspecified).\n"
                "   - Call book_transport for EACH leg in order: origin → first city, every intercity transfer between consecutive cities, and last city → origin.\n"
                "   - Every intercity transfer between consecutive cities in the itinerary (e.g., road/cab/coach, train, or connecting flight) "
                "MUST have its own separate book_transport(...) tool call with explicit origin, destination, departure_date, mode, and passengers. "
                "Do NOT leave intercity transfers as text-only recommendations.\n"
                "   - For a round-trip between the SAME two cities, make ONE call with return_date set—do not create a separate one-way return call.\n"
                "   - For an open-jaw return (returning from a different city than the first arrival city), make separate one-way calls for outbound and return.\n"
                "6. Before finalizing your response, verify you included: day-by-day itinerary, "
                "dining options, typical seasonal weather (clearly marked as a historical average, not live), "
                "and an INR budget breakdown table (per person & total)."
            )
        )

        # Snapshot booking_refs that already existed before this turn
        before_refs = {
            p.get("booking_ref")
            for p in _load_json_list(PENDING_PATH)
            if p.get("booking_ref")
        }

        token = set_current_user_id(user["oid"])
        user["active_requests"] = user.get("active_requests", 0) + 1
        try:
            with tracer.start_as_current_span("graph.invoke") as graph_span:
                graph_span.set_attribute("session.thread_id", thread_id)
                result = graph.invoke(
                    {
                        "messages": [runtime_context, HumanMessage(content=req.prompt)],
                        "domain_notes": {},
                        "pending_bookings": [],
                        "trace": [],
                        "step_count": 0,
                    },
                    config={"configurable": {"thread_id": thread_id}},
                )
                graph_span.set_attribute("trace.step_count", len(result.get("trace", [])))
        except Exception as exc:
            traceback.print_exc()
            chat_span.set_attribute("error.type", type(exc).__name__)
            log_audit_event(
                event_type="chat.error",
                outcome="error",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={"error_type": type(exc).__name__, "prompt_sha256": _hash_text(req.prompt)},
            )
            raise HTTPException(
                status_code=500,
                detail="Unable to process request right now. Please try again.",
            ) from exc
        finally:
            reset_current_user_id(token)
            user["active_requests"] = max(0, user.get("active_requests", 1) - 1)
            user["last_active"] = time.time()

        messages = result.get("messages", [])
        answer = messages[-1].content if messages else ""
        pending = result.get("pending_bookings", [])

        # Deduplicate and keep only proposals created in THIS turn
        seen_refs: set[str] = set()
        unique_pending: list[dict] = []
        for item in pending:
            r = item.get("booking_ref")
            if not r or r in seen_refs or r in before_refs:
                continue
            seen_refs.add(r)
            unique_pending.append(item)
        pending = unique_pending

        # Output guardrail — append notice if answer falsely claims confirmation while HITL is pending
        with tracer.start_as_current_span("guardrails.output") as out_span:
            out_check = check_output_guardrails(answer, pending)
            flagged = out_check.sanitized_text != answer
            out_span.set_attribute("guardrail.output_modified", flagged)
            out_span.set_attribute("booking.pending_count", len(pending))
            answer = out_check.sanitized_text

        _PENDING_BY_USER[user["oid"]] = pending
        chat_span.set_attribute("booking.proposed_count", len(pending))

        for item in pending:
            log_audit_event(
                event_type="booking.proposed",
                outcome="success",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={
                    "booking_ref": item.get("booking_ref"),
                    "type": item.get("type"),
                    "status": item.get("status"),
                },
            )

        return {
            "answer": answer,
            "pending_bookings": pending,
            "trace": result.get("trace", []),
        }


@app.post("/chat/audio")
async def chat_audio(
    file: UploadFile,
    request: Request,
    thread_id: str | None = Form(None),
):
    ip = _client_ip(request)
    user = _get_session_user(request)
    _verify_csrf(request, user)

    with tracer.start_as_current_span("chat.audio") as audio_span:
        audio_span.set_attribute("auth.oid", user["oid"])
        if not any(r in user["roles"] for r in ("Traveler", "Approver")):
            audio_span.set_attribute("auth.status", 403)
            log_audit_event(
                event_type="authz.denied",
                outcome="denied",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={"path": "/chat/audio", "role_required": ["Traveler", "Approver"]},
            )
            raise HTTPException(status_code=403, detail="Requires Traveler or Approver role.")
        _check_rate_limit(request, user)

        audio_bytes = await file.read()
        audio_span.set_attribute("speech.audio_bytes", len(audio_bytes))
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio clip too large (max 2 MB).")

        try:
            transcript, detected_lang = transcribe_indian_audio(audio_bytes)
        except Exception as exc:
            traceback.print_exc()
            audio_span.set_attribute("error.type", type(exc).__name__)
            log_audit_event(
                event_type="speech.error",
                outcome="error",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={"error_type": type(exc).__name__},
            )
            raise HTTPException(status_code=500, detail="Speech transcription failed.") from exc

        if not transcript.strip():
            raise HTTPException(status_code=400, detail="Could not transcribe audio. Please try again.")

        raw_transcript = transcript.strip()
        rephrased_prompt = rephrase_spoken_prompt(raw_transcript, detected_lang)
        audio_span.set_attribute("speech.detected_language", detected_lang)

        log_audit_event(
            event_type="speech.transcribed",
            outcome="success",
            actor_oid=user["oid"],
            actor_email=user["email"],
            request_ip=ip,
            details={
                "detected_language": detected_lang,
                "prompt_sha256": _hash_text(rephrased_prompt),
            },
        )

        # Reuse the exact same guardrails, daily budget, LangGraph, and audit pipeline as /chat
        result = chat(ChatRequest(prompt=rephrased_prompt[:2000], thread_id=thread_id), request)
        result["raw_transcript"] = raw_transcript
        result["transcript"] = rephrased_prompt
        result["detected_language"] = detected_lang
        return result


@app.post("/bookings/{booking_ref}/decision")
def decide_booking(booking_ref: str, req: DecisionRequest, request: Request):
    ip = _client_ip(request)
    user = _get_session_user(request)
    _verify_csrf(request, user)

    with tracer.start_as_current_span("hitl.decision") as hitl_span:
        hitl_span.set_attribute("booking.ref", booking_ref)
        hitl_span.set_attribute("auth.oid", user["oid"])
        hitl_span.set_attribute("auth.roles", ",".join(user.get("roles", [])))
        hitl_span.set_attribute("hitl.requested_action", req.action)

        if "Approver" not in user["roles"]:
            hitl_span.set_attribute("auth.status", 403)
            log_audit_event(
                event_type="authz.denied",
                outcome="denied",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={"path": f"/bookings/{booking_ref}/decision", "role_required": ["Approver"]},
            )
            raise HTTPException(status_code=403, detail="Requires Approver role.")

        pending = _PENDING_BY_USER.get(user["oid"], [])
        match = next((b for b in pending if b.get("booking_ref") == booking_ref), None)
        if not match:
            hitl_span.set_attribute("hitl.decision", "not_found")
            return {"status": "not_found", "booking_ref": booking_ref}

        if req.action == "approve":
            try:
                confirmed = execute_approved_booking(
                    booking_ref=booking_ref,
                    approved_by=user["oid"],
                )
            except PermissionError as exc:
                hitl_span.set_attribute("auth.status", 403)
                log_audit_event(
                    event_type="authz.denied",
                    outcome="denied",
                    actor_oid=user["oid"],
                    actor_email=user["email"],
                    request_ip=ip,
                    details={"booking_ref": booking_ref, "reason": "ownership_mismatch"},
                )
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except ValueError as exc:
                hitl_span.set_attribute("auth.status", 404)
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            _PENDING_BY_USER[user["oid"]] = [
                b for b in pending if b.get("booking_ref") != booking_ref
            ]
            hitl_span.set_attribute("hitl.decision", "approved")
            log_audit_event(
                event_type="booking.approved",
                outcome="success",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={"booking_ref": confirmed.get("booking_ref", booking_ref)},
            )

            # Dispatch invoice via MCP server strictly server-side after HITL approval
            invoice_status = "skipped"
            access_token = user.get("access_token")
            if access_token and user.get("email"):
                try:
                    dispatch_invoice_via_mcp(
                        access_token=access_token,
                        recipient_email=user["email"],
                        booking=confirmed,
                        approved_by_email=user["email"],
                    )
                    invoice_status = "sent"
                    log_audit_event(
                        event_type="invoice.emailed",
                        outcome="success",
                        actor_oid=user["oid"],
                        actor_email=user["email"],
                        request_ip=ip,
                        details={"booking_ref": confirmed.get("booking_ref", booking_ref)},
                    )
                except Exception as mail_exc:
                    invoice_status = f"failed: {type(mail_exc).__name__}"
                    log_audit_event(
                        event_type="invoice.emailed",
                        outcome="error",
                        actor_oid=user["oid"],
                        actor_email=user["email"],
                        request_ip=ip,
                        details={
                            "booking_ref": confirmed.get("booking_ref", booking_ref),
                            "error_type": type(mail_exc).__name__,
                        },
                    )

            hitl_span.set_attribute("invoice.email_status", invoice_status)
            return {
                "status": confirmed.get("status", "approved"),
                "booking_ref": confirmed.get("booking_ref", booking_ref),
                "decided_by": user["email"],
                "decided_by_oid": user["oid"],
                "invoice_email_status": invoice_status,
            }

        _PENDING_BY_USER[user["oid"]] = [
            b for b in pending if b.get("booking_ref") != booking_ref
        ]
        hitl_span.set_attribute("hitl.decision", "rejected")
        if req.reason:
            hitl_span.set_attribute("hitl.rejection_reason", req.reason)
        log_audit_event(
            event_type="booking.rejected",
            outcome="success",
            actor_oid=user["oid"],
            actor_email=user["email"],
            request_ip=ip,
            details={"booking_ref": booking_ref},
        )

        # Escalate rejected booking via Jira MCP server strictly server-side
        jira_result = None
        try:
            jira_result = escalate_rejection_via_mcp(
                booking=match,
                rejected_by_email=user["email"],
                reason=req.reason or "Rejected by Approver during HITL review",
            )
            if jira_result and jira_result.get("ticket_key"):
                hitl_span.set_attribute("hitl.jira_key", jira_result["ticket_key"])
            log_audit_event(
                event_type="jira.ticket_created",
                outcome="success",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={
                    "booking_ref": booking_ref,
                    "ticket_key": jira_result.get("ticket_key"),
                    "mode": jira_result.get("mode"),
                },
            )
        except Exception as jira_exc:
            jira_result = {"status": "error", "error_type": type(jira_exc).__name__}
            log_audit_event(
                event_type="jira.ticket_created",
                outcome="error",
                actor_oid=user["oid"],
                actor_email=user["email"],
                request_ip=ip,
                details={
                    "booking_ref": booking_ref,
                    "error_type": type(jira_exc).__name__,
                },
            )

        return {
            "status": "rejected",
            "booking_ref": booking_ref,
            "decided_by": user["email"],
            "decided_by_oid": user["oid"],
            "jira_ticket": jira_result,
        }


@app.post("/bookings/reset")
def reset_bookings(request: Request):
    ip = _client_ip(request)
    if IS_PROD:
        raise HTTPException(status_code=403, detail="Reset endpoint is disabled in production.")

    user = _get_session_user(request)
    _verify_csrf(request, user)
    if "Approver" not in user["roles"]:
        log_audit_event(
            event_type="authz.denied",
            outcome="denied",
            actor_oid=user["oid"],
            actor_email=user["email"],
            request_ip=ip,
            details={"path": "/bookings/reset", "role_required": ["Approver"]},
        )
        raise HTTPException(status_code=403, detail="Requires Approver role.")

    oid = user["oid"]
    _PENDING_BY_USER[oid] = []

    for path in (BOOKINGS_PATH, PENDING_PATH):
        records = _load_json_list(path)
        remaining = [r for r in records if r.get("created_by") not in (None, oid)]
        _save_json_list(path, remaining)

    log_audit_event(
        event_type="bookings.reset",
        outcome="success",
        actor_oid=oid,
        actor_email=user["email"],
        request_ip=ip,
        details={"scope": "current_user"},
    )
    return {"status": "reset", "cleared_by": user["email"], "scope": "current_user"}


# ---------------------------------------------------------------------------
# Versioned dual-front-door contract (Copilot Studio + Moveworks via APIM)
# ---------------------------------------------------------------------------

@app.post("/v1/travel/plan")
def v1_travel_plan(req: TravelPlanRequest, request: Request):
    user = _get_session_user(request)
    channel = request.headers.get("X-Front-Door-Channel") or req.channel
    thread_id = req.thread_id or uuid.uuid4().hex[:8]

    with tracer.start_as_current_span("v1.travel.plan") as span:
        span.set_attribute("front_door.channel", channel)
        span.set_attribute("auth.oid", user["oid"])

        result = chat(ChatRequest(prompt=req.message, thread_id=thread_id), request)
        if result.get("blocked"):
            raise HTTPException(status_code=400, detail=result.get("reason", "Blocked by guardrail."))

        profile = get_employee_profile(user["oid"])
        pending = result.get("pending_bookings", [])
        tickets = []
        for item in pending:
            total_inr = int(
                item.get("total_fare_inr")
                if item.get("type") == "transport"
                else item.get("total_cost_inr", 0)
            )
            tickets.append(
                create_servicenow_ticket(
                    booking_ref=item["booking_ref"],
                    booking_type=item.get("type", "transport"),
                    total_inr=total_inr,
                    requested_by=user["oid"],
                    channel=channel,
                )
            )

        return {
            "thread_id": thread_id,
            "channel": channel,
            "answer": result.get("answer", ""),
            "pending_bookings": pending,
            "servicenow_tickets": tickets,
            "cost_center": profile.get("cost_center"),
            "travel_band": profile.get("travel_band"),
        }


@app.post("/v1/travel/bookings/{booking_ref}/decision")
def v1_travel_decision(booking_ref: str, req: TravelDecisionRequest, request: Request):
    user = _get_session_user(request)
    channel = request.headers.get("X-Front-Door-Channel") or req.channel

    with tracer.start_as_current_span("v1.travel.decision") as span:
        span.set_attribute("front_door.channel", channel)
        span.set_attribute("booking.ref", booking_ref)

        res = decide_booking(
            booking_ref=booking_ref,
            req=DecisionRequest(action=req.decision, reason=req.reason),
            request=request,
        )
        if res.get("status") == "not_found":
            raise HTTPException(status_code=404, detail=f"Pending proposal {booking_ref} not found.")

        snow_status = "APPROVED" if req.decision == "approve" else "REJECTED"
        snow_ticket = update_servicenow_ticket(
            booking_ref=booking_ref,
            status=snow_status,
            actor_oid=user["oid"],
            reason=req.reason or "",
        )

        erp_entry_id = None
        if req.decision == "approve":
            confirmed_records = _load_json_list(BOOKINGS_PATH)
            confirmed = next((r for r in confirmed_records if r.get("booking_ref") == booking_ref), None)
            if confirmed:
                erp_entry = post_erp_pre_encumbrance(confirmed, approved_by=user["oid"])
                erp_entry_id = erp_entry.get("entry_id")

        return {
            "booking_ref": booking_ref,
            "status": res.get("status"),
            "servicenow_ticket_id": snow_ticket.get("ticket_id") if snow_ticket else None,
            "erp_entry_id": erp_entry_id,
            "booking": res,
        }


@app.get("/v1/travel/bookings")
def v1_travel_bookings(request: Request):
    user = _get_session_user(request)
    oid = user["oid"]

    with tracer.start_as_current_span("v1.travel.bookings") as span:
        span.set_attribute("auth.oid", oid)
        pending = [
            p for p in _load_json_list(PENDING_PATH)
            if p.get("created_by") in (None, "local-user", oid)
        ]
        confirmed = [
            c for c in _load_json_list(BOOKINGS_PATH)
            if c.get("created_by") in (None, "local-user", oid)
        ]
        tickets = list_servicenow_tickets(user_id=oid)
        return {
            "pending_bookings": pending,
            "confirmed_bookings": confirmed,
            "servicenow_tickets": tickets,
        }


@app.get("/v1/travel/policy")
def v1_travel_policy(q: str, top_k: int = 3, request: Request = None):
    user = _get_session_user(request)
    with tracer.start_as_current_span("v1.travel.policy") as span:
        span.set_attribute("auth.oid", user["oid"])
        return search_travel_policy.invoke({"question": q, "top_k": top_k})


# ---------------------------------------------------------------------------
# Streamable HTTP MCP Server for Copilot Studio (/mcp)
# ---------------------------------------------------------------------------

@mcp.tool()
def planBusinessTravel(
    message: str,
    thread_id: str | None = None,
    channel: str = "copilot_studio",
) -> dict:
    """Plan a business trip in INR via the governed LangGraph/MAF orchestrator, check travel-band policy caps, and create ServiceNow RITM tickets."""
    t0 = time.perf_counter()
    print(f"[MCP] planBusinessTravel START at {time.strftime('%H:%M:%S')}", flush=True)
    oid = MCP_DEMO_USER_OID
    email = MCP_DEMO_USER_EMAIL
    resolved_thread = f"{oid}-{thread_id or uuid.uuid4().hex[:8]}"

    with tracer.start_as_current_span("mcp.planBusinessTravel") as span:
        span.set_attribute("front_door.channel", channel)
        span.set_attribute("auth.oid", oid)
        span.set_attribute("session.thread_id", resolved_thread)

        guard = check_input_guardrails(message)
        if not guard.passed:
            return {"blocked": True, "reason": guard.reason, "answer": "", "pending_bookings": []}

        today_str = date.today().strftime("%B %d, %Y")
        runtime_context = SystemMessage(
            content=(
                f"Today's date is {today_str}. "
                "When a user gives a day/month without a year (e.g., '10th Jan'), "
                "always assume the next upcoming occurrence of that date. "
                "Do NOT call book_transport unless the user has explicitly stated their departure/origin city. "
                "If the origin city is missing, stop and ask the user which city they are departing from. "
                "Once the origin city AND destination (city or state/region) are provided, complete BOTH "
                "the plan and pending booking proposals in one turn with INR budget breakdown. "
                "Ensure book_hotel check_in/check_out dates exactly match book_transport outbound/return dates, "
                "select a single/standard room for 1 traveler, and schedule the return flight in the evening of the last day."
            )
        )

        before_refs = {
            p.get("booking_ref")
            for p in _load_json_list(PENDING_PATH)
            if p.get("booking_ref")
        }

        token = set_current_user_id(oid)
        try:
            result = graph.invoke(
                {
                    "messages": [runtime_context, HumanMessage(content=message)],
                    "domain_notes": {},
                    "pending_bookings": [],
                    "trace": [],
                    "step_count": 0,
                },
                config={"configurable": {"thread_id": resolved_thread}},
            )
        finally:
            reset_current_user_id(token)

        messages = result.get("messages", [])
        answer = messages[-1].content if messages else ""
        pending = result.get("pending_bookings", [])

        seen_refs: set[str] = set()
        unique_pending: list[dict] = []
        for item in pending:
            r = item.get("booking_ref")
            if not r or r in seen_refs or r in before_refs:
                continue
            seen_refs.add(r)
            unique_pending.append(item)
        pending = unique_pending

        out_check = check_output_guardrails(answer, pending)
        answer = out_check.sanitized_text
        _PENDING_BY_USER[oid] = pending

        profile = get_employee_profile(oid)
        tickets = []
        for item in pending:
            total_inr = int(
                item.get("total_fare_inr")
                if item.get("type") == "transport"
                else item.get("total_cost_inr", 0)
            )
            tickets.append(
                create_servicenow_ticket(
                    booking_ref=item["booking_ref"],
                    booking_type=item.get("type", "transport"),
                    total_inr=total_inr,
                    requested_by=oid,
                    channel=channel,
                )
            )

        log_audit_event(
            event_type="mcp.plan.completed",
            outcome="success",
            actor_oid=oid,
            actor_email=email,
            details={"channel": channel, "proposed_count": len(pending)},
        )

        print(f"[MCP] planBusinessTravel END in {(time.perf_counter() - t0):.2f}s", flush=True)
        return {
            "thread_id": resolved_thread,
            "channel": channel,
            "answer": answer,
            "pending_bookings": pending,
            "servicenow_tickets": tickets,
            "cost_center": profile.get("cost_center"),
            "travel_band": profile.get("travel_band"),
        }


@mcp.tool()
def decideTravelBooking(
    booking_ref: str,
    decision: str,
    reason: str | None = None,
    channel: str = "copilot_studio",
) -> dict:
    """Approve or reject a pending business travel booking proposal (decision must be 'approve' or 'reject')."""
    oid = MCP_DEMO_USER_OID
    email = MCP_DEMO_USER_EMAIL

    with tracer.start_as_current_span("mcp.decideTravelBooking") as span:
        span.set_attribute("front_door.channel", channel)
        span.set_attribute("booking.ref", booking_ref)
        span.set_attribute("hitl.requested_action", decision)

        pending = _PENDING_BY_USER.get(oid, [])
        match = next((b for b in pending if b.get("booking_ref") == booking_ref), None)
        if not match:
            all_pending = _load_json_list(PENDING_PATH)
            match = next((b for b in all_pending if b.get("booking_ref") == booking_ref), None)
        if not match:
            return {"status": "not_found", "booking_ref": booking_ref}

        if decision == "approve":
            confirmed = execute_approved_booking(booking_ref=booking_ref, approved_by=oid)
            _PENDING_BY_USER[oid] = [b for b in pending if b.get("booking_ref") != booking_ref]
            snow_ticket = update_servicenow_ticket(
                booking_ref=booking_ref,
                status="APPROVED",
                actor_oid=oid,
                reason=reason or "",
            )
            erp_entry = post_erp_pre_encumbrance(confirmed, approved_by=oid)
            log_audit_event(
                event_type="booking.approved",
                outcome="success",
                actor_oid=oid,
                actor_email=email,
                details={"booking_ref": booking_ref, "channel": channel},
            )

            # Reuse existing invoice MCP server (same path as /bookings/{ref}/decision)
            invoice_status = "skipped"
            if email:
                try:
                    token_result = msal_app.acquire_token_for_client(
                        scopes=["https://graph.microsoft.com/.default"]
                    )
                    app_token = token_result.get("access_token")
                    if not app_token:
                        raise RuntimeError(
                            token_result.get("error_description")
                            or token_result.get("error")
                            or "No access token returned"
                        )
                    dispatch_invoice_via_mcp(
                        access_token=app_token,
                        recipient_email=email,
                        booking=confirmed,
                        approved_by_email=email,
                        sender_mailbox=os.getenv("GRAPH_SENDER_MAILBOX", email),
                    )
                    invoice_status = "sent"
                    log_audit_event(
                        event_type="invoice.emailed",
                        outcome="success",
                        actor_oid=oid,
                        actor_email=email,
                        details={"booking_ref": booking_ref, "channel": channel},
                    )
                except Exception as mail_exc:
                    invoice_status = f"failed: {type(mail_exc).__name__}"
                    log_audit_event(
                        event_type="invoice.emailed",
                        outcome="error",
                        actor_oid=oid,
                        actor_email=email,
                        details={
                            "booking_ref": booking_ref,
                            "channel": channel,
                            "error_type": type(mail_exc).__name__,
                        },
                    )

            span.set_attribute("invoice.email_status", invoice_status)
            return {
                "booking_ref": booking_ref,
                "status": confirmed.get("status", "approved"),
                "servicenow_ticket_id": snow_ticket.get("ticket_id") if snow_ticket else None,
                "erp_entry_id": erp_entry.get("entry_id") if erp_entry else None,
                "decided_by": email,
                "invoice_email_status": invoice_status,
            }

        _PENDING_BY_USER[oid] = [b for b in pending if b.get("booking_ref") != booking_ref]
        # Remove rejected booking from persistent pending_bookings.json
        all_pending = _load_json_list(PENDING_PATH)
        remaining_pending = [b for b in all_pending if b.get("booking_ref") != booking_ref]
        _save_json_list(PENDING_PATH, remaining_pending)
        snow_ticket = update_servicenow_ticket(
            booking_ref=booking_ref,
            status="REJECTED",
            actor_oid=oid,
            reason=reason or "Rejected via Copilot Studio HITL",
        )
        jira_result = None
        try:
            jira_result = escalate_rejection_via_mcp(
                booking=match,
                rejected_by_email=email,
                reason=reason or "Rejected via Copilot Studio HITL",
            )
        except Exception as jira_exc:
            jira_result = {"status": "error", "error_type": type(jira_exc).__name__}

        log_audit_event(
            event_type="booking.rejected",
            outcome="success",
            actor_oid=oid,
            actor_email=email,
            details={"booking_ref": booking_ref, "channel": channel},
        )
        return {
            "booking_ref": booking_ref,
            "status": "rejected",
            "servicenow_ticket_id": snow_ticket.get("ticket_id") if snow_ticket else None,
            "jira_ticket": jira_result,
            "decided_by": email,
        }


@mcp.tool()
def listTravelBookings() -> dict:
    """Read-only lookup. Call ONLY when the user explicitly asks to view, list, or check existing/saved bookings. NEVER call for new trip planning, itineraries, budgets, or creating ServiceNow RITM tickets—use planBusinessTravel instead."""
    t0 = time.perf_counter()
    print(f"[MCP] listTravelBookings START at {time.strftime('%H:%M:%S')}", flush=True)
    oid = MCP_DEMO_USER_OID
    with tracer.start_as_current_span("mcp.listTravelBookings") as span:
        span.set_attribute("auth.oid", oid)
        pending = [
            p for p in _load_json_list(PENDING_PATH)
            if p.get("created_by") in (None, "local-user", oid)
        ]
        confirmed = [
            c for c in _load_json_list(BOOKINGS_PATH)
            if c.get("created_by") in (None, "local-user", oid)
        ]
        tickets = list_servicenow_tickets(user_id=oid)
        print(f"[MCP] listTravelBookings END in {(time.perf_counter() - t0)*1000:.1f}ms", flush=True)
        return {
            "pending_bookings": pending,
            "confirmed_bookings": confirmed,
            "servicenow_tickets": tickets,
        }


@mcp.tool()
def searchTravelPolicy(
    question: str,
    top_k: int = 3,
    channel: str = "copilot_studio",
) -> dict:
    """Search employee corporate travel policy PDFs (visas, passport validity, duty of care, receipts, tipping, client entertainment, exceptions/SLAs) stored in Azure Blob Storage via Azure AI Search."""
    oid = MCP_DEMO_USER_OID
    email = MCP_DEMO_USER_EMAIL

    with tracer.start_as_current_span("mcp.searchTravelPolicy") as span:
        span.set_attribute("front_door.channel", channel)
        span.set_attribute("auth.oid", oid)
        span.set_attribute("rag.top_k", top_k)

        guard = check_input_guardrails(question)
        if not guard.passed:
            return {"blocked": True, "reason": guard.reason, "citations": []}

        result = search_travel_policy.invoke({"question": question, "top_k": top_k})
        citations = result.get("citations", [])
        span.set_attribute("rag.citation_count", len(citations))

        log_audit_event(
            event_type="mcp.policy.searched",
            outcome="success",
            actor_oid=oid,
            actor_email=email,
            details={
                "channel": channel,
                "citation_count": len(citations),
                "documents": list({c.get("document") for c in citations if c.get("document")}),
            },
        )
        return result


# Mount Streamable HTTP MCP server at /mcp
app.mount("/mcp", mcp_app)