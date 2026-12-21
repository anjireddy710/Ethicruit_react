"""Reports for the analytics dashboard: filtering, aggregation and CSV export.

Everything here works on plain dicts (as returned by db.py), so it is easy to test and does
not depend on the storage backend.
"""
import csv
import io
from collections import Counter
from datetime import date

SOURCE_LABELS = {"resume": "Resume upload", "linkedin": "LinkedIn import"}
CANDIDATE_EXPORT_COLUMNS = ["id", "name", "email", "phone", "location", "source", "role",
                            "date_of_joining", "tenure_years", "skills", "created_at", "linkedin_url"]
INTERVIEW_EXPORT_COLUMNS = ["id", "candidate_name", "candidate_email", "interview_date", "interview_time",
                            "duration_min", "mode", "status", "email_status", "location"]


def parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def tenure_years(date_of_joining, today):
    """Whole-number-free tenure in years (one decimal). None if unknown or in the future."""
    joined = parse_date(date_of_joining)
    if joined is None or joined > today:
        return None
    return round((today - joined).days / 365.25, 1)


def split_skills(value):
    if isinstance(value, list):
        return [s for s in value if s]
    return [s.strip() for s in (value or "").split(",") if s.strip() and s.strip() != "Not Found"]


def _source(c):
    return (c.get("source") or "resume").lower()


def filter_candidates(candidates, date_from=None, date_to=None, source=None, skill=None):
    lo, hi = parse_date(date_from), parse_date(date_to)
    skill_l = (skill or "").strip().lower()
    out = []
    for c in candidates:
        added = parse_date(c.get("created_at"))
        if lo and (added is None or added < lo):
            continue
        if hi and (added is None or added > hi):
            continue
        if source and source != "all" and _source(c) != source:
            continue
        if skill_l and skill_l not in {s.lower() for s in split_skills(c.get("skills"))}:
            continue
        out.append(c)
    return out


def filter_interviews(interviews, candidate_emails, date_from=None, date_to=None, restrict=False):
    lo, hi = parse_date(date_from), parse_date(date_to)
    out = []
    for iv in interviews:
        when = parse_date(iv.get("interview_date"))
        if lo and (when is None or when < lo):
            continue
        if hi and (when is None or when > hi):
            continue
        if restrict and (iv.get("candidate_email") or "").lower() not in candidate_emails:
            continue
        out.append(iv)
    return out


def interview_status(iv, today):
    when = parse_date(iv.get("interview_date"))
    return "upcoming" if when and when >= today else "past"


def _ranked(counter, limit=None):
    items = [{"label": k, "count": v} for k, v in counter.most_common(limit)]
    return items


def _by_month(dates):
    counts = Counter(d.strftime("%Y-%m") for d in dates if d)
    return [{"label": k, "count": counts[k]} for k in sorted(counts)]


def apply_filters(candidates, interviews, filters):
    """Filter both datasets with one set of filters. Interviews follow the candidate filter
    when a source or skill filter is used, so the dashboard and exports agree."""
    cands = filter_candidates(candidates, filters.get("date_from"), filters.get("date_to"),
                              filters.get("source"), filters.get("skill"))
    restrict = bool(filters.get("skill") or (filters.get("source") and filters.get("source") != "all"))
    emails = {(c.get("email") or "").lower() for c in cands if c.get("email")}
    ivs = filter_interviews(interviews, emails, filters.get("date_from"), filters.get("date_to"), restrict)
    return cands, ivs


def export_rows(candidates, interviews, dataset, today, filters=None):
    cands, ivs = apply_filters(candidates, interviews, dict(filters or {}))
    if dataset == "candidates":
        return candidate_rows(cands, today)
    return interview_rows(ivs, today)


def build_report(candidates, interviews, today, filters=None):
    """Aggregate candidates and interviews for the dashboard. `filters` is echoed back."""
    filters = dict(filters or {})
    cands, ivs = apply_filters(candidates, interviews, filters)

    skill_counts = Counter()
    tenures = []
    for c in cands:
        skill_counts.update(split_skills(c.get("skills")))
        t = tenure_years(c.get("date_of_joining"), today)
        if t is not None:
            tenures.append(t)

    statuses = Counter(interview_status(iv, today) for iv in ivs)
    modes = Counter((iv.get("mode") or "Unspecified") for iv in ivs)
    email_states = Counter((iv.get("email_status") or "not sent") for iv in ivs)
    sources = Counter(SOURCE_LABELS.get(_source(c), _source(c).title()) for c in cands)
    skill_total = sum(len(split_skills(c.get("skills"))) for c in cands)

    return {
        "generated_at": today.isoformat(),
        "filters": filters,
        "totals": {
            "candidates": len(cands),
            "avg_skills": round(skill_total / len(cands), 1) if cands else None,
            "placed_with_joining_date": len(tenures),
            "avg_tenure_years": round(sum(tenures) / len(tenures), 1) if tenures else None,
            "interviews": len(ivs),
            "upcoming_interviews": statuses.get("upcoming", 0),
            "emails_sent": email_states.get("sent", 0),
            "emails_failed": email_states.get("failed", 0),
        },
        "candidates_by_source": _ranked(sources),
        "top_skills": _ranked(skill_counts, 15),
        "candidates_per_month": _by_month(parse_date(c.get("created_at")) for c in cands),
        "interviews_per_month": _by_month(parse_date(iv.get("interview_date")) for iv in ivs),
        "interviews_by_mode": _ranked(modes),
        "interview_email_status": _ranked(email_states),
    }


def candidate_rows(candidates, today):
    rows = []
    for c in candidates:
        tenure = tenure_years(c.get("date_of_joining"), today)
        rows.append({
            "id": c.get("id"),
            "name": c.get("name") or "",
            "email": c.get("email") or "",
            "phone": c.get("phone") or "",
            "location": c.get("location") or "",
            "source": SOURCE_LABELS.get(_source(c), _source(c).title()),
            "role": c.get("role") or "",
            "date_of_joining": c.get("date_of_joining") or "",
            "tenure_years": "" if tenure is None else tenure,
            "skills": "; ".join(split_skills(c.get("skills"))),
            "created_at": c.get("created_at") or "",
            "linkedin_url": c.get("linkedin_url") or "",
        })
    return rows


def interview_rows(interviews, today):
    return [{
        "id": iv.get("id"),
        "candidate_name": iv.get("candidate_name") or "",
        "candidate_email": iv.get("candidate_email") or "",
        "interview_date": iv.get("interview_date") or "",
        "interview_time": iv.get("interview_time") or "",
        "duration_min": iv.get("duration_min") or "",
        "mode": iv.get("mode") or "",
        "status": interview_status(iv, today),
        "email_status": iv.get("email_status") or "not sent",
        "location": iv.get("location") or "",
    } for iv in interviews]


def to_csv(rows, columns):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()
