"""Interview confirmation emails (with a calendar invite) sent through Gmail SMTP.

Credentials are never hard-coded. They come from Streamlit secrets
(.streamlit/secrets.toml locally) or environment variables (e.g. on Render):

    GMAIL_ADDRESS       the Gmail account that sends the email
    GMAIL_APP_PASSWORD  a 16-character Google App Password (not the normal password)
    RECRUITER_EMAIL     optional: who gets a copy of every confirmation (defaults to GMAIL_ADDRESS)
    MAIL_FROM_NAME      optional: sender display name (defaults to "Ethicruit Recruiting")
    TIMEZONE            optional: IANA timezone for interview times (defaults to America/Los_Angeles)
"""
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html import escape

GMAIL_HOST = "smtp.gmail.com"
GMAIL_PORT = 465  # implicit TLS


class EmailError(Exception):
    """A send failure with a message that is safe to show in the UI."""


@dataclass
class MailConfig:
    address: str
    app_password: str
    recruiter: str
    from_name: str = "Ethicruit Recruiting"

    @property
    def ready(self) -> bool:
        return bool(self.address and self.app_password)


@dataclass
class Interview:
    candidate_email: str
    candidate_name: str
    start: datetime          # timezone-aware
    duration_min: int
    mode: str                # "Video call" | "Phone call" | "On-site"
    location: str = ""       # meeting link, phone number or address
    notes: str = ""

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)


