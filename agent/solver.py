
import os
import json
import re

from pathlib import PurePosixPath

from agent.llm import CodingLLM
from agent.retriever import RepositoryRetriever
from agent.context_manager import ContextManager
from agent.editor import CodeEditor
from agent.adaptive_editor import try_exact_solve

class CodingAgent:

    def __init__(self, sandbox, llm=None):

        self.sandbox = sandbox

        self.llm = (
            llm if llm is not None else CodingLLM()
        )

        self.retriever = RepositoryRetriever(sandbox)

        self.context = ContextManager(
            sandbox,
            self.retriever
        )

        self.editor = CodeEditor(
            sandbox,
            self.is_candidate
        )

        self.max_files = max(
            1,
            int(os.getenv("AGENT_MAX_FILES", "3"))
        )

        self.source_budget = int(
            os.getenv(
                "AGENT_SOURCE_TOKEN_BUDGET",
                "4000"
            )
        )

        self.selected_files = []
        self.selected_issue = None
        self.attempt = 0

        self.last_response = None
        self.last_blocks = []

    @staticmethod
    def parse_json(response):

        response = response.strip()

        if response.startswith("```"):

            response = "\n".join(
                response.splitlines()[1:-1]
            )

        result = json.loads(response)

        if not isinstance(result, list):
            raise ValueError("Expected JSON array")

        return result

    @staticmethod
    def is_candidate(path):

        target = PurePosixPath(path)

        if target.is_absolute() or ".." in target.parts:
            return False

        parts = path.lower().split("/")
        filename = parts[-1]

        excluded_dirs = {
            ".git",
            "node_modules",
            "__pycache__",
            "dist",
            "build",
            "build-fixture",
            "coverage",
            "test",
            "tests",
            "__tests__",
            "integrationtests",
            "usercase-test-coderl"
        }

        if any(
            part in excluded_dirs
            for part in parts[:-1]
        ):
            return False

        if filename.startswith("test_"):
            return False

        if filename.endswith((
            "_test.cc",
            "_test.cpp",
            "_test.c",
            "_test.hh",
            "_test.hpp",
            "_test.py",
            "_test.go",
            ".test.js",
            ".test.ts",
            ".spec.js",
            ".spec.ts",
            ".lock",
            ".map",
            ".png",
            ".jpg",
            ".jpeg",
            ".svg",
            ".pdf",
            ".zip",
            ".exe",
            ".bin",
            ".so",
            ".dll",
            ".o",
            ".a",
            ".pyc"
        )):
            return False

        if filename in {
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "verification.patch",
            "test_commands.json",
            "mimo_test_command.sh"
        }:
            return False

        return True

    def candidates(self, issue):

        files = [
            path for path in self.sandbox.list_files()
            if self.is_candidate(path)
        ]

        # Include vendored dependencies when the issue
        # explicitly refers to dependencies or packages.
        allow_vendor = bool(
            re.search(
                r"\b(vendor|vendored|dependency|"
                r"dependencies|third.party|upstream)\b"
                r"|github\.com/",
                issue,
                re.IGNORECASE
            )
        )

        if not allow_vendor:

            files = [
                path for path in files
                if "vendor" not in path.lower().split("/")
            ]

        return files

    def select_files(self, issue, feedback=""):

        candidates = self.candidates(issue)

        if not candidates:
            raise RuntimeError("No candidate files")

        ranked = self.retriever.rank(
            issue,
            candidates
        )

        prompt = f"""
You are planning a software engineering fix.

ISSUE:
{issue}

PREVIOUS DIAGNOSTICS:
{feedback[:1500] or "First attempt."}

PREVIOUSLY SELECTED FILES:
{json.dumps(self.selected_files)}

AVAILABLE REPOSITORY FILES:
{json.dumps(ranked)}

Select up to {self.max_files} files required
to implement and debug the complete solution.

Consider:
- Where the defective behavior originates.
- Existing functions and their dependencies.
- Declarations and implementation files.
- Configuration and integration points.
- Files mentioned in public diagnostic errors.
- Files missing from previous attempts.

Prioritize implementation over documentation.

Return ONLY a JSON array of exact file paths.

Do not select hidden tests.
Do not invent paths.
"""


        response = self.llm.generate(
            prompt,
            max_tokens=512
        )

        selected = self.parse_json(response)

        valid = list(dict.fromkeys(
            path for path in selected
            if isinstance(path, str)
            and path in ranked
        ))[:self.max_files]

        if not valid:
            raise RuntimeError(
                "No valid files selected"
            )

        return valid

    def available_budget(self, base_prompt, output):

        budget = self.source_budget

        limiter = self.llm.rate_limiter

        if limiter is not None:

            budget = min(
                budget,
                limiter.tpm
                - self.context.count_tokens(base_prompt)
                - output
                - 350
            )

        # Also respect remaining benchmark session budget.
        remaining = getattr(
            self.llm,
            "remaining_session_tokens",
            lambda: None
        )()

        if remaining is not None:

            budget = min(
                budget,
                remaining
                - self.context.count_tokens(base_prompt)
                - output
                - 350
            )

        if budget <= 200:
            raise RuntimeError(
                "Insufficient remaining context budget"
            )

        return budget

    def analyze(self, issue):

        files = self.select_files(issue)

        base = (
            f"Issue:\n{issue}\n\n"
            "Analyze the implementation using source "
            "blocks. Explain the required changes.\n"
        )

        budget = self.available_budget(base, 1024)

        blocks = self.context.collect(
            files,
            issue,
            budget
        )

        return self.llm.generate(
            base + self.context.serialize(blocks),
            max_tokens=1024
        )


    def solve(self, issue, feedback=""):

        self.last_response = None
        self.last_blocks = []

        if self.selected_issue != issue:

            self.selected_issue = issue
            self.selected_files = []
            self.attempt = 0

        needs_reselection = (
            not self.selected_files
            or "more files required" in feedback.lower()
            or "no valid edits generated" in feedback.lower()
            or "unknown block" in feedback.lower()
            or (
                self.attempt > 0
                and self.attempt % 2 == 0
            )
        )

        if needs_reselection:

            self.selected_files = self.select_files(
                issue,
                feedback
            )

        else:

            print("[Agent] Reusing selected files")

        print("[Agent] Selected:", self.selected_files)

        previous_diff = self.sandbox.get_diff()
        adaptive_patch = try_exact_solve(
            agent=self,
            issue=issue,
            feedback=feedback,
            previous_diff=previous_diff
        )

        if adaptive_patch is not None:
            return adaptive_patch
        
        previous_patch = previous_diff[:2000]

        output_budget = self.llm.max_tokens

        base_prompt = f"""
Implement the following software engineering issue.

ISSUE:
{issue}

PREVIOUS FEEDBACK:
{feedback[:2000] or "First attempt."}

Return ONLY a JSON array of minimal line-based edits.

Example:

[
    {{
        "block_id": "src/example.py:1-20",
        "operation": "insert_after",
        "start_line": 5,
        "end_line": 5,
        "replacement": "    value = 10"
    }}
]

SUPPORTED OPERATIONS:

replace:
Replace start_line through end_line, inclusive.

insert_before:
Insert code before start_line.
Set end_line equal to start_line.

insert_after:
Insert code after start_line.
Set end_line equal to start_line.

delete:
Delete start_line through end_line, inclusive.
Set replacement to an empty string.

Before generating edits, internally verify:

- What happens when an input is absent?
- What happens when an input is empty or null?
- Are downstream functions compatible with these values?
- Does the change preserve existing behavior?
- Are all edits directly required by the issue?
- Does every edit contain its exact file path?

Return only the JSON edits.

RULES:

1. Use exact file paths and visible line numbers.
   Do not generate block IDs.
2. Never reproduce unchanged functions.
3. Generate only necessary new or replacement code.
4. Do not include line numbers in replacement code.
5. Preserve indentation and language syntax.
6. Do not modify tests or verification scripts.
7. Do not invent files, functions or APIs.
8. Do not use placeholders or omitted implementations.
9. Never replace unrelated code.
10. All edits must refer to original source line numbers.
11. Edits must not overlap.
12. Include necessary declarations, imports and integration.
13. Prefer small insertions over whole-function replacements.
14. Return [] if required source context is unavailable.
15. Preserve all existing working behavior.

16. Before adding functionality, inspect whether
    equivalent functionality already exists.

17. Never duplicate existing processing loops,
    function calls, exports or side effects.

18. Prefer modifying existing logic instead of
    introducing a second implementation.

19. Preserve the exact indentation of surrounding code.

20. On subsequent attempts, review your previous
    modifications and remove incorrect changes.

21. Make the smallest change that satisfies the issue.

PREVIOUS AGENT PATCH:
{previous_patch or "No previous changes."}

DEBUGGING WORKFLOW:

1. Identify the root cause using available evidence.
2. Inspect the current implementation and previous patch.
3. Distinguish source defects from environment errors.
4. Correct incorrect previous modifications.
5. Preserve existing functionality.
6. Request additional context by returning [] when
   the necessary implementation is not visible.
7. Return only the required JSON edits.

CURRENT SOURCE BLOCKS:
"""

        budget = self.available_budget(
            base_prompt,
            output_budget
        )

        blocks = self.context.collect(
            files=self.selected_files,
            issue=issue,
            budget=budget,
            attempt=self.attempt
        )

        self.last_blocks = blocks
        self.attempt += 1

        prompt = (
            base_prompt
            + self.context.serialize(blocks)
        )

        print(
            "[Agent] Prompt tokens:",
            self.context.count_tokens(prompt)
        )

        response = self.llm.generate(
            prompt,
            max_tokens=output_budget
        )

        self.last_response = response

        edits = self.parse_json(response)

        if not edits:

            raise RuntimeError(
                "No valid edits generated; more files required"
            )

        changed = self.editor.apply(
            edits,
            blocks
        )

        diff = self.sandbox.get_diff()

        if not diff.strip():
            raise RuntimeError("No cumulative patch generated")

        if diff == previous_diff:
            raise RuntimeError("Patch is unchanged")

        print("[Agent] Modified files:", changed)

        return diff
