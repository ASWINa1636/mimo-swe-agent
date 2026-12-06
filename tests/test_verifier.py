
import json

from pathlib import Path
from datasets import load_dataset

from environment.sandbox import DockerSandbox
from environment.verifier import Verifier


TASK_ID = "format-code-task-001240"


def main():

    dataset = load_dataset(
        "Aswina1636/mimo-rl-curated-code",
        "full",
        split="train"
    )

    task = next(
        row for row in dataset
        if row["instance_id"] == TASK_ID
    )

    print("Task:", task["instance_id"])
    print("Language:", task["prog_language"])
    print("Difficulty:", task["difficulty"])
    print("Timeout:", task["verifier_timeout_sec"])

    print("\nRunning baseline verification...")

    with DockerSandbox(task["docker_image"]) as sandbox:

        verifier = Verifier(sandbox)

        result = verifier.verify(task)

    print("\n" + "=" * 50)
    print("VERIFICATION RESULT")
    print("=" * 50)

    for key, value in result.items():

        if key != "output":
            print(f"{key}: {value}")

    print("\nLast 3000 characters of output:")
    print(result["output"][-3000:])

    destination = Path(
        f"results/benchmark/{TASK_ID}/baseline.json"
    )

    destination.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    destination.write_text(
        json.dumps(result, indent=2),
        encoding="utf-8"
    )

    print("\nResult saved:", destination)


if __name__ == "__main__":
    main()
