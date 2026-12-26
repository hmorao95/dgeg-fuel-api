# dgeg-fuel-api
*This project is independent and not affiliated with or endorsed by the Directorate-General for Energy and Geology (DGEG).*
*It was built to make research data extraction from the Directorate-General for Energy and Geology (DGEG) less burdensome and more reproducible: every request is rate-limited and logged.*

[![CI](https://github.com/hmorao95/dgeg-fuel-api/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/dgeg-fuel-api/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/dgeg-fuel-api/actions/workflows/docs.yml/badge.svg)](https://hmorao95.github.io/dgeg-fuel-api/)
[![PyPI](https://img.shields.io/pypi/v/dgeg-fuel-api.svg)](https://pypi.org/project/dgeg-fuel-api/)
[![Downloads](https://static.pepy.tech/badge/dgeg-fuel-api/month)](https://pepy.tech/projects/dgeg-fuel-api)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/dgeg-fuel-api)](https://github.com/hmorao95/dgeg-fuel-api/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](https://github.com/hmorao95/dgeg-fuel-api/blob/main/CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/hmorao95/dgeg-fuel-api/blob/main/LICENSE)

A small, typed Python wrapper around the Portuguese
[DGEG fuel-price portal](https://precoscombustiveis.dgeg.gov.pt/).

Every fuel station in mainland Portugal must report its retail prices to the
Direção-Geral de Energia e Geologia (DGEG), which publishes them on
precoscombustiveis.dgeg.gov.pt. The site is backed by a public JSON API that
needs no key. It returns:
- the current price of every fuel at every station, with the station's brand,
  type, address and coordinates;
- each station's details: opening hours, services and payment methods;
- the daily national average price of each fuel, with a minimum, a maximum and
  the number of reporting stations, back to November 2008.

Prices arrive as Portuguese text ("1,959 €", "2,149 €/litro"), every answer is
wrapped in a status envelope, and the averages are paged by date. This wrapper
handles those details:

- Reads the catalogues of fuel types, brands, station types, districts and
  municipalities.
- Searches stations and pages through every match, returning one row per
  station and fuel with the price as a float in euros, its unit and a parsed
  update time.
- Reads one station's details and price board.
- Downloads daily national averages over any date range, with every price field
  as a float and the station count as an integer.
- Accepts names as well as ids in every filter (`fuels=["Gasóleo simples"]`,
  `municipalities="Oeiras"`), matched without regard to case or accents. A list,
  a pandas Series or a NumPy array will do. An empty one is an error; leave the
  filter out for everything.
- Exports to CSV, Excel, Parquet or JSON, from Python or the command line.
- Keeps to one request per second and retries rate-limit and server errors
  (see [Request limits](#request-limits)). Nothing is cached: every call goes
  to the API, and nothing is written to disk unless you export it.

## Installation

```bash
uv add dgeg-fuel-api
# or
pip install dgeg-fuel-api
```

The package needs Python 3.12 or later. To work on the code, clone the
repository instead (see [Development](#development)).

## Usage

```python
from dgeg_fuel import DGEGFuel

dgeg = DGEGFuel()  # optional: requests_per_second=0.5

# Catalogues
dgeg.fuel_types()  # 3201 Gasolina simples 95, 2101 Gasóleo simples, ...
dgeg.districts()
dgeg.municipalities("Lisboa")

# Current prices: one row per station and fuel, cheapest first
oeiras = dgeg.stations(
    fuels=["Gasóleo simples", "Gasolina simples 95"],
    district="Lisboa",
    municipalities="Oeiras",
)
oeiras[["name", "brand", "fuel", "price", "price_unit", "updated_at"]]

# Filters take ids too, and combine: GALP motorway stations, every fuel
dgeg.stations(brand="GALP", station_type=1)

# One station
station = dgeg.station(93269)  # a Station dataclass
station.opening_hours, station.services
dgeg.station_prices(93269)  # its price board as a DataFrame

# Daily national averages
pmd = dgeg.daily_averages(
    ["Gasóleo simples", 3201], start="2022-01-01", end="2022-12-31"
)
pmd.pivot(index="date", columns="fuel", values="mean_price")

# Straight to a file: any method name as the dataset
dgeg.to_parquet("pmd.parquet", "daily_averages", fuels=2101, start="2015-06-01")
```

`stations()` returns `station_id`, `name`, `brand`, `station_type`, `fuel`,
`price`, `price_unit`, `updated_at`, `district`, `municipality`, `address`,
`locality`, `postal_code`, `latitude` and `longitude`.

`daily_averages()` returns `date`, `fuel`, `unit`, `num_stations`, `mean_price`,
`mean_price_before_discount`, `price_std`, `min_price`, `max_price` and
`mean_price_4dp` (the mean to four decimals). `mean_price` is weighted by sales
and after discounts, and the meaning of `price_std`, `min_price` and
`max_price` changes on 28 September 2021: see
[Notes on the data](#notes-on-the-data) before using them.

### Tidy output

The outputs above are the default and do not change. Pass `tidy=True` to
`stations()`, `station_prices()` or `daily_averages()` (or to a writer,
`update_csv`, or `--tidy` on the CLI) for the long shape shared by the author's
other API wrappers, so DGEG prices stack with other sources:

| Method | Columns |
|---|---|
| `daily_averages(tidy=True)` | `date`, `fuel`, `variable` (`mean_price`, `num_stations`, ...), `value`, `unit` |
| `stations(tidy=True)`, `station_prices(tidy=True)` | `date` (the price's `updated_at`), `station_id`, `fuel`, `value`, `unit` |

`date` is `datetime64[ns]` (Portuguese local time, as the API gives it), the
dimension columns are strings, `value` is `float64` and `unit` is
`EUR/litro`, `EUR/kg`, ... (`<NA>` for `num_stations`). Station names,
brands and addresses are dropped; rows are sorted by the dimension columns,
then `date`.

### Polars

`as_polars=True` on the same methods returns a `polars.DataFrame` (also with
`tidy=True`). polars is an optional extra:

```bash
uv add "dgeg-fuel-api[polars]"
# or
pip install "dgeg-fuel-api[polars]"
```

### Incremental updates

```python
dgeg.update_csv("pmd.csv", "daily_averages", fuels=2101, start="2015-06-01")  # once
dgeg.update_csv("pmd.csv", "daily_averages", fuels=2101)  # every later run
dgeg.update_csv("prices.csv", "stations", municipalities="Oeiras")
delta = dgeg.new_observations(old_frame, "daily_averages", start="2026-01-01")
```

The days asked for of the daily averages, without `start`:

- The first run writes the last 30 days only. Give it `start` for a longer file.
- A later run starts 30 days before the last stored day, however long ago that is,
  and never before the file's first day.
- A fuel the file does not hold yet is fetched from the file's first day, and one
  left out of recent runs from where it stopped, in requests of their own.

A `start` you give is kept to. If it leaves such days out, a warning names the
fuels and the `start` that completes them.

The file does not record the filters of `stations`. Give the same ones at every
run: a run with other filters, or none, adds the stations it finds to the file.

The first run writes everything it fetched; later runs upsert on the row key
(`date` and `fuel` for daily averages; `station_id`, `fuel` and `updated_at`
for station prices; the dimension columns plus `date` in the tidy shape),
overwrite revised values, append new rows and keep history the new pull no
longer covers. They return only the new or revised rows, and leave the file
untouched when nothing changed. Station prices are a live snapshot, so their
file becomes a log of price changes. `new_observations` is the file-free
version (a DataFrame or CSV path in, the missing rows out). Use the same shape
(`tidy` or not) for a given file: a file with other columns raises
`wrapkit.incremental.SchemaChangeError`. The update is wrapkit's
`update_frame`, so the file is sorted by the key with the time last and the
same extract has the same bytes on every run.

### Parquet

`dgeg.to_parquet(path, dataset, **kwargs)` and `--out x.parquet` write Parquet
(`pyarrow` is a dependency); `tidy=True` passes through.

## Command line

```bash
uv run dgeg-fuel fuel-types
uv run dgeg-fuel districts
uv run dgeg-fuel municipalities --district Lisboa
uv run dgeg-fuel stations --fuels "Gasóleo simples" --district Lisboa --municipalities Oeiras
uv run dgeg-fuel station 93269
uv run dgeg-fuel daily-averages --fuels 3201,2101 --start 2026-01-01 --out pmd.csv
uv run dgeg-fuel daily-averages --tidy --out pmd.parquet
uv run dgeg-fuel update-csv pmd.csv --fuels 2101          # daily averages
uv run dgeg-fuel update-csv prices.csv --dataset stations --tidy
uv run dgeg-fuel update-csv oeiras.csv --dataset stations --municipalities Oeiras
uv run dgeg-fuel update-csv board.csv --dataset station_prices --station-id 93269
```

Every command takes `--out`. Its suffix picks the format: `.xlsx`, `.parquet`,
`.json`, and anything else CSV. A bare filename is written under `outputs/`.
Every command also takes `--log-level` and `--log-file` (see [Logging](#logging)).

## Notes on the data

- **History.** The daily averages start on 2008-11-18 for the older fuel
  grades ("Gasóleo especial", "Gasolina especial 95", "Gasolina 98", ...), but
  report zero stations until 2009-12-21. "Gasóleo simples" and "Gasolina
  simples 95" start in spring 2015, with full coverage from 2015-06-01. The
  latest day is normally yesterday.
- **Means.** `mean_price` is not a plain mean over stations. The portal says that
  the prices are weighted by the quantities sold in the last known period and
  include discounts such as fleet cards. `mean_price_before_discount` leaves the
  discounts out, and so do `min_price` and `max_price`, so `mean_price` can lie
  below `min_price`.
- **Minimum, maximum and `price_std` change on 28 September 2021**, for all 14
  fuels. Do not build a series of price dispersion across that day.
  - Up to 27 September 2021, `price_std` behaves like a standard deviation of the
    prices. `min_price` and `max_price` are the mean before discounts minus and
    plus four times that figure, to rounding, in all but 11 of the 6,616 rows read.
    They are computed limits, not the lowest and highest price of a station.
  - From 28 September 2021 that relation is gone, and `price_std` is not a standard
    deviation of the station prices, despite its name. It is above 0 on days with a
    single station. From September 2025 to December 2026 it is 0.080 for Biodiesel
    B15 on every day published, and 0 for heating oil although the minimum and the
    maximum differ. Do not use it as a measure of dispersion from that day on.

  The column holds DGEG's `DescPadrao` as published. DGEG does not say what the
  figure is; the name `price_std` is this package's. The dates rest on DGEG's
  answers of 25 December 2026: every day for "Gasóleo especial", and for the other
  fuels December 2009 to April 2010, June to December 2021 and September 2025 to
  December 2026.
- **Missing figures.** On some days the API sends `0,000 €` for averages it does
  not hold: for example the means of 4 to 22 September 2015, and the mean before
  discounts, `price_std`, minimum and maximum of 19, 20, 22 and 23 December
  2009. `daily_averages` returns them as missing. A `price_std` of 0 next to a
  minimum or a maximum is kept as DGEG publishes it.
- **Units.** Most fuels are priced per litre. Compressed and liquefied natural
  gas are priced per kg or per m³; check `price_unit` or `unit`.
- **Times.** `updated_at` is the station's last report, in Portuguese local time.
- **Coverage.** The portal covers the 18 districts of mainland Portugal; the
  Azores and Madeira are not included.

## Request limits

DGEG publishes no rate limit for this API, and its
[robots.txt](https://precoscombustiveis.dgeg.gov.pt/robots.txt) sets no
`Crawl-delay` (read 5 December 2026). The client therefore keeps to its own
limit: **one request per second**, defined once as `dgeg_fuel.RATE_LIMIT`.

- Every request waits its turn: catalogue reads, each page of a station search
  or daily-average download, and every retry.
- All clients in one Python process share that budget. Separate processes do
  not coordinate, so two scripts running at once together send up to two
  requests per second.
- To go slower, pass a lower rate: `DGEGFuel(requests_per_second=0.5)`.
  Asking for more than one per second raises `RateLimitError`; `None` (the
  default) or `0` means one per second and cannot turn the limit off.
- A `429 Too Many Requests` or a server error is retried up to `max_retries`
  times. A numeric `Retry-After` is waited out in full, up to 120 seconds; a
  longer one is not retried and raises `DGEGError`.
- There is no daily quota, so `QuotaExhausted` never applies here.

## Logging

The library logs to the `dgeg_fuel` logger and stays silent until you attach a
handler. Requests (with their HTTP status and timing), throttle sleeps and
each page of a station search or daily-average download go
out at `DEBUG`; a retried request at `WARNING`; one summary line per fetch
or export at `INFO`. The API takes no key, so there is nothing to redact.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("dgeg_fuel").setLevel(logging.INFO)
```

On the command line, two flags work with any command (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
uv run dgeg-fuel stations --fuels "Gasóleo simples" --district Lisboa --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run dgeg-fuel daily-averages --fuels 3201 --out pmd.csv --log-file dgeg.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the short error is printed as before
and the full traceback goes to the log (visible with `--log-level debug`, always
kept in `--log-file`).

## Documentation

The documentation (installation, usage guide, API reference generated from the
docstrings, glossary and changelog) is published at <https://hmorao95.github.io/dgeg-fuel-api/>.
CI builds it on every push and pull request, with warnings as errors, and
publishes it from `main`. To build it locally, run
`uv run --group docs sphinx-build docs docs/_build/html`, then open
`docs/_build/html/index.html`.

## Layout

<!-- docs-layout-start -->

The package follows the [layout shared by every wrapkit-based
wrapper](https://github.com/hmorao95/wrapkit#wrapper-layout): `client.py` is
the only module that makes HTTP requests and `cli.py` holds the command line
and its entry point `dgeg_fuel.cli:cli`.

```text
src/dgeg_fuel/
  __init__.py          Public package interface for `dgeg_fuel`.
  __main__.py          Run the command-line interface as `python -m dgeg_fuel`.
  cli.py               Command-line interface of `dgeg_fuel`, built with
                       python-fire.
  client.py            Client and helpers for the Portuguese DGEG fuel-price
                       portal.
  exceptions.py        Exceptions raised by `dgeg_fuel`.
  frames.py            Tidy output and polars conversion; no HTTP.
  incremental.py       Helpers for incremental updates of a stored extract; no
                       HTTP.
  models.py            Typed records returned by `dgeg_fuel.DGEGFuel`.
  parsing.py           Pure helpers that read the DGEG API's answers; no HTTP.
tests/
  conftest.py          Shared pytest fixtures: the CLI facade over the fake
                       API, and logger cleanup.
  fakes.py             Synthetic DGEG answers and a fake `requests.Session` for
                       the tests.
  test_cli.py          Tests for `dgeg_fuel.cli`; the network is faked
                       throughout.
  test_client.py       Tests for `dgeg_fuel.client`; the network is faked
                       throughout.
  test_exceptions.py   Tests for `dgeg_fuel.exceptions`.
  test_frames.py       Tests for `dgeg_fuel.frames`: tidy output and polars; no
                       network.
  test_incremental.py  Tests for `dgeg_fuel.incremental`: update_csv and
                       new_observations; no network.
  test_init.py         Tests for the package interface: exports and versions.
  test_live.py         Live smoke test against the real DGEG API (run with
                       `pytest -m live`).
  test_main.py         Tests for `python -m dgeg_fuel`.
  test_models.py       Tests for `dgeg_fuel.models`.
  test_parsing.py      Tests for `dgeg_fuel.parsing`; no network.
docs/                  Sphinx site.
```

<!-- docs-layout-end -->

## Development

```bash
git clone https://github.com/hmorao95/dgeg-fuel-api.git
cd dgeg-fuel-api
uv sync
uv run pytest               # network-mocked tests + coverage
uv run pytest -m live       # one smoke test against the real API
```

See [AGENTS.md](https://github.com/hmorao95/dgeg-fuel-api/blob/main/AGENTS.md)
for the full quality gate (ruff, codespell, deptry, interrogate, strict mypy,
ty, pytest and the docs build), which CI runs on every push. The tests use a
fake HTTP session and never call the API.

The package needs Python 3.12 or later. In a clone, `uv sync` uses Python
3.12, set in `.python-version` (uv downloads it if needed).

## Citation

If you use this package, please cite it (see [CITATION.cff](https://github.com/hmorao95/dgeg-fuel-api/blob/main/CITATION.cff)):

> Morão, H. (2026). *dgeg-fuel-api* (version 0.6.0). https://github.com/hmorao95/dgeg-fuel-api

## Data and terms

The MIT License covers this code only, not the data. The data are © Direção-Geral
de Energia e Geologia (DGEG). The portal (<https://precoscombustiveis.dgeg.gov.pt/>,
read 10 December 2026) states that its information is free and may be used
freely. Reuse must:

- identify DGEG as the source of the data;
- give the date and time of the last price update;
- reproduce all the information faithfully.

These conditions are the defaults of the Portuguese law on reusing
public-sector information, Lei n.º 26/2016 as amended by Lei n.º 68/2021
(which transposes the EU Open Data Directive, 2019/1024):

- documents that a public body publishes online may be reused for commercial
  or non-commercial purposes, free of charge, without asking for permission
  (articles 19.º(1), 21.º(1) and 23.º(3)(a));
- whoever reuses them must cite the source and the date of the last update, and
  must not alter the information or distort its meaning (article 19.º(5));
- a public body may not invoke its database right to stop reuse
  (article 19.º(10)).

DGEG publishes no separate licence (no Creative Commons or similar). The
portal's footer reads "All Rights Reserved" and says the site's content is
protected by copyright. Article 21.º(1) makes an exception for documents
clearly protected by copyright, but the portal's own statement that its
information may be used freely settles the question for the price data.

To credit DGEG, keep the `updated_at` column next to the prices (for daily
averages, the `date` of each average) and cite, for example:

> Source: Direção-Geral de Energia e Geologia (DGEG), Preços dos Combustíveis
> Online, <https://precoscombustiveis.dgeg.gov.pt/>; prices as last updated at
> the time given in `updated_at`.

The client uses the portal's undocumented JSON API and identifies
itself with a User-Agent naming this package. This repository ships no data:
the test payloads are synthetic ([tests/NOTICE.md](https://github.com/hmorao95/dgeg-fuel-api/blob/main/tests/NOTICE.md)).
Not affiliated with or endorsed by DGEG.
