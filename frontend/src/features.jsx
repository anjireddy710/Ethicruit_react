import React, { useEffect, useState } from 'react';
import { Activity, ArrowLeft, Briefcase, Calendar, Check, Clock, Download, ExternalLink, Globe, Layers, Mail, MessageCircle, Plug, RefreshCw, Save, Search, Send, Target, Users } from 'lucide-react';
import './features.css';

const BOARD_ORDER = ['dice', 'monster', 'careerbuilder'];

function initials(name) {
  return (name || '?').split(' ').slice(0, 2).map(x => x[0]).join('').toUpperCase();
}

function Field({ label, children }) {
  return <label className="feature-field">{label}{children}</label>;
}

function Tags({ items }) {
  if (!items || items.length === 0) return <small className="muted">No skills recorded</small>;
  return <div className="skill-tags">{items.map(s => <span key={s}>{s}</span>)}</div>;
}

function Status({ ok, yes = 'Connected', no = 'Not configured' }) {
  return <span className={`status ${ok ? 'good' : 'neutral'}`}>{ok ? yes : no}</span>;
}

function query(params) {
  const q = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v !== '' && v !== null && v !== undefined) q.set(k, v); });
  const s = q.toString();
  return s ? `?${s}` : '';
}

// Download an export. Plain links cannot send the X-User-Email header, so fetch with it and save the blob.
async function download(API, user, path, filename, flash) {
  try {
    const r = await fetch(API + path, { headers: { 'X-User-Email': user } });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      throw Error(d.detail || 'Export failed');
    }
    const blob = await r.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    flash(e.message);
  }
}

