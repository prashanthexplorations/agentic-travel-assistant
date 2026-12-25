import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AUDIT_LOG_PATH = Path(
    os.getenv("AUDIT_LOG_PATH", str(Path(__file__).resolve().parent.parent / "data" / "audit.jsonl"))
)


def _hash_text(text: str) -> str:
    """One-way SHA-256 fingerprint so prompts can be correlated without storing raw PII."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def log_audit_event(
    event_type: str,
    outcome: str = "success",
    actor_oid: str = "anonymous",
    actor_email: str = "",
    request_ip: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a structured JSON audit record to data/audit.jsonl and stdout."""
    record: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event_type": event_type,
        "outcome": outcome,
        "actor_oid": actor_oid,
        "actor_email": actor_email,
        "request_ip": request_ip,
        "details": details or {},
    }

    line = json.dumps(record, ensure_ascii=False)

    # 1. Emit to stdout for container/cloud log collectors (Azure Monitor / Log Analytics)
    print(line, flush=True)

    # 2. Append to local JSONL file for PoC inspection / enterprise audit demos
    try:
        AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(AUDIT_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        # Never crash the main request flow solely because local disk append failed
        pass

    return record