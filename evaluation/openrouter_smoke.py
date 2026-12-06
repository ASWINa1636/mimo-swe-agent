"""Small, fail-fast OpenRouter-only EvalPlus smoke test. No Groq calls."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from evaluation.public_benchmark import ROOT, IMAGE, SYSTEM, docker_call, extract_solution, save_json
from evaluation.hybrid_public_benchmark import Quota

API = 'https://openrouter.ai/api/v1'
DEFAULT = 'nvidia/nemotron-3-ultra-550b-a55b:free'


def free_models(catalog):
    """Accept explicit free chat variants only, not paid aliases or auto routers."""
    result = []
    for model in catalog.get('data', []):
        if not isinstance(model, dict):
            continue
        slug = model.get('id', '')
        pricing = model.get('pricing') or {}
        try:
            zero = all(Decimal(str(pricing[k])) == 0 for k in ('prompt', 'completion'))
            zero = zero and Decimal(str(pricing.get('request', '0'))) == 0
        except (KeyError, InvalidOperation, ValueError, TypeError):
            continue
        arch = model.get('architecture') or {}
        inputs = arch.get('input_modalities') or []
        outputs = arch.get('output_modalities') or []
        if (isinstance(slug, str) and slug.endswith(':free') and zero
                and (not inputs or 'text' in inputs) and (not outputs or 'text' in outputs)):
            result.append(slug)
    return sorted(set(result))


def request_json(path, key, payload=None, timeout=30):
    headers = {'Accept': 'application/json'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode('utf-8')
    req = Request(API + path, data=data, headers=headers)
    with urlopen(req, timeout=timeout) as response:
        return json.load(response)


def generate(model, prompt, key, quota, timeout):
    reason = quota.reserve()
    if reason:
        return None, {'status': 'skipped', 'reason': reason}
    payload = {'model': model, 'messages': [{'role': 'system', 'content': SYSTEM},
                {'role': 'user', 'content': prompt}], 'temperature': 0.1,
                'max_tokens': 2048, 'stream': False,
                'provider': {'max_price': {'prompt': 0, 'completion': 0}}}
    try:
        response = request_json('/chat/completions', key, payload, timeout)
        if response.get('error'):
            return None, {'status': 'api_error', 'reason': 'error_in_response'}
        choice = response['choices'][0]
        text = choice['message'].get('content')
        info = {'reported_model': response.get('model'), 'provider': response.get('provider'),
                'usage': response.get('usage') or {}, 'finish_reason': choice.get('finish_reason')}
        if choice.get('finish_reason') != 'stop' or not isinstance(text, str) or not text.strip():
            return None, {**info, 'status': 'invalid_generation', 'reason': 'incomplete_or_empty'}
        return text, {**info, 'status': 'generated'}
    except HTTPError as exc:
        return None, {'status': 'api_error', 'reason': f'http_{exc.code}',
                      'retry_after': exc.headers.get('Retry-After') if exc.headers else None}
    except (URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        return None, {'status': 'api_error', 'reason': type(exc).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true', help='List currently advertised free text models; no inference')
    parser.add_argument('--model', help='Exact free model ID; overrides OPENROUTER_MODEL')
    parser.add_argument('--dataset', choices=['humaneval', 'mbpp'], default='mbpp')
    parser.add_argument('--limit', type=int, choices=[1, 2, 3], default=1)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--timeout', type=int, choices=range(5, 61), default=30, metavar='5..60')
    args = parser.parse_args()
    if args.offset < 0:
        parser.error('Offset must be nonnegative')
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    key = os.getenv('OPENROUTER_API_KEY', '').strip()
    model = args.model or os.getenv('OPENROUTER_MODEL', DEFAULT)
    try:
        available = free_models(request_json('/models', key, timeout=min(args.timeout, 15)))
    except (HTTPError, URLError, OSError, ValueError, TypeError, AttributeError) as exc:
        print('[Stopped] Model catalog unavailable:', type(exc).__name__, flush=True)
        return 1
    if args.list or model not in available:
        print('\n'.join(available) or 'No free text models advertised.', flush=True)
        if not args.list:
            print('[Stopped] Requested free model not listed. Choose --model from the list; no inference sent.', flush=True)
        return 0 if args.list else 1
    if not key:
        parser.error('Set OPENROUTER_API_KEY in .env')
    quota = Quota(ROOT / 'data' / 'openrouter_quota.sqlite3', int(os.getenv('OPENROUTER_DAILY_LIMIT', '50')),
                  int(os.getenv('OPENROUTER_RPM', '20')))
    if quota.used() >= quota.daily:
        print('[Stopped] Local rolling 24h quota exhausted; no inference sent.', flush=True)
        return 1
    try:
        manifest = docker_call(IMAGE, 'manifest', args.dataset, timeout=30)
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
        print('[Stopped] Docker manifest error:', type(exc).__name__, flush=True)
        return 1
    tasks = manifest['tasks'][args.offset:args.offset + args.limit]
    if not tasks:
        parser.error('No tasks selected')
    out = ROOT / 'results' / 'openrouter_smoke' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + args.dataset)
    out.mkdir(parents=True, exist_ok=False)
    records = []
    print(f'[Smoke] {model} | {len(tasks)} tasks | OpenRouter used {quota.used()}/{quota.daily}', flush=True)
    for task in tasks:
        started = time.monotonic()
        tid = task['task_id']
        print('[Task]', tid, flush=True)
        raw, info = generate(model, task['prompt'] + '\n\nReturn the complete Python implementation.', key, quota, args.timeout)
        record = {'task_id': tid, **info}
        if raw is not None:
            stem = tid.replace('/', '_')
            (out / (stem + '_raw.txt')).write_text(raw, encoding='utf-8')
            try:
                solution = extract_solution(raw, task['entry_point'])
            except (ValueError, SyntaxError) as exc:
                record.update(status='invalid_output', base_pass=False, plus_pass=False, reason=type(exc).__name__)
            else:
                (out / (stem + '_solution.py')).write_text(solution, encoding='utf-8')
                try:
                    result = docker_call(IMAGE, 'check', args.dataset, tid, solution, timeout=45)
                    record.update(result, status='evaluated')
                except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
                    record.update(status='verifier_error', reason=type(exc).__name__)
        record['execution_time_sec'] = round(time.monotonic() - started, 3)
        records.append(record)
        report = {'scope': 'smoke_test_only', 'requested_model': model, 'dataset': args.dataset,
                  'selected_tasks': len(tasks), 'attempted_tasks': len(records),
                  'plus_passed': sum(r.get('plus_pass') is True for r in records),
                  'openrouter_rolling_24h_used': quota.used(), 'tasks': records}
        save_json(out / 'summary.json', report)
        print(json.dumps(record), flush=True)
        if record['status'] not in ('evaluated', 'invalid_output'):
            print('[Stopped] No automatic retry or provider switch.', flush=True)
            break
    print('Results:', out, flush=True)
    return 0 if len(records) == len(tasks) and all(r.get('plus_pass') is True for r in records) else 1


if __name__ == '__main__':
    raise SystemExit(main())
