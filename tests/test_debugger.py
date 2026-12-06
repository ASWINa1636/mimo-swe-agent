
import unittest

from agent.diagnostics import Diagnostics
from agent.debugger import Debugger


class FakeSandbox:

    def list_files(self):
        return [
            "package.json",
            "src/app.js",
            "src/app.test.js"
        ]

    def read_file(self, path):

        return """
        {
            "scripts": {
                "test": "jest"
            }
        }
        """

    def execute(self, command):

        return {
            "exit_code": 1,
            "output": (
                "FAIL src/app.test.js\n"
                "AssertionError: incorrect result\n"
                "Expected: 10\n"
                "Received: 20\n"
            )
        }


class TestDebugger(unittest.TestCase):

    def test_detect_jest(self):

        diagnostics = Diagnostics(FakeSandbox())

        self.assertEqual(
            diagnostics.detect_commands(),
            [["npm", "test", "--", "--runInBand"]]
        )

    def test_failed_check(self):

        diagnostics = Diagnostics(FakeSandbox())

        result = diagnostics.run()

        self.assertEqual(
            result["status"],
            "failed"
        )

    def test_error_extraction(self):

        errors = Debugger.extract_errors(
            "Running tests\n"
            "AssertionError: incorrect result\n"
            "Expected: 10\n"
            "Received: 20"
        )

        self.assertIn("AssertionError", errors)
        self.assertIn("Expected: 10", errors)

    def test_feedback_generation(self):

        result = Diagnostics(FakeSandbox()).run()

        feedback = Debugger.build_feedback(result)

        self.assertIn(
            "Public repository diagnostics",
            feedback
        )

        self.assertIn(
            "AssertionError",
            feedback
        )

    def test_unavailable(self):

        feedback = Debugger.build_feedback({
            "status": "unavailable",
            "checks": []
        })

        self.assertIn(
            "Public tests were unavailable",
            feedback
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
