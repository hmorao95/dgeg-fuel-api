# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

## [0.7.0] - 2026-12-26

### Changed

- Without `start`, `update_csv` no longer adds days before the file's first day.
- `dgeg-fuel update-csv` no longer takes `-d` for `--dataset`, as `--district` begins
  with the same letter. The command stops before it fetches anything; write
  `--dataset`.
- `dgeg-fuel update-csv` refuses `--station-id` with a dataset other than
  `station_prices`. With `--dataset stations` it was ignored, and every station of
  the country was written.

### Fixed

- `update_csv` and `new_observations` left a hole in the daily averages when the last
  stored day was more than 31 days ago, without a warning. Without `start` they
  always asked for the last 30 days. They now start 30 days before the last stored
  day.
- A fuel added to an existing file got the last 30 days only. It is now fetched from
  the file's first day. A fuel left out of recent runs is completed from the day
  after its last one.
- **Files to complete:** files of daily averages that all releases up to 0.6.0
  updated without `start`, after a pause of more than 31 days or with a fuel added
  later. Look, fuel by fuel, for two dates in a row more than one day apart, or for
  a first date later than the file's. Some fuels do begin later (the "simples"
  fuels in 2015) or have days DGEG does not publish (Biodiesel B15). An ordinary run
  does not fill such holes. Run `update_csv` once with the file's usual arguments and
  `start` at its first day; nothing has to be deleted.
- `dgeg-fuel update-csv --dataset stations` takes `--brand`, `--station-type`,
  `--district` and `--municipalities`, as `update_csv` does in Python. Up to 0.6.0
  such a command wrote every station of the country into the file and only then
  reported the unknown option. With another dataset these options are an error, and
  nothing is written. A misspelt option is still reported only after the command has
  run.
- **Files to correct:** files of station prices that such a command, or one with
  `--dataset stations --station-id`, updated. Delete the rows of the stations you did
  not ask for. The columns `station_id`, `brand`, `station_type`, `district` and
  `municipality` show them. A tidy file has only `station_id`; compare it with the ids
  that `stations` returns for your filter.
- An empty filter, such as `fuels=[]` or `municipalities=""`, returned every fuel or
  the whole country. It raises a `ValueError` now; `None` still means no filter. So
  does an option without a value on the command line (`--municipalities` alone), which
  was taken for id 1. A file written with an empty filter holds more fuels or stations
  than were asked for; delete their rows.
- Ids and names in a pandas Series or Index, a NumPy array, a generator or the keys of
  a dict are accepted. They raised "Unknown fuel".
- `to_csv`, `to_excel`, `to_parquet` and `to_json` (and `--out`) wrote straight to the
  final file, so a write that failed halfway left a cut file in place of the earlier
  one. The earlier file now stays as it was. More rows than an Excel sheet holds are
  refused with an error that names the other formats.
- **Known fault, not corrected here:** on Windows, with Python 3.12.4 or later, a CSV
  that `update_csv` keeps can be opened only by the account that wrote it,
  administrators and the system, even in a folder shared with others. wrapkit, which
  writes it, does this up to version 0.11.9, and it stays so until wrapkit is
  updated. The data in the file are right. `icacls FILE /reset` gives it the rights
  of its folder, until the next update.
- With `start`, `update_csv` and `new_observations` fetch what is asked for, as
  before, and log a warning that names the fuels for which it leaves days out.
- The documentation said that the first run of `update_csv` writes the full extract.
  Without `start` it writes the last 30 days of the daily averages.
- The documentation called `price_std` the standard deviation and a value of 0 real.
  All releases up to 0.6.0 say so. It fits DGEG's figures up to 27 September 2021.
  From 28 September 2021, the same day for all 14 fuels, it does not: for example
  the figure is above 0 on days with a single station. DGEG does not explain the
  field (`DescPadrao`). The column keeps its name and its figures, and the
  documentation now gives both periods. Do not use it as a measure of price
  dispersion from 28 September 2021 on, and check any analysis that did.
- The documentation called `mean_price` the mean across stations, and `min_price` and
  `max_price` the minimum and the maximum. It now says that
  - `mean_price` is weighted by the quantities sold and after discounts, as the portal
    states, and so can lie below `min_price`;
  - up to 27 September 2021 `min_price` and `max_price` are computed limits, the mean
    before discounts minus and plus four times `price_std`. A series of the price
    range breaks on 28 September 2021.

