
from datasets import load_dataset
from agent.llm import CodingLLM

dataset = load_dataset(
    "Aswina1636/mimo-rl-curated-code",
    "full",
    split="train"
)

task = dataset[0]
llm = CodingLLM()

prompt = f"""
Analyze the following software engineering issue.

Issue:
{task['prompt']}

Return:
1. Problem summary
2. Expected behaviour
3. Likely root cause
4. Proposed solution
5. Files or functions to investigate

Do not invent repository contents.
Clearly identify any assumptions.
"""

print("Task ID:", task["instance_id"])
print("Model:", llm.model)
print("\nAnalyzing issue...\n")

try:
    result = llm.generate(prompt)
    print(result)
except RuntimeError as e:
    print(e)
