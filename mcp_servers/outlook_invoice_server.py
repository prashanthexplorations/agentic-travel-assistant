import httpx
from mcp.server import MCPServer

mcp = MCPServer("outlook-invoice-server")


@mcp.tool()
def send_invoice_email(
    access_token: str,
    recipient_email: str,
    booking_ref: str,
    subject: str,
    html_body: str,
    sender_mailbox: str | None = None,
) -> dict:
    """Send an approved booking invoice email via the signed-in user's Outlook mailbox or an app-only sender mailbox."""
    url = (
        f"https://graph.microsoft.com/v1.0/users/{sender_mailbox}/sendMail"
        if sender_mailbox
        else "https://graph.microsoft.com/v1.0/me/sendMail"
    )
    payload = {
        "message": {
            "subject": subject,
            "body": {"contentType": "HTML", "content": html_body},
            "toRecipients": [{"emailAddress": {"address": recipient_email}}],
        },
        "saveToSentItems": True,
    }
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=15.0) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()

    return {
        "status": "sent",
        "booking_ref": booking_ref,
        "recipient": recipient_email,
    }


if __name__ == "__main__":
    mcp.run()