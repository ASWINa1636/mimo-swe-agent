"""Local-only dashboard API for MiMo real_agent v1.2.
Run from project root: python app.py
Do not expose this server publicly: it executes repository tests via Docker.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import uuid
from collections import deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from integration import github_client as github

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results' / 'real_agent'
CLONES = ROOT / 'data' / 'github_workspaces'
HTML = ROOT / 'docs' / 'index.html'
HOSTS = {'127.0.0.1:8000', 'localhost:8000'}
ORIGINS = {'http://' + host for host in HOSTS}
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.RLock()
JOBS: dict = {}
ACTIVE = None
RUN_NAME = re.compile(r'\d{8}T\d{12}Z\Z')
app = FastAPI(title='MiMo Agent Local API', docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware('http')
async def local_guard(request: Request, call_next):
    # Reject DNS rebinding, cross-origin access and unauthorized state changes.
    if request.headers.get('host', '').lower() not in HOSTS:
        return JSONResponse({'detail': 'Local host only'}, status_code=403)
    origin = request.headers.get('origin')
    if origin and origin not in ORIGINS:
        return JSONResponse({'detail': 'Cross-origin requests are disabled'}, status_code=403)
    if request.method not in ('GET', 'HEAD'):
        if origin not in ORIGINS or not secrets.compare_digest(request.headers.get('x-mimo-token',''), TOKEN):
            return JSONResponse({'detail': 'Local session authorization required'}, status_code=403)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


class Task(BaseModel):
    repo: str = Field(default="", max_length=2048)
    issue_url: str = Field(default="", max_length=512)
    issue: str = Field(min_length=1, max_length=12000)
    test: str = Field(default='python -m pytest -q', min_length=1, max_length=1000)
    attempts: int = Field(default=2, ge=1, le=3)
    budget: int = Field(default=20000, ge=1000, le=50000)
    task_seconds: int = Field(default=180, ge=30, le=300)
    test_timeout: int = Field(default=30, ge=5, le=60)
    public_code: bool = False


def result_path(value: str):
    try:
        p = Path(value).resolve()
        if p.parent == RESULTS.resolve() and RUN_NAME.fullmatch(p.name) and p.is_dir():
            return p
    except (OSError, ValueError):
        pass
    return None


def command(task: Task, repo: Path):
    return [sys.executable, '-u', '-m', 'real_agent', '--repo', str(repo),
            '--issue='+task.issue, '--test='+task.test, '--public-code',
            '--image', 'mimo-mini-swe:pilot-v1', '--attempts', str(task.attempts),
            '--budget', str(task.budget), '--task-seconds', str(task.task_seconds),
            '--test-timeout', str(task.test_timeout)]


def worker(job_id, cmd=None, task=None):
    global ACTIVE
    job = JOBS[job_id]
    try:
        if task is not None:
            meta = github.fetch_issue(task.issue_url)
            with LOCK: job['logs'].append('[GitHub] Cloning '+meta['repo']+' / '+meta['branch'])
            checkout, head = github.clone_issue(meta, CLONES/job_id/'source')
            meta['head'] = head
            with LOCK:
                job['github'] = meta
                job['checkout'] = checkout
                job['logs'].append('[GitHub] Snapshot '+head)
            cmd = command(task, checkout)
        env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
        with subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding='utf-8', errors='replace', shell=False) as proc:
            for line in proc.stdout:
                line = line.rstrip('\r\n')
                with LOCK:
                    job['logs'].append(line[:6000])
                    if line.startswith('Results: '):
                        p = result_path(line[len('Results: '):].strip())
                        if p: job['result_dir'] = p
            code = proc.wait()
        with LOCK:
            p = job.get('result_dir')
            if p and (p/'summary.json').is_file():
                job['summary'] = json.loads((p/'summary.json').read_text(encoding='utf-8'))
            job['status'] = job.get('summary', {}).get('status', 'completed' if code == 0 else 'failed')
            job['exit_code'] = code
    except Exception as exc:
        with LOCK:
            job['status'] = 'dashboard_error'
            job['logs'].append(f'[Dashboard] {type(exc).__name__}: {str(exc)[:500]}')
    finally:
        with LOCK:
            ACTIVE = None


@app.get('/')
def home():
    return FileResponse(HTML, media_type='text/html')


@app.get('/api/health')
def health():
    with LOCK:
        return {'service': 'mimo-local', 'online': True, 'session_token': TOKEN, 'active_job': ACTIVE}


class IssueRequest(BaseModel):
    url: str = Field(min_length=1,max_length=512)


@app.post('/api/github/issue')
def issue_lookup(req: IssueRequest):
    try: return github.fetch_issue(req.url)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(400, str(exc)[:300]) from None


@app.post('/api/tasks', status_code=202)
def start(task: Task):
    global ACTIVE
    if not task.public_code:
        raise HTTPException(400, 'Confirm permission to send selected source to cloud providers.')
    if not task.issue.strip() or not task.test.strip():
        raise HTTPException(400, 'Issue and test command are required.')
    if bool(task.repo.strip()) == bool(task.issue_url.strip()):
        raise HTTPException(400, 'Choose exactly one: a local path or a GitHub issue URL.')
    repo = None
    if task.issue_url:
        try: github.parse_issue(task.issue_url)
        except ValueError as exc: raise HTTPException(400,str(exc)) from None
    else:
        try: repo = Path(task.repo).expanduser().resolve(strict=True)
        except (OSError, ValueError): raise HTTPException(400, 'Local repository path does not exist.') from None
        if not repo.is_dir() or not (repo/'.git').exists():
            raise HTTPException(400, 'Choose a local Git repository root.')
    with LOCK:
        if ACTIVE is not None:
            raise HTTPException(409, 'A task is already running.')
        # Limit dashboard memory; full CLI summaries remain on disk.
        while len(JOBS) >= 20:
            del JOBS[next(iter(JOBS))]
        job_id = uuid.uuid4().hex
        JOBS[job_id] = {'status':'running','logs':deque(maxlen=500),'summary':{},'result_dir':None}
        ACTIVE = job_id
        try:
            threading.Thread(target=worker, args=(job_id,command(task,repo) if repo else None,task if not repo else None), daemon=True).start()
        except Exception:
            ACTIVE = None
            del JOBS[job_id]
            raise
    return {'id':job_id,'status':'running'}


@app.get('/api/tasks/{job_id}')
def status(job_id: str):
    with LOCK:
        job = JOBS.get(job_id)
        if not job: raise HTTPException(404, 'Task is not in this server session.')
        p = job.get('result_dir')
        return {'id':job_id,'status':job['status'],'logs':list(job['logs']),
                'summary':job['summary'], 'patch_available':bool(p and (p/'solution.patch').is_file()),
                'result_folder':p.name if p else None, 'github':job.get('github'),
                'publish_state':job.get('publish_state'), 'pr':job.get('pr'), 'publish_error':job.get('publish_error')}


@app.get('/api/tasks/{job_id}/patch')
def patch(job_id: str):
    with LOCK:
        job = JOBS.get(job_id)
        p = job.get('result_dir') if job else None
        if not p or not (p/'solution.patch').is_file():
            raise HTTPException(404, 'No verified patch available.')
        return FileResponse(p/'solution.patch', media_type='text/plain', filename='solution.patch')


class PublishRequest(BaseModel):
    destination: str = Field(min_length=3,max_length=201)
    digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    approve: bool = False


def publishable(job):
    return bool(job and job.get('github') and job.get('status')=='verified_fix' and
                job.get('result_dir') and (job['result_dir']/'solution.patch').is_file())


@app.get('/api/tasks/{job_id}/review')
def review(job_id: str):
    with LOCK:
        job=JOBS.get(job_id)
        if not publishable(job): raise HTTPException(409,'Only a verified GitHub issue task can be published.')
        p=job['result_dir']/'solution.patch'
        if p.stat().st_size>200000: raise HTTPException(400,'Patch too large for dashboard review.')
        return {'patch':p.read_text(encoding='utf-8'),'digest':github.sha256(p), 'github':job['github']}


def publish_worker(job_id, request):
    global ACTIVE
    job=JOBS[job_id]
    try:
        pr=github.publish_verified(job['github'],job['checkout'],job['result_dir']/'solution.patch',
                                   job['summary'],request.destination,request.digest,job_id,CLONES/job_id/'publish')
        with LOCK:
            job['pr']=pr
            job['publish_state']='published'
            job['logs'].append('[GitHub] Draft pull request created: '+pr['url'])
    except Exception as exc:
        with LOCK:
            job['publish_state']='publish_failed'
            job['publish_error']=str(exc)[:500]
            job['logs'].append('[GitHub] '+job['publish_error'])
    finally:
        with LOCK: ACTIVE=None


@app.post('/api/tasks/{job_id}/publish', status_code=202)
def publish(job_id: str, req: PublishRequest):
    global ACTIVE
    if not req.approve: raise HTTPException(400,'Review the patch and explicitly approve push and draft PR creation.')
    try: github.repo_name(req.destination)
    except ValueError as exc: raise HTTPException(400,str(exc)) from None
    with LOCK:
        job=JOBS.get(job_id)
        if not publishable(job): raise HTTPException(409,'No verified GitHub issue patch.')
        if ACTIVE is not None or job.get('publish_state'):
            raise HTTPException(409,'Busy or already attempted publishing. Check GitHub before retrying.')
        if github.sha256(job['result_dir']/'solution.patch')!=req.digest:
            raise HTTPException(409,'Patch changed. Review again.')
        ACTIVE=job_id
        job['publish_state']='publishing'
        try: threading.Thread(target=publish_worker,args=(job_id,req),daemon=True).start()
        except Exception:
            ACTIVE=None
            job['publish_state']='publish_failed'
            raise
    return {'id':job_id,'publish_state':'publishing'}


if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=8000, workers=1)
