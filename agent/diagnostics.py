
import json
import os
import re
import time


class Diagnostics:

    def __init__(self, sandbox):

        self.sandbox = sandbox

        self.timeout = int(
            os.getenv("AGENT_TEST_TIMEOUT", "120")
        )

        self.max_output = int(
            os.getenv("AGENT_DIAGNOSTIC_MAX_CHARS", "3000")
        )

    def detect_commands(self):

        files = set(self.sandbox.list_files())

        # JavaScript / TypeScript
        if "package.json" in files:

            try:

                package = json.loads(
                    self.sandbox.read_file("package.json")
                )

                script = package.get(
                    "scripts", {}
                ).get("test", "")

                if script and "no test specified" not in script:

                    command = ["npm", "test"]

                    if re.search(r"\bjest\b", script):
                        command += ["--", "--runInBand"]

                    return [command]

            except (ValueError, TypeError):
                pass

            return []

        # Go
        if "go.mod" in files:

            return [
                ["go", "test", "./..."]
            ]

        # Rust
        if "Cargo.toml" in files:

            return [
                ["cargo", "test", "--offline"]
            ]

        # Python
        python_files = [
            path for path in files
            if path.endswith(".py")
        ]

        if python_files:

            tests = [
                path for path in python_files
                if path.split("/")[-1].startswith("test_")
                or path.endswith("_test.py")
            ]

            if tests:

                return [
                    ["python", "-m", "pytest", "-q", "--tb=short"]
                ]

        # C / C++
        if "CMakeLists.txt" in files:

            result = self.sandbox.execute([
                "test", "-f", "build/CMakeCache.txt"
            ])

            if result["exit_code"] == 0:

                return [
                    [
                        "cmake", "--build", "build",
                        "--parallel", "2"
                    ],
                    [
                        "ctest", "--test-dir", "build",
                        "--output-on-failure"
                    ]
                ]

        # Java / Maven
        if "pom.xml" in files:

            return [
                ["mvn", "-o", "test"]
            ]

        return []

    def run_command(self, command):

        started = time.monotonic()

        full_command = [
            "timeout",
            "--kill-after=5s",
            f"{self.timeout}s",
            "env",
            "CI=true"
        ] + command

        print(
            "[Diagnostics] Running:",
            " ".join(command)
        )

        result = self.sandbox.execute(full_command)

        exit_code = result["exit_code"]

        output = result.get("output", "")

        # Strip ANSI terminal formatting.
        output = re.sub(
            r"\x1b\[[0-?]*[ -/]*[@-~]",
            "",
            output
        )

        if len(output) > self.max_output:

            half = self.max_output // 2

            output = (
                output[:half]
                + "\n[OUTPUT TRUNCATED]\n"
                + output[-half:]
            )

        if exit_code == 0:
            status = "passed"

        elif exit_code == 124:
            status = "timeout"

        elif exit_code in {125, 126, 127, 137}:
            status = "execution_error"

        else:
            status = "failed"

        return {
            "command": command,
            "status": status,
            "exit_code": exit_code,
            "output": output,
            "execution_time_sec": round(
                time.monotonic() - started, 2
            )
        }

    def run(self):

        commands = self.detect_commands()

        if not commands:

            return {
                "status": "unavailable",
                "checks": [],
                "message": (
                    "No supported public test "
                    "command was detected."
                )
            }

        checks = []

        for command in commands:

            result = self.run_command(command)

            checks.append(result)

            if result["status"] != "passed":

                return {
                    "status": result["status"],
                    "checks": checks
                }

        return {
            "status": "passed",
            "checks": checks
        }
