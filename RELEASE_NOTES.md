# MiMo SWE Agent v1.3.2 — GitHub-connected MVP

A local-first AI coding agent that turns a reproducible repository issue into a Docker-verified patch using bounded hybrid cloud inference.

## Highlights

- Public GitHub issue fetching and automatic default-branch cloning, alongside clean local Git repository input.
- Repository retrieval, AST-aware context selection, adaptive exact-text and line-oriented editing.
- OpenRouter free-model discovery, persistent local request reservations, bounded API timeouts and Groq GPT-OSS-120B fallback.
- Independent Docker baseline and patch verification, protected-path checks, token accounting and downloadable result artifacts.
- FastAPI backend and a single-file HTML/CSS/JavaScript dashboard with execution logs, configurable budgets and patch review.
- Experimental approval-based draft PR creation, including selected Windows line-ending recovery improvements.
- Static GitHub Pages demonstration frontend.

## Evaluation evidence

| Evaluation | Result | Scope |
|---|---:|---|
| HumanEval+ | 151/164 (92.07%) | Full dataset, historical single-sample function generation |
| Mini-SWE-50 | 25/30 (83.33%) | Reserved synthetic repository evaluation split |
| MBPP+ | 183/224 (81.70%) | Partial evaluation; 224 of 378 tasks |
| more-itertools | Verified fix | Targeted historical regression tests |
| Toolz #626 | 7/7 tests passed | Historical reproduction, live dashboard, 46.55 seconds |

These are project-local results, not official leaderboard submissions. The full original MiMo task suite and full upstream regression suites were not evaluated. No model was trained or fine-tuned for this release.

## Live integration validation

GitHub issue intake, cloning, source selection, cloud fallback and independent verification were exercised on the owned demo repository. The discount calculation fix was published as [draft PR #2](https://github.com/ASWINa1636/mimo-agent-demo/pull/2) using the demo-specific recovery script, without additional inference calls. Source code was successfully pushed to the project repository.

## Known limitations

- General-purpose dashboard PR publishing remains experimental. Windows Git archive and checkout line-ending differences can block publication even after successful Docker verification. The demo recovery script is not a universal patch publisher.
- GitHub Pages is a static demo. Live agent execution requires local FastAPI, Docker and cloud credentials. Do not expose the local service publicly.
- Small, clean committed repositories and existing tracked-file edits are the intended scope. Dependencies must be present in the test image.
- Free-model availability and quotas vary by provider. A verified patch establishes only that the supplied test passed.

## Upgrade / installation

See [README.md](README.md) for setup, CLI and dashboard usage, benchmark methodology, security considerations and architecture. Keep actual credentials only in a local `.env`. The configuration template must contain empty values or placeholders, never actual keys.

GitHub Pages deployment and creation of this release tag are separate publication steps. Verify them on GitHub before describing them as live.