## [0.6.0] - 2026-12-24

### Changed

- `update_csv` runs on wrapkit's shared update, `update_frame`, instead of
  this package's own merge. What it adds, keeps and returns is unchanged, but:
  - the CSV is written through `wrapkit.io.write_frame` instead of
    `DataFrame.to_csv`, so the same extract has the same bytes on every run
    and operating system (`\n` line endings);
  - the first run sorts the rows by the key with the time last, as later runs
    already did (it used to keep the fetch order);
  - a zero-byte file counts as a first run;
  - a stored file with other columns (for example the other shape, tidy or
    not) raises `wrapkit.incremental.SchemaChangeError`, a `ValueError`,
    instead of the `ValueError` "holds a tidy extract"; the file is still left
    untouched. `new_observations` keeps its message.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a
  shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). Every answer the client
  receives is now recorded with its time and hashes, and the client can record
  and replay snapshots of the raw answers.
- `tests/NOTICE.md` now says that commits from 2026-10-30 to 2026-12-05
  (tags v0.1.0 to v0.3.4) held trimmed real DGEG answers, and credits DGEG
  as their source.

### Fixed

- `daily_averages` returns averages DGEG did not publish as missing instead of
  a price of 0. The API sends `0,000 €` for them, for example for the mean
  price of every fuel from 4 to 22 September 2015 and for the minimum and
  maximum on days in December 2009, which pulled down any average over those
  days. A standard deviation of 0 is kept where the day has a minimum or a
  maximum. Files made by `update_csv` keep their old zeros until the dates are
  fetched again, and a default run fetches only the last 30 days: run
  `update_csv` once with the file's usual arguments and `start` at its first
  date.

## [0.5.0] - 2026-12-18

### Changed

- The package is now published on PyPI and installs with
  `pip install dgeg-fuel-api` (or `uv add dgeg-fuel-api`); earlier releases
  were on GitHub only. The README, which is also the PyPI page, installs from
  PyPI and links to the repository with absolute URLs.
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `DGEGFuel` is built on wrapkit's `BaseClient` (`wrapkit.client`), which
  now provides the session handling, the User-Agent, the timeout, the
  throttle and the retries. The constructor, methods, return values,
  exceptions and their messages, the rate limit, the log lines and the CLI
  are unchanged: `max_retries` and `backoff` still apply to the next request
  when changed, redirects are still not followed, a session the client
  creates still sends `dgeg-fuel-api/<version> (+<url>)` and
  `Accept: application/json`, and `throttle` can still be replaced. Small
  differences:
  - the client can be closed (`close()`, or a `with` block), which closes a
    session it created; assigning `session` closes that session too;
  - `repr(client)` reads `DGEGFuel(timeout=30.0, max_retries=3, backoff=1.0)`,
    and the client has `user_agent`, `retries` and `connect_timeout`
    attributes;
  - a caller's session that still carries requests' own User-Agent
    (`python-requests/...`) sends the client's instead; a session with any
    other User-Agent keeps it;
  - a transport error is re-raised as a copy of the same type, without its
    chained cause.
- The client uses what wrapkit 0.9 adds in place of its own code: the retry
  rules are rebuilt for every request by `live_retry_policy` (so `_get` no
  longer passes them to each call), and the session the client creates
  gets the User-Agent through `session_user_agent`. No change in behaviour.
