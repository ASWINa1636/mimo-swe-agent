"""Offline regression tests for SDK transport, targeted source context and file modes."""
import importlib
import io
import sys
import tarfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from agent.provider_manager import _request_json, GROQ_BASE, TransportError


class SDKTests(unittest.TestCase):
    def setUp(self):
        class StatusError(Exception):
            def __init__(self, message, response, body):
                super().__init__(message)
                self.response, self.body = response, body
                self.status_code = response.status_code
        class ConnectionError(Exception):
            pass
        class TimeoutError(ConnectionError):
            pass
        self.status_error = StatusError
        self.sdk = MagicMock()
        fake = SimpleNamespace(OpenAI=self.sdk, APIStatusError=StatusError,
                               APIConnectionError=ConnectionError, APITimeoutError=TimeoutError)
        mock = patch.dict(sys.modules, {'openai': fake})
        mock.start()
        self.addCleanup(mock.stop)

    def test_groq_uses_sdk_without_retries(self):
        sdk = self.sdk
        client = sdk.return_value.__enter__.return_value
        client.chat.completions.create.return_value.model_dump.return_value = {'choices': []}
        payload = {'model': 'openai/gpt-oss-120b', 'messages': [{'role': 'user', 'content': 'OK'}],
                   'max_completion_tokens': 128, 'reasoning_effort': 'low'}
        self.assertEqual(_request_json(GROQ_BASE + '/chat/completions', 'fake', payload, 15), {'choices': []})
        sdk.assert_called_once_with(api_key='fake', base_url=GROQ_BASE, timeout=15, max_retries=0)
        client.chat.completions.create.assert_called_once_with(**payload)

    def test_groq_error_code_and_no_raw_body(self):
        sdk = self.sdk
        response = SimpleNamespace(status_code=403, headers={'retry-after': '5'})
        client = sdk.return_value.__enter__.return_value
        client.chat.completions.create.side_effect = self.status_error('sensitive message', response=response,
            body={'error': {'code': 'model_permission_denied', 'message': 'sensitive message'}})
        with self.assertRaises(TransportError) as caught:
            _request_json(GROQ_BASE + '/chat/completions', 'fake', {}, 15)
        self.assertEqual(str(caught.exception), 'http_403:model_permission_denied')
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(caught.exception.retry_after, '5')
        self.assertNotIn('sensitive', str(caught.exception))


class ContextTests(unittest.TestCase):
    def test_all_named_functions_prioritized(self):
        # Use a deterministic word/punctuation counter to isolate selection logic.
        # No tokenizer download is required for this test.
        import re
        fake = SimpleNamespace(get_encoding=lambda _: SimpleNamespace(encode=lambda text, **kw: re.findall(r'\w+|[^\s\w]', text)))
        with patch.dict(sys.modules, {'tiktoken': fake}):
            module = importlib.import_module('agent.context_manager')
            manager = module.ContextManager(None, SimpleNamespace(extract_keywords=lambda issue: ['split','empty']))
        names = ['split_before', 'split_after', 'split_when']
        content = '\n'.join('unrelated_%d = "empty split"' % i for i in range(500)) + '\n\n'
        for name in names:
            content += f'def {name}(items):\n    """' + ('Documentation about splitting. ' * 200) + '\n    """\n    if items:\n        yield list(items)\n\n'
        issue = 'Fix split_before, split_after and split_when for empty inputs.'
        blocks = manager.extract_blocks('module.py', content, issue, 600)
        source = '\n'.join(b['code'] for b in blocks)
        for name in names:
            self.assertIn(f'def {name}(', source)
        self.assertEqual(source.count('yield list(items)'), 3)
        self.assertLessEqual(manager.block_cost(blocks), 600)
        lines = content.splitlines(keepends=True)
        for b in blocks:
            self.assertEqual(b['code'], ''.join(lines[b['start_line']-1:b['end_line']]))
        regions = [set(range(b['start_line'], b['end_line']+1)) for b in blocks]
        self.assertEqual(sum(map(len, regions)), len(set().union(*regions)))


class ModeTests(unittest.TestCase):
    def test_upload_preserves_executable_mode(self):
        with patch.dict(sys.modules, {'docker': SimpleNamespace(from_env=lambda: None)}):
            module = importlib.import_module('environment.sandbox')
        box = module.DockerSandbox('fake')
        box.repo_path = '/testbed'
        box.container = MagicMock()
        box.container.put_archive.return_value = True
        for git_mode, expected in [('100755', 0o755), ('100644', 0o644), ('', 0o644)]:
            box.execute = MagicMock(return_value={'exit_code':0, 'output':f'{git_mode} abc 0\tfile.py\n' if git_mode else ''})
            box.upload_file('file.py', 'print(1)\n')
            args = box.container.put_archive.call_args.args
            with tarfile.open(fileobj=io.BytesIO(args[1])) as tar:
                self.assertEqual(tar.getmember('file.py').mode, expected)


if __name__ == '__main__':
    unittest.main()
