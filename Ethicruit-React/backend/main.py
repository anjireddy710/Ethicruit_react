import io
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import docx
from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, Response
from PyPDF2 import PdfReader
from pydantic import BaseModel

from analytics import (CANDIDATE_EXPORT_COLUMNS, INTERVIEW_EXPORT_COLUMNS, build_report,
                       export_rows, tenure_years, to_csv)
from auth import check_email, parse_emails
from boolean_search import BooleanSyntaxError, parse as parse_boolean, search_candidates
from db import backend_name, get_store
from integrations import (JOB_BOARDS, GoogleCalendar, IntegrationError, LinkedIn, WhatsApp,
                          board_configured, search_job_board)
from mailer import EmailError, Interview, MailConfig, send_interview_confirmation
from skills import SKILLS, extract_skills

ROOT = Path(__file__).resolve().parent
TZ_NAME = os.getenv('TIMEZONE', 'Asia/Kolkata')
try:
    TZ = ZoneInfo(TZ_NAME)
except Exception:
    TZ = ZoneInfo('UTC')
FRONTEND_URL = os.getenv('FRONTEND_URL', 'http://localhost:5173').rstrip('/')
MAIL = MailConfig(os.getenv('GMAIL_ADDRESS', ''), os.getenv('GMAIL_APP_PASSWORD', '').replace(' ', ''),
                  os.getenv('RECRUITER_EMAIL', ''), os.getenv('MAIL_FROM_NAME', 'Ethicruit Recruiting'))

app = FastAPI(title='Ethicruit API', version='2.0.0')
app.add_middleware(CORSMiddleware, allow_origins=os.getenv('CORS_ORIGINS', 'http://localhost:5173').split(','),
                   allow_credentials=True, allow_methods=['*'], allow_headers=['*'])


def store():
    return get_store()


def today():
    return datetime.now(TZ).date()


def allowed():
    return parse_emails(os.getenv('ALLOWED_EMAILS', ''))


def auth(x_user_email):
    if not x_user_email or check_email(allowed(), x_user_email) is None:
        raise HTTPException(401, 'Please sign in with an approved recruiter email.')
    return x_user_email.strip().lower()


def split_skill_text(s):
    return [x.strip() for x in (s or '').split(',') if x.strip() and x != 'Not Found']


def candidate_rows():
    """Candidates newest first, one row per email address."""
    rows = sorted(store().find_all('candidates'), key=lambda r: r['id'], reverse=True)
    seen, out = set(), []
    for r in rows:
        email = (r.get('email') or '').lower()
        # Resumes without an address are stored as 'Not Found'; never treat those as one person.
        person = email if email and email != 'not found' else f"id:{r['id']}"
        if person in seen:
            continue
        seen.add(person)
        d = dict(r)
        d['skills'] = split_skill_text(d.get('skills'))
        out.append(d)
    return out


def interviews_for(email):
    e = (email or '').lower()
    return [iv for iv in sorted(store().find_all('interviews'), key=lambda r: (r.get('interview_date') or '', r.get('interview_time') or ''))
            if (iv.get('candidate_email') or '').lower() == e and e]


def match(skills, jd):
    required = extract_skills(jd)
    matched = [s for s in required if s in skills]
    missing = [s for s in required if s not in skills]
    return {'required': required, 'matched': matched, 'missing': missing,
            'score': round(len(matched) * 100 / len(required)) if required else 0}


def parse_resume(text):
    names = re.findall(r'([A-Z][a-z]+\s[A-Z][a-z]+)', text)
    emails = re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', text)
    return {'name': names[0] if names else 'Not Found', 'email': emails[0] if emails else 'Not Found',
            'skills': extract_skills(text), 'parsed_resume': text[:500]}


def upsert_candidate(fields):
    """Insert a candidate, or update the existing one with the same email. Returns the id."""
    s = store()
    email = (fields.get('email') or '').strip()
    existing = None
    if email and email.lower() != 'not found':
        existing = next((c for c in s.find_all('candidates') if (c.get('email') or '').lower() == email.lower()), None)
    if existing:
        s.update('candidates', existing['id'], fields)
        return existing['id']
    return s.insert('candidates', fields)