# ---------------------------------------------------------------- calendar invite
def _ics_text(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n"))


def _ics_fold(line: str) -> str:
    """Fold lines longer than 75 octets, as RFC 5545 requires."""
    out, raw = [], line.encode("utf-8")
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # don't split a UTF-8 character
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return "\r\n".join(out)


def build_ics(iv: Interview, organizer: str, organizer_name: str) -> str:
    utc = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    description = f"{iv.mode} interview with {organizer_name}."
    if iv.location:
        description += f"\n{'Join: ' if iv.mode == 'Video call' else 'Where: '}{iv.location}"
    if iv.notes:
        description += f"\n\nNotes: {iv.notes}"
    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//Ethicruit//Interview Scheduler//EN",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        "METHOD:REQUEST",
        "BEGIN:VEVENT",
        f"UID:{uuid.uuid4()}@ethicruit.com",
        f"DTSTAMP:{utc(datetime.now(timezone.utc))}",
        f"DTSTART:{utc(iv.start)}",
        f"DTEND:{utc(iv.end)}",
        f"SUMMARY:{_ics_text(f'Interview with {organizer_name}')}",
        f"DESCRIPTION:{_ics_text(description)}",
        f"LOCATION:{_ics_text(iv.location or iv.mode)}",
        f"ORGANIZER;CN={_ics_text(organizer_name)}:mailto:{organizer}",
        f"ATTENDEE;CN={_ics_text(iv.candidate_name or iv.candidate_email)};ROLE=REQ-PARTICIPANT;"
        f"PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{iv.candidate_email}",
        "STATUS:CONFIRMED",
        "SEQUENCE:0",
        "BEGIN:VALARM",
        "TRIGGER:-PT30M",
        "ACTION:DISPLAY",
        "DESCRIPTION:Interview in 30 minutes",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"


# ---------------------------------------------------------------- email body
def _when(iv: Interview) -> tuple[str, str]:
    day = f"{iv.start:%A, %B} {iv.start.day}, {iv.start:%Y}"
    hours = f"{iv.start:%I:%M %p} – {iv.end:%I:%M %p} {iv.start:%Z}".replace(" 0", " ").lstrip("0")
    return day, hours


def build_text(iv: Interview, cfg: MailConfig) -> str:
    day, hours = _when(iv)
    greeting = f"Hi {iv.candidate_name}," if iv.candidate_name else "Hi there,"
    lines = [greeting, "", "Your interview is confirmed. Here are the details:", "",
             f"  Date:      {day}", f"  Time:      {hours}",
             f"  Duration:  {iv.duration_min} minutes", f"  Format:    {iv.mode}"]
    if iv.location:
        label = "Join link:" if iv.mode == "Video call" else "Where:"
        lines.append(f"  {label:<11}{iv.location}")
    if iv.notes:
        lines += ["", f"Notes from the recruiter: {iv.notes}"]
    lines += ["", "A calendar invite is attached — add it to your calendar so you don't miss it.",
              "Need to reschedule? Just reply to this email.", "", "Best of luck!", cfg.from_name]
    return "\n".join(lines)


def build_html(iv: Interview, cfg: MailConfig) -> str:
    day, hours = _when(iv)
    e = escape
    name = e(iv.candidate_name) if iv.candidate_name else "there"
    row = ('<tr><td style="padding:10px 0;color:#64748b;font-size:14px;width:110px;vertical-align:top">{}</td>'
           '<td style="padding:10px 0;color:#0f172a;font-size:14px;font-weight:600">{}</td></tr>')
    rows = [row.format("Date", e(day)), row.format("Time", e(hours)),
            row.format("Duration", f"{iv.duration_min} minutes"), row.format("Format", e(iv.mode))]
    is_link = iv.location.startswith(("http://", "https://"))
    if iv.location and not is_link:
        rows.append(row.format("Where", e(iv.location)))
    button = ""
    if is_link:
        button = (f'<a href="{e(iv.location)}" style="display:inline-block;margin-top:22px;background:#0d9488;'
                  f'color:#ffffff;text-decoration:none;font-weight:600;font-size:14px;padding:12px 22px;'
                  f'border-radius:10px">Join meeting</a>')
    notes = ""
    if iv.notes:
        notes = (f'<div style="margin-top:22px;padding:14px 16px;background:#f8fafc;border:1px solid #e2e8f0;'
                 f'border-radius:10px;font-size:14px;color:#334155"><b>Notes from the recruiter</b><br>'
                 f'{e(iv.notes).replace(chr(10), "<br>")}</div>')
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="margin:0;padding:0;background:#f1f5f9;font-family:Inter,-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9;padding:32px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #e2e8f0">
  <tr><td style="background:#0b1f3a;padding:26px 32px">
    <div style="font-size:22px;color:#ffffff;letter-spacing:-0.5px"><span style="font-weight:400;color:#cbd5e1">Ethic</span> <b>Core</b></div>
    <div style="font-size:11px;font-weight:600;letter-spacing:1.5px;color:#5eead4;margin-top:4px">TALENT INTELLIGENCE</div>
  </td></tr>
  <tr><td style="padding:32px">
    <div style="display:inline-block;background:#ecfdf5;color:#047857;font-size:12px;font-weight:600;padding:5px 12px;border-radius:999px">&#10003; Interview confirmed</div>
    <h1 style="font-size:22px;color:#0f172a;margin:16px 0 8px;letter-spacing:-0.3px">Hi {name}, you're all set!</h1>
    <p style="font-size:15px;color:#475569;line-height:1.6;margin:0 0 18px">Your interview has been scheduled. Here are the details:</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-top:1px solid #e2e8f0;border-bottom:1px solid #e2e8f0">
      {''.join(rows)}
    </table>
    {button}
    {notes}
    <p style="font-size:14px;color:#64748b;line-height:1.6;margin:24px 0 0">A calendar invite is attached — add it so you don't miss it.
    Need to reschedule? Just reply to this email.</p>
  </td></tr>
  <tr><td style="padding:18px 32px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#94a3b8">
    Sent by {e(cfg.from_name)} · Fair, skills-first hiring
  </td></tr>
</table>
</td></tr></table>
</body></html>"""


def build_message(iv: Interview, cfg: MailConfig) -> EmailMessage:
    day, hours = _when(iv)
    msg = EmailMessage()
    msg["Subject"] = f"Interview confirmed: {day} at {hours.split(' –')[0]} {iv.start:%Z}"
    msg["From"] = formataddr((cfg.from_name, cfg.address))
    msg["To"] = formataddr((iv.candidate_name, iv.candidate_email)) if iv.candidate_name else iv.candidate_email
    msg["Reply-To"] = cfg.recruiter or cfg.address
    msg["Message-ID"] = make_msgid(domain="ethicruit.com")
    msg.set_content(build_text(iv, cfg))
    msg.add_alternative(build_html(iv, cfg), subtype="html")
    msg.add_attachment(build_ics(iv, cfg.address, cfg.from_name).encode("utf-8"),
                       maintype="text", subtype="calendar", filename="interview.ics",
                       params={"method": "REQUEST"})
    return msg


# ---------------------------------------------------------------- sending
def _ssl_context() -> ssl.SSLContext:
    try:  # python.org builds on macOS ship without system CA certificates
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def send_interview_confirmation(iv: Interview, cfg: MailConfig) -> None:
    """Email the candidate (and BCC the recruiter). Raises EmailError on failure."""
    if not cfg.ready:
        raise EmailError("Email isn't set up yet — add GMAIL_ADDRESS and GMAIL_APP_PASSWORD.")
    msg = build_message(iv, cfg)
    recipients = [iv.candidate_email]
    recruiter = cfg.recruiter or cfg.address
    if recruiter.lower() != iv.candidate_email.lower():
        recipients.append(recruiter)  # BCC: not in the headers, so the candidate doesn't see it
    try:
        with smtplib.SMTP_SSL(GMAIL_HOST, GMAIL_PORT, context=_ssl_context(), timeout=20) as smtp:
            smtp.login(cfg.address, cfg.app_password)
            smtp.send_message(msg, to_addrs=recipients)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError("Gmail rejected the login. Check GMAIL_ADDRESS and that GMAIL_APP_PASSWORD "
                         "is an App Password (not your normal password).") from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailError(f"Gmail refused the address {iv.candidate_email}.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailError(f"Couldn't reach Gmail to send the email ({exc.__class__.__name__}: {exc}).") from exc
