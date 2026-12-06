"""Publish an already verified GitHub task, without another model or Docker run."""
import argparse
import json
from pathlib import Path
import re
import sys

from integration import github_client as gh

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--result', required=True, help='Existing real_agent result folder name')
    parser.add_argument('--issue-url', required=True)
    parser.add_argument('--destination', required=True, help='OWNER/REPO (same repository or existing public fork)')
    parser.add_argument('--job-id', help='Optional GitHub workspace ID when multiple checkouts match')
    args = parser.parse_args()
    if not re.fullmatch(r'\d{8}T\d{12}Z', args.result):
        raise ValueError('Pass the existing result folder name, not a path.')
    if args.job_id and not re.fullmatch(r'[0-9a-f]{32}', args.job_id):
        raise ValueError('Invalid workspace job ID.')
    result = ROOT / 'results' / 'real_agent' / args.result
    summary = json.loads((result / 'summary.json').read_text(encoding='utf-8'))
    patch = result / 'solution.patch'
    if summary.get('status') != 'verified_fix' or not patch.is_file():
        raise ValueError('No saved verified fix.')
    meta = gh.fetch_issue(args.issue_url)
    meta['head'] = summary['source_commit']
    destination = gh.repo_name(args.destination)
    workspaces = ROOT / 'data' / 'github_workspaces'
    matches = []
    expected = ('https://github.com/'+meta['repo']+'.git').lower()
    for checkout in workspaces.glob('*/source'):
        if not re.fullmatch(r'[0-9a-f]{32}', checkout.parent.name):
            continue
        if args.job_id and checkout.parent.name != args.job_id:
            continue
        try:
            if (gh.git(checkout,'rev-parse','HEAD') == meta['head'] and
                gh.git(checkout,'remote','get-url','origin').lower() == expected):
                matches.append(checkout)
        except RuntimeError:
            continue
    if len(matches) != 1:
        print('Matching workspace IDs:', ', '.join(p.parent.name for p in matches) or 'none')
        raise ValueError('Need exactly one matching checkout; use --job-id if more than one.')
    checkout = matches[0]
    job_id = checkout.parent.name
    branch = 'mimo/fix-'+str(meta['number'])+'-'+job_id[:12]
    remote = gh.git(checkout,'ls-remote','--heads',f'https://github.com/{destination}.git','refs/heads/'+branch)
    if remote:
        raise ValueError(f'Branch {branch} already exists on {destination}. Inspect its existing PR or open a draft manually; no push attempted.')
    gh.validate_destination(meta['repo'],destination,gh.gh_json('repos/'+destination))
    print('Issue:', meta['url'])
    print('Verified source commit:', meta['head'])
    print('Original task:', summary.get('issue'))
    print('Destination:', destination, 'branch:', branch)
    raw = patch.read_bytes()
    print('Patch CRLF lines:', raw.count(b'\r\n'), '/ total LF:', raw.count(b'\n'))
    print('\n'+raw.decode('utf-8')+'\n')
    digest = gh.sha256(patch)
    if input('Type CREATE to approve this patch and create a draft PR: ').strip() != 'CREATE':
        print('Cancelled; nothing pushed.'); return 0
    pr = gh.publish_verified(meta,checkout,patch,summary,destination,digest,job_id,checkout.parent/'publish')
    print('Draft PR:', pr['url'])
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print('Recovery stopped:', exc, file=sys.stderr)
        sys.exit(1)
