"""Email-only sign-in for Ethicruit.

The allowed emails live in the ALLOWED_EMAILS setting (secrets.toml locally, an environment variable
on Render), comma separated, so they aren't published in this public repo:

    ALLOWED_EMAILS = "you@company.com, teammate@company.com"

There is no password: anyone who types an allowed email gets in. This keeps casual visitors out,
but it is not real security.
"""
import re

EMAIL_RE = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")


def parse_emails(value: str) -> set:
    """'A@x.com, b@y.com' -> {'a@x.com', 'b@y.com'}. Anything that isn't an email is skipped."""
    emails = (part.strip().lower() for part in (value or "").replace(";", ",").split(","))
    return {email for email in emails if EMAIL_RE.match(email)}


def check_email(allowed: set, email: str):
    """Return the normalised email if it's on the allowed list, else None."""
    email = (email or "").strip().lower()
    return email if email in allowed else None
