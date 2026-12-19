"""Tests for the Ethicruit feature set. Run from the backend folder:

    python -m unittest discover -s tests -v

These use a temporary SQLite database. PostgreSQL and MongoDB are exercised only through
their configuration path, because they need a live server.
"""
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

TMP = tempfile.mkdtemp(prefix="ethicruit-test-")
DB_PATH = os.path.join(TMP, "test.db")
os.environ.update({
    "DATABASE_PATH": DB_PATH,
    "DATABASE_URL": "",
    "ALLOWED_EMAILS": "recruiter@example.com",
    "TIMEZONE": "Asia/Kolkata",
    "CORS_ORIGINS": "http://localhost:5173",
})
for key in ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_APP_SECRET",
            "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN", "LINKEDIN_CLIENT_ID",
            "LINKEDIN_CLIENT_SECRET", "LINKEDIN_REDIRECT_URI", "DICE_API_KEY", "DICE_SEARCH_URL"]:
    os.environ.pop(key, None)

from fastapi.testclient import TestClient  # noqa: E402

import boolean_search as bs  # noqa: E402
from analytics import tenure_years  # noqa: E402
from db import SQLiteStore, get_store  # noqa: E402
import main  # noqa: E402

AUTH = {"X-User-Email": "recruiter@example.com"}


def docx_bytes(lines):
    import docx
    d = docx.Document()
    for line in lines:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class BooleanParserTests(unittest.TestCase):
    def test_precedence_and_or(self):
        tree = bs.parse("a OR b AND c")
        self.assertEqual(tree.op, "or")
        self.assertEqual(tree.children[1].op, "and")

    def test_implicit_and_and_not(self):
        tree = bs.parse("python react NOT php")
        self.assertEqual(tree.op, "and")
        self.assertEqual(tree.children[2].op, "not")

    def test_parentheses_and_phrases(self):
        tree = bs.parse('"machine learning" AND (aws OR azure)')
        self.assertEqual(tree.op, "and")
        self.assertEqual(tree.children[0].text, "machine learning")

    def test_syntax_errors(self):
        for bad in ["", "(python", "python OR", "AND python", 'python "unclosed', "()"]:
            with self.subTest(query=bad):
                with self.assertRaises(bs.BooleanSyntaxError):
                    bs.parse(bad)

    def test_matching_uses_skills_and_resume_text(self):
        cand = {"name": "Asha Rao", "skills": "Python, React, Kubernetes",
                "parsed_resume": "Built data pipelines on AWS Lambda."}
        self.assertTrue(bs.matches("python AND (angular OR react)", cand))
        self.assertFalse(bs.matches("python AND php", cand))
        self.assertTrue(bs.matches("k8s", cand))  # alias resolves to tracked skill
        self.assertTrue(bs.matches('"aws lambda"', cand))
        self.assertFalse(bs.matches("java", cand))
        self.assertTrue(bs.matches("NOT java", cand))

    def test_whole_word_only(self):
        cand = {"name": "X", "skills": "", "parsed_resume": "Javascript developer"}
        self.assertFalse(bs.matches("java", cand))


