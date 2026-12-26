# Usage

## Catalogues, stations and daily averages

Everything goes through one client, {py:class}`~dgeg_fuel.DGEGFuel`. It needs no
key and performs no network access until you call a method.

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
```

Every filter accepts names as well as ids (`fuels=["Gasóleo simples"]`,
`municipalities="Oeiras"`), matched without regard to case or accents. `fuels` and
`municipalities` take a list, a pandas Series or a NumPy array. An empty one is an
error; leave the filter out for everything.
{py:meth}`~dgeg_fuel.DGEGFuel.stations` pages through every match, and
{py:meth}`~dgeg_fuel.DGEGFuel.station` returns a {py:class}`~dgeg_fuel.Station`.

{py:meth}`~dgeg_fuel.DGEGFuel.stations` returns `station_id`, `name`, `brand`,
`station_type`, `fuel`, `price`, `price_unit`, `updated_at`, `district`,
`municipality`, `address`, `locality`, `postal_code`, `latitude` and
`longitude`.

{py:meth}`~dgeg_fuel.DGEGFuel.daily_averages` returns `date`, `fuel`, `unit`,
`num_stations`, `mean_price`, `mean_price_before_discount`, `price_std`,
`min_price`, `max_price` and `mean_price_4dp` (the mean to four decimals).
`mean_price` is weighted by sales and after discounts, and the meaning of
`price_std`, `min_price` and `max_price` changes on 28 September 2021: see the
notes on the data below before using them.

## Tidy output and polars

Both are opt-in; the default frames above never change.

Pass `tidy=True` to `stations()`, `station_prices()` or `daily_averages()` (or
to a writer, `update_csv`, or `--tidy` on the CLI) for the long shape shared by
the author's other API wrappers, so DGEG prices stack with other sources:

| Method | Columns |
|---|---|
| `daily_averages(tidy=True)` | `date`, `fuel`, `variable` (`mean_price`, `num_stations`, ...), `value`, `unit` |
| `stations(tidy=True)`, `station_prices(tidy=True)` | `date` (the price's `updated_at`), `station_id`, `fuel`, `value`, `unit` |

`date` is `datetime64[ns]` (Portuguese local time, as the API gives it), the
dimension columns are strings, `value` is `float64` and `unit` is `EUR/litro`,
`EUR/kg`, ... (`<NA>` for `num_stations`). Station names, brands and addresses
are dropped; rows are sorted by the dimension columns, then `date`.

`as_polars=True` on the same methods returns a `polars.DataFrame` (also with
`tidy=True`). polars is an optional extra; see {doc}`installation`.

## Export

The writers take any method name as the dataset, followed by that method's
arguments:

```python
dgeg.to_csv("oeiras.csv", "stations", municipalities="Oeiras")
dgeg.to_excel("fuels.xlsx", "fuel_types")
dgeg.to_parquet("pmd.parquet", "daily_averages", fuels=2101, start="2015-06-01")
dgeg.to_json("pmd.json", "daily_averages", fuels=2101, tidy=True)
```

Parquet uses `pyarrow`, which is a dependency; `tidy=True` passes through.

## Incremental updates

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

The first run of {py:meth}`~dgeg_fuel.DGEGFuel.update_csv` writes everything it
fetched; later runs upsert on the row key (`date` and `fuel` for daily
averages; `station_id`, `fuel` and `updated_at` for station prices; the
dimension columns plus `date` in the tidy shape), overwrite revised values,
append new rows and keep history the new pull no longer covers. They return
only the new or revised rows, and leave the file untouched when nothing
changed. Station prices are a live snapshot, so their file becomes a log of
price changes. {py:meth}`~dgeg_fuel.DGEGFuel.new_observations` is the file-free
version (a DataFrame or CSV path in, the missing rows out). Use the same shape
(`tidy` or not) for a given file: a file with other columns raises
`wrapkit.incremental.SchemaChangeError`. The update is wrapkit's
`update_frame`, so the file is sorted by the key with the time last and the
same extract has the same bytes on every run.

## Throttling and retries

Every request passes through one choke point that throttles and retries.
Nothing is cached: every call goes to the API.

- **Request limit**: DGEG publishes no rate limit, and its robots.txt sets no
  `Crawl-delay` (read 5 December 2026), so the client keeps to one request per
  second (`dgeg_fuel.RATE_LIMIT`). Every request waits its turn, retries and
  each page included. All clients in one process share the
  budget; separate processes do not coordinate. `requests_per_second` may only
  slow it down: a faster rate raises `RateLimitError`, and `None` (the default)
  or `0` means one per second. There is no daily quota.
- **Retries**: a `429`, a server error (HTTP 5xx) or a dropped connection is
  retried up to `max_retries` times (default 3) with exponential back-off
  starting at `backoff` seconds (default 1, doubling each time). A numeric
  `Retry-After` on a 429 or 503 is waited out in full, up to 120 seconds; a
  longer one is not retried and raises `DGEGError`. Each retry is logged at
  `WARNING`.

```python
dgeg = DGEGFuel(requests_per_second=0.5, max_retries=5)
```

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

## Command line

The `dgeg-fuel` command is generated with python-fire: each method is a
subcommand and each parameter a flag.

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

Two logging flags work with any command (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
uv run dgeg-fuel stations --fuels "Gasóleo simples" --district Lisboa --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run dgeg-fuel daily-averages --fuels 3201 --out pmd.csv --log-file dgeg.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the short error is printed and the
full traceback goes to the log (visible with `--log-level debug`, always kept in
`--log-file`).

## Notes on the data

- **History.** The daily averages start on 2008-11-18
  ({py:data}`~dgeg_fuel.EARLIEST_DAILY_AVERAGE`) for the older fuel grades
  ("Gasóleo especial", "Gasolina especial 95", "Gasolina 98", ...), but report
  zero stations until 2009-12-21. "Gasóleo simples" and "Gasolina simples 95"
  start in spring 2015, with full coverage from 2015-06-01. The latest day is
  normally yesterday.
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

## Data and terms

The package's MIT License covers the code only, not the data. The data are ©
Direção-Geral de Energia e Geologia (DGEG). The portal
(<https://precoscombustiveis.dgeg.gov.pt/>, read 10 December 2026) states that
its information is free and may be used freely. Reuse must:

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

The client uses the portal's undocumented JSON API and identifies itself with a
User-Agent naming this package. Not affiliated with or endorsed by DGEG.
