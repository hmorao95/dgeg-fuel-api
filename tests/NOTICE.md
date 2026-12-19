# Test payloads: synthetic

The canned API answers in `fakes.py` (`FUELS`, `BRANDS`,
`STATION_TYPES`, `DISTRICTS`, `MUNICIPALITIES`, `STATION_ROWS`,
`STATION_DETAIL`, `pmd_row`, `PMD_PAGES`) and the payloads built inside
the tests are synthetic. They copy the shape of the DGEG API's answers: the
success envelope, the field names, Portuguese price text (`"1,859 €"`,
`"2,049 €/litro"`), timestamps and paging.

Made up: every station (id, name, address, postcode, coordinates), every
brand name, the logo file names, every price, station count, average,
minimum, maximum and standard deviation. They are not DGEG data.

Kept as keys: the ids of the fuel types, brands, station types, districts
and municipalities, with the API's labels for fuel types, station types,
districts and municipalities (the client resolves names to ids and the
tests exercise that), and generic labels such as the service, payment and
opening-hours texts.

No file in the current tree holds DGEG data. The payloads are part of this
project and are covered by its MIT License.

## Earlier versions

Older commits did hold DGEG data. From e0d8a19 (2026-10-30) to a1d7b17
(2026-12-05), and so in the tags v0.1.0 to v0.3.4 and their source archives
on GitHub, `tests/test_dgeg_fuel.py` held real answers of the DGEG
fuel-price service from 26 October 2026, trimmed to a few rows: station
names, addresses, coordinates and prices. The remaining rows were not
altered, and each kept its update time (`DataAtualizacao`). These versions
were never on PyPI. Commit 415630b replaced them with the synthetic
payloads described above.

Source: Direção-Geral de Energia e Geologia (DGEG),
<https://precoscombustiveis.dgeg.gov.pt/>; prices as last updated at the
date and time in each row's `DataAtualizacao`. Reused unaltered under
Lei n.º 26/2016 (articles 19.º, 21.º and 23.º), which allows reuse that
names DGEG, gives the time of the last update and does not alter the data.
These excerpts are not covered by the MIT License.
