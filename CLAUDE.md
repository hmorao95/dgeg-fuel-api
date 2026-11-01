# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md): lockfile check,
  ruff, ruff-format, codespell, deptry, interrogate, mypy, ty, pytest (which
  includes the version check).
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repo owner. Never add a Co-Authored-By / AI-authorship trailer
  to commits, tags or PRs.
- Tests never hit the network; the one live smoke test is opt-in
  (`pytest -m live`).
- Releases bump the version in `pyproject.toml`, `CITATION.cff`, the README
  citation and `uv.lock` together; releases are GitHub-only (not on
  PyPI; `publish.yml` is run by hand).
