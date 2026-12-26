# Integrate the WikiPulse reader into the original repository

You are working for the maintainer of `mariyamsiddiquee45-eng/wikipulse`. Integrate the tested self-hosted edition from `whomeNOme/wikipulse` through a review branch and pull request. The target is the original repository, not the fork. Preserve both histories, authorship, attribution and the original licensing status. Do not deploy, change repository settings, expose secrets, or overwrite a running installation.

## 1. Establish scope before changing anything

Use a new directory. Confirm the active GitHub identity and write permissions. Do not request credentials in chat. If you lack permission, finish local verification and provide the maintainer the commands for pushing the review branch. Run these commands in Bash with `set -euo pipefail`:

```bash
target=mariyamsiddiquee45-eng/wikipulse
source=whomeNOme/wikipulse
release=5a6c3961447d84ec5e077505f5c2bafc939aef81
gh api user --jq .login
gh repo view "$target" --json viewerPermission,defaultBranchRef,url
gh repo clone "$target" wikipulse-integration
cd wikipulse-integration
git remote add improved "https://github.com/$source.git"
git fetch --no-tags improved main:refs/remotes/improved/main
git merge-base --is-ancestor "$release" improved/main
git fetch origin main
test -z "$(git status --porcelain)"
base=$(git rev-parse origin/main)
git merge-base "$base" "$release"
git log --graph --oneline --left-right "$base...$release"
git diff --stat "$base...$release"
git diff --name-status "$base...$release"
git switch -c integration/self-hosted-reader "$base"
```

The pinned release includes the code, notebooks, documentation and operations changes, excluding this handoff. Inspect `git diff --stat "$release" improved/main` before proceeding. A later code fix needs separate review; do not blindly merge a moving branch. If the release is already an ancestor of `origin/main`, verify the existing integration instead of duplicating it. Stop if histories are unrelated, the pin is missing, or the default branch is no longer `main`.

## 2. Preserve the work and the actual timeline

Merge the existing commits rather than copying directories, replaying commits for appearance, or squashing the project into one snapshot. Use `git merge --no-ff --no-commit "$release"` on the integration branch. Review the staged diff and any conflicts before completing the merge. The fork already reconciled upstream through `5e46cb0d180b91e744845423ff6c9c635be98b93`. Check for any newer work on the original. Keep unrelated upstream changes, including CI and dependency fixes. Resolve by behavior, not a blanket choice of one side. Preserve the new reader instead of restoring removed components. Abort the merge if the intended behavior cannot be determined safely.

Review each group against the diff:

1. **Pipeline and contracts:** collection limits, ranking, classification, label studio, replay, schemas, generated TypeScript and tests. Preserve any new human labels; never substitute automatic proposals.
2. **Forecasts and research:** dated receipts, language and calendar inputs, adaptive LightGBM, abstaining breakout ranker, independent comparisons, model promotion gates, notebooks and the public benchmark roster.
3. **Archive and operations:** keep legacy desktop traffic separate from modern counts. Check retry and storage limits, locks, monitoring, backups, recovery, release auditing and rollback.
4. **Reader:** check the date player, both themes, search, article comparisons, history gaps, watchlists, accuracy and status views. Keep the fixture build separate from publication.
5. **Documentation:** adapt the clone URL to `https://github.com/mariyamsiddiquee45-eng/wikipulse.git`. Credit the integration source at `https://github.com/whomeNOme/wikipulse` instead of describing the original as a fork of itself. Keep measurements, sample dates and limitations together. Do not add a license without permission.

Finish the reviewed merge with `git commit -m 'feat: integrate the self-hosted WikiPulse reader and forecasts'`. Make target-specific documentation, conflict follow-ups and fixes separate, focused commits with their tests. Stage only reviewed files. Use real timestamps when the work happens. If reviews take several days, commit after each completed review; if work finishes in one day, keep that date. Never backdate, forge identities, create empty commits, force-push, reset the original branch, or schedule artificial activity.

## 3. Verify from a clean environment

Use Linux, Python 3.12 with uv, Node.js 24 and npm. With no production data or credentials, run from the integrated checkout:

```bash
uv sync --project pipeline --locked
npm ci --prefix web
(cd pipeline && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked mypy && WIKIPULSE_USE_FIXTURES=1 uv run --locked pytest)
WIKIPULSE_USE_FIXTURES=1 npm run check --prefix web
(cd web && npx playwright install --with-deps chromium firefox webkit && npm run test:e2e)
for script in scripts/*.sh; do bash -n "$script"; done
git diff --check "$base" HEAD
git status --short
```

Review failures and skipped live-only cases. Fix regressions, rerun affected checks and confirm generated contracts are current. Do not silently change lockfiles, disable checks or claim that fixtures verify live traffic. Reproduce the optional count benchmarks using the README in an isolated data directory only with permission for downloads. Report MAE by horizon on the same rows. The published comparisons are retrospective and were examined during tuning; they are not live breakout precision.

For a host upgrade, provide a separate migration plan, not a deployment. Stop writers and verify a restorable backup before any migration. Preserve the existing private data root, issue ledger, counts, labels, service configuration and secrets. Test only against an isolated copy, never rewrite dated predictions, and retain the previous static release for rollback. Publish only verified static output, not the checkout. Do not install timers or run upload scripts as part of this PR.

## 4. Submit for review

Inspect the final diff, including deletions, executable modes and new binaries. Scan the new history for secrets. Exclude `.env`, databases, generated exports, credentials, caches, weights, local notes and backups. If `origin/main` advanced, integrate it without rewriting history and rerun checks. With authorized access, push only the review branch:

```bash
git push -u origin HEAD:refs/heads/integration/self-hosted-reader
gh pr create --repo "$target" --base main --head integration/self-hosted-reader --title 'Integrate the self-hosted reader, forecasts and release tooling' --body-file "$PR_BODY"
```

Prepare `PR_BODY` as an absolute path to a temporary Markdown file outside the checkout before running the last command. Include source and target SHAs, significant changes, conflict decisions, verification results and skips, model limitations, migration risks and rollback instructions. Return the PR URL and outstanding checks. Leave merging to the maintainer; prefer a merge commit to retain the original commit graph. If repository rules prohibit merge commits, report the restriction instead of bypassing it.
