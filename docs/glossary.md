# Glossary

```{glossary}
DGEG
  Direção-Geral de Energia e Geologia, the Portuguese directorate-general for
  energy and geology. Every fuel station in mainland Portugal reports its retail
  prices to it; it publishes them on precoscombustiveis.dgeg.gov.pt.

catalogue
  A lookup table the API serves for the filters: fuel types, brands, station
  types, districts and municipalities. See {py:meth}`~dgeg_fuel.DGEGFuel.fuel_types`,
  {py:meth}`~dgeg_fuel.DGEGFuel.brands`, {py:meth}`~dgeg_fuel.DGEGFuel.station_types`,
  {py:meth}`~dgeg_fuel.DGEGFuel.districts` and
  {py:meth}`~dgeg_fuel.DGEGFuel.municipalities`.

fuel type
  A fuel grade with a numeric id, such as `2101` ("Gasóleo simples", plain
  diesel) or `3201` ("Gasolina simples 95", plain 95-octane petrol). Filters
  take the id or the name.

station type
  The kind of station, e.g. motorway, hypermarket or other; a filter of
  {py:meth}`~dgeg_fuel.DGEGFuel.stations`.

district
  One of the 18 districts of mainland Portugal (the Azores and Madeira are not
  covered). Municipalities are looked up within a district when one is given.

station price
  The current price of one fuel at one station, as a float in euros with its
  `price_unit` (`litro`, `kg` or `m3`) and the time the station last reported
  it (`updated_at`, Portuguese local time). See
  {py:meth}`~dgeg_fuel.DGEGFuel.stations` and
  {py:meth}`~dgeg_fuel.DGEGFuel.station_prices`.

daily average
  DGEG's daily national average price of a fuel (PMD, *preço médio diário*),
  weighted by the quantities sold and after discounts, with the mean before
  discounts, a minimum and a maximum, the number of reporting stations and
  `price_std`. See {py:meth}`~dgeg_fuel.DGEGFuel.daily_averages`.

price_std
  This package's name for a figure DGEG publishes with each daily average
  (`DescPadrao`) without saying what it is. It behaves like a standard deviation
  of the prices up to 27 September 2021, and not from the next day on. See the
  notes on the data in {doc}`usage`.

envelope
  The `{"status", "mensagem", "resultado"}` wrapper around every API answer.
  The client unwraps it; a "Nenhum ..." message means an empty result, any
  other failure raises {py:class}`~dgeg_fuel.DGEGError`.

tidy shape
  The opt-in long layout (`tidy=True`) shared with the author's other API
  wrappers: `date`, string dimension columns, `variable` (daily averages only),
  a float `value` and its `unit`.
```