def assistant_reply(message, candidate=None, jd_text=''):
    """Rule-based FAQ assistant shared by the web chat and the WhatsApp channel."""
    q = (message or '').lower()
    faqs = {
        'what are the roles open': 'Please visit the Ethicruit careers page for open positions.',
        'application status': 'You can track your application status via your career portal or by contacting HR.',
        'resume shortlisted': 'Ethicruit will notify you once your resume is shortlisted for the next round.',
        'skills required': 'Skills vary by role; common ones include Python, SQL, Java and problem-solving.',
        'process timeline': 'The typical hiring process takes 2–3 weeks including interviews and feedback.',
        'pay range': 'Compensation is role-dependent. Details can be shared during the HR round.',
        'visa': 'H1B and OPT candidates may be considered depending on client requirements.',
        'client': 'Client details are disclosed once you progress to the next stage.',
    }
    for k, v in faqs.items():
        if k in q:
            return v
    if 'hello' in q or q.strip() in {'hi', 'hey'}:
        return "Hello! I'm Ethicruit. I can help parse resumes, check job matches, answer FAQs and schedule recruiter conversations."
    if any(x in q for x in ['schedule', 'interview']):
        return 'Open the Schedule section to book an interview slot with a recruiter.'
    if any(x in q for x in ['job', 'jd', 'match']):
        if not (jd_text or '').strip():
            return 'Paste a job description and I’ll compare it with your resume.'
        if not candidate:
            return 'Upload a resume first so I can check the match.'
        result = match(candidate.get('skills', []), jd_text)
        return (f"Your profile is a {result['score']}% match. Matching skills: {', '.join(result['matched']) or 'None'}. "
                f"Missing skills: {', '.join(result['missing']) or 'None'}.")
    if 'resume' in q or 'upload' in q:
        return 'Upload your resume (PDF or DOCX) using the Resume panel.'
    return 'I didn’t quite get that. Ask about open roles, hiring timelines or visas, or upload a resume to check a job match.'


# ---------------------------------------------------------------- request models
class Login(BaseModel):
    email: str


class Chat(BaseModel):
    message: str
    candidate: dict | None = None
    jd_text: str = ''


class Booking(BaseModel):
    candidate_name: str
    candidate_email: str
    interview_date: str
    interview_time: str
    duration_min: int = 30
    mode: str = 'Video call'
    location: str = ''
    notes: str = ''
    send_email: bool = False
    add_calendar_event: bool = False


class ProfileUpdate(BaseModel):
    name: str | None = None
    phone: str | None = None
    location: str | None = None
    role: str | None = None
    date_of_joining: str | None = None
    linkedin_url: str | None = None


class BooleanSearch(BaseModel):
    query: str
    scope: str = 'both'  # candidates | job_boards | both
    location: str = ''
    boards: list[str] | None = None


class WhatsAppSend(BaseModel):
    to: str
    message: str


# ---------------------------------------------------------------- core endpoints
@app.get('/api/health')
def health():
    return {'status': 'ok', 'product': 'Ethicruit'}


@app.get('/api/config')
def config():
    return {'sign_in_configured': bool(allowed()), 'email_ready': MAIL.ready, 'timezone': TZ_NAME,
            'skills_count': len(SKILLS)}


@app.post('/api/login')
def login(body: Login):
    user = check_email(allowed(), body.email)
    if not user:
        raise HTTPException(403, 'This email does not have access to Ethicruit.')
    return {'email': user}


