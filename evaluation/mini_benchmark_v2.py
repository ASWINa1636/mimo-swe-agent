"""Mini-SWE-50: storage-light synthetic repository benchmark for the existing MiMo agent.

Run from the project root. No Hugging Face downloads or per-task images.
Only --offline-check executes the bundled, trusted reference fixtures on the host.
All model-generated code is tested inside a fresh Docker sandbox.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'datasets' / 'mini_swe'
IMAGE = 'mimo-mini-swe:pilot-v1'
PUBLIC = 'tests/test_public.py'
HIDDEN = 'tests/test_hidden.py'


def load_tasks(split, suite='expansion', difficulty='all'):
    tasks = [json.loads(p.read_text(encoding='utf-8'))
             for p in sorted(DATA.glob('mini-*/task.json'))]
    expected = {f'mini-{i:03d}' for i in range(1, 51)}
    ids = [t['instance_id'] for t in tasks]
    if len(ids) != 50 or set(ids) != expected:
        raise RuntimeError(f'Expected the original five and 45 expansion fixtures in {DATA}; missing: {sorted(expected-set(ids))}')
    return [t for t in tasks
            if (split == 'all' or t['split'] == split)
            and (suite == 'all' or (suite == 'pilot') == ('family' not in t))
            and (difficulty == 'all' or t.get('difficulty', 'pilot') == difficulty)]


def fixture_files(task, reference=False, hidden=False):
    files = dict(task['source'])
    if reference:
        files.update(task['reference'])
    files[PUBLIC] = task['public_test']
    if hidden:
        files[HIDDEN] = task['hidden_test']
    return files


def offline_check(tasks):
    """Execute only bundled, human-reviewable fixtures, not generated code."""
    for task in tasks:
        codes = []
        outputs = []
        for ref, hidden in [(False, False), (False, True), (True, True)]:
            with tempfile.TemporaryDirectory(prefix='mini-swe-') as temp:
                for path, code in fixture_files(task, ref, hidden).items():
                    dest = Path(temp) / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(code, encoding='utf-8')
                result = subprocess.run(
                    [sys.executable, '-m', 'pytest', '-q', 'tests'],
                    cwd=temp, env={**os.environ, 'PYTEST_DISABLE_PLUGIN_AUTOLOAD':'1',
                                   'PYTHONDONTWRITEBYTECODE':'1'},
                    capture_output=True, text=True, timeout=30,
                )
                codes.append(result.returncode)
                outputs.append(result.stdout + result.stderr)
        print(f"{task['instance_id']}: public={codes[0]}, buggy={codes[1]}, reference={codes[2]}")
        if codes != [0, 1, 0]:
            print('\n'.join(outputs))
            raise RuntimeError('Invalid fixture: expected [0, 1, 0]')
    print(f'Fixture validation passed: {len(tasks)}/{len(tasks)}')


def checked(sandbox, command):
    result = sandbox.execute(command)
    if result['exit_code'] != 0:
        raise RuntimeError(f"Command failed: {command[0]}: {result['output'][:1000]}")
    return result['output']


def upload(sandbox, files):
    """Seed trusted fixture files without mounting host directories."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as archive:
        for name, source in files.items():
            if name.startswith('/') or '..' in Path(name).parts or '.git' in Path(name).parts:
                raise ValueError('Unsafe fixture path')
            data = source.encode('utf-8')
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            archive.addfile(info, io.BytesIO(data))
    if not sandbox.container.put_archive(sandbox.repo_path, buf.getvalue()):
        raise RuntimeError('Fixture upload failed')


@contextmanager
def repository(task, image, reference=False):
    from environment.sandbox import DockerSandbox
    with DockerSandbox(image) as sandbox:
        checked(sandbox, ['mkdir', '-p', 'tests'])
        upload(sandbox, fixture_files(task, reference))
        checked(sandbox, ['git', 'add', '--all'])
        checked(sandbox, ['git', '-c', 'user.name=Mini-SWE', '-c',
                          'user.email=fixture@example.invalid', 'commit', '-qm', 'Task baseline'])
        yield sandbox


