"""Public GitHub issue intake and explicitly approved pull-request publishing.
No GitHub credentials are needed for intake. Publishing uses the user's gh CLI.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid

NAME = r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}'
REPO_RE = re.compile(rf'({NAME})/({NAME})\Z')
ISSUE_RE = re.compile(rf'https://github\.com/({NAME})/({NAME})/issues/([1-9][0-9]{{0,9}})/?\Z')


def parse_issue(url):
    m = ISSUE_RE.fullmatch(url.strip())
    if not m: raise ValueError('Use https://github.com/OWNER/REPO/issues/NUMBER (public issues only).')
    owner, repo, number = m.groups()
    if repo.endswith('.git'): raise ValueError('Use the repository name, without .git.')
    return f'{owner}/{repo}', int(number)


def repo_name(value):
    if not REPO_RE.fullmatch(value) or value.endswith('.git'):
        raise ValueError('Destination must be OWNER/REPO, without a URL or .git.')
    return value


def public_api(path):
    request = urllib.request.Request('https://api.github.com/'+path, headers={
        'Accept':'application/vnd.github+json', 'User-Agent':'MiMo-SWE-MVP',
        'X-GitHub-Api-Version':'2022-11-28'})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw = response.read(1024*1024+1)
            if len(raw)>1024*1024: raise ValueError('GitHub response exceeds size limit.')
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'GitHub public API returned HTTP {exc.code}. Check the URL or public API quota.') from None


def fetch_issue(url):
    repo, number = parse_issue(url)
    info = public_api(f'repos/{repo}')
    issue = public_api(f'repos/{repo}/issues/{number}')
    if info.get('private') or info.get('archived') or 'pull_request' in issue:
        raise ValueError('Use an active public repository and an issue, not a pull request.')
    if info.get('size',0)>50000:
        raise ValueError('Repository exceeds the MVP 50,000 KB GitHub-reported size cap.')
    canonical = repo_name(info['full_name'])
    title = str(issue.get('title') or '')
    body = str(issue.get('body') or '')
    description = (title+'\n\n'+body)[:12000]
    return {'repo':canonical,'number':number,'url':f'https://github.com/{canonical}/issues/{number}',
            'branch':info['default_branch'],'title':title[:240],'description':description,'state':issue.get('state')}


def git_env():
    # Ignore inherited Git configuration, hooks, credentials and extra transports.
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1', GIT_ALLOW_PROTOCOL='https:file')
    return env


def run(args, *, timeout=45, env=None, input=None):
    try:
        proc = subprocess.run(args, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, encoding='utf-8', errors='replace', timeout=timeout,
                              env=env, shell=False)
    except FileNotFoundError:
        raise RuntimeError(f'{args[0]} is not installed or not on PATH.') from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'{args[0]} timed out; check remote state before retrying a publish.') from None
    if proc.returncode:
        # Do not expose arbitrary credential helper or remote error content to the browser.
        steps = ('clone','rev-parse','ls-remote','checkout','apply','diff','commit','push')
        step = next((v for v in args[1:] if v in steps), 'command') if args[0]=='git' else 'command'
        err = proc.stderr.lower()
        hints = [('patch does not apply','Patch context or line endings do not match the checkout.'),
                 ('does not match index','Worktree does not match the Git index.'),
                 ('authentication failed','Authentication failed.'),
                 ('could not read username','Git credential helper could not authenticate.'),
                 ('permission denied','Permission denied.'),
                 ('non-fast-forward','Remote branch already exists or has changed.')]
        hint = next((msg for key,msg in hints if key in err), 'Check authentication, permissions or repository state.')
        raise RuntimeError(f'{args[0]} {step} failed (exit {proc.returncode}). {hint}')
    return proc.stdout.strip()


def git(repo, *args, timeout=45):
    return run(['git','-c','core.hooksPath='+os.devnull,'-c','credential.helper=',
                '-C',str(repo),*args],timeout=timeout,env=git_env())


def clone_issue(meta, path):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists(): raise ValueError('Clone destination already exists.')
    source = repo_name(meta['repo'])
    run(['git','-c','core.hooksPath='+os.devnull,'-c','credential.helper=',
         'clone','--depth','1','--single-branch','--branch',meta['branch'],
         '--no-tags','--no-recurse-submodules','--',f'https://github.com/{source}.git',str(path)],
         timeout=75,env=git_env())
    return path, git(path,'rev-parse','HEAD')


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def gh(*args, input=None):
    env = dict(os.environ, GH_PROMPT_DISABLED='1', GH_NO_UPDATE_NOTIFIER='1', GH_HOST='github.com')
    return run(['gh',*args], timeout=45, env=env, input=input)


def gh_json(path):
    return json.loads(gh('api','--hostname','github.com',path))


def validate_destination(source, destination, info):
    repo_name(destination)
    if info.get('full_name','').lower()!=destination.lower() or info.get('private'):
        raise ValueError('Destination must be the specified public repository or public fork.')
    if not info.get('permissions',{}).get('push'):
        raise ValueError('GitHub CLI account does not have push access to destination.')
    if source.lower()!=destination.lower():
        parents = [info.get(k,{}).get('full_name','').lower() for k in ('parent','source')]
        if not info.get('fork') or source.lower() not in parents:
            raise ValueError('Destination must be an existing fork of the source repository.')


def legacy_patch_bytes(raw):
    # Older Windows real_agent used text-mode writes, translating every LF to CRLF.
    # Git-generated patch headers are LF; uniformly CRLF files are legacy candidates.
    if raw.count(b'\n') and raw.count(b'\r\n') == raw.count(b'\n'):
        return raw.replace(b'\r\n', b'\n')
    return raw


def apply_reviewed_patch(target, patch):
    # Publish from the staged Git blobs, not a platform-converted working tree.
    # This clone is disposable and the subsequent commit uses only the index.
    # Prefer exact reviewed bytes; retry only the known legacy transport encoding.
    try:
        git(target,'apply','--check','--cached',str(patch))
    except RuntimeError:
        raw = patch.read_bytes()
        normalized = legacy_patch_bytes(raw)
        if normalized == raw:
            raise
        temporary = target.parent / ('normalized-'+uuid.uuid4().hex+'.patch')
        try:
            temporary.write_bytes(normalized)
            git(target,'apply','--check','--cached',str(temporary))
            git(target,'apply','--cached',str(temporary))
        finally:
            temporary.unlink(missing_ok=True)
    else:
        git(target,'apply','--cached',str(patch))


def publish_verified(meta, checkout, patch, summary, destination, digest, job_id, publish_root):
    """Recheck reviewed patch and original base, commit only in an isolated clone, push new branch.
    Never auto-fork or push to an existing branch; no host tests are run here.
    """
    from integration.real_repository import protected_path
    source=repo_name(meta['repo']); destination=repo_name(destination)
    patch=Path(patch).resolve(); checkout=Path(checkout).resolve()
    if summary.get('status')!='verified_fix' or summary.get('baseline',{}).get('status')!='failed' or not any(a.get('verification',{}).get('status')=='passed' for a in summary.get('attempts',[])):
        raise ValueError('Only a verified fix with a failing baseline can be published.')
    if sha256(patch)!=digest: raise ValueError('Patch changed after review. Review again.')
    head=summary.get('source_commit','')
    if head!=meta.get('head') or head!=git(checkout,'rev-parse','HEAD'):
        raise ValueError('Verified commit does not match the prepared checkout.')
    validate_destination(source,destination,gh_json(f'repos/{destination}'))
    # Reject stale base, including historical snapshots. Require fresh verification instead.
    base=meta['branch']; branch_ref='refs/heads/'+base
    remote=git(checkout,'ls-remote','--exit-code',f'https://github.com/{source}.git',branch_ref)
    if remote.split()[0]!=head: raise ValueError('Upstream branch changed; run a fresh task before publishing.')
    target=Path(publish_root)/uuid.uuid4().hex
    target.parent.mkdir(parents=True,exist_ok=True)
    run(['git','-c','core.hooksPath='+os.devnull,'clone','--no-hardlinks','--no-tags','--no-recurse-submodules','--',str(checkout),str(target)],env=git_env())
    branch='mimo/fix-'+str(meta['number'])+'-'+job_id[:12]
    git(target,'checkout','-b',branch,head)
    apply_reviewed_patch(target, patch)
    changed=git(target,'diff','--cached','--name-only','-z').split('\0')
    if not any(changed) or any(protected_path(p) for p in changed if p):
        raise ValueError('Empty patch or protected file changed.')
    user=gh_json('user')
    login=user['login']; uid=int(user['id'])
    git(target,'-c',f'user.name={login}','-c',f'user.email={uid}+{login}@users.noreply.github.com',
        '-c','commit.gpgsign=false','commit','-m',f'Fix issue #{meta["number"]} with MiMo SWE')
    # Use gh's credential helper for HTTPS; no token is put in argv or source.
    push_env=git_env(); push_env['GH_PROMPT_DISABLED']='1'; push_env['GH_HOST']='github.com'
    run(['git','-c','core.hooksPath='+os.devnull,'-c','credential.helper=',
         '-c','credential.https://github.com.helper=!gh auth git-credential',
         '-C',str(target),'push',f'https://github.com/{destination}.git',f'HEAD:refs/heads/{branch}'],
        timeout=45,env=push_env)
    body=(f'AI-assisted patch for #{meta["number"]}.\n\n'
          'Generated by MiMo SWE and passed the configured Docker regression command. '
          'Human review and broader tests are still required.\n\n'
          f'Base commit: `{head}`\n\nTest command: `{ " ".join(summary.get("test_command", [])) }`')
    payload={'title':f'Fix #{meta["number"]}: {meta["title"]}'[:240], 'body':body,
             'base':base,'head':branch if source.lower()==destination.lower() else destination.split('/')[0]+':'+branch,
             'draft':True,'maintainer_can_modify':False}
    if source.lower()!=destination.lower() and source.split('/')[0].lower()==destination.split('/')[0].lower():
        payload['head_repo']=destination.split('/')[1]
    try:
        pr=json.loads(gh('api','--hostname','github.com','--method','POST',f'repos/{source}/pulls','--input','-',input=json.dumps(payload)))
    except Exception:
        raise RuntimeError(f'Branch {branch} was pushed to {destination}; draft PR creation failed or response was lost. Check GitHub before retrying.') from None
    return {'url':pr['html_url'],'number':pr['number'],'branch':branch,'destination':destination}