- The documentation is published to GitHub Pages, at
  <https://hmorao95.github.io/dgeg-fuel-api/>: the Docs workflow deploys the site
  on pushes to `main` instead of keeping it as a `docs-html` run artifact.
  Pull requests still only build it.
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`).
- Code moved to the standard wrapper layout: `core.py` is split into
  `cli.py` (the CLI), `client.py` (`DGEGFuel`), `exceptions.py`
  (`DGEGError`), `models.py` (`Station`), `parsing.py`, `frames.py` and
  `incremental.py`, and `__version__` is defined in `dgeg_fuel/__init__.py`.
  The console script now targets `dgeg_fuel.cli:cli`, which also writes
  UTF-8 when its output is piped. Public imports from `dgeg_fuel` are
  unchanged; `dgeg_fuel.core` is gone.

- Contributor tooling only: `CLAUDE.md` now just points to `AGENTS.md`, which
  gains "Writing for human readers" and "Code review" sections; an
  `.editorconfig` and a pull-request template are added. The pre-commit hooks
  are pinned to commit SHAs and also validate `pyproject.toml`, check `uv.lock`
  and lint the workflows (zizmor, actionlint, check-github-workflows).
- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".

### Security

- The workflows pin every action to a commit SHA, check out without keeping
  the token, and run with read-only permissions unless a job needs more.
  Dependabot waits seven days before proposing a new release.
- `DGEGFuel.to_excel` and the CLI's `--out` with an `.xlsx` name stored text
  starting with `=` as a live formula, so a value from the API such as
  `=HYPERLINK(...)`, in a cell or a column header, would run when the
  workbook was opened. It is now stored as text. Excel files are always
  written with openpyxl, even when xlsxwriter is installed; the sheet name
  (`Sheet1`) and the missing index are unchanged, and a `.xls` name still
  raises `ValueError`.
- Requires `wrapkit>=0.5,<0.6` from PyPI (was the v0.3.1 git tag), for
  wrapkit 0.4.1's fixes: a key logged on a child logger reached the console
  and `--log-file` unmasked, and an unexpected CLI error printed its
  traceback, with any key in a URL, in clear; it is now masked and exits 1.

## [0.4.0] - 2026-12-10

### Changed

- **Breaking:** Python 3.12 is now the minimum supported version (3.10
  reached end of life in October 2026); 3.10 and 3.11 users keep the last
  release that supports them. CI runs on 3.12.
- Lock refreshed; soupsieve 4.x (security fixes).
- The test payloads are now synthetic: the stations, brands, addresses,
  coordinates, prices and averages that were copied from live answers on
  2026-10-26 (trimmed to a few rows) are replaced by made-up ones of the same
  shape. Fuel, brand, district and municipality ids stay as keys.
  `tests/NOTICE.md` describes them; tests check the synthetic values.

- The client now enforces a strict request limit of one per second
  (`dgeg_fuel.RATE_LIMIT`; DGEG publishes none). The default was two per
  second. `requests_per_second` may only be lower: a faster rate raises
  `RateLimitError`. **`requests_per_second=None` no longer turns the throttle
  off**; it means one per second. All clients in a process share the budget,
  and every attempt, retries included, waits its turn. The README has a new
  "Request limits" section.
- Requests go through wrapkit's `get_with_retries`: a `429 Too Many Requests`
  and a dropped connection are now retried (before, only 5xx), and a numeric
  `Retry-After` is waited out in full up to 120 s. A longer one is not retried;
  the `DGEGError` names the wait the server asked for. Retry warnings now read
  "Retrying GET <endpoint> in <wait>s (attempt n/m): HTTP <status>".
- The User-Agent is now `dgeg-fuel-api/<version>
  (+https://github.com/hmorao95/dgeg-fuel-api)` instead of a browser string.
- wrapkit is now pinned at
  [v0.3.1](https://github.com/hmorao95/wrapkit/releases/tag/v0.3.1) (was
  v0.2.10), for its `RateLimit`, shared `Throttle` and `get_with_retries`.
- README: the "License" section is now "Data and terms". The MIT License
  covers the code only; DGEG's reuse conditions (credit DGEG, give the date and
  time of the last price update, reproduce faithfully; read 2026-12-10) and
  the undocumented API are stated. The section gives the legal basis of those
  conditions (Lei n.º 26/2016, articles 19.º, 21.º and 23.º, as amended by
  Lei n.º 68/2021), explains the portal's "All Rights Reserved" footer and
  suggests a credit line. The usage docs have the same section.

### Removed

- **Breaking:** the optional on-disk response cache is gone. None of the
  author's API wrappers keeps provider data on disk by itself any more, so
  this one no longer keeps API answers on disk either (DGEG's own terms do not
  forbid storing its data). Removed: the `cache_dir` and `cache_ttl_hours`
  arguments of `DGEGFuel` (and its `cache_dir` / `cache_ttl_seconds`
  attributes). Every call goes to the API; with a cache directory set, a repeat request used to be
  served from disk and is now sent again. The one-request-per-second limit
  (`RATE_LIMIT`, enforced by the shared throttle) still applies to every
  request. Catalogue answers used to resolve names are still remembered in
  memory for the life of a client. Folders you passed as `cache_dir` are no
  longer read and can be deleted by hand.