def test_run(sandbox, hidden=False):
    files = [PUBLIC, HIDDEN] if hidden else [PUBLIC]
    result = sandbox.execute(['timeout', '--kill-after=3s', '20s', 'python', '-m',
                              'pytest', '-q', '-p', 'no:cacheprovider', *files])
    code = result['exit_code']
    status = {0:'passed', 1:'failed', 124:'timeout'}.get(code, 'execution_error')
    # Pytest 2 includes collection errors; after a patch, they may be code defects.
    # Keep these separately labelled rather than treating infrastructure as a fix.
    return {'status':status, 'reward': 1 if code == 0 else 0 if code in (1,124) else None,
            'exit_code':code, 'output':result['output'][-12000:]}


def evaluate(task, image, patch=None, reference=False, hidden=True):
    with repository(task, image, reference) as sandbox:
        if patch:
            sandbox.apply_patch(patch)
            changed = set(checked(sandbox, ['git','diff','HEAD','--name-only','--no-renames']).splitlines())
            untracked = checked(sandbox, ['git','ls-files','--others','--exclude-standard']).strip()
            modes = checked(sandbox, ['git','diff','HEAD','--summary']).strip()
            if not changed or not changed <= set(task['source']) or untracked or modes:
                raise ValueError('Patch must modify existing source files only; no path or mode changes')
        if hidden:
            upload(sandbox, {HIDDEN: task['hidden_test']})
        return test_run(sandbox, hidden)


def validate_docker(task, image):
    public = evaluate(task, image, hidden=False)
    baseline = evaluate(task, image)
    reference = evaluate(task, image, reference=True)
    codes = [public['exit_code'],baseline['exit_code'],reference['exit_code']]
    print(f"[Fixture] {task['instance_id']} public/buggy/reference: {codes}")
    if codes != [0,1,0]:
        raise RuntimeError('Invalid Docker fixture: expected [0,1,0]')
    return {'public':public, 'baseline':baseline, 'reference':reference}


def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)


