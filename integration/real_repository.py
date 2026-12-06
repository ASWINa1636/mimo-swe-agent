"""Read-only host Git snapshot and isolated container verification helpers."""
import io
from pathlib import Path, PurePosixPath
import subprocess
import tarfile


def git(repo, *args):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, timeout=30, check=False)
    if result.returncode:
        raise RuntimeError('Git command failed: '+result.stderr.decode(errors='replace')[:500])
    return result.stdout


def sensitive_path(path):
    parts = PurePosixPath(path).parts
    name = parts[-1].lower() if parts else ''
    return (any(p.lower() in ('.git','.ssh','.aws','.gnupg') for p in parts)
            or name == '.env' or name.startswith('.env.')
            or name in ('credentials.json','secrets.json','id_rsa','id_ed25519','.netrc','.npmrc','.pypirc')
            or name.endswith(('.pem','.key','.p12','.pfx')))


def protected_path(path):
    """Conservative protection for tests and common test-runner configuration."""
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1] if parts else ''
    return (sensitive_path(path) or any(p in ('test','tests','__tests__','.github','fixtures') for p in parts[:-1])
            or name in ('tests.py','test.py','conftest.py','pytest.ini','pyproject.toml','setup.cfg','tox.ini','setup.py',
                        'package.json','makefile','cmakelists.txt','cargo.toml','go.mod','pom.xml','.gitattributes')
            or name.startswith(('test_','jest.config','vitest.config','pytest_'))
            or name.endswith(('_test.py','_test.go','.test.js','.test.ts','.spec.js','.spec.ts')))


def snapshot(repo, max_bytes=20*1024*1024):
    repo = Path(repo).resolve()
    root = Path(git(repo,'rev-parse','--show-toplevel').decode().strip()).resolve()
    if repo != root:
        raise ValueError('Use the repository root')
    if git(repo,'status','--porcelain','--untracked-files=normal').strip():
        raise ValueError('Commit or stash tracked/untracked changes first; only clean HEAD is evaluated')
    head = git(repo,'rev-parse','HEAD').decode().strip()
    entries = git(repo,'ls-tree','-r','-z',head).split(b'\0')
    if any(e.startswith((b'120000 ',b'160000 ')) for e in entries):
        raise ValueError('V1 does not support symlinks or submodules')
    archive = git(repo,'archive','--format=tar',head)
    if len(archive)>max_bytes:
        raise ValueError('Repository archive exceeds size cap; choose a smaller repository')
    with tarfile.open(fileobj=io.BytesIO(archive),mode='r:') as tar:
        members = tar.getmembers()
        for m in members:
            path = PurePosixPath(m.name)
            if path.is_absolute() or '..' in path.parts or sensitive_path(m.name):
                raise ValueError(f'Unsafe or sensitive tracked path: {m.name}')
            if not (m.isfile() or m.isdir()):
                raise ValueError(f'Unsupported archive member: {m.name}')
    return head, archive


def prepare(sandbox, archive):
    """Populate a new, empty Git worktree. Never mount the host repo."""
    if sandbox.list_files():
        raise RuntimeError('The chosen image must have an empty Git worktree')
    if not sandbox.container.put_archive(sandbox.repo_path, archive):
        raise RuntimeError('Unable to upload repository snapshot')
    for cmd in (['git','add','-f','--','.'],
                ['git','-c','user.name=MiMo Agent','-c','user.email=agent@example.invalid',
                 '-c','core.hooksPath=/dev/null','commit','--allow-empty','-m','Repository snapshot']):
        result = sandbox.execute(cmd)
        if result['exit_code'] != 0:
            raise RuntimeError('Snapshot initialization failed: '+result['output'][-500:])


def verify_command(sandbox, command, seconds, failure_code=1):
    if seconds < 1: raise TimeoutError('Task time budget exhausted')
    result = sandbox.execute(['timeout','--kill-after=5s',f'{int(seconds)}s',*command])
    code = result['exit_code']
    status = 'passed' if code == 0 else 'failed' if code == failure_code else 'infrastructure_error'
    return {'status':status,'exit_code':code,'output':result['output'][-6000:]}
