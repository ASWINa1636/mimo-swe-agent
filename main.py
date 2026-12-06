
import os
import json
from pathlib import Path

from dotenv import load_dotenv
from datasets import load_dataset

from agent.solver import CodingAgent
from environment.sandbox import DockerSandbox
from environment.verifier import Verifier

load_dotenv()

MAX_ATTEMPTS = int(os.getenv("AGENT_MAX_ATTEMPTS", "3"))


def evaluate(task, patch=None):
    # Use a fresh container for every verification.
    with DockerSandbox(task["docker_image"]) as sandbox:
        if patch:
            sandbox.apply_patch(patch)

        return Verifier(sandbox).verify(task)


def main():
    dataset = load_dataset(
        "Aswina1636/mimo-rl-curated-code",
        "full",
        split="train"
    )

    task = dataset[0]
    task_id = task["instance_id"]

    results_dir = Path("results") / task_id
    results_dir.mkdir(parents=True, exist_ok=True)

    history = []
    feedback = ""

    print("Task:", task_id)

    # Establish the original repository baseline.
    print("\nRunning baseline verification...")

    try:
        baseline = evaluate(task)

        (results_dir / "baseline.json").write_text(
            json.dumps(baseline, indent=2),
            encoding="utf-8"
        )

        print("Baseline:", baseline["status"])

        if baseline["status"] != "failed":
            print("Task is already passing or cannot be evaluated.")
            return

        with DockerSandbox(task["docker_image"]) as sandbox:
            agent = CodingAgent(sandbox)

            for attempt in range(1, MAX_ATTEMPTS + 1):
                print(f"\n{'=' * 50}")
                print(f"ATTEMPT {attempt}/{MAX_ATTEMPTS}")
                print(f"{'=' * 50}")

                try:
                    patch = agent.solve(
                        task["prompt"],
                        feedback=feedback
                    )

                    print("\nGenerated patch:\n", patch)

                    (results_dir / f"attempt_{attempt}.patch").write_text(
                        patch,
                        encoding="utf-8"
                    )

                    result = evaluate(task, patch)

                    result["attempt"] = attempt
                    result["model"] = agent.llm.model

                    history.append(result)

                    print(result["output"])
                    print("Status:", result["status"])
                    print("Reward:", result["reward"])

                    if result["reward"] == 1:
                        (results_dir / "solution.patch").write_text(
                            patch,
                            encoding="utf-8"
                        )

                        print("\nTASK RESOLVED!")
                        break

                    if result["reward"] is None:
                        print("Verification infrastructure error.")
                        break

                    # Provide coarse feedback without revealing
                    # hidden verification test code.
                    feedback = (
                        f"Attempt {attempt} failed verification.\n"
                        f"Status: {result['status']}\n\n"
                        "Inspect the implementation logic, not only "
                        "configuration files. Consider missing input "
                        "handling and runtime validation.\n"
                        "Preserve correct previous changes."
                    )

                except Exception as e:
                    print("Attempt error:", e)

                    history.append({
                        "attempt": attempt,
                        "status": "agent_error",
                        "reward": None,
                        "error": str(e)
                    })

                    feedback = (
                        f"Previous attempt failed: {str(e)}\n"
                        "Read the current source carefully.\n"
                        "The old text must match exactly once.\n"
                        "Use a larger surrounding code block if "
                        "the replacement is ambiguous.\n"
                        "Do not repeat already applied changes."
                    )

    except Exception as e:
        print("Pipeline error:", e)

        history.append({
            "status": "pipeline_error",
            "reward": None,
            "error": str(e)
        })

    finally:
        (results_dir / "history.json").write_text(
            json.dumps(history, indent=2),
            encoding="utf-8"
        )

        print("\nResults saved:", results_dir)


if __name__ == "__main__":
    main()
