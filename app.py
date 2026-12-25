import json
import uuid
import requests
import streamlit as st
import streamlit.components.v1 as components

API_BASE_URL = "http://localhost:8000"

st.set_page_config(
    page_title="Employee Business-Travel Assistant",
    page_icon="✈️",
    layout="wide",
)

# --- Custom Production UI Styling ---
st.markdown(
    """
    <style>
      /* Clean page container */
      .block-container { padding-top: 1.5rem; padding-bottom: 5rem; max-width: 1100px; }

      /* Approval queue banner */
      .hitl-banner {
        display: flex; align-items: center; justify-content: space-between;
        background: linear-gradient(90deg, #fff8eb 0%, #fff3d6 100%);
        border: 1px solid #f2c97d; border-radius: 12px;
        padding: 12px 18px; margin: 16px 0 14px 0;
        color: #7a4f01; font-size: 0.95rem;
      }
      .hitl-banner b { color: #5c3a00; }
      .hitl-total {
        background: #ffffff; border: 1px solid #f0d49a; border-radius: 8px;
        padding: 4px 12px; font-weight: 600; color: #5c3a00; font-size: 0.9rem;
      }

      /* Card shell */
      .booking-card {
        border: 1px solid #e5e7eb; border-radius: 14px;
        overflow: hidden; background: #ffffff;
        box-shadow: 0 2px 10px rgba(15, 23, 42, 0.05);
        margin-bottom: 6px;
      }
      .card-header {
        display: flex; justify-content: space-between; align-items: center;
        padding: 14px 20px; border-bottom: 1px solid #edf0f3;
        background: #f8fafc;
      }
      .card-header.flight { background: linear-gradient(90deg, #eff6ff 0%, #f8fafc 100%); }
      .card-header.hotel  { background: linear-gradient(90deg, #ecfdf5 0%, #f8fafc 100%); }

      .card-title { font-size: 1.15rem; font-weight: 700; color: #0f172a; margin: 0; }
      .card-subtitle { font-size: 0.82rem; color: #64748b; margin-top: 2px; }

      .status-pill {
        background: #fef3c7; color: #92400e; border: 1px solid #fcd34d;
        border-radius: 999px; padding: 4px 12px;
        font-size: 0.78rem; font-weight: 600; white-space: nowrap;
      }
      .ref-pill {
        background: #e2e8f0; color: #334155; border-radius: 6px;
        padding: 2px 8px; font-size: 0.78rem; font-weight: 600;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        margin-left: 6px;
      }

      /* Grid body */
      .card-grid {
        display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 14px; padding: 16px 20px;
      }
      .field-label {
        font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.05em;
        color: #64748b; font-weight: 600; margin-bottom: 3px;
      }
      .field-value {
        font-size: 1.05rem; font-weight: 700; color: #0f172a;
        line-height: 1.3; word-break: break-word;
      }
      .field-sub { font-size: 0.78rem; color: #64748b; margin-top: 2px; }

      /* Footer strip */
      .card-footer {
        display: flex; justify-content: space-between; align-items: center;
        flex-wrap: wrap; gap: 10px;
        padding: 12px 20px; background: #f8fafc;
        border-top: 1px dashed #cbd5e1;
      }
      .footer-meta { font-size: 0.8rem; color: #475569; line-height: 1.45; }
      .footer-price { text-align: right; }
      .price-label { font-size: 0.72rem; text-transform: uppercase; color: #64748b; font-weight: 600; }
      .price-value { font-size: 1.35rem; font-weight: 800; color: #0f172a; }
      .price-sub { font-size: 0.74rem; color: #64748b; }

      /* Front-door badge */
      .channel-badge {
        display: inline-block; padding: 3px 10px; border-radius: 999px;
        font-size: 0.76rem; font-weight: 600; margin-bottom: 8px;
      }
      .channel-copilot { background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
      .channel-moveworks { background: #ede9fe; color: #5b21b6; border: 1px solid #c4b5fd; }

      /* Keep native buttons crisp */
      div.stButton > button {
        border-radius: 10px; font-weight: 600; padding: 0.5rem 1rem;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


def _dedupe_bookings(items: list[dict]) -> list[dict]:
    """Keep only the first occurrence of each booking_ref."""
    seen: set[str] = set()
    unique: list[dict] = []
    for item in items or []:
        ref = item.get("booking_ref")
        if ref and ref in seen:
            continue
        if ref:
            seen.add(ref)
        unique.append(item)
    return unique


def _force_logout(reason: str | None = None) -> None:
    """Clear local Streamlit state and return to the sign-in screen."""
    st.session_state.clear()
    if reason:
        st.session_state["logout_reason"] = reason
    st.rerun()


# Grab session id passed back from FastAPI /auth/callback
params = st.query_params
if "sid" in params:
    st.session_state["session_id"] = params["sid"]
    st.query_params.clear()

session_id = st.session_state.get("session_id")
cookies = {"session_id": session_id} if session_id else {}

# Verify session with backend
user = None
if session_id:
    try:
        me_resp = requests.get(f"{API_BASE_URL}/auth/me", cookies=cookies, timeout=10)
        if me_resp.ok:
            user = me_resp.json()
        else:
            st.session_state.pop("session_id", None)
            if me_resp.status_code == 401:
                st.session_state["logout_reason"] = "Your session expired due to inactivity. Please sign in again."
    except requests.RequestException:
        st.error("Unable to reach backend API. Make sure FastAPI is running on port 8000.")
        st.stop()

# Unauthenticated screen — clean production sign-in
if not user:
    st.title("Employee Business-Travel Assistant")
    if st.session_state.get("logout_reason"):
        st.warning(st.session_state.pop("logout_reason"))
    st.info("Please sign in with your Microsoft account to continue.")
    st.link_button("Sign in with Microsoft", f"{API_BASE_URL}/auth/login", type="primary")
    st.stop()


# Background idle-timeout watchdog with 1-minute grace period before logout
@st.fragment(run_every="5s")
def _idle_watchdog() -> None:
    sid = st.session_state.get("session_id")
    if not sid:
        return
    try:
        resp = requests.get(f"{API_BASE_URL}/auth/me", cookies={"session_id": sid}, timeout=5)
        if not resp.ok:
            _force_logout("Your session expired due to inactivity. Please sign in again.")
            return
        remaining = int(resp.json().get("expires_in_seconds", 0))
        if remaining <= 0:
            _force_logout("Your session expired due to inactivity. Please sign in again.")
            return

        if remaining <= 60:
            st.warning(
                f"⏱️ You have been inactive. Logging out in **{remaining}s** unless you continue."
            )
            c1, c2 = st.columns(2)
            with c1:
                if st.button("Stay signed in", key="keepalive_btn", type="primary", use_container_width=True):
                    ka = requests.post(f"{API_BASE_URL}/auth/keepalive", cookies={"session_id": sid}, timeout=5)
                    if ka.ok:
                        st.rerun()
                    else:
                        _force_logout("Your session expired due to inactivity. Please sign in again.")
            with c2:
                if st.button("Sign out now", key="signout_warn_btn", use_container_width=True):
                    try:
                        requests.post(f"{API_BASE_URL}/auth/logout", cookies={"session_id": sid}, timeout=5)
                    except requests.RequestException:
                        pass
                    _force_logout()
    except requests.RequestException:
        pass


# Initialize chat, pending HITL state & stable multi-turn thread_id
if "messages" not in st.session_state:
    st.session_state.messages = []
if "pending_bookings" not in st.session_state:
    st.session_state.pending_bookings = []
if "servicenow_tickets" not in st.session_state:
    st.session_state.servicenow_tickets = {}
if "chat_thread_id" not in st.session_state:
    st.session_state["chat_thread_id"] = uuid.uuid4().hex[:12]

# Sidebar — clean identity card + Front Door switcher (zero JWT exposed)
with st.sidebar:
    st.markdown(f"### {user['name']}")
    st.caption(user["email"])
    roles_html = " ".join(
        f"<span style='background:#e0f2fe;color:#0369a1;padding:2px 8px;border-radius:999px;font-size:0.75rem;font-weight:600;margin-right:4px;'>{r}</span>"
        for r in (user.get("roles") or ["None"])
    )
    st.markdown(roles_html, unsafe_allow_html=True)

    st.divider()
    front_door_label = st.radio(
        "Front Door Channel",
        options=["Microsoft Copilot Studio (Teams)", "Moveworks (Creator Studio)"],
        index=0,
        help="Both front doors invoke the exact same governed /v1/travel/* FastAPI backend.",
    )
    active_channel = "copilot_studio" if "Copilot" in front_door_label else "moveworks"
    st.session_state["active_channel"] = active_channel

    if st.session_state.get("cost_center"):
        st.caption(
            f"**Workday Cost Center:** `{st.session_state['cost_center']}`  \n"
            f"**Travel Band:** `{st.session_state.get('travel_band', 'N/A')}`"
        )

    _idle_watchdog()
    st.markdown("")
    if st.button("Clear chat & approvals", use_container_width=True):
        requests.post(f"{API_BASE_URL}/bookings/reset", cookies=cookies, timeout=10)
        st.session_state["messages"] = []
        st.session_state["pending_bookings"] = []
        st.session_state["servicenow_tickets"] = {}
        st.session_state["chat_thread_id"] = uuid.uuid4().hex[:12]
        st.rerun()
    if st.button("Sign out", use_container_width=True):
        try:
            requests.post(f"{API_BASE_URL}/auth/logout", cookies=cookies, timeout=10)
        except requests.RequestException:
            pass
        _force_logout()

badge_cls = "channel-copilot" if active_channel == "copilot_studio" else "channel-moveworks"
badge_txt = (
    "Front Door A: Microsoft Copilot Studio → APIM → Governed FastAPI (/v1/travel/*)"
    if active_channel == "copilot_studio"
    else "Front Door B: Moveworks Creator Studio → APIM → Governed FastAPI (/v1/travel/*)"
)
st.markdown(f"<span class='channel-badge {badge_cls}'>{badge_txt}</span>", unsafe_allow_html=True)
st.title("Employee Business-Travel Assistant")

# Browser-level activity tracker: any mouse movement, click, scroll, or keypress
# sends a throttled (max once per 15s) keepalive ping to extend the server-side session.
components.html(
    f"""
    <script>
      (function() {{
        const API_URL = "{API_BASE_URL}/auth/keepalive";
        const THROTTLE_MS = 15000;
        let lastSent = 0;

        function ping() {{
          const now = Date.now();
          if (now - lastSent < THROTTLE_MS) return;
          lastSent = now;
          fetch(API_URL, {{
            method: "POST",
            credentials: "include",
            keepalive: true
          }}).catch(() => {{}});
        }}

        const events = ["mousemove", "mousedown", "keydown", "scroll", "touchstart"];
        events.forEach((evt) => {{
          window.parent.document.addEventListener(evt, ping, {{ passive: true }});
        }});
      }})();
    </script>
    """,
    height=0,
    width=0,
)


def _format_inr(amount) -> str:
    try:
        return f"₹{int(round(float(amount))):,}"
    except (TypeError, ValueError):
        return "₹0"


def _clean_text(val: str | None, fallback: str) -> str:
    if not val or str(val).strip().lower() in ("none", "null", "not specified", "n/a"):
        return fallback
    return str(val).strip()


def _item_total(prop: dict) -> float:
    return float(
        prop.get("total_fare_inr")
        or prop.get("total_cost_inr")
        or prop.get("fare_breakdown_inr", {}).get("total")
        or prop.get("rate_breakdown_inr", {}).get("total")
        or 0
    )


def _render_trace(trace: list):
    if not trace:
        return
    with st.expander("View Agent Routing & Provider Trace", expanded=False):
        for ev in trace:
            if isinstance(ev, dict):
                st.code(f"[{ev.get('node', '?')}] ({ev.get('provider', '?')}) -> {ev.get('detail', '')}")
            else:
                st.code(str(ev))


def _build_front_door_payload(prop: dict, ref: str, ticket_id: str | None, channel: str) -> dict:
    """Preview payload sent to Teams Adaptive Card (Copilot Studio) or Moveworks Creator Studio."""
    if channel == "copilot_studio":
        return {
            "type": "AdaptiveCard",
            "version": "1.5",
            "channel": "copilot_studio",
            "body": [
                {"type": "TextBlock", "text": f"Business Travel Approval — {ref}", "weight": "Bolder", "size": "Medium"},
                {"type": "FactSet", "facts": [
                    {"title": "Type", "value": str(prop.get("type", "")).title()},
                    {"title": "Total", "value": _format_inr(_item_total(prop))},
                    {"title": "ServiceNow", "value": ticket_id or "pending"},
                    {"title": "Cost Center", "value": st.session_state.get("cost_center", "CC-4100-CLOUD-AI")},
                ]},
            ],
            "actions": [
                {"type": "Action.Execute", "title": f"Approve {ref}", "data": {"decision": "approve", "booking_ref": ref}},
                {"type": "Action.Execute", "title": f"Reject {ref}", "data": {"decision": "reject", "booking_ref": ref}},
            ],
        }
    return {
        "plugin_id": "employee_business_travel_assistant",
        "channel": "moveworks",
        "action_id": "decide_travel_booking",
        "booking_ref": ref,
        "servicenow_ticket_id": ticket_id or "pending",
        "cost_center": st.session_state.get("cost_center", "CC-4100-CLOUD-AI"),
        "amount_inr": int(_item_total(prop)),
    }


def _send_chat_turn(prompt: str) -> None:
    """Shared helper for typed prompts and quick-refine buttons via /v1/travel/plan."""
    channel = st.session_state.get("active_channel", "copilot_studio")
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner(f"Planning via {channel}..."):
            try:
                r = requests.post(
                    f"{API_BASE_URL}/v1/travel/plan",
                    headers={"X-Front-Door-Channel": channel},
                    json={
                        "message": prompt,
                        "thread_id": st.session_state["chat_thread_id"],
                        "channel": channel,
                    },
                    cookies=cookies,
                    timeout=300,
                )
            except requests.RequestException as exc:
                st.error(f"Backend connection error: {exc}")
                return

        if r.status_code == 401:
            _force_logout("Your session expired due to inactivity. Please sign in again.")
        if r.status_code == 400:
            msg = f"Input blocked by guardrail: {r.json().get('detail', r.text)}"
            st.error(msg)
            st.session_state.messages.append({"role": "assistant", "content": msg})
            return
        if not r.ok:
            st.error(f"Request denied ({r.status_code}): {r.text}")
            return

        data = r.json()
        if data.get("cost_center"):
            st.session_state["cost_center"] = data["cost_center"]
        if data.get("travel_band"):
            st.session_state["travel_band"] = data["travel_band"]

        for t in data.get("servicenow_tickets", []):
            if t.get("booking_ref"):
                st.session_state.servicenow_tickets[t["booking_ref"]] = t.get("ticket_id")

        answer = data.get("answer", "")
        trace = data.get("trace", [])
        st.markdown(answer)
        _render_trace(trace)

        st.session_state.messages.append({"role": "assistant", "content": answer, "trace": trace})

        if data.get("pending_bookings"):
            st.session_state.pending_bookings = _dedupe_bookings(data["pending_bookings"])
        st.rerun()


def _render_quick_refinements(msg_idx: int) -> None:
    """One-click refine chips below the latest assistant reply; queues prompt for full-width rendering."""
    tid = st.session_state["chat_thread_id"]
    st.caption("Quick refine (applies to your current trip):")
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        if st.button("Budget tier", key=f"qr_budget_{tid}_{msg_idx}", use_container_width=True):
            st.session_state["queued_prompt"] = "Regenerate the current trip options in a Budget tier with 3-star hotels."
            st.rerun()
    with c2:
        if st.button("Luxury / 5★", key=f"qr_lux_{tid}_{msg_idx}", use_container_width=True):
            st.session_state["queued_prompt"] = "Upgrade the current trip options to 5-star heritage or luxury hotels."
            st.rerun()
    with c3:
        if st.button("Train instead of Flight", key=f"qr_train_{tid}_{msg_idx}", use_container_width=True):
            st.session_state["queued_prompt"] = "Switch intercity travel from flights to AC train options."
            st.rerun()
    with c4:
        if st.button("Generate booking proposal", key=f"qr_book_{tid}_{msg_idx}", type="primary", use_container_width=True):
            st.session_state["queued_prompt"] = "Proceed with the recommended mid-range option and create HITL booking proposals for transport and hotel."
            st.rerun()


def _render_booking_card(prop: dict, ref: str):
    b_type = prop.get("type", "booking").lower()
    snow_id = st.session_state.servicenow_tickets.get(ref)
    snow_html = f"<b>ServiceNow:</b> <code>{snow_id}</code><br/>" if snow_id else ""

    if b_type == "transport":
        mode = str(prop.get("mode", "flight")).strip().lower()
        icon = {
            "flight": "✈️",
            "train": "🚆",
            "bus": "🚌",
            "taxi": "🚕",
            "cab": "🚕",
            "road": "🚕",
        }.get(mode, "🚗")

        operator = _clean_text(prop.get("operator"), mode.title())
        service_no = _clean_text(prop.get("service_no"), "Scheduled Service")
        travel_class = _clean_text(prop.get("travel_class"), "Standard")
        baggage = _clean_text(prop.get("baggage_allowance"), "15 kg check-in / 7 kg cabin")
        baggage_html = f"<b>Baggage:</b> {baggage}<br/>" if mode == "flight" else ""
        policy = _clean_text(prop.get("cancellation_policy"), "Free cancellation up to 24 hrs before departure")
        origin = _clean_text(prop.get("origin"), "—")
        destination = _clean_text(prop.get("destination"), "—")
        dep = _clean_text(prop.get("departure_date"), "—")
        ret = _clean_text(prop.get("return_date"), "One-way")
        arrow = "⇄" if ret != "One-way" else "→"
        pax = prop.get("passengers", 1)

        breakdown = prop.get("fare_breakdown_inr", {})
        total = _item_total(prop)
        base = breakdown.get("base_fare", 0)
        taxes = breakdown.get("taxes_and_fees", 0)
        breakdown_line = f"Base {_format_inr(base)} + Taxes & Fees {_format_inr(taxes)}" if breakdown else "Includes taxes & fees"

        html = f"""
        <div class="booking-card">
          <div class="card-header flight">
            <div>
              <div class="card-title">{icon} {operator} <span class="ref-pill">{ref}</span></div>
              <div class="card-subtitle">{service_no} &nbsp;•&nbsp; {travel_class}</div>
            </div>
            <span class="status-pill">⏳ Pending Approval</span>
          </div>
          <div class="card-grid">
            <div>
              <div class="field-label">Route</div>
              <div class="field-value">{origin} {arrow} {destination}</div>
              <div class="field-sub">{"Round-trip" if ret != "One-way" else "One-way"}</div>
            </div>
            <div>
              <div class="field-label">Departure</div>
              <div class="field-value">{dep}</div>
              <div class="field-sub">Outbound</div>
            </div>
            <div>
              <div class="field-label">Return</div>
              <div class="field-value">{ret}</div>
              <div class="field-sub">{"Inbound" if ret != "One-way" else "—"}</div>
            </div>
            <div>
              <div class="field-label">Passengers</div>
              <div class="field-value">{pax} Pax</div>
              <div class="field-sub">{travel_class}</div>
            </div>
          </div>
          <div class="card-footer">
            <div class="footer-meta">
              {snow_html}{baggage_html}<b>Cancellation:</b> {policy}
            </div>
            <div class="footer-price">
              <div class="price-label">Total Fare</div>
              <div class="price-value">{_format_inr(total)}</div>
              <div class="price-sub">{breakdown_line}</div>
            </div>
          </div>
        </div>
        """
        st.markdown(html, unsafe_allow_html=True)

    elif b_type == "hotel":
        hotel_name = _clean_text(prop.get("hotel_name"), "Hotel Stay")
        city = _clean_text(prop.get("city"), "")
        room_type = _clean_text(prop.get("room_type"), "Deluxe Family Room (Breakfast Included)")
        policy = _clean_text(prop.get("cancellation_policy"), "Free cancellation up to 48 hrs prior to check-in")
        check_in = _clean_text(prop.get("check_in"), "—")
        check_out = _clean_text(prop.get("check_out"), "—")
        nights = prop.get("nights", 1)
        rooms = prop.get("rooms", 1)
        guests = prop.get("guests", 1)

        breakdown = prop.get("rate_breakdown_inr", {})
        total = _item_total(prop)
        nightly = breakdown.get("rate_per_night", 0)
        gst = breakdown.get("gst_12_pct", 0)
        breakdown_line = (
            f"{_format_inr(nightly)}/night × {rooms} rm × {nights} nt + GST {_format_inr(gst)}"
            if breakdown
            else "Includes applicable taxes"
        )

        html = f"""
        <div class="booking-card">
          <div class="card-header hotel">
            <div>
              <div class="card-title">🏨 {hotel_name} <span class="ref-pill">{ref}</span></div>
              <div class="card-subtitle">{city} &nbsp;•&nbsp; {room_type}</div>
            </div>
            <span class="status-pill">⏳ Pending Approval</span>
          </div>
          <div class="card-grid">
            <div>
              <div class="field-label">Check-in</div>
              <div class="field-value">{check_in}</div>
              <div class="field-sub">From 2:00 PM</div>
            </div>
            <div>
              <div class="field-label">Check-out</div>
              <div class="field-value">{check_out}</div>
              <div class="field-sub">By 11:00 AM</div>
            </div>
            <div>
              <div class="field-label">Stay</div>
              <div class="field-value">{nights} Nights</div>
              <div class="field-sub">{rooms} Room(s)</div>
            </div>
            <div>
              <div class="field-label">Guests</div>
              <div class="field-value">{guests} Guests</div>
              <div class="field-sub">Breakfast Included</div>
            </div>
          </div>
          <div class="card-footer">
            <div class="footer-meta">
              {snow_html}<b>Room Type:</b> {room_type}<br/>
              <b>Cancellation:</b> {policy}
            </div>
            <div class="footer-price">
              <div class="price-label">Total Stay Cost</div>
              <div class="price-value">{_format_inr(total)}</div>
              <div class="price-sub">{breakdown_line}</div>
            </div>
          </div>
        </div>
        """
        st.markdown(html, unsafe_allow_html=True)

    else:
        st.markdown(f"**{b_type.title()} Proposal — `{ref}`**")
        for k, v in prop.items():
            if k not in ("booking_ref", "type", "status", "created_at_utc"):
                st.markdown(f"- **{k.replace('_', ' ').title()}:** {v}")

    channel = st.session_state.get("active_channel", "copilot_studio")
    label = "Teams Adaptive Card JSON (Copilot Studio)" if channel == "copilot_studio" else "Moveworks Creator Studio Payload"
    with st.expander(f"Inspect {label}", expanded=False):
        st.code(json.dumps(_build_front_door_payload(prop, ref, snow_id, channel), indent=2), language="json")


# Chat History + Quick-Refine Chips on latest assistant message
total_msgs = len(st.session_state.messages)
for i, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        _render_trace(m.get("trace", []))
    if (
        i == total_msgs - 1
        and m["role"] == "assistant"
        and not st.session_state.pending_bookings
        and "Input blocked by guardrail:" not in m["content"]
    ):
        _render_quick_refinements(i)

# Run any queued quick-refine prompt at full page width (outside st.columns)
queued_prompt = st.session_state.pop("queued_prompt", None)
if queued_prompt:
    _send_chat_turn(queued_prompt)

# HITL Approval Gate (deduplicated)
st.session_state.pending_bookings = _dedupe_bookings(st.session_state.pending_bookings)
if st.session_state.pending_bookings:
    count = len(st.session_state.pending_bookings)
    grand_total = sum(_item_total(p) for p in st.session_state.pending_bookings)

    st.markdown(
        f"""
        <div class="hitl-banner">
          <div><b>Approval Required</b> — {count} pending reservation{"s" if count > 1 else ""} awaiting your decision.</div>
          <div class="hitl-total">Combined Total: {_format_inr(grand_total)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    for idx, prop in enumerate(list(st.session_state.pending_bookings)):
        ref = prop.get("booking_ref", f"ITEM-{idx}")
        _render_booking_card(prop, ref)

        reject_key = f"confirming_reject_{ref}"
        is_rejecting = st.session_state.get(reject_key, False)
        channel = st.session_state.get("active_channel", "copilot_studio")

        col1, col2, _spacer = st.columns([1.2, 1.2, 2.6])
        with col1:
            if st.button(f"✓ Approve {ref}", key=f"approve_{ref}_{idx}", type="primary", use_container_width=True):
                st.session_state.pop(reject_key, None)
                r = requests.post(
                    f"{API_BASE_URL}/v1/travel/bookings/{ref}/decision",
                    headers={"X-Front-Door-Channel": channel},
                    json={"decision": "approve", "channel": channel},
                    cookies=cookies,
                    timeout=30,
                )
                if r.status_code == 401:
                    _force_logout("Your session expired due to inactivity. Please sign in again.")
                elif r.ok:
                    res = r.json()
                    st.session_state.pending_bookings = [
                        p for p in st.session_state.pending_bookings if p.get("booking_ref") != ref
                    ]
                    msg = f"Booking **{ref}** `{res.get('status', 'approved')}` via `{channel}`."
                    if res.get("servicenow_ticket_id"):
                        msg += f" ServiceNow: `{res['servicenow_ticket_id']}`."
                    if res.get("erp_entry_id"):
                        msg += f" ERP Pre-encumbrance: `{res['erp_entry_id']}`."
                    st.session_state.messages.append({"role": "assistant", "content": msg})
                    st.rerun()
                else:
                    st.error(f"Denied ({r.status_code}): {r.text}")
        with col2:
            if st.button(f"✕ Reject {ref}", key=f"reject_{ref}_{idx}", use_container_width=True):
                st.session_state[reject_key] = True
                st.rerun()

        if is_rejecting:
            with st.container(border=True):
                reason_text = st.text_input(
                    "Rejection reason (optional)",
                    key=f"reject_reason_{ref}_{idx}",
                    placeholder="e.g., Over budget, prefer direct flight, wrong hotel tier...",
                )
                rc1, rc2, _rspacer = st.columns([1.3, 1.0, 2.7])
                with rc1:
                    if st.button(f"Confirm Reject {ref}", key=f"confirm_reject_{ref}_{idx}", type="primary", use_container_width=True):
                        payload = {"decision": "reject", "channel": channel}
                        clean_reason = reason_text.strip()
                        if clean_reason:
                            payload["reason"] = clean_reason

                        r = requests.post(
                            f"{API_BASE_URL}/v1/travel/bookings/{ref}/decision",
                            headers={"X-Front-Door-Channel": channel},
                            json=payload,
                            cookies=cookies,
                            timeout=30,
                        )
                        if r.status_code == 401:
                            _force_logout("Your session expired due to inactivity. Please sign in again.")
                        elif r.ok:
                            res = r.json()
                            st.session_state.pop(reject_key, None)
                            st.session_state.pending_bookings = [
                                p for p in st.session_state.pending_bookings if p.get("booking_ref") != ref
                            ]
                            booking_info = res.get("booking") or {}
                            jira = booking_info.get("jira_ticket") or {}
                            ticket_key = jira.get("ticket_key")
                            msg = f"Booking **{ref}** `rejected` via `{channel}`."
                            if clean_reason:
                                msg += f" Reason: *{clean_reason}*."
                            if res.get("servicenow_ticket_id"):
                                msg += f" ServiceNow: `{res['servicenow_ticket_id']}`."
                            if ticket_key:
                                msg += f" Jira ticket: `{ticket_key}`."
                            st.session_state.messages.append({"role": "assistant", "content": msg})
                            st.rerun()
                        else:
                            st.error(f"Denied ({r.status_code}): {r.text}")
                with rc2:
                    if st.button("Cancel", key=f"cancel_reject_{ref}_{idx}", use_container_width=True):
                        st.session_state.pop(reject_key, None)
                        st.rerun()

        st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

# --- Chat Input with Inline Mic (Gemini-style) ---
user_input = st.chat_input(
    "e.g., Plan and book a 4N/5D Udaipur business trip (19-23 Jan 2027, 4 adults, ex-Pune)",
    accept_audio=True,
    audio_sample_rate=16000,
)

if user_input:
    # Handle voice recording if user clicked the inline mic
    if getattr(user_input, "audio", None) is not None:
        audio_bytes = user_input.audio.read()
        with st.spinner("Transcribing & planning your trip..."):
            r = requests.post(
                f"{API_BASE_URL}/chat/audio",
                files={"file": ("voice.wav", audio_bytes, "audio/wav")},
                data={"thread_id": st.session_state["chat_thread_id"]},
                cookies=cookies,
                timeout=300,
            )
        if r.status_code == 401:
            _force_logout("Your session expired due to inactivity. Please sign in again.")
        elif not r.ok:
            st.error(f"Voice request failed ({r.status_code}): {r.text}")
            st.stop()
        else:
            data = r.json()
            rephrased = data.get("transcript", "")
            raw_spoken = data.get("raw_transcript", rephrased)
            lang = data.get("detected_language", "en-IN")

            user_display = f"🎤 {rephrased}"
            if raw_spoken and raw_spoken != rephrased:
                user_display += f'\n\n*Spoken ({lang}): "{raw_spoken}"*'

            st.session_state.messages.append(
                {"role": "user", "content": user_display}
            )
            if data.get("blocked"):
                msg = f"Input blocked by guardrail: {data.get('reason')}"
                st.session_state.messages.append({"role": "assistant", "content": msg})
            else:
                st.session_state.messages.append({
                    "role": "assistant",
                    "content": data.get("answer", ""),
                    "trace": data.get("trace", []),
                })
                if data.get("pending_bookings"):
                    st.session_state.pending_bookings = _dedupe_bookings(data["pending_bookings"])
            st.rerun()

    # Handle typed text prompt
    elif getattr(user_input, "text", None):
        _send_chat_turn(user_input.text)