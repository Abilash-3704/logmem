# logmem

## Commits and PRs

- Never add a `Co-Authored-By:` trailer for Claude or any other AI tool or agent (no "Co-authored-by: Claude", no router or bot attribution), and no "Generated with ..." lines in PR bodies. Commits are authored by the user alone.
- A local `commit-msg` hook rejects such trailers. Don't bypass it with `--no-verify`.
- Use only the personal GitHub account `Abilash-3704` for `gh` against this repo, never the work `GITHUB_TOKEN`. See `docs/agents/issue-tracker.md`.
- `origin` is `git@github-personal:Abilash-3704/logmem.git` (the personal SSH key). Don't change it to a `github.com` URL: that host uses the work key.

## Agent skills

### Issue tracker

Issues live in GitHub Issues on `Abilash-3704/logmem`, accessed with `gh` as the personal account. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
