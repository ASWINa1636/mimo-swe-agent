"""Adapter to EvalPlus 0.3.1's official correctness primitives.
Only the prompt manifest leaves the trusted dataset loader. Candidate execution
occurs in a disposable, network-disabled container, never on the Windows host.
"""
import argparse
import json
import sys
from importlib.metadata import version


def dataset(name):
    from evalplus.data import (get_human_eval_plus, get_human_eval_plus_hash,
                               get_mbpp_plus, get_mbpp_plus_hash)
    if name == 'humaneval':
        return get_human_eval_plus(), get_human_eval_plus_hash()
    return get_mbpp_plus(), get_mbpp_plus_hash()


def score(name, problem, solution):
    from evalplus.eval import untrusted_check, PASS
    from evalplus.eval._special_oracle import MBPP_OUTPUT_NOT_NONE_TASKS
    from evalplus.gen.util import trusted_exec
    from copy import deepcopy
    statuses = {}
    for group in ('base', 'plus'):
        expected, timings = trusted_exec(
            problem['prompt'] + problem['canonical_solution'],
            problem[group + '_input'], problem['entry_point'], record_time=True,
            output_not_none=(name == 'mbpp' and problem['entry_point'] in MBPP_OUTPUT_NOT_NONE_TASKS))
        status, _ = untrusted_check(
            name, solution, deepcopy(problem[group + '_input']),
            problem['entry_point'], expected, problem['atol'], timings,
            fast_check=True)
        statuses[group + '_status'] = status
    statuses['base_pass'] = statuses['base_status'] == PASS
    statuses['plus_pass'] = statuses['base_pass'] and statuses['plus_status'] == PASS
    return statuses


def main():
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['manifest', 'check', 'reference'])
    p.add_argument('dataset', choices=['humaneval', 'mbpp'])
    p.add_argument('--task-id')
    args = p.parse_args()
    problems, digest = dataset(args.dataset)
    if args.action == 'manifest':
        payload = {'dataset': args.dataset, 'dataset_hash': digest,
                   'evalplus_version': version('evalplus'),
                   'tasks': [{k: t[k] for k in ('task_id','prompt','entry_point')}
                             for t in sorted(problems.values(), key=lambda t: int(t['task_id'].split('/')[-1]))]}
    else:
        if args.task_id not in problems:
            p.error('Unknown task ID')
        problem = problems[args.task_id]
        solution = (problem['prompt'] + problem['canonical_solution'] if args.action == 'reference'
                    else json.load(sys.stdin)['solution'])
        if not isinstance(solution, str):
            raise TypeError('Expected solution string')
        payload = {'task_id': args.task_id, **score(args.dataset, problem, solution)}
    print('RESULT_JSON:' + json.dumps(payload, ensure_ascii=True))

if __name__ == '__main__':
    main()