/* ------------------------------------------------------------------ Profile */
export function ProfileView({ candidateId, req, flash, onBack, onChanged }) {
  const [profile, setProfile] = useState(null);
  const [form, setForm] = useState({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!candidateId) return;
    req(`/api/candidates/${candidateId}/profile`)
      .then(p => { setProfile(p); setForm(fromProfile(p)); })
      .catch(e => flash(e.message));
  }, [candidateId]);

  if (!candidateId) {
    return <section className="panel"><div className="empty"><Users size={25} /><b>No candidate selected</b><small>Open a candidate from the Candidates list to see their profile.</small><button className="outline" onClick={onBack}>Go to candidates</button></div></section>;
  }
  if (!profile) return <section className="panel"><small className="muted">Loading profile…</small></section>;

  const set = k => e => setForm({ ...form, [k]: e.target.value });

  async function save(e) {
    e.preventDefault();
    setBusy(true);
    try {
      const updated = await req(`/api/candidates/${candidateId}/profile`, { method: 'PUT', body: JSON.stringify(form) });
      setProfile(updated);
      setForm(fromProfile(updated));
      flash('Profile saved');
      onChanged && onChanged();
    } catch (err) {
      flash(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="feature-stack">
      <section className="panel profile-hero">
        <button className="outline small" onClick={onBack}><ArrowLeft size={15} /> Back to candidates</button>
        <div className="profile-head">
          <div className="avatar large">{initials(profile.name)}</div>
          <div className="profile-id">
            <b>{profile.name}</b>
            <small>{profile.role || 'Role not set'} · {profile.source === 'linkedin' ? 'Imported from LinkedIn' : 'Resume upload'}</small>
          </div>
          <div className="tenure">
            <span>Tenure</span>
            <strong>{profile.tenure_years === null ? '—' : profile.tenure_years}</strong>
            <small>{profile.tenure_years === null ? 'Add a date of joining' : profile.tenure_years === 1 ? 'year' : 'years'}</small>
          </div>
        </div>
      </section>

      <div className="feature-grid-2">
        <section className="panel">
          <div className="section-head"><div><b>Personal information</b><small>Contact details kept with this candidate.</small></div><span className="icon-square"><Users /></span></div>
          <form className="booking-form" onSubmit={save}>
            <Field label="Full name"><input required value={form.name} onChange={set('name')} /></Field>
            <Field label="Email"><input value={profile.email} disabled /></Field>
            <div className="form-grid">
              <Field label="Phone"><input placeholder="+91 …" value={form.phone} onChange={set('phone')} /></Field>
              <Field label="Location"><input placeholder="City, Country" value={form.location} onChange={set('location')} /></Field>
            </div>
            <Field label="LinkedIn URL"><input placeholder="https://www.linkedin.com/in/…" value={form.linkedin_url} onChange={set('linkedin_url')} /></Field>

            <div className="section-sub"><Briefcase size={15} /> Professional</div>
            <div className="form-grid">
              <Field label="Role"><input placeholder="e.g. Data Engineer" value={form.role} onChange={set('role')} /></Field>
              <Field label="Date of joining"><input type="date" max={new Date().toISOString().slice(0, 10)} value={form.date_of_joining} onChange={set('date_of_joining')} /></Field>
            </div>
            <button className="primary full" disabled={busy}><Save size={16} /> {busy ? 'Saving…' : 'Save profile'}</button>
          </form>
        </section>

        <section className="panel">
          <div className="section-head"><div><b>Skills</b><small>{profile.skills.length} tracked</small></div><span className="icon-square"><Target /></span></div>
          <Tags items={profile.skills} />
          <div className="section-sub"><Calendar size={15} /> Interview history</div>
          {profile.interviews.length === 0
            ? <small className="muted">No interviews booked with this email yet.</small>
            : profile.interviews.map(iv => (
              <div className="mini-row" key={iv.id}>
                <Clock size={14} />
                <span>{iv.interview_date} · {iv.interview_time} · {iv.duration_min || 30} min · {iv.mode}</span>
                <Status ok={iv.email_status === 'sent'} yes="Emailed" no={iv.email_status === 'failed' ? 'Email failed' : 'Not emailed'} />
              </div>
            ))}
          <div className="section-sub"><Mail size={15} /> Contact</div>
          <small className="muted">{profile.email || 'No email on file'}</small>
          {profile.created_at && <small className="muted block">Added {profile.created_at.replace('T', ' ')}</small>}
        </section>
      </div>
    </div>
  );
}

function fromProfile(p) {
  return {
    name: p.name || '', phone: p.phone || '', location: p.location || '',
    linkedin_url: p.linkedin_url || '', role: p.role || '', date_of_joining: p.date_of_joining || '',
  };
}

/* ------------------------------------------------------------------ Search */
export function SearchView({ API, user, req, flash, onOpenCandidate }) {
  const [text, setText] = useState('');
  const [scope, setScope] = useState('both');
  const [location, setLocation] = useState('');
  const [boards, setBoards] = useState(BOARD_ORDER);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [integrations, setIntegrations] = useState(null);
  const [wa, setWa] = useState({ to: '', message: '' });

  useEffect(() => {
    req('/api/integrations').then(setIntegrations).catch(() => {});
  }, []);

  async function run(e) {
    e.preventDefault();
    setBusy(true);
    try {
      setResult(await req('/api/search/boolean', {
        method: 'POST',
        body: JSON.stringify({ query: text, scope, location, boards }),
      }));
    } catch (err) {
      flash(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function sendWhatsApp(e) {
    e.preventDefault();
    try {
      await req('/api/integrations/whatsapp/send', { method: 'POST', body: JSON.stringify(wa) });
      flash('WhatsApp message sent');
      setWa({ ...wa, message: '' });
    } catch (err) {
      flash(err.message);
    }
  }

  function linkedInLink() {
    const url = `${API}/api/integrations/linkedin/start`;
    navigator.clipboard?.writeText(url).then(() => flash('LinkedIn import link copied'), () => flash(url));
  }

  const toggleBoard = b => setBoards(bs => bs.includes(b) ? bs.filter(x => x !== b) : [...bs, b]);

  return (
    <div className="feature-stack">
      <div className="feature-grid-2">
        <section className="panel">
          <div className="section-head"><div><b>Boolean search</b><small>Search candidates and job boards with AND, OR, NOT, parentheses and "quoted phrases".</small></div><span className="icon-square"><Search /></span></div>
          <form className="booking-form" onSubmit={run}>
            <Field label="Query">
              <textarea rows="3" required placeholder={'python AND (react OR angular) NOT php\n"machine learning" AND aws'} value={text} onChange={e => setText(e.target.value)} />
            </Field>
            <div className="form-grid">
              <Field label="Search in">
                <select value={scope} onChange={e => setScope(e.target.value)}>
                  <option value="both">Candidates and job boards</option>
                  <option value="candidates">Candidates only</option>
                  <option value="job_boards">Job boards only</option>
                </select>
              </Field>
              <Field label="Location (job boards)"><input placeholder="e.g. Bengaluru" value={location} onChange={e => setLocation(e.target.value)} /></Field>
            </div>
            <div className="checkrow">
              {BOARD_ORDER.map(b => (
                <label key={b} className="checkline">
                  <input type="checkbox" checked={boards.includes(b)} onChange={() => toggleBoard(b)} /> {b === 'careerbuilder' ? 'CareerBuilder' : b[0].toUpperCase() + b.slice(1)}
                </label>
              ))}
            </div>
            <button className="primary full" disabled={busy}><Search size={16} /> {busy ? 'Searching…' : 'Run search'}</button>
          </form>
        </section>

        <section className="panel">
          <div className="section-head"><div><b>Connections</b><small>Set these in the backend environment.</small></div><span className="icon-square"><Plug /></span></div>
          <div className="conn-list">
            <div className="conn"><MessageCircle size={16} /><span>WhatsApp Cloud API</span><Status ok={integrations?.whatsapp?.configured} /></div>
            <div className="conn"><Calendar size={16} /><span>Google Calendar</span><Status ok={integrations?.google_calendar?.configured} /></div>
            <div className="conn"><Globe size={16} /><span>LinkedIn sign-in</span><Status ok={integrations?.linkedin?.configured} /></div>
            {BOARD_ORDER.map(b => (
              <div className="conn" key={b}><Briefcase size={16} /><span>{integrations?.job_boards?.[b]?.label || b}</span><Status ok={integrations?.job_boards?.[b]?.configured} /></div>
            ))}
            <div className="conn"><Layers size={16} /><span>Database</span><small className="muted">{integrations?.database || '…'}</small></div>
          </div>
          <div className="section-sub"><ExternalLink size={15} /> LinkedIn import link</div>
          <small className="muted">Share this link with a candidate. When they approve sign-in, their verified name and email are added to Candidates.</small>
          <button className="outline full" onClick={linkedInLink}><ExternalLink size={15} /> Copy LinkedIn import link</button>

          <div className="section-sub"><Send size={15} /> Send a WhatsApp message</div>
          <form className="booking-form" onSubmit={sendWhatsApp}>
            <Field label="Phone (with country code)"><input required placeholder="919876543210" value={wa.to} onChange={e => setWa({ ...wa, to: e.target.value })} /></Field>
            <Field label="Message"><textarea rows="2" required value={wa.message} onChange={e => setWa({ ...wa, message: e.target.value })} /></Field>
            <button className="outline full" type="submit"><Send size={15} /> Send</button>
          </form>
        </section>
      </div>

      {result && (
        <section className="panel">
          <div className="section-head">
            <div><b>Results for “{result.query}”</b><small>{result.candidates.length} candidate{result.candidates.length === 1 ? '' : 's'} matched{result.job_boards.length ? ` · ${result.job_boards.reduce((n, b) => n + b.results.length, 0)} job postings` : ''}</small></div>
            <span className="icon-square"><Check /></span>
          </div>
          {result.candidates.length > 0 && (
            <div className="result-list">
              {result.candidates.map(c => (
                <button className="result-row" key={c.id} onClick={() => onOpenCandidate && onOpenCandidate(c.id)}>
                  <div className="avatar">{initials(c.name)}</div>
                  <div className="result-main"><b>{c.name}</b><small>{c.email}</small></div>
                  <Tags items={c.skills} />
                </button>
              ))}
            </div>
          )}
          {result.job_boards.map(b => (
            <div className="board" key={b.board}>
              <div className="board-head"><b>{b.label}</b><Status ok={b.configured} yes={`${b.results.length} results`} no="Not configured" /></div>
              {b.error && <small className="muted block">{b.error}</small>}
              {b.results.map((j, i) => (
                <div className="job-row" key={i}>
                  <div className="result-main"><b>{j.title || 'Untitled role'}</b><small>{[j.company, j.location, j.posted].filter(Boolean).join(' · ')}</small></div>
                  {j.url && <a href={j.url} target="_blank" rel="noreferrer">Open <ExternalLink size={13} /></a>}
                </div>
              ))}
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Reports */
function BarList({ title, items, unit = '', labelFor = x => x.label }) {
  const max = Math.max(1, ...items.map(i => i.count));
  return (
    <div className="bar-card">
      <b>{title}</b>
      {items.length === 0 && <small className="muted block">No data for these filters.</small>}
      {items.map(i => (
        <div className="bar-row" key={i.label}>
          <span className="bar-label">{labelFor(i)}</span>
          <div className="bar-track"><i style={{ width: `${(i.count / max) * 100}%` }} /></div>
          <span className="bar-value">{i.count}{unit}</span>
        </div>
      ))}
    </div>
  );
}

export function ReportsView({ API, user, req, flash }) {
  const [filters, setFilters] = useState({ date_from: '', date_to: '', source: 'all', skill: '' });
  const [report, setReport] = useState(null);
  const [busy, setBusy] = useState(false);

  async function load(f = filters) {
    setBusy(true);
    try {
      setReport(await req('/api/analytics' + query({ ...f, source: f.source === 'all' ? '' : f.source })));

    } catch (e) {
      flash(e.message);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => { load(); }, []);

  const set = k => e => setFilters({ ...filters, [k]: e.target.value });
  const filterParams = () => ({ ...filters, source: filters.source === 'all' ? '' : filters.source });
  const exportFile = (dataset, format, name) =>
    download(API, user, '/api/analytics/export' + query({ dataset, format, ...filterParams() }), name, flash);
  const t = report?.totals;

  return (
    <div className="feature-stack">
      <section className="panel">
        <div className="section-head">
          <div><b>Reports</b><small>Filter the pipeline, then export the same view as CSV or JSON.</small></div>
          <span className="icon-square"><Activity /></span>
        </div>
        <form className="report-filters" onSubmit={e => { e.preventDefault(); load(); }}>
          <Field label="From"><input type="date" value={filters.date_from} onChange={set('date_from')} /></Field>
          <Field label="To"><input type="date" value={filters.date_to} onChange={set('date_to')} /></Field>
          <Field label="Source">
            <select value={filters.source} onChange={set('source')}>
              <option value="all">All sources</option>
              <option value="resume">Resume upload</option>
              <option value="linkedin">LinkedIn import</option>
            </select>
          </Field>
          <Field label="Skill"><input placeholder="e.g. Python" value={filters.skill} onChange={set('skill')} /></Field>
          <button className="primary" disabled={busy}><RefreshCw size={15} /> {busy ? 'Updating…' : 'Apply'}</button>
        </form>
        <div className="export-row">
          <button className="outline" onClick={() => exportFile('candidates', 'csv', 'ethicruit-candidates.csv')}><Download size={15} /> Candidates CSV</button>
          <button className="outline" onClick={() => exportFile('interviews', 'csv', 'ethicruit-interviews.csv')}><Download size={15} /> Interviews CSV</button>
          <button className="outline" onClick={() => exportFile('candidates', 'json', 'ethicruit-candidates.json')}><Download size={15} /> Candidates JSON</button>
        </div>
      </section>

      {report && t && (
        <>
          <section className="kpis">
            <div className="kpi"><div className="kpi-top"><span>Candidates</span><Users size={18} /></div><strong>{t.candidates}</strong><small>Matching filters</small></div>
            <div className="kpi"><div className="kpi-top"><span>Interviews</span><Calendar size={18} /></div><strong>{t.interviews}</strong><small>{t.upcoming_interviews} upcoming</small></div>
            <div className="kpi"><div className="kpi-top"><span>Avg. skills</span><Target size={18} /></div><strong>{t.avg_skills ?? '—'}</strong><small>Per candidate</small></div>
            <div className="kpi"><div className="kpi-top"><span>Avg. tenure</span><Briefcase size={18} /></div><strong>{t.avg_tenure_years ?? '—'}</strong><small>{t.placed_with_joining_date} with a joining date</small></div>
            <div className="kpi"><div className="kpi-top"><span>Emails sent</span><Mail size={18} /></div><strong>{t.emails_sent}</strong><small>{t.emails_failed} failed</small></div>
          </section>
          <div className="feature-grid-2">
            <section className="panel"><BarList title="Candidates by source" items={report.candidates_by_source} /></section>
            <section className="panel"><BarList title="Top skills" items={report.top_skills} /></section>
            <section className="panel"><BarList title="Candidates added per month" items={report.candidates_per_month} /></section>
            <section className="panel"><BarList title="Interviews per month" items={report.interviews_per_month} /></section>
            <section className="panel"><BarList title="Interviews by format" items={report.interviews_by_mode} /></section>
            <section className="panel"><BarList title="Invitation email status" items={report.interview_email_status} /></section>
          </div>
          <small className="muted block">Generated {report.generated_at}. Interview and candidate filters apply together: a skill or source filter narrows interviews to those candidates.</small>
        </>
      )}
    </div>
  );
}
