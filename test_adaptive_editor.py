"""Offline tests. Run from the project root after copying both files."""
import json
import unittest
from types import SimpleNamespace
from agent.adaptive_editor import apply_exact_edits, try_exact_solve


class Sandbox:
    def __init__(self):
        self.files = {"a.py": "x = 1\ny = 2\n", "b.py": "z = 3\n"}
        self.original = self.files.copy()
        self.fail_once = None
    def read_file(self, path):
        return self.files[path]
    def write_file(self, path, content):
        self.files[path] = content
        if path == self.fail_once:
            self.fail_once = None
            raise OSError("simulated write failure")
    def get_diff(self):
        return "mock diff" if self.files != self.original else ""


def edit(path, old, new):
    return {"file": path, "old": old, "new": new}


class Tests(unittest.TestCase):
    def setUp(self):
        self.s = Sandbox()
        self.snapshot = self.s.files.copy()
    def apply(self, edits):
        return apply_exact_edits(self.s, lambda p: p.endswith(".py"), self.snapshot, edits)
    def test_replace(self):
        self.apply([edit("a.py", "x = 1", "x = 10")])
        self.assertEqual(self.s.files["a.py"], "x = 10\ny = 2\n")
    def test_multiple(self):
        self.apply([edit("a.py", "x = 1", "x = 100"), edit("a.py", "y = 2", "y = 20")])
        self.assertEqual(self.s.files["a.py"], "x = 100\ny = 20\n")
    def test_missing_path(self):
        with self.assertRaises(ValueError): self.apply([edit(None, "x", "z")])
        self.assertEqual(self.s.files, self.snapshot)
    def test_ambiguous(self):
        with self.assertRaises(ValueError): self.apply([edit("a.py", " = ", ": ")])
    def test_overlap(self):
        with self.assertRaises(ValueError): self.apply([edit("a.py", "x = 1", "x = 4"), edit("a.py", "1", "5")])
    def test_stale(self):
        self.s.files["a.py"] += "# comment\n"
        with self.assertRaises(ValueError): self.apply([edit("a.py", "x = 1", "x = 4")])
    def test_noop(self):
        self.apply([edit("a.py", "x = 1", "x = 1"), edit("a.py", "y = 2", "y = 4")])
        self.assertIn("y = 4", self.s.files["a.py"])
    def test_placeholder(self):
        with self.assertRaises(ValueError): self.apply([edit("a.py", "x = 1", "# omitted for brevity")])
    def test_rollback(self):
        self.s.fail_once = "b.py"
        with self.assertRaises(OSError): self.apply([edit("a.py", "x = 1", "x = 4"), edit("b.py", "z = 3", "z = 5")])
        self.assertEqual(self.s.files, self.snapshot)
    def make_agent(self, budget=1000, attempt=0):
        calls = []
        def generate(prompt, max_tokens):
            calls.append(prompt)
            return json.dumps([edit("a.py", "x = 1", "x = 10")])
        a = SimpleNamespace(sandbox=self.s, is_candidate=lambda p: True,
            selected_files=["a.py", "b.py"], attempt=attempt, last_response=None,
            last_blocks=[], llm=SimpleNamespace(max_tokens=256, generate=generate),
            context=SimpleNamespace(count_tokens=len), available_budget=lambda b,o: budget,
            parse_json=json.loads)
        return a,calls
    def test_strategy(self):
        a,calls = self.make_agent()
        self.assertEqual(try_exact_solve(a,"fix issue","",""), "mock diff")
        self.assertEqual(len(calls),1)
        self.assertEqual(a.attempt,1)
        self.assertTrue(a.last_blocks)
    def test_budget_fallback(self):
        a,calls = self.make_agent(budget=1)
        self.assertIsNone(try_exact_solve(a,"fix issue","",""))
        self.assertEqual(calls,[])
    def test_alternate(self):
        a,calls = self.make_agent(attempt=1)
        self.assertIsNone(try_exact_solve(a,"fix issue","",""))
        self.assertEqual(calls,[])

if __name__ == "__main__":
    unittest.main(verbosity=2)
