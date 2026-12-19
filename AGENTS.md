# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`dgeg-fuel-api` is a small, typed Python wrapper around the keyless JSON API
behind the Portuguese DGEG fuel-price portal (precoscombustiveis.dgeg.gov.pt).
It reads the catalogues (fuel types, brands, station types, districts,
municipalities), searches stations and their current prices, reads one
station's details, and downloads the daily national average prices into tidy
pandas DataFrames, with names accepted in every filter, CSV/Excel/Parquet/JSON
export and a python-fire CLI.

Layout:

- `src/dgeg_fuel/`: the package.
  - `__init__.py` re-exports the public names and defines `__version__`.
  - `__main__.py` enables `python -m dgeg_fuel`.
  - `cli.py` is the python-fire CLI: the `_Cli` facade, `main()` and `cli()`,
    the console-script target.
  - `client.py` holds `DGEGFuel`, `RATE_LIMIT` and `EARLIEST_DAILY_AVERAGE`;
    it is the only module that makes HTTP requests.
  - `exceptions.py` holds `DGEGError` and re-exports wrapkit's
    `RateLimitError`.
  - `models.py` holds the `Station` record.
  - `parsing.py` parses the API's answers: price text, name folding, filter
    arguments, dates, the column maps and the envelope check.
  - `frames.py` builds the tidy shape, converts to polars and writes Excel
    with formula-like text kept as text.
  - `incremental.py` holds the `update_csv` / `new_observations` helpers.
- `tests/`: network-mocked pytest suite (no API calls), one
  `test_<module>.py` per module, the fake session in `fakes.py`, shared
  fixtures in `conftest.py`, and one live smoke test in `test_live.py`,
  deselected by default.
