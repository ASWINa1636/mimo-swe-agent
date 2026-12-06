# MiMo SWE Agent

**A repository-aware AI software engineering agent that converts a reported bug into a Docker-verified code patch.**

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?logo=javascript&logoColor=black) ![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white) ![Status](https://img.shields.io/badge/Status-MVP-blue) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[Repository](https://github.com/ASWINa1636/mimo-swe-bench) · [Web demo (GitHub Pages)](https://aswina1636.github.io/mimo-swe-bench/) · [Example draft pull request](https://github.com/ASWINa1636/mimo-agent-demo/pull/2) · [Curated dataset](https://huggingface.co/datasets/Aswina1636/mimo-rl-curated-code)



> **Version 1.3.2 | Local-first MVP.** The GitHub repository is published. The Pages link becomes available after deployment is enabled. Live execution requires a local Python backend, Docker and provider credentials. General-purpose dashboard PR publishing is experimental; a recovery-assisted draft PR has been successfully created on the demo repository.

## Overview

MiMo SWE Agent is an experimental software engineering system that goes beyond generating code snippets. It locates relevant implementation files, constructs a bounded context, generates targeted edits and verifies the resulting patch against a user-supplied test command in an independent Docker environment.

The project originated as an investigation into the MiMo reinforcement-learning coding dataset and evolved into a practical coding agent with hybrid cloud inference, an adaptive editing pipeline, reproducible evaluation tools, a browser-based dashboard and GitHub issue integration.

The main design goal is to make repository-level bug repair possible on an ordinary development laptop without downloading large model weights or requiring a dedicated GPU server. The agent uses free-model routing where available, explicit token budgets, request deadlines and test-based acceptance rather than trusting an LLM's claim that its solution is correct.

## Highlights

| Achievement | Recorded result |
|---|---:|
| Curated MiMo coding dataset | 2,698 tasks |
| HumanEval+ — complete dataset | **151/164 (92.07%)** |
| Mini-SWE-50 — reserved evaluation split | **25/30 (83.33%)** |
| MBPP+ — evaluated subset | **183/224 (81.70%)** |
| Historical public repository bug reproductions | **2 verified fixes** |
| Toolz dashboard case | **7/7 targeted tests passed in 46.55s** |
| GitHub integration demo | **Verified patch and recovery-assisted draft PR** |

These figures represent different evaluation protocols and development stages; they are not interchangeable measures of general coding-agent accuracy. See [Evaluation](#evaluation) for denominators, model settings and limitations.

## What the agent can do

| Capability | Description |
|---|---|
| Local Git repository analysis | Take a snapshot of a clean committed repository and identify relevant source files. |
| GitHub issue intake | Fetch a public issue's title and description and clone the repository's default branch. |
| Context-aware code retrieval | Rank source candidates with lexical/BM25-style retrieval and prioritize explicitly named Python functions using AST analysis. |
| Adaptive editing | Use complete-file context and exact-text edits for small files; switch to bounded line-oriented context for large files. |
| Multi-region changes | Modify several relevant code regions or existing source files within configured budgets. |
| Bug repair | Attempt logic corrections, edge-case fixes and small implementation changes described by an issue. |
| Test-driven verification | Run a baseline test, independently apply the proposed patch to a fresh snapshot and rerun the test. |
| Bounded retries | Use failure diagnostics for a subsequent attempt; each retry starts from the original snapshot. |
| Hybrid cloud inference | Discover approved free OpenRouter models and switch to Groq if the primary route cannot complete a request. |
| Usage controls | Track requests, reported tokens, estimated budget charges, elapsed time and local OpenRouter quota. |
| Web dashboard | Configure tasks, inspect live logs, review results and download verified patches and JSON reports. |
| GitHub publishing | Review an approved verified patch and attempt draft PR creation to a repository or existing fork with push permission. **Experimental.** |

The agent is best suited to bounded maintenance tasks with a reproducible test and an environment that already contains the required dependencies. It is not currently a general-purpose application generator, an unattended production deployment system or a replacement for human code review.

## System architecture

```mermaid
flowchart TD
    A[Local Git repository] --> C[Task intake]
    B[Public GitHub issue URL] --> C
    C --> D[FastAPI dashboard or CLI]
    D --> E[Clean Git snapshot]
    E --> F[Docker baseline test]
    F -->|Reproduced failure| G[Repository retrieval]
    F -->|Pass or infrastructure error| S[Stop and report]
    G --> H[AST-aware context selection]
    H --> I[Hybrid cloud inference]
    I --> J[OpenRouter free model]
    J -->|Unavailable or timeout| K[Groq GPT-OSS]
    J --> L[Adaptive editor]
    K --> L
    L --> M[Candidate patch]
    M --> N[Independent Docker verification]
    N -->|Failed and budget remains| G
    N -->|Passed| O[Verified patch and JSON report]
    N -->|Budget exhausted or infrastructure error| S
    O --> P[Human review and approval]
    P --> Q[Draft PR publishing - experimental]
```

The browser does not communicate with inference providers or Docker directly. The backend holds credentials and coordinates the agent. The original host repository remains unchanged by the repair pipeline; PR publishing uses a separate checkout and branch.

### Core engineering components

| Component | Responsibility |
|---|---|
| `agent/retriever.py` | Rank candidate files based on issue text and repository content. |
| `agent/context_manager.py` | Fit source excerpts into token budgets; prioritize explicit Python symbols. |
| `agent/solver.py` | Coordinate file selection, generation, editing and feedback. |
| `agent/adaptive_editor.py`, `agent/editor.py` | Apply exact-text or line-oriented edits with context checks. |
| `agent/provider_manager.py` | Cloud model discovery, inference, provider fallback and usage accounting. |
| `agent/quota_manager.py` | Persistent SQLite request reservations for OpenRouter. |
| `environment/sandbox.py` | Docker lifecycle, repository access, command execution and patch operations. |
| `integration/real_repository.py` | Clean snapshot validation, protected-path checks and test execution. |
| `integration/github_client.py` | Public issue metadata, shallow cloning and experimental draft PR workflow. |
| `real_agent.py` | End-to-end real-repository task runner and result persistence. |
| `app.py` | Local FastAPI service, task orchestration, log streaming via polling and result endpoints. |
| `docs/index.html` | Responsive single-file dashboard with embedded HTML, CSS and JavaScript. |
| `evaluation/` | Synthetic repository tasks, EvalPlus integration and cloud experiments. |

## How repair works

1. **Define the task.** Provide a clean local Git repository or public GitHub issue URL, a precise issue description and a Linux-compatible test command.
2. **Reproduce the failure.** Export the committed source into a fresh container and run the baseline test. By default, a passing baseline or infrastructure error stops the pipeline.
3. **Retrieve context.** Rank relevant files; use deterministic inclusion when the repository has sufficiently few candidates. Prioritize explicitly named Python functions and include only source context that fits the budget.
4. **Generate and apply edits.** Request a structured edit from the selected model. Prefer minimal implementation changes, preserve supported file modes and reject edits to protected test/configuration paths.
5. **Verify independently.** Apply the candidate patch to a fresh original snapshot and execute the same test command. A failed candidate may trigger another attempt using bounded test diagnostics; retries are not cumulative edits.
6. **Return evidence.** Save attempts, the final status, provider events, test output and the successful diff. `verified_fix` requires a failing baseline and a passing patched test under the configured protocol.
7. **Review and optionally publish.** Inspect the patch and its scope. Draft PR publishing requires explicit approval, an authorized destination and an unchanged upstream base; encoding-related compatibility issues can still require recovery.

## Hybrid inference and resource management

```text
Attempt 1
  OpenRouter catalog -> approved available free text model
       | success: continue with that model
       | timeout / quota / unavailable / incomplete response
       v
  Groq -> openai/gpt-oss-120b (default)

Later verification attempts -> Groq
No usable provider or insufficient budget -> report failure and stop
```

| Route | Design |
|---|---|
| OpenRouter | Preferred model during validation: `nvidia/nemotron-3-ultra-550b-a55b:free`. Available alternatives are selected from a configurable allowlist. Catalog checks require free variants and explicit zero prompt/completion prices. |
| Groq | Default fallback: `openai/gpt-oss-120b`. A different compatible Groq model can be configured, but automatic routing across multiple Groq models is not implemented. |
| Local inference | Earlier experiments used LM Studio with Qwen2.5-Coder-3B. The real-repository dashboard uses the cloud adapter; local inference remains an experimental benchmark path. |

The runtime persists OpenRouter request reservations in SQLite with a configured maximum of 50 requests per rolling 24 hours and 20 per minute. These are application caps, not guarantees of provider availability. The Groq adapter maintains a process-local minute budget (historical configuration: 8,000 TPM × 90% safety margin and 30 RPM). Daily provider quotas remain enforced by the provider, not a persistent Groq daily tracker.

Each outbound inference request has a wall-clock timeout. Failed requests may retain estimated budget charges because their actual usage is unknown. Reported tokens and internal budget charges are therefore deliberately separate. Free-model availability, account limits and pricing can change; monitor the provider dashboards before running large workloads. No local model weights are required for the cloud workflow.

## Technology stack

| Layer | Technologies |
|---|---|
| Agent | Python, lexical retrieval, Python AST, structured patch editing |
| Inference | OpenRouter API, Groq OpenAI-compatible API, OpenAI Python SDK |
| Context and usage | Token estimation with `tiktoken`, SQLite |
| Execution | Docker, Git, pytest, Linux test environment |
| API | FastAPI, Uvicorn, Pydantic |
| Frontend | HTML5, CSS3, vanilla JavaScript — no frontend build tooling |
| Evaluation | Mini-SWE-50, EvalPlus 0.3.1, custom benchmark runners |
| Integration | GitHub REST API, GitHub CLI |
| Hosting | GitHub Pages (static demo), localhost FastAPI (live execution) |

## Getting started

### Requirements

- Python 3.11 or later; the development host used Windows and a virtual environment. Install dependencies compatible with your Python version.
- Git and a running Docker Engine or Docker Desktop in Linux-container mode.
- A compatible Docker test image; the demonstrated real-repository workflow uses `mimo-mini-swe:pilot-v1`.
- OpenRouter and/or Groq credentials. Both are recommended for fallback testing.
- GitHub CLI (`gh`) only for authenticated PR publishing.

### 1. Clone and install

```powershell
git clone https://github.com/ASWINa1636/mimo-swe-bench.git
cd mimo-swe-bench
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

On Linux/macOS, use `.venv/bin/python` in place of `.\.venv\Scripts\python.exe`.

If FastAPI, Uvicorn or the HTTP test client is missing:

```powershell
.\.venv\Scripts\python.exe -m pip install fastapi uvicorn httpx
```

### 2. Configure credentials

```powershell
Copy-Item .env.example .env
notepad .env
```

For an existing installation, keep your working `.env` instead of overwriting it. Set credentials only in the local file. Example configuration (no real keys):

```dotenv
GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b
GROQ_REASONING_EFFORT=low
GROQ_RPM=30
GROQ_TPM=8000
GROQ_SAFETY_RATIO=0.90
REAL_GROQ_TIMEOUT=30
OPENROUTER_API_KEY=
OPENROUTER_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free
OPENROUTER_FALLBACK_MODELS=nvidia/nemotron-3.5-lightning:free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free
OPENROUTER_DAILY_LIMIT=50
OPENROUTER_RPM=20
OPENROUTER_TIMEOUT=25
AGENT_SOURCE_TOKEN_BUDGET=3000
AGENT_MAX_FILES=5
LM_MAX_TOKENS=2048
LM_TEMPERATURE=0.1
```

Use the provider consoles to create keys: [Groq](https://console.groq.com/keys) and [OpenRouter](https://openrouter.ai/settings/keys). Never commit real values in `.env.example`.

### 3. Prepare Docker

```powershell
docker info
docker image inspect mimo-mini-swe:pilot-v1
```

If the image is missing and the pilot Dockerfile is present in your checkout, build it:

```powershell
docker build -t mimo-mini-swe:pilot-v1 -f docker/mini/Dockerfile docker/mini
```

The compatible image must contain Python, Git, the required test runner and dependencies, Linux `timeout`, and an empty Git worktree (for example `/testbed`). Install dependencies while building the image; test containers have network access disabled. The real-repository CLI allows a custom image through `--image`; the current dashboard uses the pilot image.

### 4. Start the dashboard

```powershell
.\.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:8000** in your browser. Keep Docker running. The dashboard supports one active job at a time and displays the task's progress and evidence.

## Usage

### A. Repair a local Git repository

1. Select **Local repository** in the dashboard.
2. Enter the repository root. Ensure all intended files, including regression tests, are committed and the working tree is clean.
3. Describe the bug and enter a test command such as `python -m pytest -q`.
4. Choose attempts, token budget, task time target and test timeout.
5. Confirm permission to send selected public source and diagnostics to cloud providers, then run the task.
6. Review the baseline, verification outcome and downloadable patch.

### B. Repair a public GitHub issue

1. Select **GitHub issue URL** and paste an issue URL such as `https://github.com/owner/repo/issues/123` (replace with a real issue).
2. Fetch the issue and review the description. The repository is cloned from its current default branch when execution begins.
3. Supply a Linux-compatible test that reproduces the bug. An already-fixed issue stops at a passing baseline. Historical bug reproduction should instead use a prepared local checkout at the affected commit.
4. Confirm public-code permission and run. Inspect the generated patch and test evidence.

For a safe first test, use a repository you own. Do not create unsolicited demonstration PRs in unrelated projects.

### C. CLI workflow

The same engine can run without the browser. Example for a prepared local Toolz checkout with a committed regression test:

```powershell
.\.venv\Scripts\python.exe -m real_agent `
    --repo "$HOME\mimo-toolz" `
    --issue "Fix tail(0, seq) to return an empty result while preserving positive-n behavior." `
    --test "python -m pytest -q test_mimo_regression.py" `
    --public-code `
    --image mimo-mini-swe:pilot-v1 `
    --attempts 2 `
    --budget 10000 `
    --task-seconds 120 `
    --test-timeout 30
```

The checkout and test file in this example must already exist; the command does not create them. For a longer issue, use `--issue-file` instead of `--issue`. Test commands are parsed into arguments, not executed as shell pipelines.

| CLI option | Meaning |
|---|---|
| `--repo` | Clean local Git repository root |
| `--issue` / `--issue-file` | Bug description or UTF-8 issue text file |
| `--test` | Linux test command |
| `--public-code` | Required confirmation of authorized cloud source sharing |
| `--image` | Compatible Docker image |
| `--attempts` | 1–3 candidate attempts |
| `--budget` | Internal session token budget |
| `--task-seconds` | Task deadline target, not a strict bound on all Docker/clone operations |
| `--test-timeout` | Per-test time limit in seconds |
| `--failure-code` | Exit code interpreted as a reproduced test failure (default 1) |
| `--allow-passing-baseline` | Permit changes when the baseline passes; result is not a reproduced verified fix |

### D. Draft pull request publishing (experimental)

```powershell
winget install --id GitHub.cli -e
gh auth login --hostname github.com --git-protocol https --web
gh auth setup-git
gh auth status
```

Restart the terminal if `gh` is not on PATH, then reactivate your virtual environment.

For a verified GitHub-mode task, review the patch, choose a source repository or existing public fork you can push to, and explicitly approve publication. The backend checks the patch digest, source commit, current upstream branch and destination permissions. It uses a separate clone and a new branch rather than pushing to the default branch. It never automatically merges a pull request.

**Known limitation:** Windows Git archive, checkout and Docker line-ending differences can make an otherwise verified patch fail during publishing. The general dashboard publisher is still experimental. The successful demonstration used `recover_demo_pr_v2.py`, a narrowly scoped recovery script for the owned demo repository; it is not a universal repair tool. Review any partially created branch or PR before retrying. Dashboard job and publishing state is session-local.

See the actual [demo pull request #2](https://github.com/ASWINa1636/mimo-agent-demo/pull/2).

## Results and artifacts

```text
results/real_agent/<UTC-run-id>/
├── summary.json          # Outcome, source commit, baseline, attempts, usage
├── attempt_1.patch       # Candidate patch (when generated)
├── attempt_2.patch       # Additional candidate, when applicable
└── solution.patch        # Written after successful verification
```

`summary.json` is the authoritative local run record. It contains test exit codes, output, elapsed time, provider events, reported token usage and budget accounting. Logs and patches can contain source excerpts; review them before sharing. Runtime results and cloned workspaces are intentionally excluded from Git.

| Status | Interpretation |
|---|---|
| `verified_fix` | Baseline failed and the patched snapshot passed the configured test. |
| `regression_passed_only` | Passing baseline was explicitly permitted and the patched test passed. |
| `baseline_already_passes` | The supplied test did not reproduce a failure. |
| `unresolved` | No candidate passed within the attempted repair budget. |
| `provider_unavailable` | Inference could not continue within provider or session constraints. |
| `baseline_infrastructure_error` / `verification_infrastructure_error` | Test environment or command failed in a way not classified as an assertion failure. |
| `pipeline_error` | Repository, setup or orchestration error. Inspect the report. |

## Evaluation

### 1. Dataset engineering: MiMo-RL-Curated

The associated [MiMo-RL-Curated dataset](https://huggingface.co/datasets/Aswina1636/mimo-rl-curated-code) contains 2,698 coding tasks derived from [XiaomiMiMo/MiMo-V2.6-RL-oss](https://huggingface.co/datasets/XiaomiMiMo/MiMo-V2.6-RL-oss). The separate [curation project](https://github.com/ASWINa1636/MiMo-RL-Curated) explored task metadata, language/difficulty distribution, issue labeling, near-duplicate checks and environment/test bundle inspection.

| Difficulty | Tasks |
|---|---:|
| Easy | 900 |
| Medium | 899 |
| Hard | 899 |
| **Total** | **2,698** |

Dataset curation does not mean the agent solved all these tasks. The original task-specific Docker images can require substantial storage. A selected original JavaScript task (`format-code-task-001457`, optional secrets in a Vault Action) passed 26 tests in an earlier agent experiment, but the full original suite was not evaluated. The project does not train or fine-tune a model.

### 2. Mini-SWE-50: controlled repository repair

Mini-SWE-50 is a separate, AI-generated synthetic suite of small Python repositories. Fixtures contain buggy source, public/hidden tests and reference solutions for validation. The 45 expansion cases form 15 related repository families; development and reserved evaluation families are separated. The fixtures were checked to ensure the reference passes and the buggy version fails the full test set. Hidden tests are not provided to the solver; their local separation is procedural, not a cryptographic guarantee.

| Split | Resolved / evaluated | Resolution rate |
|---|---:|---:|
| Pilot | 5/5 | 100.00% |
| Initial development split | 10/15 | 66.67% |
| Reserved evaluation split | 25/30 | **83.33%** |
| Combined initial suite | 40/50 | 80.00% |
| Later development rerun | 14/15 | 93.33% |

The later development rerun followed agent improvements and is not an independent held-out score. A subsequent targeted configuration adjustment resolved the remaining development case separately; it is not a single-run 15/15 result. The historical cloud runs used Groq GPT-OSS-120B. A local Qwen2.5-Coder-3B experiment resolved 3/15 development cases (20%) and was not pursued further for the MVP.

Example fixture validation and small evaluation batch:

```powershell
.\.venv\Scripts\python.exe -m evaluation.mini_benchmark_v2 --suite all --split all --limit 50 --offline-check
.\.venv\Scripts\python.exe -m evaluation.mini_benchmark_v2 --split eval --offset 0 --limit 5 --attempts 1 --budget 15000
```

The reserved split consists of 30 tasks; offsets apply after filtering. For a full repeat, aggregate counts across all batches and record model/configuration, coverage and exclusions. The synthetic suite is not SWE-bench or SWE-bench Verified and should not be compared directly to their leaderboard results.

### 3. EvalPlus: function-level code generation

[EvalPlus](https://github.com/evalplus/evalplus) v0.3.1 was integrated using a separate Docker worker and a custom one-sample complete-function generation protocol. This measures function synthesis, not the end-to-end repository repair pipeline. The historical runs used Groq GPT-OSS-120B.

| Benchmark | Evaluated / total | Coverage | Base pass@1 | Plus pass@1 |
|---|---:|---:|---:|---:|
| HumanEval / HumanEval+ | 164/164 | 100% | 160/164 (97.56%) | **151/164 (92.07%)** |
| MBPP / MBPP+ | 224/378 | 59.26% | 212/224 (94.64%) | **183/224 (81.70%)** |

HumanEval+ was completed. The MBPP+ run stopped with partial coverage during resource-constrained evaluation; 81.70% applies only to the 224 evaluated tasks, not to all 378. These are project-local results, not official leaderboard submissions.

The evaluation runner is `evaluation/public_benchmark.py`, with the worker image definition under `docker/evalplus/`. Use `python -m evaluation.public_benchmark --help` to inspect the available options before starting an experiment. Prefer small batches to respect provider limits.

### 4. Real repository case studies

| Repository | Task | Verified result |
|---|---|---|
| [more-itertools](https://github.com/more-itertools/more-itertools) | Correct `split_before`, `split_after` and `split_when` for empty input with `maxsplit=0`. | Three implementation regions changed; targeted tests passed. |
| [Toolz #626](https://github.com/pytoolz/toolz/issues/626) | Correct `tail(0, seq)` for sequences while preserving positive-`n` behavior. | Baseline: 3 failed, 4 passed. Patched: **7 passed**. |
| [Owned demo repository](https://github.com/ASWINa1636/mimo-agent-demo) | Fix `calculate_discount` to return final price, not discount amount. | GitHub issue intake, automatic clone, Docker verification and recovery-assisted [draft PR #2](https://github.com/ASWINa1636/mimo-agent-demo/pull/2). |

#### Toolz: recorded dashboard run

| Metric | Result |
|---|---:|
| Total runtime | 46.55 seconds |
| API attempts | 3 |
| Reported tokens | 4,783 |
| Internal charged tokens | 10,577 |
| OpenRouter file-selection request | 12.469 seconds |
| OpenRouter generation timeout | 25.012 seconds |
| Groq generation | 3.003 seconds |
| Final status | `verified_fix` |

The timeout triggered automatic Groq fallback during the same repair attempt. The patch introduced a small zero-length slicing branch with a tuple fallback for ordinary non-sliceable iterators. All seven targeted tests passed in the independent verifier.

#### GitHub demo: verified change

```diff
 def calculate_discount(price, percent):
-    return price * percent / 100
+    return price - (price * percent / 100)
```

The agent generated this change after automatically cloning the issue repository. The draft PR was subsequently created using targeted line-ending-aware recovery without further inference or Docker runs.

The two external library cases are historical reproductions with manually prepared regression tests, not newly discovered defects or upstream contributions. Full upstream suites were not evaluated. Model training contamination cannot be ruled out. A passing targeted test is evidence of repair under that test, not proof of complete correctness.

## Repository structure

```text
mimo-swe-bench/
├── agent/                    # Retrieval, context, editing and inference
├── environment/              # Docker execution and verification
├── integration/              # Repository snapshot and GitHub integration
├── evaluation/               # Benchmark and smoke-test runners
├── datasets/mini_swe/        # Synthetic task fixtures
├── docker/                   # Test and evaluation image definitions
├── docs/
│   ├── index.html            # Complete single-file web dashboard
│   └── .nojekyll             # Static Pages configuration
├── app.py                    # FastAPI local dashboard service
├── real_agent.py             # Real-repository CLI
├── main.py                   # Earlier agent entry point
├── recover_pr.py             # Experimental saved-result recovery
├── recover_demo_pr_v2.py     # Demo-specific publishing recovery
├── test_*.py                 # Unit and integration tests
├── requirements.txt
├── .env.example              # Configuration template only
├── README.md
└── RELEASE_NOTES.md
```

Local-only directories include `data/github_workspaces/`, `data/openrouter_quota.sqlite3`, `results/`, `.venv/` and `.env`. Keep these outside version control.

## Testing and development

From the project root with dependencies installed:

```powershell
.\.venv\Scripts\python.exe -m unittest -v test_real_agent test_agent_v12 test_provider_hotfix
.\.venv\Scripts\python.exe -m unittest -v test_github_release test_pr_line_endings
```

The GitHub integration suite uses simulated remote operations; it does not create real PRs. The line-ending tests cover selected Git checkout cases, not all encodings or archive transformations. The historical release checks recorded 13 GitHub integration tests and 3 line-ending tests passing. Live validations were carried out separately on the development machine.

## Deployment

| Mode | Execution | Access |
|---|---|---|
| Local dashboard | FastAPI + Docker + cloud inference | `http://127.0.0.1:8000` |
| GitHub Pages | Static `docs/index.html` | Public demonstration only |

To publish the demo, open the repository's **Settings → Pages**, choose **Deploy from a branch**, select `adaptive-editor` (or your published branch) and `/docs`, then save. Once deployment succeeds, use the Pages URL displayed by GitHub.

GitHub Pages does not execute Python or Docker. Do not expose this local backend publicly or place provider keys in frontend JavaScript. A public live service would need separate authenticated infrastructure, authorization, stronger isolation and abuse controls.

## Security and known limitations

- **Credentials:** keep actual keys in `.env`, never `.env.example`, JavaScript, screenshots or committed logs. Rotate any previously exposed keys. Secret scanning is useful but not a substitute for reviewing source and history.
- **Sandboxing:** test containers have disabled networking, no host repository mounts, dropped capabilities, no-new-privileges, a 3 GiB memory limit, two CPU equivalents and a PID limit of 256. These measures reduce risk but do not establish a hardened hostile-code execution boundary.
- **Source scope:** clean committed Git snapshots only; symlinks, submodules and sensitive tracked paths are rejected. The real-repository archive cap is 20 MiB. GitHub intake also applies a 50,000 KB reported repository-size cap; actual clone sizes can differ.
- **Edit scope:** existing tracked implementation files only. Tests and common configuration files are protected; arbitrary new-file creation and major multi-repository refactors are not supported by this MVP.
- **Dependencies:** test environments must already contain dependencies. Missing packages, unavailable images or invalid test commands can stop execution.
- **Privacy:** selected source and diagnostics leave the machine during cloud inference. Use public or otherwise explicitly authorized code. Filename protections do not detect every possible secret embedded in source text.
- **Verification:** success means the chosen test passed after repair. Review broader regressions, security, performance and maintainability before merging.
- **Budget and timing:** provider limits and availability vary. OpenRouter quota tracking excludes external application usage; Groq minute accounting is process-local. Docker and cloning operations can exceed the nominal task time target.
- **PR publishing:** generic dashboard PR creation has unresolved archive/line-ending compatibility limitations. The recovery-assisted demo is the validated live publication path, not evidence of universally reliable PR publishing.
- **Local service:** host/origin checks and local session authorization are not multi-user authentication. Job state is in memory and does not survive a server restart. Managed clones and results accumulate on disk.

## Development journey

| Phase | Outcome |
|---|---|
| Dataset exploration | Curated 2,698 MiMo coding tasks and investigated task environments and verification data. |
| Initial agent | Built retrieval, model integration, patch generation and Docker verification. |
| Adaptive editing | Improved large-file context handling and exact/line-based edits. |
| Evaluation | Built synthetic repair fixtures and integrated EvalPlus function-generation benchmarks. |
| Resource optimization | Moved the main runtime to cloud inference; added quotas, token accounting and fail-fast timeouts. |
| Repository repair | Validated historical bugs in more-itertools and Toolz. |
| Product interface | Built FastAPI and a single-file HTML/CSS/JS dashboard and tested live execution. |
| GitHub integration | Added issue intake, repository cloning, patch review and experimental publishing; demonstrated a recovery-assisted draft PR. |
| MVP publication | Published the project source on GitHub; static Pages and tagged release can be enabled separately. |

## Roadmap

The current MVP is sufficient for local, test-driven repair of small repositories. Future work includes a general encoding-safe patch publisher, broader independently authored repository evaluations, resumable tasks, additional model routing, richer patch review, controlled new-file support and stronger execution isolation. Model fine-tuning and a multi-user hosted service are research directions, not implemented features.

## Author and acknowledgements

**A Aswin** — project developer. [GitHub profile](https://github.com/ASWINa1636)

This project uses and builds on open-source tooling including Python, FastAPI, Docker, Git and EvalPlus, and relies on external model providers for cloud inference. The MiMo dataset is attributed to its original publishers. MiMo SWE Agent is an independent project, not an official XiaomiMiMo, SWE-bench, EvalPlus, NVIDIA, Groq or OpenRouter product. Respect the applicable licenses and terms of the upstream datasets, models and repositories. No project-wide license is asserted here; consult the repository's license file if one is added.

## License

The original MiMo SWE Agent source code is licensed
under the MIT License.

Copyright (c) 2026 Aswin A.

See [LICENSE](LICENSE) for details.

Third-party datasets, models, dependencies and source
repositories remain subject to their respective licenses
and terms of use.