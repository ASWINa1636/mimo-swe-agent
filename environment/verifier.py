
import time
from pathlib import PurePosixPath


class Verifier:

    def __init__(self, sandbox):
        self.sandbox = sandbox

    def verify(self, task: dict) -> dict:

        started = time.monotonic()

        timeout = int(
            task.get("verifier_timeout_sec", 300)
        )

        def build_result(status, reward, exit_code, output):

            return {
                "instance_id": task["instance_id"],
                "status": status,
                "reward": reward,
                "exit_code": exit_code,
                "execution_time": round(
                    time.monotonic() - started, 2
                ),
                "output": output
            }

        # ----------------------------------------------
        # APPLY VERIFICATION PATCH
        # ----------------------------------------------

        print("[Verifier] Applying test patch...")

        try:

            self.sandbox.apply_patch(
                task["test_patch"]
            )

        except Exception as e:

            return build_result(
                "patch_error",
                None,
                None,
                str(e)
            )

        # ----------------------------------------------
        # VALIDATE VERIFICATION FILES
        # ----------------------------------------------

        print("[Verifier] Checking test files...")

        test_files = task.get("test_files") or []

        required_files = list(dict.fromkeys(
            [*test_files, "mimo_test_command.sh"]
        ))

        missing_files = []

        for path in required_files:

            target = PurePosixPath(path)

            if (
                target.is_absolute()
                or ".." in target.parts
                or ".git" in target.parts
            ):
                return build_result(
                    "invalid_test_path",
                    None,
                    None,
                    f"Invalid test path: {path}"
                )

            result = self.sandbox.execute([
                "test",
                "-f",
                path
            ])

            if result["exit_code"] != 0:

                missing_files.append(path)

                print("[Verifier] Missing:", path)

            else:

                print("[Verifier] Found:", path)

        if missing_files:

            return build_result(
                "missing_test_files",
                None,
                None,
                "\n".join(missing_files)
            )

        # ----------------------------------------------
        # EXECUTE VERIFICATION
        # ----------------------------------------------

        print(
            f"[Verifier] Repository: "
            f"{self.sandbox.repo_path}"
        )

        print(
            f"[Verifier] Timeout: {timeout} seconds"
        )

        print("[Verifier] Running tests...")

        try:

            result = self.sandbox.execute([
                "timeout",
                "--kill-after=10s",
                f"{timeout}s",
                "bash",
                "mimo_test_command.sh"
            ])

        except Exception as e:

            return build_result(
                "execution_error",
                None,
                None,
                str(e)
            )

        exit_code = result["exit_code"]
        output = result["output"]

        # ----------------------------------------------
        # CLASSIFY VERIFICATION RESULT
        # ----------------------------------------------

        if exit_code == 0:

            status = "passed"
            reward = 1

        elif exit_code == 124:

            status = "timeout"
            reward = 0

        elif exit_code in (125, 126, 127, 137):

            status = "execution_error"
            reward = None

        else:

            status = "failed"
            reward = 0

        print("[Verifier] Status:", status)
        print("[Verifier] Reward:", reward)

        return build_result(
            status,
            reward,
            exit_code,
            output
        )
