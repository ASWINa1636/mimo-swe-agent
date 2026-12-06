"""Cloud model evaluation using official EvalPlus tasks and correctness checks.
Run from project root. A partial run is a subset result, not full benchmark pass@1.
"""
from __future__ import annotations
import argparse
import ast
import json
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = 'mimo-evalplus:0.3.1'
SYSTEM = 'You are a Python programmer. Follow the user specification exactly. Output only complete Python source code, including required imports and the requested function. No explanations or tests.'


def docker_call(image, action, dataset, task_id=None, solution=None, timeout=240):
    name = 'mimo-evalplus-' + uuid.uuid4().hex[:12]
    cmd = ['docker','run','--rm','-i','--name',name,'--network','none',
           '--read-only','--tmpfs','/tmp:rw,nosuid,nodev,size=128m',
           '--cap-drop','ALL','--security-opt','no-new-privileges',
           '--memory','2g','--cpus','2','--pids-limit','128', '--init', image, action, dataset]
    if task_id:
        cmd += ['--task-id', task_id]
    try:
        r = subprocess.run(cmd, input=json.dumps({'solution':solution}) if solution is not None else '',
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f'Docker verifier exit {r.returncode}: {(r.stderr + r.stdout)[-2000:]}')
        lines = [line.removeprefix('RESULT_JSON:') for line in r.stdout.splitlines() if line.startswith('RESULT_JSON:')]
        if len(lines) != 1:
            raise RuntimeError('Missing or ambiguous verifier result')
        result = json.loads(lines[0])
        if task_id and result.get('task_id') != task_id:
            raise RuntimeError('Verifier returned wrong task ID')
        return result
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        subprocess.run(['docker','rm','-f',name], capture_output=True, timeout=30)
        raise


def extract_solution(raw, entry):
    """Remove an outer Markdown fence only. Do not execute or repair source."""
    text = raw.strip()
    match = re.fullmatch(r'```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n```', text, flags=re.S|re.I)
    if match:
        text = match.group(1)
    tree = ast.parse(text)
    if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == entry for node in tree.body):
        raise ValueError(f'Missing required function: {entry}')
    return text + '\n'


def save_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)


def summary(records, selected, total, meta, usage):
    evaluated = [r for r in records if r['status'] in ('evaluated','invalid_output')]
    base = sum(r.get('base_pass',False) for r in evaluated)
    plus = sum(r.get('plus_pass',False) for r in evaluated)
    n = len(evaluated)
    full = n == total == len(selected)
    return {**meta, 'score_scope':'full' if full else 'subset',
            'dataset_tasks':total, 'selected_tasks':len(selected), 'evaluated_tasks':n,
            'dataset_coverage':n/total, 'selected_coverage':n/len(selected),
            'base_pass_at_1':base/n if n else None, 'plus_pass_at_1':plus/n if n else None,
            'base_passed':base,'plus_passed':plus,
            'generation_or_verifier_errors':len(records)-n, 'usage':usage,'tasks':records}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',choices=['humaneval','mbpp'], required=True)
    p.add_argument('--limit',type=int,default=5)
    p.add_argument('--offset',type=int,default=0)
    p.add_argument('--budget',type=int,default=15000)
    p.add_argument('--max-output',type=int,default=2048)
    p.add_argument('--image',default=IMAGE)
    p.add_argument('--validate',action='store_true',help='Check trusted reference solutions; no API calls')
    args=p.parse_args()
    if min(args.limit,args.budget,args.max_output)<1 or args.offset<0:
        p.error('Positive limit/budget/max-output and nonnegative offset required')
    manifest=docker_call(args.image,'manifest',args.dataset)
    tasks=manifest['tasks']
    selected=tasks[args.offset:args.offset+args.limit]
    if not selected:
        p.error('No tasks selected')
    print(f"[EvalPlus] {args.dataset} | {len(selected)}/{len(tasks)} tasks | version {manifest['evalplus_version']}")
    if args.validate:
        for task in selected:
            result=docker_call(args.image,'reference',args.dataset,task['task_id'])
            if not result['plus_pass']:
                raise RuntimeError(f'Reference validation failed: {result}')
            print(task['task_id'], 'reference passed base + plus')
        print(f'Reference validation passed: {len(selected)}/{len(selected)}; no LLM calls')
        return
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    from agent.llm import CodingLLM
    out=ROOT/'results'/'evalplus'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+args.dataset)
    out.mkdir(parents=True,exist_ok=False)
    records=[]
    meta={k:v for k,v in manifest.items() if k!='tasks'}
    meta.update({'offset':args.offset,'image':args.image,'generation_protocol':'complete-function; one sample; outer fence removal only', 'max_output':args.max_output})
    save_json(out/'selection.json',{'metadata':meta,'task_ids':[t['task_id'] for t in selected]})
    with CodingLLM() as llm:
        llm.set_session_budget(args.budget)
        for task in selected:
            tid=task['task_id']; started=time.monotonic()
            record={'task_id':tid}
            print(f'\n[Task] {tid}',flush=True)
            raw=None
            try:
                raw=llm.generate(task['prompt']+'\n\nReturn the complete Python implementation.', system_prompt=SYSTEM, max_tokens=args.max_output)
            except Exception as exc:
                record.update(status='generation_error', error=type(exc).__name__)
                records.append(record)
                save_json(out/'summary.json',summary(records,selected,len(tasks),meta,llm.get_usage()))
                print(f'[Stopped] {type(exc).__name__}; see LLM logs and remaining budget')
                break
            (out/(tid.replace('/','_')+'_raw.txt')).write_text(raw,encoding='utf-8')
            try:
                solution=extract_solution(raw,task['entry_point'])
            except (SyntaxError,ValueError) as exc:
                record.update(status='invalid_output',base_pass=False,plus_pass=False,error=str(exc))
            else:
                with (out/'samples.jsonl').open('a',encoding='utf-8') as f:
                    f.write(json.dumps({'task_id':tid,'solution':solution},ensure_ascii=True)+'\n')
                try:
                    result=docker_call(args.image,'check',args.dataset,tid,solution)
                    record.update(status='evaluated',**result)
                except (RuntimeError,subprocess.TimeoutExpired) as exc:
                    record.update(status='verifier_error',error=str(exc))
            record['execution_time_sec']=round(time.monotonic()-started,3)
            records.append(record)
            report=summary(records,selected,len(tasks),meta,llm.get_usage())
            save_json(out/'summary.json',report)
            print(f"[Result] {record['status']} | base={record.get('base_pass')} | plus={record.get('plus_pass')}",flush=True)
            if record['status']=='verifier_error':
                print('[Stopped] Inspect Docker verifier error before continuing')
                break
        report=summary(records,selected,len(tasks),meta,llm.get_usage())
        print(json.dumps({k:v for k,v in report.items() if k!='tasks'},indent=2))
    print('Results:',out)
    if report['evaluated_tasks'] != len(selected):
        raise SystemExit(1)

if __name__=='__main__':
    main()
