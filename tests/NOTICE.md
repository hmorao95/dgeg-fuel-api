# Test payloads: synthetic

The canned API answers in `test_dgeg_fuel.py` (`_FUELS`, `_BRANDS`,
`_STATION_TYPES`, `_DISTRICTS`, `_MUNICIPALITIES`, `_STATION_ROWS`,
`_STATION_DETAIL`, `_pmd_row`, `_PMD_PAGES` and the payloads built inside
tests) are synthetic. They copy the shape of the DGEG API's answers: the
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

No file in this repository holds DGEG data. The payloads are part of this
project and are covered by its MIT License.
