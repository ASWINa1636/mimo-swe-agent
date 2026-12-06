
from datasets import load_dataset

from environment.sandbox import DockerSandbox
from agent.retriever import RepositoryRetriever
from agent.solver import CodingAgent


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

    print("Task:", TASK_ID)
    print("\nIssue:")
    print(task["prompt"])

    with DockerSandbox(task["docker_image"]) as sandbox:

        retriever = RepositoryRetriever(sandbox)

        files = sandbox.list_files()

        candidates = [
            path for path in files
            if CodingAgent.is_candidate(path)
        ]

        print("\nTotal files:", len(files))
        print("Filtered files:", len(candidates))

        selected = retriever.rank(
            task["prompt"],
            candidates
        )

        print("\nFINAL RETRIEVAL RESULTS")

        for index, path in enumerate(selected, 1):

            print(f"{index:02d}. {path}")

        print("\nRetrieval completed.")
        print("Groq API calls: 0")


if __name__ == "__main__":
    main()
