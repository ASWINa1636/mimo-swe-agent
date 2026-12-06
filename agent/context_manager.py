
import os
import ast
import json
import re

import tiktoken


class ContextManager:

    def __init__(self, sandbox, retriever):

        self.sandbox = sandbox
        self.retriever = retriever

        self.encoder = tiktoken.get_encoding(
            "o200k_base"
        )

        self.radius = max(
            5,
            int(os.getenv("AGENT_SNIPPET_LINES", "35"))
        )

    def count_tokens(self, text):

        return len(
            self.encoder.encode(
                text,
                disallowed_special=()
            )
        )


    @staticmethod
    def serialize(blocks):

        numbered_blocks = []

        for block in blocks:

            lines = block["code"].splitlines()

            numbered_code = "\n".join(
                f"{number} | {line}"
                for number, line in enumerate(
                    lines,
                    start=block["start_line"]
                )
            )

            numbered_blocks.append({
                "block_id": block["block_id"],
                "file": block["file"],
                "start_line": block["start_line"],
                "end_line": block["end_line"],
                "code": numbered_code
            })

        return json.dumps(
            numbered_blocks,
            ensure_ascii=False,
            separators=(",", ":")
        )


    def block_cost(self, blocks):

        return self.count_tokens(
            self.serialize(blocks)
        )

    @staticmethod
    def make_block(path, lines, start, end):

        return {
            "block_id": f"{path}:{start + 1}-{end}",
            "file": path,
            "start_line": start + 1,
            "end_line": end,
            "code": "".join(lines[start:end])
        }

    def extract_blocks(
        self,
        path,
        content,
        issue,
        budget,
        attempt=0
    ):

        lines = content.splitlines(keepends=True)

        if not lines or budget <= 0:
            return []

        full_block = self.make_block(
            path, lines, 0, len(lines)
        )

        if self.block_cost([full_block]) <= budget:
            return [full_block]

        # Prioritize complete implementation bodies of explicitly named Python
        # functions, before broad keyword search. Keep original line coordinates.
        named_blocks = []
        named_regions = set()
        if path.endswith('.py'):
            try:
                tree = ast.parse(content)
            except (SyntaxError, ValueError, RecursionError):
                tree = None
            if tree is not None:
                symbols = set(re.findall(r'\b[A-Za-z_][A-Za-z0-9_]*\b', issue))
                nodes = sorted((node for node in ast.walk(tree)
                                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                                and node.name in symbols), key=lambda node: node.lineno)
                # Cover every named function before adding optional docstrings.
                for node in nodes:
                    start, end = node.lineno - 1, node.end_lineno
                    first = node.body[0]
                    doc = (isinstance(first, ast.Expr) and
                           isinstance(first.value, ast.Constant) and
                           isinstance(first.value.value, str) and len(node.body) > 1
                           and first.lineno > node.lineno)
                    spans = [(start, end)]
                    if doc:
                        compact = [(start, first.lineno - 1), (node.body[1].lineno - 1, end)]
                        # Use compact spans first, to leave room for other symbols.
                        spans = [(a, b) for a, b in compact if a < b]
                    region = {i for a, b in spans for i in range(a, b)}
                    if region & named_regions:
                        continue
                    additions = [self.make_block(path, lines, a, b) for a, b in spans]
                    if additions and self.block_cost(named_blocks + additions) <= budget:
                        named_blocks.extend(additions)
                        named_regions.update(region)
                if named_blocks:
                    print(f"[Context] Explicit symbol priority: {len(named_blocks)} blocks in {path}")

        keywords = self.retriever.extract_keywords(
            issue
        )

        pattern = (
            re.compile(
                "|".join(
                    re.escape(word)
                    for word in keywords
                ),
                re.IGNORECASE
            )
            if keywords else None
        )

        ranked = []

        for index, line in enumerate(lines):

            hits = (
                pattern.findall(line)
                if pattern else []
            )

            if hits:

                score = sum(
                    len(word)
                    for word in set(
                        hit.lower() for hit in hits
                    )
                )

                ranked.append((score, index))

        ranked.sort(
            key=lambda item: (-item[0], item[1])
        )

        centers = [
            index for _, index in ranked
        ]

        if not centers:
            centers = [0]

        # Explore alternative regions on later attempts.
        if attempt and len(centers) > 1:

            offset = min(
                attempt * 3,
                len(centers) - 1
            )

            centers = (
                centers[offset:]
                + centers[:offset]
            )

        # Include imports and declarations as a candidate.
        centers = centers[:2] + [0] + centers[2:]

        blocks = list(named_blocks)
        occupied = set(named_regions)

        for center in centers[:40]:

            if center in occupied:
                continue

            for radius in (
                self.radius,
                20,
                10,
                5,
                2
            ):

                start = max(0, center - radius)

                end = min(
                    len(lines),
                    center + radius + 1
                )

                region = set(range(start, end))

                if region.intersection(occupied):
                    continue

                block = self.make_block(
                    path, lines, start, end
                )

                proposed = blocks + [block]

                if self.block_cost(proposed) <= budget:

                    blocks.append(block)
                    occupied.update(region)
                    break

        return sorted(
            blocks,
            key=lambda block: block["start_line"]
        )


    def collect(
        self,
        files,
        issue,
        budget,
        attempt=0
    ):

        blocks = []
        contents = {}

        implementation_extensions = {
            ".py", ".js", ".ts", ".jsx", ".tsx",
            ".go", ".rs", ".java", ".c", ".cpp",
            ".cc", ".cs", ".rb", ".php"
        }

        def priority(path):

            extension = os.path.splitext(path)[1].lower()

            if extension in implementation_extensions:
                return 0

            if extension in {
                ".h", ".hh", ".hpp",
                ".json", ".yaml", ".yml", ".toml"
            }:
                return 1

            return 2

        ordered_files = sorted(
            dict.fromkeys(files),
            key=priority
        )

        for path in ordered_files:
            contents[path] = self.sandbox.read_file(path)

        for index, path in enumerate(ordered_files):

            content = contents[path]
            lines = content.splitlines(keepends=True)

            if not lines:
                continue

            remaining = (
                budget - self.block_cost(blocks) - 20
            )

            if remaining <= 100:
                break

            files_left = len(ordered_files) - index

            # Reserve some context for other selected files.
            reserve = 250 * (files_left - 1)

            allocation = max(
                remaining // files_left,
                remaining - reserve
            )

            full_block = self.make_block(
                path,
                lines,
                0,
                len(lines)
            )

            # Prefer complete files whenever possible.
            if (
                self.block_cost([full_block]) <= allocation
                and self.block_cost(
                    blocks + [full_block]
                ) <= budget
            ):

                blocks.append(full_block)

                print(
                    f"[Context] {path} | "
                    f"Complete file | {len(lines)} lines"
                )

                continue

            # Large files use relevant source snippets.
            snippet_budget = min(
                allocation,
                max(
                    remaining // files_left,
                    int(remaining * 0.55)
                )
            )

            if path.endswith('.py'):
                try:
                    tree = ast.parse(content)
                    names = set(re.findall(r'\b[A-Za-z_][A-Za-z0-9_]*\b', issue))
                    if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
                           for n in ast.walk(tree)):
                        snippet_budget = allocation
                except (SyntaxError, ValueError, RecursionError):
                    pass

            selected = self.extract_blocks(
                path=path,
                content=content,
                issue=issue,
                budget=snippet_budget,
                attempt=attempt
            )

            for block in selected:

                proposed = blocks + [block]

                if self.block_cost(proposed) <= budget:
                    blocks.append(block)

            print(
                f"[Context] {path} | "
                f"{len(selected)} blocks"
            )

        if not blocks:
            raise RuntimeError(
                "No source blocks fit the token budget"
            )

        print(
            f"[Context] Total blocks: {len(blocks)} | "
            f"Tokens: {self.block_cost(blocks)}/{budget}"
        )

        return blocks