## [0.3.4] - 2026-12-01

### Changed

- wrapkit is now pinned at
  [v0.2.10](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.10) (was
  v0.2.9). Its one fix, a cached answer dated ahead of the clock now counts as
  expired, is in wrapkit's `DiskCache`, which this package does not use (its
  cache is its own), so nothing changes here.

### Fixed

- `dgeg-fuel update-csv --dataset station_prices` failed with a `TypeError`
  traceback (it passed `--fuels` to a method that takes a station id). It
  now takes `--station-id` and keeps that station's price board as a log of
  price changes; without `--station-id` it stops with a clear error.
- `update_csv` (and `new_observations`) on data stored in the other shape
  (a default CSV updated with `tidy=True`, or the reverse) failed with a
  `KeyError`, or for a tidy file updated without `tidy=True` rewrote the
  file mixing both shapes. It now raises a `ValueError` naming the shape the
  file holds, and leaves the file untouched.

## [0.3.3] - 2026-11-18

### Fixed

- With the disk cache on (the default), one API error reply (`status:
  false` with an error message) was saved to the cache and replayed for 24
  hours, so every call in that window failed without asking the API again.
  Only answers are cached now: results, and the "Nenhum ..." replies that
  mean nothing matched. An error reply cached by an earlier version is
  fetched again instead of reused.
- wrapkit is now pinned at
  [v0.2.9](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.9) (was
  v0.2.6), which brings this fix:
  - `--out ./data.csv` now writes to the current directory, as a path with a
    folder should; it used to land in `outputs/data.csv`.

  v0.2.9's security fixes (key masking on more loggers and in the CLI's
  error line, safer cache writes) are in parts this package does not use:
  the API needs no key and the cache is its own. Nothing else changes here.
- On Windows, a clone whose path has non-ASCII characters (such as
  `C:\Users\João\...`) left `dgeg_fuel` unimportable when `uv sync` built the
  environment on Python 3.10 or 3.11, which read the editable install's `.pth`
  file in the ANSI code page. The development environment now defaults to
  Python 3.12 (`.python-version`), which reads it as UTF-8. CI still runs the
  checks on 3.10. The README gives workarounds for 3.10 and 3.11.

## [0.3.2] - 2026-11-04

### Changed

- wrapkit is now pinned at v0.2.6 (was v0.2.1). Its fixes since then are in
  parts this package does not use, so nothing changes here.

## [0.3.1] - 2026-11-03

### Changed

- `.gitignore` now also ignores LaTeX build files (`*.aux`, `*.log`,
  `*.synctex.gz`, `*.fdb_latexmk` and the like) and Jupyter checkpoints
  (`.ipynb_checkpoints/`). No change to the package.

## [0.3.0] - 2026-11-03

### Changed

- wrapkit pin moved from v0.2.0 to [v0.2.1](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.1):
  log lines mask registered secrets longest first, so a secret that
  contains another is never masked in pieces. No other change here.
- The shared plumbing now comes from
  [`wrapkit`](https://github.com/hmorao95/wrapkit) v0.2.0, a new runtime
  dependency installed from GitHub by tag: the package logger, CLI logging
  (`--log-level` / `--log-file`), the `main()` runner, the `outputs/` routing
  of bare file names, the tidy shape and polars conversion. `fire` and
  `colorlog` arrive through it. The public API, outputs and messages are
  unchanged.
- `--tidy` now works in any position, including right before a positional
  argument (`dgeg-fuel station --tidy 93269 --out board.csv`). A value after a
  space (`--tidy False`) is no longer read as the flag's value; write
  `--tidy=False` or `--notidy`.
- `pre-commit` is no longer a dev dependency: run the hooks with
  `uvx pre-commit` (for example `uvx pre-commit install`). This drops
  `virtualenv` and `filelock` from `uv.lock`; filelock has no patched release
  for Python 3.10.

## [0.2.0] - 2026-11-01

### Added

- Documentation site (Sphinx + PyData theme + MyST) in `docs/`: installation,
  usage, API reference generated from the docstrings, glossary and the
  changelog. Build it with
  `uv run --group docs sphinx-build docs docs/_build/html` (a new `docs`
  dependency group). `.github/workflows/docs.yml` builds it on every push and
  pull request with warnings as errors and uploads the HTML as the `docs-html`
  artifact; it is not deployed.
- `tidy=True` on `stations()`, `station_prices()` and `daily_averages()`: opt-in
  long shape shared with the author's other wrappers (`date`, dimension
  columns, `value`, `unit`; daily averages get a `variable` column for their
  seven measures). The default output is unchanged. `tidy` also works through
  the writers and the CLI (`--tidy`).
