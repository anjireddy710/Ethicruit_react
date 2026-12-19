# Ethicruit React — monochrome rebuild

A React + Vite frontend and FastAPI backend rebuilt from the supplied Ethicruit Streamlit project. The React UI uses a black, white and grey design system. The Python backend reuses the project's `skills.py`, `mailer.py`, and `auth.py` modules and preserves resume parsing, skills-based job matching, email allow-list sign-in, candidate records, interview booking, and FAQ assistant behavior.

## Project structure

```text
Ethicruit-React/
├── backend/
│   ├── main.py
│   ├── skills.py
│   ├── mailer.py
│   ├── auth.py
│   └── requirements.txt
├── frontend/
│   ├── index.html
│   ├── package.json
│   └── src/ (React app, styles, logo asset)
└── .env.example
```

## Run on Windows (PowerShell)

Open two PowerShell terminals from the `Ethicruit-React` folder.

### 1. Backend

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:ALLOWED_EMAILS="you@company.com"
$env:TIMEZONE="Asia/Kolkata"
# Optional email settings:
# $env:GMAIL_ADDRESS="you@gmail.com"
# $env:GMAIL_APP_PASSWORD="your-google-app-password"
# $env:RECRUITER_EMAIL="you@gmail.com"
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

If PowerShell blocks activation, run the venv executable directly instead:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### 2. Frontend

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Open the Vite URL (normally `http://localhost:5173`). Use the exact same email configured in `ALLOWED_EMAILS` to sign in.

Using `npm.cmd` rather than `npm` avoids the PowerShell `npm.ps1` execution-policy issue encountered on some Windows installations.

## Production notes

- Set `ALLOWED_EMAILS`, `TIMEZONE`, and optional Gmail settings as backend environment variables. Do not commit credentials.
- Set `VITE_API_URL` at frontend build time if the API is hosted at a different URL.
- Storage is chosen by `DATABASE_URL`: `postgresql://…` uses PostgreSQL, `mongodb://…` or `mongodb+srv://…` uses MongoDB, and leaving it unset uses SQLite at `DATABASE_PATH` for local development. Existing SQLite databases are upgraded in place. Ephemeral hosting filesystems can reset SQLite, so use PostgreSQL or MongoDB in production.
- Integrations (WhatsApp, Google Calendar, LinkedIn, Dice, Monster, CareerBuilder) are off until their environment variables are set. Each one reports "not configured" rather than returning sample data. The job-board search URLs must come from your partner documentation.
- WhatsApp webhooks are accepted only when signed with `WHATSAPP_APP_SECRET`, so `WHATSAPP_APP_SECRET` must be set before you subscribe the webhook.
- The original email-only allow-list is retained for compatibility. It is not strong authentication; use a proper identity provider before exposing this to a broad user base.
- The resume parser and matching logic are heuristic/keyword based, as in the source application. They are not an automated hiring decision and should be reviewed by a recruiter.
- The backend is a separate service from the Vite frontend. Deploy them separately or configure a reverse proxy.

## API

`/api/health`, `/api/config`, `/api/login`, `/api/dashboard`, `/api/resumes`, `/api/match`, `/api/chat`, `/api/candidates`, `/api/interviews`.

Added in this revision:

- `GET/PUT /api/candidates/{id}/profile`: personal details plus role, date of joining and computed tenure in years.
- `POST /api/search/boolean`: boolean search over candidates and job boards (`AND`, `OR`, `NOT`, parentheses, quoted phrases).
- `GET /api/analytics` and `GET /api/analytics/export?dataset=candidates|interviews&format=csv|json`: filterable metrics and exports (`date_from`, `date_to`, `source`, `skill`).
- `GET /api/integrations`: status of every external connection and the active database.
- `POST /api/integrations/whatsapp/send`, `GET|POST /api/integrations/whatsapp/webhook`.
- `GET /api/integrations/linkedin/start` (public link for candidates) and `/api/integrations/linkedin/callback`.

All application endpoints except health/config/login and the WhatsApp and LinkedIn callbacks require `X-User-Email` containing an email from `ALLOWED_EMAILS`.

## Tests

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests use a temporary SQLite file. PostgreSQL and MongoDB are not covered by the test suite; run the app against a real server before relying on them.
