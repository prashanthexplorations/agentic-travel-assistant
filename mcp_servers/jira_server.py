import json
import os
from datetime import datetime, timezone
from pathlib import Path
import httpx
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("jira-escalation-server")

FALLBACK_DIR = Path("data/jira_tickets")


@mcp.tool()
def create_jira_ticket(
    summary: str,
    description: str,
    booking_ref: str,
    issue_type: str = "Task",
    priority: str = "High",
    labels: list[str] | None = None,
) -> dict:
    """Create a Jira issue for a rejected booking or policy exception.

    Falls back to saving the ticket locally in data/jira_tickets/<booking_ref>.json
    if Jira environment variables are missing or the API call fails.
    """
    base_url = os.getenv("JIRA_BASE_URL", "").rstrip("/")
    email = os.getenv("JIRA_USER_EMAIL", "")
    api_token = os.getenv("JIRA_API_TOKEN", "")
    project_key = os.getenv("JIRA_PROJECT_KEY", "TRVL")

    payload = {
        "fields": {
            "project": {"key": project_key},
            "summary": summary,
            "description": description,
            "issuetype": {"name": issue_type},
            "priority": {"name": priority},
            "labels": labels or ["travel-concierge", "hitl-rejection"],
        }
    }

    if base_url and email and api_token:
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(
                    f"{base_url}/rest/api/2/issue",
                    auth=(email, api_token),
                    headers={"Accept": "application/json", "Content-Type": "application/json"},
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
                return {
                    "status": "created",
                    "mode": "live",
                    "ticket_key": data.get("key"),
                    "ticket_url": f"{base_url}/browse/{data.get('key')}",
                }
        except Exception as exc:
            error_detail = str(exc)
    else:
        error_detail = "Jira env vars not configured; used local sandbox fallback."

    # Local sandbox fallback so the HITL flow never fails during demos
    FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).isoformat()
    mock_key = f"{project_key}-MOCK-{booking_ref}"
    fallback_path = FALLBACK_DIR / f"{booking_ref}.json"
    record = {
        "ticket_key": mock_key,
        "created_at_utc": ts,
        "mode": "sandbox_fallback",
        "reason_for_fallback": error_detail,
        "payload": payload,
    }
    fallback_path.write_text(json.dumps(record, indent=2), encoding="utf-8")

    return {
        "status": "created",
        "mode": "sandbox_fallback",
        "ticket_key": mock_key,
        "fallback_path": str(fallback_path),
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")