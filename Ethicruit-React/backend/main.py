import os, re, sqlite3, io
from datetime import datetime, date
from zoneinfo import ZoneInfo
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from PyPDF2 import PdfReader
import docx
from skills import SKILLS, extract_skills
from auth import parse_emails, check_email
from mailer import EmailError, Interview, MailConfig, send_interview_confirmation

ROOT=Path(__file__).resolve().parent
DB=Path(os.getenv('DATABASE_PATH', str(ROOT/'recruitbot.db')))
TZ_NAME=os.getenv('TIMEZONE','Asia/Kolkata')
try: TZ=ZoneInfo(TZ_NAME)
except Exception: TZ=ZoneInfo('UTC')
MAIL=MailConfig(os.getenv('GMAIL_ADDRESS',''),os.getenv('GMAIL_APP_PASSWORD','').replace(' ',''),os.getenv('RECRUITER_EMAIL',''),os.getenv('MAIL_FROM_NAME','Ethicruit Recruiting'))
app=FastAPI(title='Ethicruit API',version='1.0.0')
app.add_middleware(CORSMiddleware,allow_origins=os.getenv('CORS_ORIGINS','http://localhost:5173').split(','),allow_credentials=True,allow_methods=['*'],allow_headers=['*'])

def db():
 c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
 c.execute('''CREATE TABLE IF NOT EXISTS candidates(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,email TEXT,skills TEXT,parsed_resume TEXT,created_at TEXT)''')
 c.execute('''CREATE TABLE IF NOT EXISTS interviews(id INTEGER PRIMARY KEY AUTOINCREMENT,candidate_email TEXT,interview_date TEXT,interview_time TEXT,candidate_name TEXT,duration_min INTEGER,mode TEXT,location TEXT,notes TEXT,email_status TEXT)''')
 # Migrate databases created by earlier Ethicruit/RecruitBot revisions.
 ccols={r['name'] for r in c.execute('PRAGMA table_info(candidates)')}
 if 'created_at' not in ccols: c.execute('ALTER TABLE candidates ADD COLUMN created_at TEXT')
 icols={r['name'] for r in c.execute('PRAGMA table_info(interviews)')}
 for col,kind in [('candidate_name','TEXT'),('duration_min','INTEGER'),('mode','TEXT'),('location','TEXT'),('notes','TEXT'),('email_status','TEXT')]:
  if col not in icols: c.execute(f'ALTER TABLE interviews ADD COLUMN {col} {kind}')
 c.commit(); return c

def allowed(): return parse_emails(os.getenv('ALLOWED_EMAILS',''))
def auth(x_user_email):
 if not x_user_email or check_email(allowed(),x_user_email) is None: raise HTTPException(401,'Please sign in with an approved recruiter email.')
 return x_user_email.strip().lower()
def candidate_rows(c):
 rows=c.execute('SELECT * FROM candidates ORDER BY id DESC').fetchall(); seen=set(); out=[]
 for r in rows:
  person=(r['email'] or '').lower() or f"id:{r['id']}"
  if person in seen: continue
  seen.add(person); d=dict(r); d['skills']=split_skills(d.get('skills')); out.append(d)
 return out
def split_skills(s): return [x.strip() for x in (s or '').split(',') if x.strip() and x!='Not Found']
def match(skills,jd):
 required=extract_skills(jd); matched=[s for s in required if s in skills]; missing=[s for s in required if s not in skills]
 return {'required':required,'matched':matched,'missing':missing,'score':round(len(matched)*100/len(required)) if required else 0}
def parse_resume(text):
 names=re.findall(r'([A-Z][a-z]+\s[A-Z][a-z]+)',text); emails=re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',text)
 return {'name':names[0] if names else 'Not Found','email':emails[0] if emails else 'Not Found','skills':extract_skills(text),'parsed_resume':text[:500]}
class Login(BaseModel): email:str
class Chat(BaseModel): message:str; candidate:dict|None=None; jd_text:str=''
class Booking(BaseModel): candidate_name:str; candidate_email:str; interview_date:str; interview_time:str; duration_min:int=30; mode:str='Video call'; location:str=''; notes:str=''; send_email:bool=False
class Delete(BaseModel): id:int
@app.get('/api/health')
def health(): return {'status':'ok','product':'Ethicruit'}
@app.get('/api/config')
def config(): return {'sign_in_configured':bool(allowed()),'email_ready':MAIL.ready,'timezone':TZ_NAME,'skills_count':len(SKILLS)}
@app.post('/api/login')
def login(body:Login):
 user=check_email(allowed(),body.email)
 if not user: raise HTTPException(403,'This email does not have access to Ethicruit.')
 return {'email':user}
@app.get('/api/dashboard')
def dashboard(x_user_email:str|None=Header(default=None)):
 auth(x_user_email); c=db(); people=candidate_rows(c); today=date.today().isoformat()
 interviews=c.execute('SELECT COUNT(*) FROM interviews').fetchone()[0]; upcoming=c.execute('SELECT COUNT(*) FROM interviews WHERE interview_date>=?',(today,)).fetchone()[0]
 avg=round(sum(len(x['skills']) for x in people)/len(people),1) if people else None
 return {'candidates':len(people),'interviews':interviews,'upcoming':upcoming,'avg_skills':avg,'skills_count':len(SKILLS)}
