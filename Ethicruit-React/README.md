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
- SQLite is retained for local development. For production, use persistent storage or migrate to PostgreSQL; ephemeral hosting filesystems can reset.
- The original email-only allow-list is retained for compatibility. It is not strong authentication; use a proper identity provider before exposing this to a broad user base.
- The resume parser and matching logic are heuristic/keyword based, as in the source application. They are not an automated hiring decision and should be reviewed by a recruiter.
- The backend is a separate service from the Vite frontend. Deploy them separately or configure a reverse proxy.

## API

`/api/health`, `/api/config`, `/api/login`, `/api/dashboard`, `/api/resumes`, `/api/match`, `/api/chat`, `/api/candidates`, `/api/interviews`.

All application endpoints except health/config/login require `X-User-Email` containing an email from `ALLOWED_EMAILS`.
