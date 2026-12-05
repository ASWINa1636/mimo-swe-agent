
import os
import json
import time
import hashlib

from pathlib import Path
from collections import Counter

import docker

from dotenv import load_dotenv
from datasets import load_dataset

from agent.llm import (
    CodingLLM,
    TokenBudgetExceeded
)

from agent.solver import CodingAgent
from environment.sandbox import DockerSandbox
from environment.verifier import Verifier

from agent.diagnostics import Diagnostics
from agent.debugger import Debugger

# ======================================================
# CONFIGURATION
# ======================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]

load_dotenv(PROJECT_ROOT / ".env")

BENCHMARK_VERSION = "v4-adaptive"

DATASET_NAME = "Aswina1636/mimo-rl-curated-code"
DATASET_CONFIG = "full"

REGISTRY = "xiaomimimo/mimo-v2.6-rl-oss"

MAX_TASKS = int(
    os.getenv("BENCHMARK_MAX_TASKS", "1")
)

START_INDEX = int(
    os.getenv("BENCHMARK_START_INDEX", "1")
)

MAX_ATTEMPTS = int(
    os.getenv("AGENT_MAX_ATTEMPTS", "2")
)

TOKEN_BUDGET = int(
    os.getenv("BENCHMARK_TOKEN_BUDGET", "15000")
)

RESUME = os.getenv(
    "BENCHMARK_RESUME", "true"
).lower() in {"true", "1", "yes"}

CACHE_BASELINE = os.getenv(
    "BENCHMARK_CACHE_BASELINE", "true"
).lower() in {"true", "1", "yes"}

RESULTS_DIR = (
    PROJECT_ROOT
    / "results"
    / "benchmark"
    / BENCHMARK_VERSION
)

RESULTS_DIR.mkdir(
    parents=True,
    exist_ok=True
)


# ======================================================
# VALIDATE CONFIGURATION
# ======================================================

def validate_config():

    if MAX_TASKS <= 0:
        raise ValueError(
            "BENCHMARK_MAX_TASKS must be positive"
        )

    if START_INDEX < 0:
        raise ValueError(
            "BENCHMARK_START_INDEX cannot be negative"
        )

    if MAX_ATTEMPTS <= 0:
        raise ValueError(
            "AGENT_MAX_ATTEMPTS must be positive"
        )

    if TOKEN_BUDGET <= 0:
        raise ValueError(
            "BENCHMARK_TOKEN_BUDGET must be positive"
        )


# ======================================================
# FILE UTILITIES
# ======================================================

