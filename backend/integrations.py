"""Outbound and inbound connections to external services.

Every integration reads its credentials from environment variables and reports
`configured: False` when they are missing. Nothing here fabricates data: when a service is
not configured, the API says so instead of returning sample results.

Services:
  WhatsApp       Meta WhatsApp Cloud API (send messages, receive webhooks)
  Google         Google Calendar API (interview events; OAuth refresh-token flow)
  LinkedIn       "Sign in with LinkedIn" (OpenID Connect) to import a candidate's profile
  Job boards     Dice, Monster, CareerBuilder. Each is a partner-gated API whose exact
                 endpoint and response shape vary by agreement, so the adapter takes the
                 search URL from configuration and reads results tolerantly. Confirm the
                 URL and field names against your partner documentation before relying on it.
"""
import hashlib
import hmac
import os
import secrets
import time
from urllib.parse import urlencode

import httpx

TIMEOUT = 15.0


def env(name, default=""):
    return os.getenv(name, default).strip()


class IntegrationError(Exception):
    """Raised when an external service is missing configuration or rejects a request."""


def _post_json(url, **kwargs):
    try:
        r = httpx.post(url, timeout=TIMEOUT, **kwargs)
    except httpx.HTTPError as e:
        raise IntegrationError(f"Could not reach the service: {e}") from e
    if r.status_code >= 400:
        raise IntegrationError(f"Service returned {r.status_code}: {r.text[:200]}")
    return r.json()


# --------------------------------------------------------------------------------------
# WhatsApp Cloud API
# --------------------------------------------------------------------------------------
class WhatsApp:
    @staticmethod
    def configured():
        return bool(env("WHATSAPP_TOKEN") and env("WHATSAPP_PHONE_NUMBER_ID"))

    @staticmethod
    def send_text(to_number, body):
        if not WhatsApp.configured():
            raise IntegrationError("WhatsApp is not configured (WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID).")
        digits = "".join(ch for ch in to_number if ch.isdigit())
        if len(digits) < 8:
            raise IntegrationError("Enter the recipient's phone number with country code.")
        version = env("WHATSAPP_API_VERSION", "v20.0")
        url = f"https://graph.facebook.com/{version}/{env('WHATSAPP_PHONE_NUMBER_ID')}/messages"
        return _post_json(
            url,
            headers={"Authorization": f"Bearer {env('WHATSAPP_TOKEN')}"},
            json={"messaging_product": "whatsapp", "to": digits, "type": "text",
                  "text": {"body": body[:4096]}},
        )

    @staticmethod
    def verify_challenge(mode, token, challenge):
        """Answer Meta's one-time webhook subscription check."""
        expected = env("WHATSAPP_VERIFY_TOKEN")
        if mode == "subscribe" and expected and hmac.compare_digest(token or "", expected):
            return challenge
        return None

    @staticmethod
    def signature_ok(raw_body, header):
        """Check X-Hub-Signature-256 against the app secret. Refuses everything if no secret is set."""
        secret = env("WHATSAPP_APP_SECRET")
        if not secret or not header or not header.startswith("sha256="):
            return False
        digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(f"sha256={digest}", header)

    @staticmethod
    def inbound_messages(payload):
        """Extract (sender_number, text) pairs from a webhook payload."""
        out = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                for msg in change.get("value", {}).get("messages", []):
                    if msg.get("type") == "text" and msg.get("text", {}).get("body"):
                        out.append((msg.get("from", ""), msg["text"]["body"]))
        return out


# --------------------------------------------------------------------------------------
# Google Calendar
# --------------------------------------------------------------------------------------
class GoogleCalendar:
    TOKEN_URL = "https://oauth2.googleapis.com/token"

    @staticmethod
    def configured():
        return bool(env("GOOGLE_CLIENT_ID") and env("GOOGLE_CLIENT_SECRET") and env("GOOGLE_REFRESH_TOKEN"))

    @staticmethod
    def _access_token():
        data = _post_json(
            GoogleCalendar.TOKEN_URL,
            data={"client_id": env("GOOGLE_CLIENT_ID"), "client_secret": env("GOOGLE_CLIENT_SECRET"),
                  "refresh_token": env("GOOGLE_REFRESH_TOKEN"), "grant_type": "refresh_token"},
        )
        return data["access_token"]

    @staticmethod
    def create_interview_event(title, description, location, start, end, attendee_email, tz_name):
        """Create a calendar event and email the attendee an invitation. Returns the event id."""
        if not GoogleCalendar.configured():
            raise IntegrationError("Google Calendar is not configured (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN).")
        calendar_id = env("GOOGLE_CALENDAR_ID", "primary")
        url = f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events?sendUpdates=all"
        body = {
            "summary": title,
            "description": description,
            "location": location,
            "start": {"dateTime": start.isoformat(), "timeZone": tz_name},
            "end": {"dateTime": end.isoformat(), "timeZone": tz_name},
            "attendees": [{"email": attendee_email}],
        }
        data = _post_json(url, headers={"Authorization": f"Bearer {GoogleCalendar._access_token()}"}, json=body)
        return data.get("id")