- `as_polars=True` on the same methods: return a `polars.DataFrame`; polars is
  an optional extra (`dgeg-fuel-api[polars]`).
- `update_csv()` and `new_observations()`: incremental upserts for the daily
  averages (keyed on date and fuel) and for station prices (keyed on station,
  fuel and `updated_at`, so the file logs price changes), in either shape;
  CLI `update-csv`.

- Logging: the library now logs to the `dgeg_fuel` logger (silent by default via
  a `NullHandler`). Requests with their status and timing, cache hits and
  expiries, throttle sleeps and each page are logged at DEBUG, retried server
  errors at WARNING, and a summary per fetch and export at INFO.
- CLI flags `--log-level` (colored console output on stderr, via `colorlog`) and
  `--log-file` (appends a full DEBUG log with timestamps), accepted with any
  command. On a failed command the traceback goes to the log.

### Changed

- CI fails when test coverage drops below 97%: `fail_under = 97` in
  `[tool.coverage.report]`, which `uv run pytest` enforces (coverage was
  99.46% when the threshold was set).

## [0.1.0] - 2026-10-26

### Added

- `DGEGFuel`: a client for the API behind the DGEG fuel-price portal
  (precoscombustiveis.dgeg.gov.pt). No key is needed.
  - Catalogues: `fuel_types()`, `brands()`, `station_types()`, `districts()`
    and `municipalities(district=None)`.
  - `stations()` searches stations by fuel, brand, station type, district and
    municipality. It pages through every match and returns one row per station
    and fuel, with the price as a float in euros, a `price_unit` column and a
    parsed `updated_at`.
  - `station(id)` returns a `Station` dataclass (address, coordinates, opening
    hours, services, payment methods and price board); `station_prices(id)`
    returns the price board as a DataFrame.
  - `daily_averages(fuels, start, end)` downloads the daily national averages
    (mean, mean before discount, standard deviation, minimum, maximum, the mean
    to four decimals and the number of stations). It pages by date. The history
    starts on 2008-11-18 (`EARLIEST_DAILY_AVERAGE`).
  - Filters accept names as well as ids, matched without regard to case or
    accents; an unknown name raises `ValueError`.
  - One `_request` choke point: it unwraps the `status`/`mensagem`/`resultado`
    envelope, treats "Nenhum ... encontrado" as an empty result, raises
    `DGEGError` on API errors, HTML or non-JSON answers, and retries 5xx answers
    with exponential back-off.
  - A client-side throttle, an optional on-disk cache with a time-to-live, and
    an injectable `requests.Session`.
  - `to_csv`, `to_excel`, `to_parquet` and `to_json` writers.
- A python-fire command-line interface (`dgeg-fuel`): `fuel-types`, `brands`,
  `station-types`, `districts`, `municipalities`, `stations`, `station` and
  `daily-averages`, each with `--out`. Expected errors print one line and exit
  with code 1.
- Network-mocked test suite with canned API answers, one opt-in live smoke test
  (`pytest -m live`), and a check that `pyproject.toml`, `CITATION.cff` and the
  README citation agree on the version.
- Tooling: uv project config, strict ruff lint/format, mypy `--strict`, ty,
  deptry, interrogate (docstring coverage), codespell, pre-commit hooks, and
  GitHub Actions CI and publish workflows.

[Unreleased]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/dgeg-fuel-api/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hmorao95/dgeg-fuel-api/releases/tag/v0.1.0