def save_json(path, data):
    """Save JSON atomically."""

    path = Path(path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp = path.with_suffix(
        path.suffix + ".tmp"
    )

    temp.write_text(
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    temp.replace(path)


def save_text(path, content):
    """Save text atomically."""

    path = Path(path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp = path.with_suffix(
        path.suffix + ".tmp"
    )

    temp.write_text(
        content,
        encoding="utf-8"
    )

    temp.replace(path)


def load_json(path):

    path = Path(path)

    if not path.exists():
        return None

    try:

        return json.loads(
            path.read_text(
                encoding="utf-8"
            )
        )

    except (
        OSError,
        json.JSONDecodeError
    ) as error:

        print(
            f"[Cache] Unable to read {path}: "
            f"{error}"
        )

        return None


# ======================================================
# DOCKER IMAGE MANAGEMENT
# ======================================================

def ensure_image(client, task):
    """Download the task image if unavailable locally."""

    image = task["docker_image"]

    try:

        existing = client.images.get(image)

        print(
            "[Docker] Image already available"
        )

        return existing.id

    except docker.errors.ImageNotFound:

        pass

    remote = (
        f"{REGISTRY}:{task['instance_id']}"
    )

    print("[Docker] Pulling:", remote)

    downloaded = client.images.pull(remote)

    if not downloaded.tag(image):

        raise RuntimeError(
            f"Unable to tag image: {image}"
        )

    print("[Docker] Image ready:", image)

    return downloaded.id


# ======================================================
# TASK FINGERPRINT
# ======================================================

def task_fingerprint(task, image_id):
    """Identify the exact task and environment."""

    payload = {
        "instance_id": task["instance_id"],
        "prompt": task["prompt"],
        "test_patch": task["test_patch"],
        "docker_image_id": image_id,
        "test_files": task.get("test_files"),
        "timeout": task.get(
            "verifier_timeout_sec"
        ),
        "benchmark_version": BENCHMARK_VERSION
    }

    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False
    ).encode("utf-8")

    return hashlib.sha256(
        encoded
    ).hexdigest()


# ======================================================
# VERIFICATION
# ======================================================

def evaluate(task, patch=None):
    """Evaluate a solution in a fresh Docker container."""

    with DockerSandbox(
        task["docker_image"]
    ) as sandbox:

        if patch is not None:

            if not patch.strip():

                raise ValueError(
                    "Solution patch is empty"
                )

            sandbox.apply_patch(patch)

        verifier = Verifier(sandbox)

        return verifier.verify(task)


def evaluate_public(task, patch):

    """Run public tests without installing hidden tests."""

    try:

        with DockerSandbox(
            task["docker_image"]
        ) as sandbox:

            sandbox.apply_patch(patch)

            diagnostics = Diagnostics(sandbox)

            return diagnostics.run()

    except Exception as error:

        return {
            "status": "unavailable",
            "checks": [],
            "message": str(error)
        }

# ======================================================
# BASELINE CACHE
# ======================================================

def get_baseline(
    task,
    task_dir,
    fingerprint
):
    """Reuse a matching baseline when available."""

    baseline_path = (
        task_dir / "baseline.json"
    )

    if CACHE_BASELINE:

        cached = load_json(
            baseline_path
        )

        if (
            isinstance(cached, dict)
            and cached.get("fingerprint")
            == fingerprint
            and cached.get("status")
            in {"failed", "passed"}
        ):

            print(
                "[Baseline] Using cached result"
            )

            return cached

    print("\nRunning baseline...")

    baseline = evaluate(task)

    baseline["fingerprint"] = (
        fingerprint
    )

    save_json(
        baseline_path,
        baseline
    )

    return baseline


# ======================================================
# AGENT CONFIGURATION
# ======================================================

def agent_configuration(llm):

    return {
        "benchmark_version": BENCHMARK_VERSION,
        "provider": llm.provider,
        "model": llm.model,
        "temperature": llm.temperature,
        "max_attempts": MAX_ATTEMPTS,
        "max_output_tokens": llm.max_tokens,
        "reasoning_effort": llm.reasoning_effort,
        "max_files": os.getenv(
            "AGENT_MAX_FILES", "3"
        ),
        "retrieval_top_k": os.getenv(
            "AGENT_RETRIEVAL_TOP_K", "30"
        ),
        "search_max_terms": os.getenv(
            "AGENT_SEARCH_MAX_TERMS", "20"
        ),
        "source_token_budget": os.getenv(
            "AGENT_SOURCE_TOKEN_BUDGET", "4000"
        ),
        "snippet_lines": os.getenv(
            "AGENT_SNIPPET_LINES", "35"
        )
    }


# ======================================================
# DEBUG ARTIFACTS
# ======================================================

def save_attempt_artifacts(
    agent,
    attempt,
    task_dir
):
    """Save the exact model response and source context."""

    response = getattr(
        agent,
        "last_response",
        None
    )

    blocks = getattr(
        agent,
        "last_blocks",
        []
    )

    if response is not None:

        save_text(
            task_dir
            / f"attempt_{attempt}_response.txt",
            response
        )

    if blocks:

        save_json(
            task_dir
            / f"attempt_{attempt}_context.json",
            blocks
        )


# ======================================================
# RESUME LOGIC
# ======================================================

def get_completed_result(
    task_dir,
    fingerprint,
    configuration
):

    if not RESUME:
        return None

    existing = load_json(
        task_dir / "result.json"
    )

    if not isinstance(existing, dict):
        return None

    if existing.get(
        "fingerprint"
    ) != fingerprint:

        return None

    if existing.get(
        "configuration"
    ) != configuration:

        return None

    if existing.get("status") not in {
        "resolved",
        "unresolved",
        "agent_failed",
        "baseline_already_passed"
    }:

        return None

    if (
        existing.get("status") == "resolved"
        and not (
            task_dir / "solution.patch"
        ).exists()
    ):

        return None

    return existing


# ======================================================
# SINGLE TASK BENCHMARK
# ======================================================

def run_task(
    task,
    llm,
    task_dir,
    fingerprint,
    configuration
):

    task_id = task["instance_id"]

    started = time.monotonic()

    usage_before = llm.get_usage()

    record = {
        "instance_id": task_id,
        "benchmark_version": BENCHMARK_VERSION,
        "fingerprint": fingerprint,
        "configuration": configuration,
        "language": task.get("prog_language"),
        "difficulty": task.get("difficulty"),
        "model": llm.model,
        "status": "unresolved",
        "reward": 0,
        "attempts": [],
        "baseline_status": None
    }

    feedback = ""

    verification_completed = False

    # Remove stale attempt artifacts when rerunning.
    for path in task_dir.glob("attempt_*"):

        if path.is_file():
            path.unlink()

    solution_path = (
        task_dir / "solution.patch"
    )

    if solution_path.exists():
        solution_path.unlink()

    try:

        # ----------------------------------------------
        # BASELINE VERIFICATION
        # ----------------------------------------------

        baseline = get_baseline(
            task,
            task_dir,
            fingerprint
        )

        record["baseline_status"] = (
            baseline["status"]
        )

        if baseline["status"] == "passed":

            record["status"] = (
                "baseline_already_passed"
            )

            record["reward"] = None

            return record

        if baseline["status"] != "failed":

            record["status"] = (
                "baseline_error"
            )

            record["reward"] = None

            return record

        # ----------------------------------------------
        # AGENT SANDBOX
        # ----------------------------------------------

        with DockerSandbox(
            task["docker_image"]
        ) as sandbox:

            # Share one LLM and rate limiter across
            # the entire benchmark session.
            agent = CodingAgent(
                sandbox,
                llm=llm
            )

            # ------------------------------------------
            # AGENT ATTEMPTS
            # ------------------------------------------

            for attempt in range(
                1,
                MAX_ATTEMPTS + 1
            ):

                print(
                    f"\nAttempt "
                    f"{attempt}/{MAX_ATTEMPTS}"
                )

                remaining = (
                    llm.remaining_session_tokens()
                )

                print(
                    "[Budget] Remaining:",
                    remaining
                )

                if (
                    remaining is not None
                    and remaining <= 0
                ):

                    record["status"] = (
                        "budget_exhausted"
                    )

                    record["reward"] = None

                    break

                attempt_started = (
                    time.monotonic()
                )

                attempt_usage_before = (
                    llm.get_usage()
                )

                attempt_record = {
                    "attempt": attempt,
                    "status": "started",
                    "reward": None
                }

                try:

                    # ----------------------------------
                    # GENERATE SOLUTION
                    # ----------------------------------

                    patch = agent.solve(
                        task["prompt"],
                        feedback=feedback
                    )

                    if (
                        not isinstance(patch, str)
                        or not patch.strip()
                    ):

                        raise ValueError(
                            "Agent returned empty patch"
                        )

                    save_text(
                        task_dir
                        / f"attempt_{attempt}.patch",
                        patch
                    )

                    # ----------------------------------
                    # VERIFY IN CLEAN CONTAINER
                    # ----------------------------------

                    print(
                        "[Benchmark] Verifying patch..."
                    )

                    try:

                        result = evaluate(
                            task,
                            patch
                        )

                    except docker.errors.DockerException:

                        raise

                    except Exception as error:

                        # A generated patch that cannot
                        # be applied is an agent failure.
                        attempt_record.update({
                            "status": "patch_apply_error",
                            "reward": 0,
                            "error": str(error)
                        })

                        feedback = (
                            "The previous generated patch "
                            "could not be applied in a clean "
                            "repository. Generate valid "
                            "minimal edits."
                        )

                        print(
                            "[Patch Error]",
                            error
                        )

                        continue

                    attempt_record.update(
                        result
                    )

                    if result["reward"] in (0, 1):

                        verification_completed = True

                    print(
                        "Status:",
                        result["status"]
                    )

                    print(
                        "Reward:",
                        result["reward"]
                    )

                    # ----------------------------------
                    # SUCCESS
                    # ----------------------------------

                    if result["reward"] == 1:

                        record["status"] = (
                            "resolved"
                        )

                        record["reward"] = 1

                        save_text(
                            solution_path,
                            patch
                        )

                        print(
                            "[Success] Task resolved"
                        )

                        break

                    # ----------------------------------
                    # VERIFICATION INFRASTRUCTURE ERROR
                    # ----------------------------------

                    if result["reward"] is None:

                        record["status"] = (
                            "verification_error"
                        )

                        record["reward"] = None

                        break

                    # ----------------------------------
                    # FAILED SOLUTION
                    # ----------------------------------

                    # Do not expose hidden test source,
                    # output or test patch to the agent.

                    if attempt < MAX_ATTEMPTS:

                        print(
                            "[Debugger] Running public checks..."
                        )

                        public_result = evaluate_public(
                            task,
                            patch
                        )

                        save_json(
                            task_dir
                            / f"attempt_{attempt}_diagnostics.json",
                            public_result
                        )

                        attempt_record[
                            "public_diagnostics"
                        ] = public_result

                        feedback = Debugger.build_feedback(
                            public_result
                        )

                        print("[Debugger] Feedback:")
                        print(feedback)

                    else:

                        feedback = (
                            "Final attempt failed verification."
                        )

                # --------------------------------------
                # SESSION BUDGET EXHAUSTED
                # --------------------------------------

                except TokenBudgetExceeded as error:

                    attempt_record.update({
                        "status": "budget_exhausted",
                        "error": str(error)
                    })

                    record["status"] = (
                        "budget_exhausted"
                    )

                    record["reward"] = None

                    record["error"] = str(error)

                    print("[Budget]", error)

                    break

                # --------------------------------------
                # DOCKER INFRASTRUCTURE ERROR
                # --------------------------------------

                except docker.errors.DockerException as error:

                    attempt_record.update({
                        "status": "docker_error",
                        "error": str(error)
                    })

                    record["status"] = (
                        "pipeline_error"
                    )

                    record["reward"] = None

                    record["error"] = str(error)

                    print("[Docker Error]", error)

                    break

                # --------------------------------------
                # INVALID AGENT OUTPUT
                # --------------------------------------

                except (
                    ValueError,
                    json.JSONDecodeError
                ) as error:

                    attempt_record.update({
                        "status": "agent_error",
                        "reward": 0,
                        "error": str(error)
                    })

                    feedback = (
                        f"Previous edit error: "
                        f"{str(error)[:500]}\n"
                        "Use exact block IDs and visible line numbers. "
                        "Generate minimal line-based edits without "
                        "placeholders or overlapping ranges."
                    )

                    print("[Agent Error]", error)

                # --------------------------------------
                # OTHER ERRORS
                # --------------------------------------

                except RuntimeError as error:

                    message = str(error)

                    lower_message = message.lower()

                    infrastructure_error = any(
                        marker in lower_message
                        for marker in (
                            "invalid api credentials",
                            "invalid api key",
                            "api rate limit persists",
                            "llm connection failed",
                            "api error",
                            "sandbox is not running",
                            "failed to upload"
                        )
                    )

                    attempt_record.update({
                        "status": (
                            "pipeline_error"
                            if infrastructure_error
                            else "agent_error"
                        ),
                        "reward": (
                            None
                            if infrastructure_error
                            else 0
                        ),
                        "error": message
                    })

                    print("[Agent Error]", message)

                    if infrastructure_error:

                        record["status"] = (
                            "pipeline_error"
                        )

                        record["reward"] = None

                        record["error"] = message

                        break

                    if (
                        "insufficient remaining "
                        "context budget"
                        in lower_message
                    ):

                        record["status"] = (
                            "budget_exhausted"
                        )

                        record["reward"] = None

                        break

                    feedback = (
                        f"Previous attempt error: "
                        f"{message[:500]}\n"
                        "Inspect the available source "
                        "blocks carefully and generate "
                        "valid minimal edits."
                    )

                except Exception as error:

                    attempt_record.update({
                        "status": "pipeline_error",
                        "error": str(error)
                    })

                    record["status"] = (
                        "pipeline_error"
                    )

                    record["reward"] = None

                    record["error"] = str(error)

                    print(
                        "[Unexpected Error]",
                        error
                    )

                    break

                # --------------------------------------
                # SAVE ATTEMPT DATA
                # --------------------------------------

                finally:

                    attempt_usage_after = (
                        llm.get_usage()
                    )

                    attempt_record["input_tokens"] = (
                        attempt_usage_after["input_tokens"]
                        - attempt_usage_before["input_tokens"]
                    )

                    attempt_record["output_tokens"] = (
                        attempt_usage_after["output_tokens"]
                        - attempt_usage_before["output_tokens"]
                    )

                    attempt_record["total_tokens"] = (
                        attempt_record["input_tokens"]
                        + attempt_record["output_tokens"]
                    )

                    attempt_record["api_requests"] = (
                        attempt_usage_after["requests"]
                        - attempt_usage_before["requests"]
                    )

                    attempt_record["execution_time_sec"] = round(
                        time.monotonic()
                        - attempt_started,
                        2
                    )

                    record["attempts"].append(
                        attempt_record
                    )

                    save_attempt_artifacts(
                        agent,
                        attempt,
                        task_dir
                    )

                    save_json(
                        task_dir
                        / f"attempt_{attempt}_result.json",
                        attempt_record
                    )

    # --------------------------------------------------
    # TASK INTERRUPTION
    # --------------------------------------------------

    except KeyboardInterrupt:

        record["status"] = "interrupted"
        record["reward"] = None

        raise

    # --------------------------------------------------
    # PIPELINE FAILURE
    # --------------------------------------------------

    except Exception as error:

        record["status"] = "pipeline_error"

        record["reward"] = None

        record["error"] = str(error)

        print("[Pipeline Error]", error)

    # --------------------------------------------------
    # FINAL TASK ACCOUNTING
    # --------------------------------------------------

    finally:

        # Model failures count against the benchmark.
        if (
            record["status"] == "unresolved"
            and not verification_completed
        ):

            record["status"] = "agent_failed"

            record["reward"] = 0

        usage_after = llm.get_usage()

        record["input_tokens"] = (
            usage_after["input_tokens"]
            - usage_before["input_tokens"]
        )

        record["output_tokens"] = (
            usage_after["output_tokens"]
            - usage_before["output_tokens"]
        )

        record["total_tokens"] = (
            record["input_tokens"]
            + record["output_tokens"]
        )

        record["api_requests"] = (
            usage_after["requests"]
            - usage_before["requests"]
        )

        record["api_attempts"] = (
            usage_after.get("api_attempts", 0)
            - usage_before.get("api_attempts", 0)
        )

        record["charged_tokens"] = (
            usage_after.get(
                "session_charged_tokens", 0
            )
            - usage_before.get(
                "session_charged_tokens", 0
            )
        )

        record["execution_time_sec"] = round(
            time.monotonic() - started,
            2
        )

        record["remaining_session_tokens"] = (
            llm.remaining_session_tokens()
        )

        save_json(
            task_dir / "result.json",
            record
        )

    return record


# ======================================================
# BENCHMARK SUMMARY
# ======================================================

def generate_summary(
    results,
    session_usage,
    elapsed,
    resumed_tasks=0,
    planned_tasks=0
):

    evaluated = [
        result
        for result in results
        if result.get("reward") in (0, 1)
    ]

    resolved = sum(
        result["reward"] == 1
        for result in evaluated
    )

    unresolved = (
        len(evaluated) - resolved
    )

    excluded = (
        len(results) - len(evaluated)
    )

    total_tokens = sum(
        result.get("total_tokens", 0)
        for result in results
    )

    status_counts = Counter(
        result.get("status", "unknown")
        for result in results
    )

    return {
        "benchmark_version": BENCHMARK_VERSION,

        "planned_tasks": planned_tasks,

        "total_tasks": len(results),

        "evaluated_tasks": len(evaluated),

        "resolved_tasks": resolved,

        "unresolved_tasks": unresolved,

        "excluded_tasks": excluded,

        "resumed_tasks": resumed_tasks,

        "not_processed_tasks": max(
            0,
            planned_tasks - len(results)
        ),

        "success_rate": (
            round(
                resolved / len(evaluated) * 100,
                2
            )
            if evaluated
            else None
        ),

        "evaluation_coverage": (
            round(
                len(evaluated) / planned_tasks * 100,
                2
            )
            if planned_tasks
            else 0
        ),

        "overall_resolution_rate": (
            round(
                resolved / planned_tasks * 100,
                2
            )
            if planned_tasks
            else 0
        ),

        "status_counts": dict(
            status_counts
        ),

        # Historical usage includes resumed results.
        "total_tokens": total_tokens,

        "average_tokens_per_task": (
            round(
                total_tokens / len(results),
                2
            )
            if results
            else 0
        ),

        "total_api_requests": sum(
            result.get("api_requests", 0)
            for result in results
        ),

        # Actual usage for the current session only.
        "session_tokens": session_usage.get(
            "total_tokens", 0
        ),

        "session_input_tokens": session_usage.get(
            "input_tokens", 0
        ),

        "session_output_tokens": session_usage.get(
            "output_tokens", 0
        ),

        "session_api_requests": session_usage.get(
            "requests", 0
        ),

        "session_api_attempts": session_usage.get(
            "api_attempts", 0
        ),

        "session_failed_requests": session_usage.get(
            "failed_requests", 0
        ),

        "session_charged_tokens": session_usage.get(
            "session_charged_tokens", 0
        ),

        "session_token_budget": TOKEN_BUDGET,

        "remaining_session_tokens": session_usage.get(
            "remaining_session_tokens"
        ),

        "total_execution_time_sec": round(
            sum(
                result.get(
                    "execution_time_sec", 0
                )
                for result in results
            ),
            2
        ),

        "session_execution_time_sec": round(
            elapsed,
            2
        )
    }


# ======================================================
# SAVE BENCHMARK PROGRESS
# ======================================================

def save_progress(
    results,
    llm,
    started,
    resumed_tasks,
    planned_tasks
):

    summary = generate_summary(
        results=results,
        session_usage=llm.get_usage(),
        elapsed=time.monotonic() - started,
        resumed_tasks=resumed_tasks,
        planned_tasks=planned_tasks
    )

    save_json(
        RESULTS_DIR / "summary.json",
        summary
    )

    save_json(
        RESULTS_DIR / "all_results.json",
        results
    )

    save_json(
        RESULTS_DIR / "session_usage.json",
        llm.get_usage()
    )

    return summary


# ======================================================
# MAIN BENCHMARK RUNNER
# ======================================================

def main():

    validate_config()

    started = time.monotonic()

    print("\n" + "=" * 60)
    print("MiMo-SWE Agent Benchmark "f"{BENCHMARK_VERSION.upper()}")
    print("=" * 60)

    print("Dataset:", DATASET_NAME)
    print("Start index:", START_INDEX)
    print("Maximum tasks:", MAX_TASKS)
    print("Maximum attempts:", MAX_ATTEMPTS)
    print("Session token budget:", TOKEN_BUDGET)
    print("Resume:", RESUME)
    print("Baseline cache:", CACHE_BASELINE)
    print("Results directory:", RESULTS_DIR)

    # --------------------------------------------------
    # LOAD DATASET
    # --------------------------------------------------

    dataset = load_dataset(
        DATASET_NAME,
        DATASET_CONFIG,
        split="train"
    )

    if START_INDEX >= len(dataset):

        raise ValueError(
            f"Start index {START_INDEX} exceeds "
            f"dataset size {len(dataset)}"
        )

    end_index = min(
        START_INDEX + MAX_TASKS,
        len(dataset)
    )

    planned_tasks = (
        end_index - START_INDEX
    )

    print("Dataset size:", len(dataset))
    print("Planned tasks:", planned_tasks)

    # --------------------------------------------------
    # INITIALIZE SHARED SERVICES
    # --------------------------------------------------

    llm = CodingLLM()

    llm.set_session_budget(
        TOKEN_BUDGET
    )

    client = None

    results = []

    resumed_tasks = 0

    active_result_path = None

    configuration = agent_configuration(
        llm
    )

    try:

        client = docker.from_env()

        client.ping()

        print("[Docker] Connection successful")

        # ----------------------------------------------
        # TASK LOOP
        # ----------------------------------------------

        for index in range(
            START_INDEX,
            end_index
        ):

            active_result_path = None

            task = dataset[index]

            task_id = task["instance_id"]

            print("\n" + "=" * 60)

            print(
                f"TASK "
                f"{index - START_INDEX + 1}"
                f"/{planned_tasks}"
            )

            print("Instance:", task_id)

            print(
                "Language:",
                task.get("prog_language")
            )

            print(
                "Difficulty:",
                task.get("difficulty")
            )

            print("=" * 60)

            # Avoid downloading additional images
            # when the session budget is exhausted.
            remaining = (
                llm.remaining_session_tokens()
            )

            if (
                remaining is not None
                and remaining <= 0
            ):

                print(
                    "[Budget] Session budget reached"
                )

                break

            task_dir = RESULTS_DIR / task_id

            task_dir.mkdir(
                parents=True,
                exist_ok=True
            )

            # ------------------------------------------
            # PREPARE TASK ENVIRONMENT
            # ------------------------------------------

            try:

                image_id = ensure_image(
                    client,
                    task
                )

                fingerprint = task_fingerprint(
                    task,
                    image_id
                )

            except Exception as error:

                record = {
                    "instance_id": task_id,
                    "language": task.get(
                        "prog_language"
                    ),
                    "difficulty": task.get(
                        "difficulty"
                    ),
                    "model": llm.model,
                    "status": "image_error",
                    "reward": None,
                    "error": str(error),
                    "attempts": [],
                    "total_tokens": 0,
                    "api_requests": 0
                }

                save_json(
                    task_dir / "result.json",
                    record
                )

                results.append(record)

                print("[Image Error]", error)

                save_progress(
                    results,
                    llm,
                    started,
                    resumed_tasks,
                    planned_tasks
                )

                continue

            # ------------------------------------------
            # RESUME COMPLETED TASK
            # ------------------------------------------

            existing = get_completed_result(
                task_dir,
                fingerprint,
                configuration
            )

            if existing is not None:

                print(
                    "[Resume] Task already evaluated"
                )

                results.append(existing)

                resumed_tasks += 1

                save_progress(
                    results,
                    llm,
                    started,
                    resumed_tasks,
                    planned_tasks
                )

                continue

            # ------------------------------------------
            # RUN TASK
            # ------------------------------------------

            active_result_path = (
                task_dir / "result.json"
            )

            result = run_task(
                task=task,
                llm=llm,
                task_dir=task_dir,
                fingerprint=fingerprint,
                configuration=configuration
            )

            results.append(result)

            active_result_path = None

            summary = save_progress(
                results,
                llm,
                started,
                resumed_tasks,
                planned_tasks
            )

            print("\nCurrent benchmark summary:")

            print(
                json.dumps(
                    summary,
                    indent=2
                )
            )

            if result["status"] == "budget_exhausted":

                print(
                    "\n[Budget] Stopping benchmark "
                    "to avoid additional API usage"
                )

                break

    # --------------------------------------------------
    # USER INTERRUPTION
    # --------------------------------------------------

    except KeyboardInterrupt:

        print(
            "\nBenchmark stopped by user"
        )

        if active_result_path is not None:

            interrupted = load_json(
                active_result_path
            )

            if (
                isinstance(interrupted, dict)
                and interrupted.get("status")
                == "interrupted"
            ):

                results.append(interrupted)

    # --------------------------------------------------
    # FINAL RESULTS
    # --------------------------------------------------

    finally:

        try:

            summary = save_progress(
                results,
                llm,
                started,
                resumed_tasks,
                planned_tasks
            )

            print("\n" + "=" * 60)

            print("FINAL BENCHMARK RESULTS")

            print("=" * 60)

            print(
                json.dumps(
                    summary,
                    indent=2
                )
            )

            print("\nSession API usage:")

            print(
                json.dumps(
                    llm.get_usage(),
                    indent=2
                )
            )

            print(
                "\nResults saved to:",
                RESULTS_DIR
            )

        finally:

            try:

                if client is not None:
                    client.close()

            finally:

                llm.close()


if __name__ == "__main__":

    main()
