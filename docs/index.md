# dgeg-fuel-api

A small, typed Python wrapper around the Portuguese
[DGEG fuel-price portal](https://precoscombustiveis.dgeg.gov.pt/).

Every fuel station in mainland Portugal must report its retail prices to the
Direção-Geral de Energia e Geologia (DGEG), which publishes them through a
public JSON API that needs no key. This package reads the catalogues (fuel
types, brands, station types, districts, municipalities), searches stations and
their current prices, reads one station's details, and downloads the daily
national average prices back to November 2008, all as
[pandas](https://pandas.pydata.org/) DataFrames with prices as floats in euros.
Filters accept names as well as ids, matched without regard to case or accents.
Results export to CSV, Excel, Parquet or JSON, from Python or from a
[python-fire](https://github.com/google/python-fire) command-line interface.

```python
from dgeg_fuel import DGEGFuel

dgeg = DGEGFuel()

dgeg.fuel_types()  # 3201 Gasolina simples 95, 2101 Gasóleo simples, ...
dgeg.stations(fuels="Gasóleo simples", district="Lisboa", municipalities="Oeiras")
dgeg.daily_averages(["Gasóleo simples", 3201], start="2022-01-01", end="2022-12-31")
```

```{toctree}
:maxdepth: 2
:caption: Guide

installation
usage
```

```{toctree}
:maxdepth: 2
:caption: Reference

layout
api
glossary
changelog
```