@app.get('/api/dashboard')
def dashboard(x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    people = candidate_rows()
    ivs = store().find_all('interviews')
    t = today().isoformat()
    avg = round(sum(len(x['skills']) for x in people) / len(people), 1) if people else None
    return {'candidates': len(people), 'interviews': len(ivs),
            'upcoming': sum(1 for iv in ivs if (iv.get('interview_date') or '') >= t),
            'avg_skills': avg, 'skills_count': len(SKILLS)}


@app.post('/api/resumes')
async def upload_resume(file: UploadFile = File(...), x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    data = await file.read()
    name = (file.filename or '').lower()
    try:
        if name.endswith('.pdf'):
            text = ''.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(data)).pages)
        elif name.endswith('.docx'):
            text = '\n'.join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
        else:
            raise HTTPException(400, 'Upload a PDF or DOCX resume.')
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f'Could not read this resume: {e}')
    cand = parse_resume(text)
    now = datetime.now(TZ).isoformat(timespec='minutes')
    upsert_candidate({'name': cand['name'], 'skills': ', '.join(cand['skills']) or 'Not Found',
                      'parsed_resume': cand['parsed_resume'], 'created_at': now,
                      'email': cand['email'], 'source': 'resume'})
    return cand


@app.post('/api/match')
def job_match(body: dict, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return match(body.get('skills', []), body.get('jd_text', ''))


@app.get('/api/candidates')
def candidates(x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return candidate_rows()


@app.get('/api/candidates/{candidate_id}')
def get_candidate(candidate_id: int, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    row = next((c for c in store().find_all('candidates') if c['id'] == candidate_id), None)
    if not row:
        raise HTTPException(404, 'Candidate not found.')
    row['skills'] = split_skill_text(row.get('skills'))
    return row


@app.delete('/api/candidates/{candidate_id}')
def remove_candidate(candidate_id: int, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    store().delete('candidates', candidate_id)
    return {'deleted': True}


# ---------------------------------------------------------------- profile
def profile_payload(row):
    t = today()
    return {
        'id': row['id'], 'name': row.get('name') or '', 'email': row.get('email') or '',
        'phone': row.get('phone') or '', 'location': row.get('location') or '',
        'linkedin_url': row.get('linkedin_url') or '', 'source': row.get('source') or 'resume',
        'role': row.get('role') or '', 'date_of_joining': row.get('date_of_joining') or '',
        'tenure_years': tenure_years(row.get('date_of_joining'), t),
        'skills': split_skill_text(row.get('skills')), 'created_at': row.get('created_at') or '',
        'interviews': interviews_for(row.get('email')),
    }


def find_candidate(candidate_id):
    row = next((c for c in store().find_all('candidates') if c['id'] == candidate_id), None)
    if not row:
        raise HTTPException(404, 'Candidate not found.')
    return row


@app.get('/api/candidates/{candidate_id}/profile')
def get_profile(candidate_id: int, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return profile_payload(find_candidate(candidate_id))


@app.put('/api/candidates/{candidate_id}/profile')
def update_profile(candidate_id: int, body: ProfileUpdate, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    row = find_candidate(candidate_id)
    changes = {}
    for field, value in body.model_dump(exclude_unset=True).items():
        value = (value or '').strip() or None
        if field == 'date_of_joining' and value:
            try:
                joined = date.fromisoformat(value)
            except ValueError:
                raise HTTPException(400, 'Date of joining must be a date in YYYY-MM-DD format.')
            if joined > today():
                raise HTTPException(400, 'Date of joining cannot be in the future.')
            value = joined.isoformat()
        if field == 'linkedin_url' and value and not re.match(r'^https?://', value):
            raise HTTPException(400, 'LinkedIn URL must start with https://')
        if field == 'phone' and value and len(value) > 30:
            raise HTTPException(400, 'Phone number is too long.')
        changes[field] = value
    if 'name' in changes and not changes['name']:
        raise HTTPException(400, 'Name cannot be empty.')
    store().update('candidates', candidate_id, changes)
    return profile_payload(find_candidate(candidate_id))


# ---------------------------------------------------------------- interviews
@app.get('/api/interviews')
def interviews(x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return sorted(store().find_all('interviews'), key=lambda r: (r.get('interview_date') or '', r.get('interview_time') or ''))


@app.post('/api/interviews')
def book(body: Booking, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    if not re.fullmatch(r'[\w.+-]+@[\w-]+\.[\w.-]+', body.candidate_email.strip()):
        raise HTTPException(400, 'Enter a valid candidate email.')
    if body.duration_min not in [30, 45, 60, 90]:
        raise HTTPException(400, 'Choose a supported interview duration.')
    try:
        start = datetime.fromisoformat(body.interview_date + 'T' + body.interview_time).replace(tzinfo=TZ)
    except Exception:
        raise HTTPException(400, 'Invalid date or time.')
    if start <= datetime.now(TZ):
        raise HTTPException(400, 'Choose a future date and time.')
    if body.add_calendar_event and not GoogleCalendar.configured():
        raise HTTPException(400, 'Google Calendar is not configured on the backend.')
    iv = Interview(body.candidate_email.strip(), body.candidate_name.strip(), start, body.duration_min,
                   body.mode, body.location.strip(), body.notes.strip())
    s = store()
    iid = s.insert('interviews', {
        'candidate_email': iv.candidate_email, 'interview_date': start.date().isoformat(),
        'interview_time': start.strftime('%H:%M'), 'candidate_name': iv.candidate_name,
        'duration_min': iv.duration_min, 'mode': iv.mode, 'location': iv.location,
        'notes': iv.notes, 'email_status': 'pending'})
    status, messages = 'not sent', ['Interview booked.']
    if body.send_email:
        if not MAIL.ready:
            raise HTTPException(400, 'Email is not configured on the backend.')
        try:
            send_interview_confirmation(iv, MAIL)
            status = 'sent'
            messages = ['Interview booked and confirmation sent.']
        except EmailError as e:
            status = 'failed'
            messages = [f'Interview booked, but email failed: {e}']
    calendar_event_id = None
    if body.add_calendar_event:
        try:
            calendar_event_id = GoogleCalendar.create_interview_event(
                title=f'Interview: {iv.candidate_name}', description=iv.notes or 'Ethicruit interview',
                location=iv.location, start=start, end=start + timedelta(minutes=iv.duration_min),
                attendee_email=iv.candidate_email, tz_name=TZ_NAME)
            messages.append('Added to Google Calendar.')
        except IntegrationError as e:
            messages.append(f'Calendar event failed: {e}')
    s.update('interviews', iid, {'email_status': status, 'calendar_event_id': calendar_event_id})
    return {'id': iid, 'email_status': status, 'calendar_event_id': calendar_event_id, 'message': ' '.join(messages)}


@app.delete('/api/interviews/{interview_id}')
def remove_interview(interview_id: int, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    store().delete('interviews', interview_id)
    return {'deleted': True}


@app.post('/api/chat')
def chat(body: Chat, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return {'reply': assistant_reply(body.message, body.candidate, body.jd_text)}


# ---------------------------------------------------------------- boolean search
@app.post('/api/search/boolean')
def boolean_search(body: BooleanSearch, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    try:
        parse_boolean(body.query)
    except BooleanSyntaxError as e:
        raise HTTPException(400, f'Search syntax: {e}')
    if body.scope not in {'candidates', 'job_boards', 'both'}:
        raise HTTPException(400, 'Scope must be candidates, job_boards or both.')
    result = {'query': body.query, 'candidates': [], 'job_boards': []}
    if body.scope in {'candidates', 'both'}:
        result['candidates'] = search_candidates(body.query, candidate_rows())
    if body.scope in {'job_boards', 'both'}:
        boards = body.boards or list(JOB_BOARDS)
        unknown = [b for b in boards if b not in JOB_BOARDS]
        if unknown:
            raise HTTPException(400, f'Unknown job board: {", ".join(unknown)}')
        result['job_boards'] = [search_job_board(b, body.query, body.location) for b in boards]
    return result


# ---------------------------------------------------------------- integrations
@app.get('/api/integrations')
def integrations(x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return {
        'database': backend_name(),
        'whatsapp': {'configured': WhatsApp.configured(), 'webhook_ready': bool(os.getenv('WHATSAPP_APP_SECRET'))},
        'google_calendar': {'configured': GoogleCalendar.configured()},
        'linkedin': {'configured': LinkedIn.configured()},
        'job_boards': {name: {'label': cfg['label'], 'configured': board_configured(name)}
                       for name, cfg in JOB_BOARDS.items()},
    }


@app.post('/api/integrations/whatsapp/send')
def whatsapp_send(body: WhatsAppSend, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    if not body.message.strip():
        raise HTTPException(400, 'Message is empty.')
    try:
        WhatsApp.send_text(body.to, body.message.strip())
    except IntegrationError as e:
        raise HTTPException(400, str(e))
    return {'sent': True}


def _handle_whatsapp_inbound(raw, signature, payload):
    if not WhatsApp.signature_ok(raw, signature):
        return 403, {'detail': 'Invalid signature.'}
    replies = 0
    for sender, text in WhatsApp.inbound_messages(payload):
        try:
            WhatsApp.send_text(sender, assistant_reply(text))
            replies += 1
        except IntegrationError:
            pass  # Meta retries on non-2xx, so a failed reply must not fail the webhook.
    return 200, {'replies': replies}


@app.get('/api/integrations/whatsapp/webhook')
def whatsapp_verify(request: Request):
    p = request.query_params
    challenge = WhatsApp.verify_challenge(p.get('hub.mode'), p.get('hub.verify_token'), p.get('hub.challenge'))
    if challenge is None:
        raise HTTPException(403, 'Verification failed.')
    return Response(content=challenge, media_type='text/plain')


@app.post('/api/integrations/whatsapp/webhook')
async def whatsapp_inbound(request: Request):
    raw = await request.body()
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, 'Expected a JSON webhook payload.')
    status, body = await run_in_threadpool(_handle_whatsapp_inbound, raw,
                                           request.headers.get('x-hub-signature-256'), payload)
    if status != 200:
        raise HTTPException(status, body['detail'])
    return body


@app.get('/api/integrations/linkedin/start')
def linkedin_start():
    """Public link a candidate opens to import their verified LinkedIn profile."""
    if not LinkedIn.configured():
        raise HTTPException(503, 'LinkedIn sign-in is not configured.')
    return RedirectResponse(LinkedIn.authorize_url(), status_code=302)


@app.get('/api/integrations/linkedin/callback')
def linkedin_callback(code: str | None = None, state: str | None = None, error: str | None = None):
    def back(result):
        return RedirectResponse(f'{FRONTEND_URL}/?linkedin={result}', status_code=302)

    if error or not code:
        return back('denied')
    if not LinkedIn.consume_state(state):
        return back('expired')
    try:
        profile = LinkedIn.fetch_profile(code)
    except IntegrationError:
        return back('error')
    email = (profile.get('email') or '').strip()
    upsert_candidate({'name': profile.get('name') or 'LinkedIn member', 'email': email or None,
                      'skills': 'Not Found', 'parsed_resume': '',
                      'created_at': datetime.now(TZ).isoformat(timespec='minutes'), 'source': 'linkedin'})
    return back('imported')


# ---------------------------------------------------------------- analytics
def _filters(date_from, date_to, source, skill):
    return {'date_from': date_from or None, 'date_to': date_to or None,
            'source': source or 'all', 'skill': (skill or '').strip() or None}


@app.get('/api/analytics')
def analytics(date_from: str | None = None, date_to: str | None = None, source: str | None = None,
              skill: str | None = None, x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    return build_report(candidate_rows(), store().find_all('interviews'), today(),
                        _filters(date_from, date_to, source, skill))


@app.get('/api/analytics/export')
def analytics_export(dataset: str = 'candidates', format: str = 'csv', date_from: str | None = None,
                     date_to: str | None = None, source: str | None = None, skill: str | None = None,
                     x_user_email: str | None = Header(default=None)):
    auth(x_user_email)
    if dataset not in {'candidates', 'interviews'}:
        raise HTTPException(400, 'Dataset must be candidates or interviews.')
    if format not in {'csv', 'json'}:
        raise HTTPException(400, 'Format must be csv or json.')
    rows = export_rows(candidate_rows(), store().find_all('interviews'), dataset, today(),
                       _filters(date_from, date_to, source, skill))
    if format == 'json':
        return rows
    columns = CANDIDATE_EXPORT_COLUMNS if dataset == 'candidates' else INTERVIEW_EXPORT_COLUMNS
    return Response(content=to_csv(rows, columns), media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="ethicruit-{dataset}.csv"'})