- `outputs/`: default destination for CLI extracts (contents gitignored).
- `docs/`: Sphinx site (PyData theme, MyST Markdown pages, autodoc API
  reference; `docs` dependency group). CI builds it in
  `.github/workflows/docs.yml` and publishes it from `main` to GitHub Pages
  (https://hmorao95.github.io/dgeg-fuel-api/). Keep the usage page in step with the README.

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
required from PyPI (`>=0.10,<0.11`) in `pyproject.toml`: the package logger, CLI
logging, the `main()` runner, `outputs/` routing, the tidy shape and polars
conversion. Fix shared bugs there, release a version, then raise the
requirement here. `DGEGFuel` subclasses `wrapkit.client.BaseClient`, which
owns the session (`close`, `with`), the User-Agent, the timeout, the throttle
(`RATE_LIMIT` in `client.py`, one request per second, shared by every client
under `throttle_key`) and the retries. The client keeps its own behaviour
through BaseClient's hooks and settings: `_retry_policy` builds the policy
from the `max_retries` and `backoff` attributes, and `live_retry_policy`
has `_send` ask for it on every request so a change to either applies at
once; `_send(allow_redirects=False)` keeps the portal's 301 to its home page
from being followed; `_user_agent` keeps the plain
`dgeg-fuel-api/<version> (+<url>)` string, which `session_user_agent` puts on
a session the client creates (`__init__` adds `Accept: application/json`);
`_throttle_for` waits on the public, replaceable `throttle` attribute;
`_announce` logs the request without its empty filters; `_check` raises
`DGEGError` for an HTTP error. `_request` keeps the envelope checks. There is
no response cache (no `cache_dir` is passed to BaseClient).
The writers (JSON keeps non-ASCII text, Excel keeps the default
sheet name) and the `new_observations` helpers (dtype restoration and the
station-price key) stay here, because their behaviour differs from wrapkit's.
`update_csv` runs on wrapkit's `update_frame`, given this package's key,
value columns and sort order.

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

The supported floor is Python 3.12. `.python-version` pins the local
environment to it, and CI runs the checks there by setting `UV_PYTHON` for the
job.

Run anything through `uv run` (the console script lives in `.venv`):

```bash
uv run dgeg-fuel fuel-types
uv run python -m dgeg_fuel --help
```

The API needs no key.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html   # docs build, warnings are errors
```

`uv run pytest` also enforces test coverage >= 97% (`fail_under` in
`[tool.coverage.report]`).

`uv run pytest -m live` runs one smoke test against the real API; CI does not.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy and ty they validate `pyproject.toml` (validate-pyproject), check that
`uv.lock` matches it (uv-lock) and lint the workflows (zizmor, actionlint,
check-github-workflows). mypy and ty run through `uv run` at the locked
versions; every other hook is pinned to a commit SHA. Update them with
`uvx pre-commit autoupdate --freeze`, then set ruff and codespell back to the
versions in `uv.lock` if it moved them past those.

## Conventions

- **Docstrings**: verbose Google style: a summary line, an explanatory
  paragraph, then typed `Args:` / `Returns:` / `Raises:`. Every public and most
  private functions are documented; `interrogate` and the ruff `D`/`DOC` rules
  enforce this. Comment non-obvious lines.
- **Typing**: `mypy --strict` and `ty` must pass; annotate everything.
  `from __future__ import annotations` is on.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). User-facing messages are fine. API problems raise `DGEGError`; bad
  user input (unknown names, malformed dates) raises `ValueError`.
- **HTTP**: every request goes through the single `DGEGFuel._request` choke
  point, which sends it with BaseClient's `_send` (throttling at `RATE_LIMIT`,
  never exceeded, and 429/5xx retries) and checks the API's
  `{"status", "mensagem", "resultado"}` envelope ("Nenhum ..." means an empty
  result). Tests stub `session.get`; never hit the network in tests.
- **No caching**: the client never stores API answers on disk; do not add a
  response cache back. This follows the owner's rule for all the API wrappers
  (2026-12-05): no wrapper keeps provider data on disk by itself. It is not a
  DGEG requirement: DGEG's terms and Lei n.º 26/2016 allow reuse and storage,
  provided DGEG is credited, the update time is given and the data are
  reproduced faithfully (README, "Data and terms"). The only memo is the
  in-memory, per-client `_memo` of catalogue answers used for name resolution.
- **Portuguese**: the API's field names and values are Portuguese. Output
  columns are English snake_case; values (fuel, brand, place names) are kept as
  the API sends them. Portuguese words that codespell flags go in
  `ignore-words-list` in `pyproject.toml`.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: fire is imported lazily (inside wrapkit's CLI helpers) on purpose.

## Tests

- Never hit the network. Stub `session.get` with the fake session in
  `tests/fakes.py` (`FakeSession`, `make_client`), whose canned payloads
  are synthetic: the API's shape with made-up stations, brands and prices
  (`tests/NOTICE.md`). Never paste or trim real API answers into the tests
  (DGEG asks that its information be reproduced faithfully); write made-up
  payloads of the same shape. `make_client` swaps in a no-op `Throttle` so tests
  do not sleep; throttle tests build the real one.
- CLI tests drive fire directly: `fire.Fire(dgeg_cli._Cli, command=[...])`, or
  use the `cli` fixture in `tests/conftest.py`.
- Add tests for every new behavior; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev/typing deps go in the `dev`/`typing`
  groups in `pyproject.toml`.
- A dependency used only at runtime by pandas (e.g. `openpyxl`, `pyarrow`) must
  be added to `[tool.deptry.per_rule_ignores] DEP002`, since it is not imported
  directly.

## Writing for human readers

- Code comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are read later by someone who was not in the session that
  produced them. Write them for that reader.
- Describe the final code and facts you checked. Lead with the behaviour a
  user sees, or the problem being fixed, before the implementation, and spell
  functions, files and parameters exactly as the code does.
- Leave out abandoned approaches, intermediate edits, the tools and local
  commands used, branch or draft status and the session's history, unless the
  reader needs them.
- A PR description says what changed and why. It does not repeat the checks CI
  runs; it does mention what CI cannot show, such as a run against the live
  API or a decision about the source's data terms.
- Keep useful existing comments; change them only when the change makes them
  wrong.
- Before finishing, reread every text you changed as a reader with none of the
  session's context.

## Code review

- Review thoroughly: report bugs, regressions, missing or weak tests, unclear
  code, needless complexity and departures from this guide.
- Number the findings, order them from most to least severe, give the file and
  line of each and say whether it blocks the merge.
- Review the change itself: leave pre-existing problems in untouched code out
  of it, and do not hold human authors to rules meant only for agents (such as
  committing as the repo owner).

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green. Reference issues with `Closes #N`.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): after merging to `main`,
  1. move the `[Unreleased]` changelog items under a new `## [X.Y.Z] - <date>`
     section and update the compare links at the bottom;
  2. bump the version in **`pyproject.toml`**, **`CITATION.cff`**, the README
     citation line, `__version__` in **`src/dgeg_fuel/__init__.py`**, and
     **`uv.lock`** (`uv lock`);
  3. commit, push, wait for CI;
  4. `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- The package is on PyPI (`pip install dgeg-fuel-api`, `uv add dgeg-fuel-api`)
  from 0.5.0. Publishing a GitHub release (step 4) publishes it:
  `.github/workflows/publish.yml` runs on the release, checks that the tag,
  `pyproject`, `CITATION` and `__version__` versions agree, and uploads through
  the PyPI Trusted Publisher and the `pypi` environment. It has no manual
  trigger. The README is the PyPI page, so its links must be absolute URLs.
