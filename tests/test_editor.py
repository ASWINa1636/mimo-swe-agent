
import unittest

from agent.editor import CodeEditor


class FakeSandbox:

    def __init__(self):

        self.files = {
            "example.py": (
                "def calculate():\n"
                "    x = 10\n"
                "    y = 20\n"
                "    return x + y\n"
            )
        }

    def read_file(self, path):
        return self.files[path]

    def write_file(self, path, content):
        self.files[path] = content


class TestCodeEditor(unittest.TestCase):

    def setUp(self):

        self.sandbox = FakeSandbox()

        self.editor = CodeEditor(
            self.sandbox,
            lambda path: path == "example.py"
        )

        self.blocks = [{
            "block_id": "example.py:1-4",
            "file": "example.py",
            "start_line": 1,
            "end_line": 4,
            "code": self.sandbox.read_file("example.py")
        }]

    def edit(self, operation, start, end, replacement=""):

        return {
            "block_id": "example.py:1-4",
            "operation": operation,
            "start_line": start,
            "end_line": end,
            "replacement": replacement
        }

    def test_replace(self):

        self.editor.apply([
            self.edit("replace", 2, 2, "    x = 50")
        ], self.blocks)

        self.assertIn(
            "    x = 50\n",
            self.sandbox.read_file("example.py")
        )

    def test_insert_before(self):

        self.editor.apply([
            self.edit(
                "insert_before", 4, 4,
                "    z = 100"
            )
        ], self.blocks)

        self.assertIn(
            "    z = 100\n    return",
            self.sandbox.read_file("example.py")
        )

    def test_insert_after(self):

        self.editor.apply([
            self.edit(
                "insert_after", 2, 2,
                "    z = 100"
            )
        ], self.blocks)

        self.assertIn(
            "    x = 10\n    z = 100\n",
            self.sandbox.read_file("example.py")
        )

    def test_delete(self):

        self.editor.apply([
            self.edit("delete", 3, 3)
        ], self.blocks)

        self.assertNotIn(
            "y = 20",
            self.sandbox.read_file("example.py")
        )

    def test_multiple_edits(self):

        self.editor.apply([
            self.edit("replace", 2, 2, "    x = 50"),
            self.edit("replace", 3, 3, "    y = 60")
        ], self.blocks)

        result = self.sandbox.read_file("example.py")

        self.assertIn("x = 50", result)
        self.assertIn("y = 60", result)

    def test_overlap(self):

        with self.assertRaises(ValueError):

            self.editor.apply([
                self.edit("replace", 2, 3, "    x = 50"),
                self.edit("delete", 3, 3)
            ], self.blocks)

    def test_out_of_bounds(self):

        with self.assertRaises(ValueError):

            self.editor.apply([
                self.edit("replace", 99, 99, "x = 50")
            ], self.blocks)

    def test_stale_source(self):

        self.sandbox.write_file(
            "example.py",
            "changed source\n"
        )

        with self.assertRaises(ValueError):

            self.editor.apply([
                self.edit("replace", 2, 2, "    x = 50")
            ], self.blocks)

    def test_skip_noop(self):

        self.editor.apply([
            self.edit("replace", 2, 2, "    x = 10"),
            self.edit("replace", 3, 3, "    y = 100")
        ], self.blocks)

        self.assertIn(
            "y = 100",
            self.sandbox.read_file("example.py")
        )

    def test_placeholder_rejection(self):

        with self.assertRaises(ValueError):

            self.editor.apply([
                self.edit(
                    "replace", 2, 2,
                    "# Existing implementation omitted"
                )
            ], self.blocks)

    def test_all_noop(self):

        with self.assertRaises(RuntimeError):

            self.editor.apply([
                self.edit("replace", 2, 2, "    x = 10")
            ], self.blocks)


if __name__ == "__main__":
    unittest.main(verbosity=2)
