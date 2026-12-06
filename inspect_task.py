from datasets import load_dataset

dataset = load_dataset(
    "Aswina1636/mimo-rl-curated-code",
    "full",
    split="train"
)

task = next(
    row for row in dataset
    if row["instance_id"] == "format-code-task-001240"
)

for key in [
    "instance_id",
    "prog_language",
    "difficulty",
    "docker_image",
    "verifier_timeout_sec",
    "test_files"
]:
    print(f"{key}: {task[key]}")

print("\nTEST PATCH:")
print(task["test_patch"])