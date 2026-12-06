
from datasets import load_dataset

dataset = load_dataset(
    "Aswina1636/mimo-rl-curated-code",
    "full",
    split="train"
)

print("Total tasks:", len(dataset))
print("Columns:", dataset.column_names)

task = dataset[0]

for key in [
    "instance_id",
    "prompt",
    "docker_image",
    "verifier_timeout_sec",
    "test_patch",
]:
    print(f"\n{key}:\n{task.get(key)}")