@app.post('/api/resumes')
async def upload_resume(file:UploadFile=File(...),x_user_email:str|None=Header(default=None)):
 auth(x_user_email); data=await file.read(); name=(file.filename or '').lower()
 try:
  if name.endswith('.pdf'): text=''.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(data)).pages)
  elif name.endswith('.docx'): text='\n'.join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
  else: raise HTTPException(400,'Upload a PDF or DOCX resume.')
 except HTTPException: raise
 except Exception as e: raise HTTPException(400,f'Could not read this resume: {e}')
 cand=parse_resume(text); c=db(); now=datetime.now(TZ).isoformat(timespec='minutes'); existing=None
 if cand['email']!='Not Found': existing=c.execute('SELECT id FROM candidates WHERE lower(email)=lower(?)',(cand['email'],)).fetchone()
 vals=(cand['name'],', '.join(cand['skills']) or 'Not Found',cand['parsed_resume'],now)
 if existing: c.execute('UPDATE candidates SET name=?,skills=?,parsed_resume=?,created_at=? WHERE id=?',(*vals,existing['id']))
 else: c.execute('INSERT INTO candidates(name,skills,parsed_resume,created_at,email) VALUES(?,?,?,?,?)',(*vals,cand['email']))
 c.commit(); return cand
@app.post('/api/match')
def job_match(body:dict,x_user_email:str|None=Header(default=None)):
 auth(x_user_email); return match(body.get('skills',[]),body.get('jd_text',''))
@app.get('/api/candidates')
def candidates(x_user_email:str|None=Header(default=None)):
 auth(x_user_email); return candidate_rows(db())
@app.delete('/api/candidates/{candidate_id}')
def remove_candidate(candidate_id:int,x_user_email:str|None=Header(default=None)):
 auth(x_user_email); c=db(); c.execute('DELETE FROM candidates WHERE id=?',(candidate_id,)); c.commit(); return {'deleted':True}
@app.get('/api/interviews')
def interviews(x_user_email:str|None=Header(default=None)):
 auth(x_user_email); c=db(); return [dict(r) for r in c.execute('SELECT * FROM interviews ORDER BY interview_date,interview_time').fetchall()]
@app.post('/api/interviews')
def book(body:Booking,x_user_email:str|None=Header(default=None)):
 auth(x_user_email)
 if not re.fullmatch(r'[\w.+-]+@[\w-]+\.[\w.-]+',body.candidate_email.strip()): raise HTTPException(400,'Enter a valid candidate email.')
 if body.duration_min not in [30,45,60,90]: raise HTTPException(400,'Choose a supported interview duration.')
 try: start=datetime.fromisoformat(body.interview_date+'T'+body.interview_time).replace(tzinfo=TZ)
 except: raise HTTPException(400,'Invalid date or time.')
 if start<=datetime.now(TZ): raise HTTPException(400,'Choose a future date and time.')
 iv=Interview(body.candidate_email.strip(),body.candidate_name.strip(),start,body.duration_min,body.mode,body.location.strip(),body.notes.strip())
 c=db(); cur=c.execute('INSERT INTO interviews(candidate_email,interview_date,interview_time,candidate_name,duration_min,mode,location,notes,email_status) VALUES(?,?,?,?,?,?,?,?,?)',(iv.candidate_email,start.date().isoformat(),start.strftime('%H:%M'),iv.candidate_name,iv.duration_min,iv.mode,iv.location,iv.notes,'pending')); iid=cur.lastrowid; c.commit(); status='not sent'; message='Interview booked.'
 if body.send_email:
  if not MAIL.ready: raise HTTPException(400,'Email is not configured on the backend.')
  try: send_interview_confirmation(iv,MAIL); status='sent'; message='Interview booked and confirmation sent.'
  except EmailError as e: status='failed'; message=f'Interview booked, but email failed: {e}'
 c.execute('UPDATE interviews SET email_status=? WHERE id=?',(status,iid)); c.commit(); return {'id':iid,'email_status':status,'message':message}
@app.delete('/api/interviews/{interview_id}')
def remove_interview(interview_id:int,x_user_email:str|None=Header(default=None)):
 auth(x_user_email); c=db(); c.execute('DELETE FROM interviews WHERE id=?',(interview_id,)); c.commit(); return {'deleted':True}
@app.post('/api/chat')
def chat(body:Chat,x_user_email:str|None=Header(default=None)):
 auth(x_user_email); q=body.message.lower(); faqs={'what are the roles open':'Please visit the Ethicruit careers page for open positions.','application status':'You can track your application status via your career portal or by contacting HR.','resume shortlisted':'Ethicruit will notify you once your resume is shortlisted for the next round.','skills required':'Skills vary by role; common ones include Python, SQL, Java and problem-solving.','process timeline':'The typical hiring process takes 2–3 weeks including interviews and feedback.','pay range':'Compensation is role-dependent. Details can be shared during the HR round.','visa':'H1B and OPT candidates may be considered depending on client requirements.','client':'Client details are disclosed once you progress to the next stage.'}
 for k,v in faqs.items():
  if k in q:return {'reply':v}
 if 'hello' in q or q.strip() in {'hi','hey'}: return {'reply':"Hello! I'm Ethicruit. I can help parse resumes, check job matches, answer FAQs and schedule recruiter conversations."}
 if any(x in q for x in ['schedule','interview']): return {'reply':'Open the Schedule section to book an interview slot with a recruiter.'}
 if any(x in q for x in ['job','jd','match']):
  if not body.jd_text.strip(): return {'reply':'Paste a job description and I’ll compare it with your resume.'}
  if not body.candidate: return {'reply':'Upload a resume first so I can check the match.'}
  result=match(body.candidate.get('skills',[]),body.jd_text); return {'reply':f"Your profile is a {result['score']}% match. Matching skills: {', '.join(result['matched']) or 'None'}. Missing skills: {', '.join(result['missing']) or 'None'}."}
 if 'resume' in q or 'upload' in q:return {'reply':'Upload your resume (PDF or DOCX) using the Resume panel.'}
 return {'reply':'I didn’t quite get that. Ask about open roles, hiring timelines or visas, or upload a resume to check a job match.'}
