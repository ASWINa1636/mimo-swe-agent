"""Two-stage EvalPlus evaluation: free Nemotron first, then Groq GPT-OSS.
Separate from the single-model public benchmark. Never sends hidden test data.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from evaluation.public_benchmark import ROOT, IMAGE, SYSTEM, docker_call, extract_solution, save_json

NVIDIA = 'nvidia/nemotron-3-ultra-550b-a55b:free'
GPT = 'openai/gpt-oss-120b'
URL = 'https://openrouter.ai/api/v1/chat/completions'


class Quota:
    """Atomic, persistent rolling-window limit for this project's OpenRouter calls.
    Reservations count even if the request fails or the process crashes.
    Does not see requests made by other applications on the same account.
    """
    def __init__(self, path: Path, daily=50, rpm=20):
        if not 1 <= daily <= 50 or not 1 <= rpm <= 20:
            raise ValueError('Free tier caps: daily 1..50; rpm 1..20')
        self.path, self.daily, self.rpm = path, daily, rpm
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS calls (ts REAL NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS calls_ts ON calls(ts)')

    def reserve(self, now=None):
        now = time.time() if now is None else now
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM calls WHERE ts <= ?', (now-86400,))
            daily = db.execute('SELECT COUNT(*) FROM calls').fetchone()[0]
            minute = db.execute('SELECT COUNT(*) FROM calls WHERE ts > ?', (now-60,)).fetchone()[0]
            if daily >= self.daily:
                return 'daily_cap'
            if minute >= self.rpm:
                return 'minute_cap'
            db.execute('INSERT INTO calls VALUES (?)', (now,))
            return None

    def used(self, now=None):
        now = time.time() if now is None else now
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            return db.execute('SELECT COUNT(*) FROM calls WHERE ts > ?', (now-86400,)).fetchone()[0]


class OpenRouterError(RuntimeError):
    def __init__(self, reason, status=None):
        super().__init__(reason)
        self.status = status


class Nemotron:
    def __init__(self, key, quota, timeout=120):
        if not key:
            raise ValueError('OPENROUTER_API_KEY is missing')
        self.key, self.quota, self.timeout = key, quota, timeout
        self.blocked = None

    def generate(self, prompt, max_output):
        if self.blocked:
            return None, {'status': 'skipped', 'reason': self.blocked}
        reason = self.quota.reserve()
        if reason:
            return None, {'status': 'skipped', 'reason': reason}
        payload = {'model': NVIDIA, 'messages': [{'role':'system','content':SYSTEM},
                    {'role':'user','content':prompt}], 'temperature':0.1,
                    'max_tokens':max_output, 'stream':False}
        req = Request(URL, data=json.dumps(payload).encode(), headers={
            'Authorization':'Bearer '+self.key, 'Content-Type':'application/json'}, method='POST')
        try:
            # No SDK automatic retries: exactly one attempted HTTP call per reservation.
            with urlopen(req, timeout=self.timeout) as response:
                data = json.load(response)
            if data.get('error'):
                raise OpenRouterError('api_error')
            choice = data['choices'][0]
            msg = choice['message'].get('content')
            if choice.get('finish_reason') == 'length':
                raise OpenRouterError('truncated_output')
            if not isinstance(msg, str) or not msg.strip():
                raise OpenRouterError('empty_output')
            usage = data.get('usage') or {}
            return msg, {'status':'generated', 'usage':usage,
                         'reported_model':data.get('model')}
        except HTTPError as exc:
            # Quota or account errors: do not hammer the provider again in this run.
            if exc.code in (401, 402, 403, 429):
                self.blocked = f'http_{exc.code}'
            return None, {'status':'api_error','reason':f'http_{exc.code}'}
        except (URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError, OpenRouterError) as exc:
            return None, {'status':'api_error','reason':str(exc) if isinstance(exc, OpenRouterError) else type(exc).__name__}


def verify(raw, task, image, dataset, out, label):
    tid = task['task_id']
    stem = tid.replace('/','_') + '_' + label
    (out/(stem+'_raw.txt')).write_text(raw,encoding='utf-8')
    try:
        solution = extract_solution(raw, task['entry_point'])
    except (SyntaxError, ValueError) as exc:
        return {'status':'invalid_output','base_pass':False,'plus_pass':False,'error':str(exc)}
    (out/(stem+'_solution.py')).write_text(solution,encoding='utf-8')
    try:
        result = docker_call(image,'check',dataset,tid,solution)
        return {'status':'evaluated', **result}
    except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as exc:
        return {'status':'verifier_error','error':str(exc)}


def run_task(task, nvidia, groq, args, out, checkpoint):
    prompt = task['prompt']+'\n\nReturn the complete Python implementation.'
    record = {'task_id':task['task_id'], 'attempts':[]}
    raw, info = nvidia.generate(prompt,args.max_output)
    first = {'provider':'openrouter','model':NVIDIA,**info}
    if raw is not None:
        first.update(verify(raw,task,args.image,args.dataset,out,'nvidia'))
    record['attempts'].append(first)
    checkpoint(record)
    if first.get('plus_pass') or first['status']=='verifier_error':
        record.update(status='resolved' if first.get('plus_pass') else 'verifier_error', final_model=NVIDIA)
        return record
    # Fresh prompt only. No hidden test output, expected values or reference solution.
    second = {'provider':'groq','model':GPT}
    try:
        raw = groq.generate(prompt,system_prompt=SYSTEM,max_tokens=args.max_output)
    except Exception as exc:
        second.update(status='generation_error',error=type(exc).__name__)
    else:
        second.update(verify(raw,task,args.image,args.dataset,out,'gpt'))
    record['attempts'].append(second)
    status = second['status']
    record.update(status='resolved' if second.get('plus_pass') else
                  status if status in ('generation_error','verifier_error') else 'unresolved', final_model=GPT)
    return record


def report(records, selected, total, meta, quota, groq):
    done = [r for r in records if r.get('status') in ('resolved','unresolved')]
    first_pass = sum(bool(r['attempts'][0].get('plus_pass')) for r in done)
    direct_gpt = sum(r['attempts'][0]['status']=='skipped' for r in done)
    rescued = sum(r['status']=='resolved' and len(r['attempts'])==2 for r in done)
    resolved = sum(r['status']=='resolved' for r in done)
    nvidia_attempts = [r['attempts'][0] for r in records if r.get('attempts') and r['attempts'][0]['status']!='skipped']
    return {**meta,'dataset_tasks':total,'selected_tasks':len(selected), 'completed_tasks':len(done),
            'resolved_tasks':resolved,'selected_resolution_rate':resolved/len(selected),
            'completed_resolution_rate':resolved/len(done) if done else None,
            'dataset_coverage':len(done)/total,'nvidia_first_passes':first_pass,
            'gpt_resolutions':rescued,'direct_gpt_tasks':direct_gpt,
            'gpt_recovered_primary_failures':sum(r['status']=='resolved' and len(r['attempts'])==2 and r['attempts'][0]['status']!='skipped' for r in done),
            'nvidia_http_attempts':len(nvidia_attempts), 'nvidia_rolling_24h_used':quota.used(),
            'nvidia_reported_tokens':sum((a.get('usage') or {}).get('total_tokens') or 0 for a in nvidia_attempts),
            'groq_usage':groq.get_usage(), 'tasks':records}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',choices=['humaneval','mbpp'],required=True)
    p.add_argument('--limit',type=int,default=5)
    p.add_argument('--offset',type=int,default=0)
    p.add_argument('--budget',type=int,default=15000,help='Groq session budget only')
    p.add_argument('--max-output',type=int,default=2048)
    p.add_argument('--image',default=IMAGE)
    args=p.parse_args()
    if min(args.limit,args.budget,args.max_output)<1 or args.offset<0:
        p.error('Positive limits and nonnegative offset required')
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    if os.getenv('LLM_PROVIDER','groq').lower() != 'groq' or os.getenv('GROQ_MODEL',GPT)!=GPT:
        p.error('Set LLM_PROVIDER=groq and GROQ_MODEL='+GPT)
    from agent.llm import CodingLLM
    quota=Quota(ROOT/'data'/'openrouter_quota.sqlite3',int(os.getenv('OPENROUTER_DAILY_LIMIT','50')),
                int(os.getenv('OPENROUTER_RPM','20')))
    nvidia=Nemotron(os.getenv('OPENROUTER_API_KEY'),quota,int(os.getenv('OPENROUTER_TIMEOUT','120')))
    manifest=docker_call(args.image,'manifest',args.dataset)
    tasks=manifest['tasks']; selected=tasks[args.offset:args.offset+args.limit]
    if not selected: p.error('No tasks selected')
    out=ROOT/'results'/'evalplus_hybrid'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+args.dataset)
    out.mkdir(parents=True,exist_ok=False)
    meta={k:v for k,v in manifest.items() if k!='tasks'}
    meta.update(protocol='hybrid: Nemotron first; Groq fallback; extended-test binary gate; no hidden feedback',
                offset=args.offset,max_output=args.max_output, image=args.image,
                primary_model=NVIDIA,fallback_model=GPT)
    save_json(out/'selection.json',{'metadata':meta,'task_ids':[t['task_id'] for t in selected]})
    records=[]
    print(f'[Hybrid] {args.dataset} | {len(selected)} tasks | OpenRouter used {quota.used()}/{quota.daily} in rolling 24h',flush=True)
    with CodingLLM() as groq:
        groq.set_session_budget(args.budget)
        for task in selected:
            print('[Task]',task['task_id'],flush=True)
            def checkpoint(row):
                save_json(out/'summary.json',report(records+[row],selected,len(tasks),meta,quota,groq))
                a=row['attempts'][-1]
                print(f"[Primary] {a['status']} | {a.get('reason','')} | plus={a.get('plus_pass')}",flush=True)
            started=time.monotonic()
            record=run_task(task,nvidia,groq,args,out,checkpoint)
            record['execution_time_sec']=round(time.monotonic()-started,3)
            records.append(record)
            save_json(out/'summary.json',report(records,selected,len(tasks),meta,quota,groq))
            print(f"[Result] {record['status']} | {record['final_model']}",flush=True)
            if record['status'] in ('generation_error','verifier_error'):
                print('[Stopped] inspect error; completed tasks saved',flush=True)
                break
        final=report(records,selected,len(tasks),meta,quota,groq)
        print(json.dumps({k:v for k,v in final.items() if k!='tasks'},indent=2))
    print('Results:',out)
    if final['completed_tasks']!=len(selected): raise SystemExit(1)

if __name__=='__main__':
    main()