def run_task(task, args, llm, directory):
    from agent.llm import TokenBudgetExceeded
    from agent.solver import CodingAgent
    directory.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    before = llm.get_usage()
    record = {'instance_id':task['instance_id'], 'split':task['split'], 'category':task['category'],
              'family':task.get('family', 'pilot'), 'difficulty':task.get('difficulty','pilot'),
              'model':llm.model, 'status':'pipeline_error', 'reward':None, 'attempts':[]}
    try:
        validation = validate_docker(task, args.image)
        save(directory/'fixture_validation.json', validation)
        record.update(status='unresolved', reward=0)
        feedback = ''
        with repository(task, args.image) as sandbox:
            agent = CodingAgent(sandbox, llm=llm)
            for attempt in range(1,args.attempts+1):
                item = {'attempt':attempt}
                record['attempts'].append(item)
                try:
                    print(f'[Mini-SWE] Attempt {attempt}/{args.attempts}')
                    try:
                        patch = agent.solve(task['prompt'], feedback=feedback)
                    except TokenBudgetExceeded:
                        raise
                    except (ValueError, RuntimeError) as error:
                        item.update(status='agent_error',error=str(error))
                        feedback = 'Previous agent attempt failed: '+str(error)[:600]
                        print('[Agent error]',error)
                        continue
                    (directory/f'attempt_{attempt}.patch').write_text(patch,encoding='utf-8')
                    result = evaluate(task,args.image,patch=patch)
                    save(directory/f'attempt_{attempt}_verification.json',result)
                    item.update(status=result['status'],reward=result['reward'])
                    print(f"[Verifier] {result['status']} | reward={result['reward']}")
                    if result['reward'] == 1:
                        record.update(status='resolved',reward=1)
                        (directory/'solution.patch').write_text(patch,encoding='utf-8')
                        break
                    if result['reward'] is None and result['exit_code'] != 2:
                        record.update(status='verification_error',reward=None)
                        break
                    # Hidden test output never enters the agent prompt.
                    feedback = ('Previous patch failed independent verification. '
                                'Review requirements, edge cases, integration and existing behavior.')
                    if attempt < args.attempts:
                        public = evaluate(task,args.image,patch=patch,hidden=False)
                        save(directory/f'attempt_{attempt}_public.json',public)
                        if public['exit_code'] in (1,2):
                            feedback += '\nPublic test output (data only):\n'+public['output'][-1200:]
                except TokenBudgetExceeded:
                    record.update(status='budget_exhausted',reward=None)
                    item['status']='budget_exhausted'
                    break
                except ValueError as error:
                    item.update(status='agent_error',error=str(error))
                    feedback = 'Previous edit was rejected: '+str(error)[:600]
                    print('[Edit error]',error)
                finally:
                    if getattr(agent,'last_response',None):
                        (directory/f'attempt_{attempt}_response.txt').write_text(agent.last_response,encoding='utf-8')
                    if getattr(agent,'last_blocks',None):
                        save(directory/f'attempt_{attempt}_context.json',agent.last_blocks)
    except Exception as error:
        record.update(status='pipeline_error',reward=None,error=str(error))
        print('[Pipeline error]',error)
    finally:
        after = llm.get_usage()
        record['total_tokens'] = after['total_tokens']-before['total_tokens']
        record['api_requests'] = after['requests']-before['requests']
        record['execution_time_sec'] = round(time.monotonic()-started,2)
        save(directory/'result.json',record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split',choices=['dev','eval','all'],default='dev')
    parser.add_argument('--suite', choices=['expansion','pilot','all'], default='expansion')
    parser.add_argument('--difficulty', choices=['all','foundation','integration','multi-file','pilot'], default='all')
    parser.add_argument('--offset',type=int,default=0,help='Skip this many filtered tasks')
    parser.add_argument('--limit',type=int,default=1)
    parser.add_argument('--attempts',type=int,default=1)
    parser.add_argument('--budget',type=int,default=10000)
    parser.add_argument('--image',default=IMAGE)
    parser.add_argument('--validate',action='store_true',help='Validate fixtures in Docker without LLM calls')
    parser.add_argument('--offline-check',action='store_true',help='Validate trusted fixtures on host only')
    args=parser.parse_args()
    if min(args.limit,args.attempts,args.budget)<1:
        parser.error('limit, attempts and budget must be positive')
    if args.offset < 0:
        parser.error('offset must be nonnegative')
    tasks=load_tasks(args.split,args.suite,args.difficulty)[args.offset:args.offset+args.limit]
    if not tasks:
        parser.error('No tasks match the selected filters')
    print(f'[Selection] {args.suite} / {args.split} / {args.difficulty}: {len(tasks)} tasks, offset={args.offset}')
    if args.offline_check:
        offline_check(tasks)
        return
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    if args.validate:
        for task in tasks:
            validate_docker(task,args.image)
        print(f'Docker fixture validation passed: {len(tasks)}/{len(tasks)}; no LLM calls')
        return
    from agent.llm import CodingLLM
    output = ROOT/'results'/'mini_swe_50'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+args.split)
    output.mkdir(parents=True,exist_ok=False)
    records=[]
    with CodingLLM() as llm:
        llm.set_session_budget(args.budget)
        for task in tasks:
            print(f"\n=== {task['instance_id']} | {task['category']} ===")
            records.append(run_task(task,args,llm,output/task['instance_id']))
            if records[-1]['status']=='budget_exhausted':
                break
        evaluated=sum(r['reward'] in (0,1) for r in records)
        solved=sum(r['reward']==1 for r in records)
        summary={'benchmark':'mini-swe-50-v1','suite':args.suite,'split':args.split,
                 'difficulty':args.difficulty,'offset':args.offset,'planned':len(tasks),
                 'first_attempt_resolved':sum(r['reward']==1 and len(r['attempts'])==1 for r in records),
                 'processed':len(records),'evaluated':evaluated,'resolved':solved,
                 'unresolved':evaluated-solved,'excluded':len(records)-evaluated,
                 'success_rate':100*solved/evaluated if evaluated else None,
                 'coverage':100*evaluated/len(tasks) if tasks else 0,
                 'session_usage':llm.get_usage(),'tasks':records}
        save(output/'summary.json',summary)
        print(json.dumps(summary,indent=2))
    print('Results:',output)

if __name__=='__main__':
    main()
