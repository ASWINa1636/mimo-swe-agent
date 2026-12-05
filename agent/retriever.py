
import os
import re
from collections import Counter
from pathlib import PurePosixPath

from rank_bm25 import BM25Okapi


class RepositoryRetriever:

    STOP_WORDS = set("""
        a an the is are was were be been being
        to of in on for with and or not this that
        it its as at by from can could should would
        will have has had do does did we you they
        i my our your their issue problem please
        fix change update need want currently
        expected actual behavior code file
    """.split())

    def __init__(self, sandbox):

        self.sandbox = sandbox

        self.top_k = int(
            os.getenv("AGENT_RETRIEVAL_TOP_K", "30")
        )

        self.max_terms = int(
            os.getenv("AGENT_SEARCH_MAX_TERMS", "20")
        )

    @classmethod
    def tokenize(cls, text: str) -> list[str]:

        # Split camelCase and PascalCase identifiers.
        text = re.sub(
            r"([a-z0-9])([A-Z])",
            r"\1 \2",
            text
        )

        tokens = re.findall(
            r"[a-zA-Z][a-zA-Z0-9]*",
            text.lower()
        )

        return [
            token for token in tokens
            if len(token) >= 3
            and token not in cls.STOP_WORDS
        ]

    def extract_keywords(self, issue: str) -> list[str]:

        tokens = self.tokenize(issue)

        frequencies = Counter(tokens)

        ranked = sorted(
            frequencies,
            key=lambda token: (
                frequencies[token],
                len(token)
            ),
            reverse=True
        )

        return ranked[:self.max_terms]

    def search_content(self, keyword: str) -> list[str]:

        result = self.sandbox.execute([
            "git",
            "grep",
            "-I",
            "-l",
            "-i",
            "-F",
            "-e",
            keyword,
            "--"
        ])

        if result["exit_code"] == 1:
            return []

        if result["exit_code"] != 0:
            raise RuntimeError(result["output"])

        return result["output"].splitlines()

    def rank(
        self,
        issue: str,
        candidates: list[str]
    ) -> list[str]:

        if not candidates:
            return []

        keywords = self.extract_keywords(issue)

        print("[Retriever] Keywords:", keywords)

        if not keywords:
            return candidates[:self.top_k]

        candidate_set = set(candidates)

        documents = [
            self.tokenize(path) or ["unknown"]
            for path in candidates
        ]

        # BM25 ranking over repository paths.
        bm25 = BM25Okapi(documents)

        scores = bm25.get_scores(keywords)

        ranking = {
            path: float(score)
            for path, score in zip(candidates, scores)
        }

        # Search actual source code locally.
        for keyword in keywords:

            matches = [
                path
                for path in self.search_content(keyword)
                if path in candidate_set
            ]

            if not matches:
                continue

            # Rare matches receive more weight.
            weight = 4.0 / (
                1 + len(matches) ** 0.5
            )

            for path in matches:
                ranking[path] += weight

        # Boost relevant filenames and explicit paths.
        issue_lower = issue.lower()

        for path in candidates:

            filename = PurePosixPath(path).stem

            filename_tokens = set(
                self.tokenize(filename)
            )

            for keyword in keywords:

                if keyword in filename_tokens:
                    ranking[path] += 3.0

            if path.lower() in issue_lower:
                ranking[path] += 15.0

        ordered = sorted(
            candidates,
            key=lambda path: (-ranking[path], path)
        )

        selected = ordered[:self.top_k]

        print(
            f"[Retriever] Reduced {len(candidates)} "
            f"files to {len(selected)} candidates"
        )

        for path in selected[:10]:

            print(
                f"  {ranking[path]:.2f} | {path}"
            )

        return selected