# --------------------------------------------------------------------------------------
# LinkedIn (OpenID Connect sign-in, used to import a candidate's verified profile)
# --------------------------------------------------------------------------------------
class LinkedIn:
    AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
    TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
    USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
    STATE_TTL = 600  # seconds a sign-in attempt stays valid
    _states = {}

    @staticmethod
    def configured():
        return bool(env("LINKEDIN_CLIENT_ID") and env("LINKEDIN_CLIENT_SECRET") and env("LINKEDIN_REDIRECT_URI"))

    @staticmethod
    def authorize_url():
        now = time.time()
        LinkedIn._states = {s: t for s, t in LinkedIn._states.items() if t > now}
        state = secrets.token_urlsafe(24)
        LinkedIn._states[state] = now + LinkedIn.STATE_TTL
        query = urlencode({
            "response_type": "code",
            "client_id": env("LINKEDIN_CLIENT_ID"),
            "redirect_uri": env("LINKEDIN_REDIRECT_URI"),
            "state": state,
            "scope": "openid profile email",
        })
        return f"{LinkedIn.AUTH_URL}?{query}"

    @staticmethod
    def consume_state(state):
        """Single-use check for the state value returned by LinkedIn."""
        expires = LinkedIn._states.pop(state or "", None)
        return expires is not None and expires > time.time()

    @staticmethod
    def fetch_profile(code):
        token = _post_json(
            LinkedIn.TOKEN_URL,
            data={"grant_type": "authorization_code", "code": code,
                  "redirect_uri": env("LINKEDIN_REDIRECT_URI"),
                  "client_id": env("LINKEDIN_CLIENT_ID"), "client_secret": env("LINKEDIN_CLIENT_SECRET")},
        )["access_token"]
        try:
            r = httpx.get(LinkedIn.USERINFO_URL, headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        except httpx.HTTPError as e:
            raise IntegrationError(f"Could not reach LinkedIn: {e}") from e
        if r.status_code >= 400:
            raise IntegrationError(f"LinkedIn profile request failed ({r.status_code}).")
        return r.json()


# --------------------------------------------------------------------------------------
# Job boards
# --------------------------------------------------------------------------------------
JOB_BOARDS = {
    "dice": {"label": "Dice", "key": "DICE_API_KEY", "url": "DICE_SEARCH_URL"},
    "monster": {"label": "Monster", "key": "MONSTER_API_KEY", "url": "MONSTER_SEARCH_URL"},
    "careerbuilder": {"label": "CareerBuilder", "key": "CAREERBUILDER_API_KEY", "url": "CAREERBUILDER_SEARCH_URL"},
}


def board_configured(name):
    cfg = JOB_BOARDS[name]
    return bool(env(cfg["key"]) and env(cfg["url"]))


def _first(item, *keys):
    for k in keys:
        if item.get(k):
            return item[k]
    return ""


def _job_items(data):
    if isinstance(data, list):
        return data
    for k in ("data", "jobs", "results", "items"):
        if isinstance(data.get(k), list):
            return data[k]
    return []


def search_job_board(name, query, location="", limit=20):
    """Run a boolean query against one board. Returns a dict; errors are reported, not raised."""
    cfg = JOB_BOARDS[name]
    base = {"board": name, "label": cfg["label"], "configured": board_configured(name), "results": []}
    if not base["configured"]:
        base["error"] = f"Not configured ({cfg['key']} and {cfg['url']})."
        return base
    params = {"q": query, "limit": limit}
    if location:
        params["location"] = location
    try:
        r = httpx.get(env(cfg["url"]), params=params, timeout=TIMEOUT,
                      headers={"Authorization": f"Bearer {env(cfg['key'])}", "Accept": "application/json"})
        r.raise_for_status()
        items = _job_items(r.json())
    except (httpx.HTTPError, ValueError) as e:
        base["error"] = f"Search failed: {e}"
        return base
    base["results"] = [
        {
            "title": _first(i, "title", "jobTitle", "job_title"),
            "company": _first(i, "company", "companyName", "company_name"),
            "location": _first(i, "location", "jobLocation"),
            "url": _first(i, "url", "detailUrl", "jobUrl", "link"),
            "posted": _first(i, "posted", "postedDate", "posted_date", "date"),
        }
        for i in items[:limit] if isinstance(i, dict)
    ]
    return base
