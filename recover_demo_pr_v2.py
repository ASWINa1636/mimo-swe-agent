"""Recover only the reviewed demo patch; preserve original Git blob line endings."""
from pathlib import Path
import hashlib
import re
import subprocess
import sys

from integration import github_client as gh

OLD_LINE = b'    return price * percent / 100'
NEW_LINE = b'    return price - (price * percent / 100)'
HEADER = b'def calculate_discount(price, percent):'
OLD_LF = HEADER + b'\n' + OLD_LINE + b'\n'
NEW_LF = HEADER + b'\n' + NEW_LINE + b'\n'
EXPECTED = b'''diff --git a/pricing.py b/pricing.py
index 3ba4cbb..551c330 100644
--- a/pricing.py
+++ b/pricing.py
@@ -1,2 +1,2 @@
 def calculate_discount(price, percent):
-    return price * percent / 100
+    return price - (price * percent / 100)
'''


def git_bytes(repo, *args, data=None):
    p = subprocess.run(['git', '-C', str(repo), *args], input=data,
                       capture_output=True, env=gh.git_env(), timeout=30)
    if p.returncode:
        raise RuntimeError(f'Git {args[0]} failed ({p.returncode}): '
                           + p.stderr.decode('utf-8', errors='replace')[:400])
    return p.stdout


def blob_id(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode('ascii') + b'\0' + data).hexdigest()


def apply_exact_demo_patch(target, patch):
    # Refuse a different diff, even if the summary claims it passed.
    if Path(patch).read_bytes().replace(b'\r', b'') != EXPECTED:
        raise ValueError('Saved patch differs from the reviewed demo patch. Nothing staged.')
    # Confirm the two advertised snapshot blob IDs from the exact expected bytes.
    if not (blob_id(OLD_LF.replace(b'\n', b'\r\n')).startswith('3ba4cbb') and
            blob_id(NEW_LF.replace(b'\n', b'\r\n')).startswith('551c330')):
        raise RuntimeError('Unexpected snapshot blob IDs.')
    # Use the actual committed source and index, not the exported snapshot hash.
    entry = git_bytes(target, 'ls-files', '--stage', '-z', '--', 'pricing.py')
    m = re.fullmatch(rb'(100644|100755) ([0-9a-f]{40}) 0\tpricing\.py\x00', entry)
    if not m:
        raise ValueError(f'Unexpected index entry: {entry!r}. Nothing staged.')
    mode, oid = (v.decode('ascii') for v in m.groups())
    head_oid = git_bytes(target, 'rev-parse', 'HEAD:pricing.py').decode('ascii').strip()
    if oid != head_oid or git_bytes(target, 'diff', '--cached', '--name-only', '-z'):
        raise ValueError('Index is not clean or differs from HEAD. Nothing staged.')
    original = git_bytes(target, 'cat-file', 'blob', oid)
    print(f'Actual committed blob: {oid}; mode: {mode}; bytes: {len(original)}; '
          f'CRLF: {original.count(bytes([13, 10]))}; LF: {original.count(bytes([10]))}', flush=True)
    if blob_id(original) != oid:
        raise ValueError('Committed blob hash verification failed. Nothing staged.')
    if original.replace(b'\r\n', b'\n') != OLD_LF:
        # This is a known two-line public demo, so exact bytes are useful diagnostic data.
        raise ValueError(f'Committed source differs beyond LF/CRLF: {original[:200]!r}. Nothing staged.')
    # Preserve the original file's line endings and mode, changing only the reviewed line.
    replacement = original.replace(OLD_LINE, NEW_LINE, 1)
    if replacement.replace(b'\r\n', b'\n') != NEW_LF:
        raise ValueError('Replacement differs from verified source text. Nothing staged.')
    expected_oid = blob_id(replacement)
    new_oid = git_bytes(target, 'hash-object', '-w', '--stdin', data=replacement).decode('ascii').strip()
    if new_oid != expected_oid:
        raise RuntimeError('Replacement hash mismatch. Nothing staged.')
    git_bytes(target, 'update-index', '--cacheinfo', f'{mode},{new_oid},pricing.py')
    if (git_bytes(target, 'show', ':pricing.py') != replacement or
            git_bytes(target, 'diff', '--cached', '--name-only', '-z') != b'pricing.py\0'):
        raise RuntimeError('Staged source verification failed. Nothing will be pushed.')
    print(f'Staged verified source text, original line endings preserved: {new_oid}', flush=True)


if __name__ == '__main__':
    import recover_pr
    gh.apply_reviewed_patch = apply_exact_demo_patch
    sys.argv[1:] = [
        '--result', '20261206T150306227956Z',
        '--issue-url', 'https://github.com/ASWINa1636/mimo-agent-demo/issues/1',
        '--destination', 'ASWINa1636/mimo-agent-demo',
    ]
    try:
        sys.exit(recover_pr.main())
    except (ValueError, RuntimeError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
        print('Recovery stopped:', exc, file=sys.stderr)
        sys.exit(1)
