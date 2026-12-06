# v1.3.0 — GitHub-connected MVP

## Added
- Public GitHub issue lookup and default-branch cloning.
- Verified patch review with SHA-256 binding and explicit authorization.
- Draft PR creation through GitHub CLI, using an existing fork or permitted source repository.
- Single-file dashboard: GitHub/local input modes, issue metadata, PR status and link.
- GitHub Pages static demo setup, safe configuration example, and release instructions.

## Validation
- Existing engine: historical controlled smoke tests and two public repository reproductions (more-itertools and toolz).
- New integration: offline unit/API tests using simulated remote calls; Python and JavaScript syntax checks.
- Pending: live GitHub-mode run, live draft PR creation, Pages deployment. No remote writes performed by the update author.

## Release commands
Run from the project root, after validation. Stage only named files; inspect `git status` and `git diff --cached` first. Make sure `.env`, API keys, quota databases, workspaces and private results are not tracked. Push to the intended repository only.

```powershell
git add app.py docs/index.html docs/.nojekyll integration/github_client.py test_github_release.py README.md RELEASE_NOTES.md .env.example .gitignore
git diff --cached --stat
git status
git commit -m "Release GitHub-connected MiMo SWE MVP"
git push origin HEAD
```

If this tag does not exist and you are ready to publish:

```powershell
git tag -a v1.3.0 -m "GitHub-connected MiMo SWE MVP"
git push origin v1.3.0
gh release create v1.3.0 --title "MiMo SWE v1.3.0" --notes-file RELEASE_NOTES.md --draft
```

Review and publish the draft release on GitHub after completing the live checks. The release command is optional; it requires GitHub CLI authentication and release permissions.