class TenureTests(unittest.TestCase):
    def test_tenure_in_years(self):
        self.assertEqual(tenure_years("2023-01-01", date(2024, 1, 1)), 1.0)
        self.assertIsNone(tenure_years(None, date(2024, 1, 1)))
        self.assertIsNone(tenure_years("2030-01-01", date(2024, 1, 1)))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        # Seed one candidate so every test is independent of run order.
        seed = docx_bytes(["Jane Doe", "jane.doe@example.com", "Python, React, AWS, Docker"])
        r = cls.client.post("/api/resumes", headers=AUTH, files={"file": (
            "cv.docx", seed, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        assert r.status_code == 200, r.text

    def test_auth_required(self):
        self.assertEqual(self.client.get("/api/candidates").status_code, 401)
        self.assertEqual(self.client.get("/api/candidates", headers={"X-User-Email": "other@example.com"}).status_code, 401)

    def test_resume_upload_creates_candidate_and_profile(self):
        data = docx_bytes(["Jane Doe", "jane.doe@example.com", "Python, React, AWS, Docker"])
        r = self.client.post("/api/resumes", headers=AUTH,
                             files={"file": ("cv.docx", data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        self.assertEqual(r.status_code, 200, r.text)
        cands = self.client.get("/api/candidates", headers=AUTH).json()
        jane = next(c for c in cands if c["email"] == "jane.doe@example.com")
        self.assertIn("Python", jane["skills"])

        prof = self.client.get(f"/api/candidates/{jane['id']}/profile", headers=AUTH).json()
        self.assertIsNone(prof["tenure_years"])

        r = self.client.put(f"/api/candidates/{jane['id']}/profile", headers=AUTH,
                            json={"role": "Data Engineer", "date_of_joining": "2022-01-01", "phone": "+91 98765 43210",
                                  "linkedin_url": "https://www.linkedin.com/in/jane"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["role"], "Data Engineer")
        self.assertGreaterEqual(body["tenure_years"], 3.0)
        self.assertEqual(body["phone"], "+91 98765 43210")

    def test_profile_validation(self):
        cid = self.client.get("/api/candidates", headers=AUTH).json()[0]["id"]
        url = f"/api/candidates/{cid}/profile"
        self.assertEqual(self.client.put(url, headers=AUTH, json={"date_of_joining": "2999-01-01"}).status_code, 400)
        self.assertEqual(self.client.put(url, headers=AUTH, json={"date_of_joining": "not-a-date"}).status_code, 400)
        self.assertEqual(self.client.put(url, headers=AUTH, json={"linkedin_url": "linkedin.com/x"}).status_code, 400)
        self.assertEqual(self.client.put(url, headers=AUTH, json={"name": "  "}).status_code, 400)
        self.assertEqual(self.client.get("/api/candidates/999999/profile", headers=AUTH).status_code, 404)

    def test_boolean_search_endpoint(self):
        r = self.client.post("/api/search/boolean", headers=AUTH,
                             json={"query": "python AND (react OR angular) NOT php", "scope": "candidates"})
        self.assertEqual(r.status_code, 200, r.text)
        emails = [c["email"] for c in r.json()["candidates"]]
        self.assertIn("jane.doe@example.com", emails)
        bad = self.client.post("/api/search/boolean", headers=AUTH, json={"query": "python AND"})
        self.assertEqual(bad.status_code, 400)

    def test_job_boards_report_not_configured(self):
        r = self.client.post("/api/search/boolean", headers=AUTH,
                             json={"query": "python", "scope": "job_boards"})
        self.assertEqual(r.status_code, 200, r.text)
        boards = {b["board"]: b for b in r.json()["job_boards"]}
        self.assertEqual(set(boards), {"dice", "monster", "careerbuilder"})
        self.assertFalse(boards["dice"]["configured"])
        self.assertEqual(boards["dice"]["results"], [])

    def test_integrations_status(self):
        r = self.client.get("/api/integrations", headers=AUTH).json()
        self.assertEqual(r["database"], "sqlite")
        self.assertFalse(r["whatsapp"]["configured"])
        self.assertFalse(r["google_calendar"]["configured"])
        self.assertFalse(r["linkedin"]["configured"])

    def test_whatsapp_webhook_verification_and_signature(self):
        os.environ["WHATSAPP_VERIFY_TOKEN"] = "verify-me"
        try:
            ok = self.client.get("/api/integrations/whatsapp/webhook",
                                 params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "123"})
            self.assertEqual(ok.text, "123")
            bad = self.client.get("/api/integrations/whatsapp/webhook",
                                  params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"})
            self.assertEqual(bad.status_code, 403)
        finally:
            os.environ.pop("WHATSAPP_VERIFY_TOKEN", None)
        # Without an app secret every inbound POST is refused, so it cannot trigger outbound messages.
        r = self.client.post("/api/integrations/whatsapp/webhook", json={"entry": []})
        self.assertEqual(r.status_code, 403)

    def test_whatsapp_send_requires_configuration(self):
        r = self.client.post("/api/integrations/whatsapp/send", headers=AUTH, json={"to": "919876543210", "message": "hi"})
        self.assertEqual(r.status_code, 400)

    def test_calendar_booking_requires_configuration(self):
        r = self.client.post("/api/interviews", headers=AUTH, json={
            "candidate_name": "Jane", "candidate_email": "jane.doe@example.com", "interview_date": "2999-01-02",
            "interview_time": "10:00", "add_calendar_event": True})
        self.assertEqual(r.status_code, 400)

    def test_interview_booking_and_analytics(self):
        r = self.client.post("/api/interviews", headers=AUTH, json={
            "candidate_name": "Jane", "candidate_email": "jane.doe@example.com", "interview_date": "2999-01-02",
            "interview_time": "10:00", "mode": "Phone call"})
        self.assertEqual(r.status_code, 200, r.text)
        report = self.client.get("/api/analytics", headers=AUTH).json()
        self.assertGreaterEqual(report["totals"]["candidates"], 1)
        self.assertGreaterEqual(report["totals"]["interviews"], 1)
        self.assertGreaterEqual(report["totals"]["upcoming_interviews"], 1)
        self.assertTrue(any(s["label"] == "Python" for s in report["top_skills"]))
        self.assertIn("Phone call", {m["label"] for m in report["interviews_by_mode"]})

    def test_analytics_filters(self):
        none = self.client.get("/api/analytics", headers=AUTH, params={"skill": "COBOL"}).json()
        self.assertEqual(none["totals"]["candidates"], 0)
        linked = self.client.get("/api/analytics", headers=AUTH, params={"source": "linkedin"}).json()
        self.assertEqual(linked["totals"]["candidates"], 0)
        self.assertEqual(linked["filters"]["source"], "linkedin")

    def test_csv_and_json_export(self):
        r = self.client.get("/api/analytics/export", headers=AUTH, params={"dataset": "candidates", "format": "csv"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("text/csv"))
        header = r.text.splitlines()[0].split(",")
        self.assertEqual(header[:3], ["id", "name", "email"])
        self.assertIn("jane.doe@example.com", r.text)

        self.client.post("/api/interviews", headers=AUTH, json={
            "candidate_name": "Jane", "candidate_email": "jane.doe@example.com", "interview_date": "2999-03-04",
            "interview_time": "09:30"})
        r = self.client.get("/api/analytics/export", headers=AUTH, params={"dataset": "interviews", "format": "json"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()[0]["candidate_email"], "jane.doe@example.com")
        self.assertEqual(r.json()[0]["status"], "upcoming")

        self.assertEqual(self.client.get("/api/analytics/export", headers=AUTH, params={"dataset": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/api/analytics/export", headers=AUTH, params={"format": "xls"}).status_code, 400)

    def test_delete_candidate(self):
        r = self.client.post("/api/resumes", headers=AUTH, files={"file": ("cv.docx", docx_bytes(["Tmp Person", "tmp@example.com", "Go"]),
                                                                          "application/octet-stream")})
        self.assertEqual(r.status_code, 200, r.text)
        cid = next(c["id"] for c in self.client.get("/api/candidates", headers=AUTH).json() if c["email"] == "tmp@example.com")
        self.client.delete(f"/api/candidates/{cid}", headers=AUTH)
        self.assertFalse(any(c["email"] == "tmp@example.com" for c in self.client.get("/api/candidates", headers=AUTH).json()))


class IntegrationUnitTests(unittest.TestCase):
    def test_whatsapp_signature_roundtrip(self):
        import hashlib
        import hmac
        from integrations import WhatsApp
        body = b'{"entry":[]}'
        os.environ["WHATSAPP_APP_SECRET"] = "s3cret"
        try:
            good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
            self.assertTrue(WhatsApp.signature_ok(body, good))
            self.assertFalse(WhatsApp.signature_ok(b'{"tampered":1}', good))
            self.assertFalse(WhatsApp.signature_ok(body, None))
        finally:
            os.environ.pop("WHATSAPP_APP_SECRET", None)

    def test_whatsapp_inbound_extraction(self):
        from integrations import WhatsApp
        payload = {"entry": [{"changes": [{"value": {"messages": [
            {"from": "919876543210", "type": "text", "text": {"body": "visa?"}},
            {"from": "919876543211", "type": "image", "image": {}}]}}]}]}
        self.assertEqual(WhatsApp.inbound_messages(payload), [("919876543210", "visa?")])

    def test_linkedin_state_is_single_use(self):
        from integrations import LinkedIn
        os.environ.update({"LINKEDIN_CLIENT_ID": "id", "LINKEDIN_CLIENT_SECRET": "sec",
                           "LINKEDIN_REDIRECT_URI": "http://localhost:8000/api/integrations/linkedin/callback"})
        try:
            url = LinkedIn.authorize_url()
            self.assertIn("scope=openid+profile+email", url)
            state = url.split("state=")[1].split("&")[0]
            self.assertTrue(LinkedIn.consume_state(state))
            self.assertFalse(LinkedIn.consume_state(state))  # replay rejected
            self.assertFalse(LinkedIn.consume_state("forged"))
        finally:
            for k in ["LINKEDIN_CLIENT_ID", "LINKEDIN_CLIENT_SECRET", "LINKEDIN_REDIRECT_URI"]:
                os.environ.pop(k, None)


class SchemaUpgradeTests(unittest.TestCase):
    def test_old_sqlite_schema_is_upgraded_in_place(self):
        path = os.path.join(TMP, "legacy.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE candidates(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,email TEXT,skills TEXT,parsed_resume TEXT,created_at TEXT)")
        conn.execute("INSERT INTO candidates(name,email,skills,parsed_resume,created_at) VALUES('Old Row','old@example.com','Java','x','2024-01-01T10:00')")
        conn.commit()
        conn.close()

        store = SQLiteStore(path)
        rows = store.find_all("candidates")
        self.assertEqual(rows[0]["name"], "Old Row")
        self.assertIsNone(rows[0]["source"])
        new_id = store.insert("candidates", {"name": "New", "email": "n@example.com", "source": "linkedin"})
        self.assertGreater(new_id, rows[0]["id"])
        store.update("candidates", new_id, {"role": "QA"})
        self.assertEqual(next(r for r in store.find_all("candidates") if r["id"] == new_id)["role"], "QA")
        store.delete("candidates", new_id)
        self.assertEqual(len(store.find_all("candidates")), 1)

    def test_backend_selection_from_url(self):
        from db import build_store
        self.assertEqual(build_store(os.path.join(TMP, "x.db")).backend, "sqlite")
        self.assertIs(type(get_store()), SQLiteStore)


if __name__ == "__main__":
    unittest.main()
