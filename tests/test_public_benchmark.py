"""Offline tests for the public benchmark adapter; no API or Docker calls."""
import json
import subprocess
import unittest
from unittest.mock import patch
from evaluation.public_benchmark import extract_solution, summary, docker_call


class BenchmarkTests(unittest.TestCase):
    def test_plain_code(self):
        self.assertEqual(extract_solution('def f(x):\n    return x', 'f'), 'def f(x):\n    return x\n')

    def test_fenced_code(self):
        self.assertEqual(extract_solution('```python\ndef f():\n    return 1\n```', 'f'), 'def f():\n    return 1\n')

    def test_missing_entry_point(self):
        with self.assertRaises(ValueError):
            extract_solution('def other():\n    pass', 'f')

    def test_invalid_syntax(self):
        with self.assertRaises(SyntaxError):
            extract_solution('def f(:', 'f')

    def test_does_not_execute(self):
        self.assertIn('raise RuntimeError()', extract_solution('raise RuntimeError()\ndef f():\n    pass', 'f'))

    def test_subset_scoring(self):
        rows = [{'status':'evaluated','base_pass':True,'plus_pass':True},
                {'status':'invalid_output'}, {'status':'verifier_error'}]
        r=summary(rows,[1,2,3],10,{}, {})
        self.assertEqual(r['score_scope'],'subset')
        self.assertEqual(r['plus_pass_at_1'],0.5)
        self.assertEqual(r['dataset_coverage'],0.2)
        self.assertEqual(r['generation_or_verifier_errors'],1)

    def test_full_scoring(self):
        r=summary([{'status':'evaluated','base_pass':True,'plus_pass':False}], [1],1,{}, {})
        self.assertEqual(r['score_scope'],'full')
        self.assertEqual(r['base_pass_at_1'],1)
        self.assertEqual(r['plus_pass_at_1'],0)

    @patch('evaluation.public_benchmark.subprocess.run')
    def test_docker_isolation(self, run):
        payload={'task_id':'HumanEval/0','base_pass':True,'plus_pass':True}
        run.return_value=subprocess.CompletedProcess([],0,'RESULT_JSON:'+json.dumps(payload),'')
        self.assertEqual(docker_call('image','check','humaneval','HumanEval/0','def f(): pass'),payload)
        cmd=run.call_args.args[0]
        self.assertIn('--read-only',cmd)
        self.assertIn('--network',cmd)
        self.assertEqual(cmd[cmd.index('--network')+1],'none')
        self.assertNotIn('-v',cmd)
        self.assertNotIn('--env-file',cmd)

    @patch('evaluation.public_benchmark.subprocess.run')
    def test_docker_failure(self, run):
        run.return_value=subprocess.CompletedProcess([],1,'','failure')
        with self.assertRaises(RuntimeError):
            docker_call('image','manifest','mbpp')

    @patch('evaluation.public_benchmark.subprocess.run')
    def test_wrong_task_rejected(self, run):
        run.return_value=subprocess.CompletedProcess([],0,'RESULT_JSON:{"task_id":"wrong"}','')
        with self.assertRaises(RuntimeError):
            docker_call('image','check','mbpp','Mbpp/2','def f(): pass')

if __name__=='__main__':
    unittest.main()
