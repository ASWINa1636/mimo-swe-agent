"""Real repository patch generation with fail-fast hybrid cloud routing."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import time

from integration.real_repository import snapshot, prepare, verify_command, protected_path
from agent.provider_manager import CloudLLM, ProviderUnavailable

ROOT = Path(__file__).resolve().parent


def save_json(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8')
    tmp.replace(path)


def run_task(args, archive, head, llm, sandbox_factory, agent_factory, out):
    """Fresh original snapshot per attempt and per verification; no host changes."""
    out.mkdir(parents=True,exist_ok=False)
    started = time.monotonic()
    llm.deadline = started+args.task_seconds
    record = {'status':'started','source_commit':head,'issue':args.issue,'image':args.image,
              'test_command':args.test_command,'attempts':[]}
    def checkpoint():
        record['elapsed_sec'] = round(time.monotonic()-started,3)
        record['usage'] = llm.get_usage()
        save_json(out/'summary.json',record)
    def remaining_test():
        return min(args.test_timeout, int(llm.deadline-time.monotonic()))
    def verify(patch=None):
        with sandbox_factory(args.image) as sandbox:
            prepare(sandbox,archive)
            if patch: sandbox.apply_patch(patch)
            return verify_command(sandbox,args.test_command,remaining_test(),args.failure_code)
    feedback = ''
    try:
        checkpoint()
        baseline = verify()
        record['baseline'] = baseline
        checkpoint()
        print('[Baseline]',baseline['status'],flush=True)
        if baseline['status']=='infrastructure_error':
            record['status']='baseline_infrastructure_error'
            return record
        if baseline['status']=='passed' and not args.allow_passing_baseline:
            record['status']='baseline_already_passes'
            return record
        for n in range(1,args.attempts+1):
            item={'attempt':n,'status':'started'}
            record['attempts'].append(item)
            checkpoint()
            llm.begin_attempt(n)
            with sandbox_factory(args.image) as sandbox:
                prepare(sandbox,archive)
                agent=agent_factory(sandbox,llm=llm)
                # Prefer deterministic inclusion for tiny repositories, avoiding an API call.
                original_select=agent.select_files
                def select(issue, feedback=''):
                    candidates=agent.candidates(issue)
                    if candidates and len(candidates)<=agent.max_files:
                        return candidates
                    return original_select(issue,feedback)
                agent.select_files=select
                # Fresh sandbox each retry; alternate editing method as usual.
                agent.selected_issue=args.issue
                agent.attempt=n-1
                try:
                    patch=agent.solve(args.issue,feedback=feedback)
                    if not patch.strip(): raise ValueError('Empty patch')
                except ProviderUnavailable as exc:
                    item.update(status='provider_unavailable',error=str(exc))
                    record['status']='provider_unavailable'
                    return record
                except (ValueError,RuntimeError) as exc:
                    item.update(status='agent_error',error=str(exc)[:1000])
                    feedback='Previous edit was invalid. Use exact visible source and make a minimal complete fix.'
                    checkpoint()
                    continue
                changed=sandbox.execute(["git","diff","--name-only","-z","HEAD"])
                if changed["exit_code"]:
                    raise RuntimeError('Could not inspect generated patch')
                if any(protected_path(p) for p in changed["output"].split("\0") if p):
                    item.update(status='agent_error',error='Patch modifies protected tests, configuration or sensitive files')
                    feedback='Previous patch touched protected files. Modify implementation only.'
                    checkpoint()
                    continue
            item['last_model']=llm.model
            (out/f'attempt_{n}.patch').write_bytes(patch.encode('utf-8'))
            # Any verifier setup/transport error ends the run instead of retrying the model.
            result=verify(patch)
            item.update(status=result['status'],verification=result)
            checkpoint()
            print('[Verification]',result['status'],flush=True)
            if result['status']=='passed':
                (out/'solution.patch').write_bytes(patch.encode('utf-8'))
                record['status']='verified_fix' if baseline['status']=='failed' else 'regression_passed_only'
                return record
            if result['status']=='infrastructure_error':
                record['status']='verification_infrastructure_error'
                return record
            # Public test output is data, not instructions. Keep feedback small.
            feedback='Previous independent attempt failed the public test command. Review the issue and this diagnostic data:\n'+result['output'][-1200:]
        record['status']='unresolved'
        return record
    except (Exception,KeyboardInterrupt) as exc:
        record.update(status='interrupted' if isinstance(exc,KeyboardInterrupt) else 'pipeline_error',error=type(exc).__name__+': '+str(exc)[:500])
        return record
    finally:
        checkpoint()


def main():
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env', override=True)  # Match explicit .env connectivity test.
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',required=True,help='Clean local Git repository root')
    issues=p.add_mutually_exclusive_group(required=True)
    issues.add_argument('--issue')
    issues.add_argument('--issue-file',type=Path)
    p.add_argument('--test',required=True,help='Explicit Linux test command, no shell syntax')
    p.add_argument('--public-code',action='store_true',help='Confirm permission to send selected code and public diagnostics to cloud providers')
    p.add_argument('--image',default='mimo-mini-swe:pilot-v1')
    p.add_argument('--attempts',type=int,default=2,choices=[1,2,3])
    p.add_argument('--budget',type=int,default=16000)
    p.add_argument('--task-seconds',type=int,default=240)
    p.add_argument('--test-timeout',type=int,default=45)
    p.add_argument('--failure-code',type=int,default=1,help='Test assertion failure exit code, not an infrastructure error')
    p.add_argument('--allow-passing-baseline',action='store_true')
    args=p.parse_args()
    if not args.public_code: p.error('Cloud inference sends source excerpts to third parties; use --public-code only with permission')
    if min(args.budget,args.task_seconds,args.test_timeout)<1 or not 1<=args.failure_code<=123: p.error('Invalid budget, timeout or failure code')
    args.issue = args.issue if args.issue is not None else args.issue_file.read_text(encoding='utf-8')
    if not args.issue.strip(): p.error('Empty issue')
    args.test_command=shlex.split(args.test)
    if not args.test_command: p.error('Empty test command')
    head, archive=snapshot(args.repo)
    from environment.sandbox import DockerSandbox
    from agent.solver import CodingAgent
    llm=CloudLLM()
    llm.set_session_budget(args.budget)
    out=ROOT/'results'/'real_agent'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    record=run_task(args,archive,head,llm,DockerSandbox,CodingAgent,out)
    print('[Result]',record['status'])
    print('Results:',out)
    return 0 if record['status'] in ('verified_fix','regression_passed_only') else 1

if __name__=='__main__':
    raise SystemExit(main())
