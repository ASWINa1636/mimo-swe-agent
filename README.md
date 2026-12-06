# MiMo SWE Agent

A cloud-first, repository-aware coding agent that turns an issue into a Docker-verified patch. A single-file HTML/CSS/JavaScript dashboard drives a local FastAPI backend. OpenRouter free-model discovery and Groq fallback provide inference without local model weights.

**MVP v1.3 — local-first.** GitHub URL intake and approval-based draft PR publishing are implemented; live publishing and Pages deployment must be validated by the repository owner. The public dashboard is a static demonstration, not an internet-facing execution service.

## Features

- Repository retrieval, Python AST-aware context selection, adaptive exact-text/line editing.
- Preferred OpenRouter free model with allowlisted alternatives, persistent local 50-request/24-hour cap, bounded request deadlines, and GPT-OSS-120B fallback.
- Fresh Docker sandbox for baseline and patch verification; original checkout stays unchanged.
- Local repository or public GitHub issue URL input; shallow clone of the default branch.
- Live execution console, patch and JSON downloads, explicit review of verified GitHub patches, and optional draft pull request creation to a source repository or existing fork with push access.

## Evidence from development

| Evaluation | Result | Scope |
|---|---:|---|
| Mini-SWE-50 reserved split | 25/30 (83.33%) | AI-generated synthetic tasks; historical agent configuration |
| HumanEval+ | 151/164 (92.07%) | GPT-OSS-120B, full dataset, custom one-sample generation protocol |
| MBPP+ | 183/224 (81.70%) | GPT-OSS-120B, partial coverage of 378 tasks; not a full benchmark score |
| more-itertools | Verified fix | Historical upstream bug reproduction, targeted regression tests |
| toolz #626 | 7/7 targeted tests passed | Historical reproduction, live web dashboard; 46.55s total reported runtime |

MiMo-RL-Curated contains 2,698 curated coding tasks, separate from Mini-SWE-50. The entire original MiMo suite has not been run. These results are not official leaderboard submissions. Historical issues may have appeared in model training data. Full upstream regression suites and generalization remain unverified. Model training is not part of this MVP.

## Quick start (Windows PowerShell)

Use the existing project containing the working v1.2 engine and Docker image. Extract the v1.3 update at the project root (back up existing README and dashboard if customized).

```powershell
python -m pip install fastapi uvicorn httpx
python -m unittest -v test_github_release
python app.py
```

Open http://127.0.0.1:8000. Docker Desktop must be running and `mimo-mini-swe:pilot-v1` must exist. If setting up from the full project source on a new machine, install `requirements.txt` and build `docker/mini/Dockerfile` using `docker build -t mimo-mini-swe:pilot-v1 -f docker/mini/Dockerfile docker/mini` (the update archive alone is not the full project).

Keep the existing `.env`; provider credentials are server-side only. See `.env.example` for a safe example. Rotate previously disclosed credentials. Do not put keys in Git, the dashboard, or issue text.

## GitHub workflow

1. Select **GitHub issue URL**, paste a public issue URL, and click **Fetch issue**. Inspect the issue text; edit it if needed. The agent sends selected source and diagnostics to external providers only after permission is confirmed.
2. Supply a Linux test command that demonstrates the issue on the default branch (exit code 1 for failed assertions). Choose a small Python repository with no additional dependencies. An already-fixed issue or a passing baseline stops intentionally. You may use an explicit `python -c` regression assertion for a small bug rather than altering the repository. Only local Git mode supports a manually prepared historical checkout.
3. Run. A shallow clone goes into `data/github_workspaces/`; patches and reports go into `results/real_agent/`. Cloning is limited by a 50,000 KB GitHub-reported repository size cap; actual clone size can differ. Existing engine snapshot size cap and symlink/submodule restrictions also apply.
4. For a verified GitHub-mode task, review the patch and specify an existing public fork (`your-account/repo`) or the source repository if you have permission to push. Install and authenticate GitHub CLI first:

   ```powershell
   winget install --id GitHub.cli -e
   gh auth login --hostname github.com --git-protocol https --web
   gh auth status --hostname github.com
   ```

   Reopen PowerShell if `gh` is not on PATH after installation. Do not use a token pasted into JavaScript. No extra API key is needed for public issue lookup; GitHub's unauthenticated API quota applies.
5. Explicitly approve the displayed patch and destination and click **Create draft PR**. The backend rechecks the digest, verified source commit and current upstream branch, checks push permissions and fork relationship, then applies the patch in a separate clone, pushes a new unique branch and opens a **draft** PR. No force pushes, auto-forks or auto-merges. If publish fails after pushing, check the named branch and GitHub PR list before retrying. Publishing state is session-local, so do not restart the server before reviewing/publishing.

Use a **repository you own** for the first live publishing test; do not create unsolicited test PRs on unrelated public repositories. A draft PR is not proof of general correctness. Review the patch and run appropriate broader tests before merging.

## GitHub Pages

Publish `docs/index.html` and `docs/.nojekyll` on a public repository branch. Go to Settings → Pages → Deploy from a branch → select the published branch and `/docs` → Save. GitHub displays the actual site URL after deployment. The public page intentionally has no live cloud/Docker access; the local FastAPI instance provides execution.

## Architecture

```text
GitHub issue URL / clean local Git checkout
  -> FastAPI + single-page dashboard (localhost)
  -> real_agent.py -> repository retrieval / AST context / adaptive editor
  -> OpenRouter (free-model allowlist) -> Groq fallback
  -> Docker baseline + fresh patch verification
  -> solution.patch + summary.json
  -> explicit approval -> GitHub CLI push -> draft PR
```

## Safety and limits

Do not expose the FastAPI service to the internet. Localhost host/origin checks and session authorization are not multi-user authentication. Run trusted test commands only inside the configured restricted Docker sandbox; do not run untrusted repository scripts on your host. No public deployment of a Docker execution API is included. Verify current model availability and free-tier quotas; OpenRouter's local counter cannot see calls made outside the application. Groq has its own organization/project limits. GitHub publication uses the authenticated CLI identity; ensure it is the intended account. The task time target does not strictly bound clone or all Docker operations. Managed clones accumulate and may be removed after reviewing results (never while a task runs). GitHub mode uses the current default branch and supports only existing tracked-file edits. No live PR creation or full end-to-end GitHub-mode run was performed by the update author; the release tests use mocks for remote operations.

## Release checklist

- Run offline tests and start the dashboard.
- Test GitHub-mode intake and verification on your own public test repo.
- Review and create one draft PR on your own repository.
- Enable GitHub Pages and verify the static demo.
- Publish a release after those checks. See `RELEASE_NOTES.md`.
