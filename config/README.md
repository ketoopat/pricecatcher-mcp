# Hand-edited settings

## holiday_overrides.csv
Corrections to the `holidays` library's calendar. One row per state and day.

- `state`: as in the shop lookup (e.g. `Selangor`, `W.P. Kuala Lumpur`), or `ALL` for every state
- `date`: `YYYY-MM-DD`
- `name`: the holiday's name
- `action`: `add` (a holiday the library misses, e.g. a one-off special holiday) or `remove` (a library date that turned out wrong, e.g. an Islamic holiday moved after moon sighting)

Each year, check the library's Islamic holiday dates against the JPM gazette (kabinet.gov.my) and add corrections here.

## item_holds_released.csv
When an item's unit changes under the same code (e.g. 10 eggs → 30 eggs), the quality checks put that item **on hold**: its trends stop until a person reviews it. To release a hold after review, add a row:

- `item_code`: the item
- `released_on`: `YYYY-MM-DD`; releases holds detected on or before this date
- `note`: what was checked

## cpi_weights.csv
How much of a Malaysian household's spending goes on each kind of thing, from DOSM's Consumer Price Index weights (weight reference period 2022, from the Household Expenditure Survey 2022). Used to choose the home page's 12 "Everyday items" from data instead of by hand (rule in `src/pricecatcher/site.py`, `choose_everyday`): the 12 subclasses households spend most on, one item each (the one sold in the most shops), skipping personal care (13120) and price-controlled goods; each item needs normal national confidence and a number in at least 12 states.

- Source: DOSM, *Indeks Harga Pengguna Malaysia, September 2026*, Table 25 (`https://storage.dosm.gov.my/cpi/cpi_2026-09.pdf`), copied 2026-12-14. The monthly CPI files on data.gov.my (`cpi_4d`, `cpi_5d`) hold index numbers only, no weights.
- `subclass`: DOSM's 5-digit CPI subclass (COICOP 2018)
- `name_bm`: DOSM's own name; `name_en`: an English name written for this file
- `weight_pct`: share of all household spending, in per cent, as DOSM prints it (1 decimal place, so small subclasses show 0.1 or 0.0)
- Only the subclasses PriceCatcher items can fall into are kept (food and drinks at home, cleaning products, personal care). Check again when DOSM updates the weights (next Household Expenditure Survey).

## item_cpi_class.csv
Which CPI subclass (from `cpi_weights.csv`) each PriceCatcher item belongs to. Drafted by ILMU with `uv run python scripts/match_cpi_classes.py`; every draft is `reviewed = no` and is used as it is (Aiman, 2026-12-14: no hand review). Rows marked `reviewed = yes` are never redrafted. `subclass = none` means no subclass fitted.

## price_controlled.csv
Goods with a standing (all-year) government price. The home page shows them apart, in a "Fixed prices set by KPDN" box below Everyday items, with the price listed here; they're never chosen as everyday items (their price doesn't move, so it's a guide to what shops may charge, not a price to compare). An item is listed only when **both** KPDN's own list of controlled goods says so **and** PriceCatcher shows nearly every shop at that price. Festive maximum price schemes (SHMMP: Chinese New Year, Hari Raya, Kaamatan/Gawai, Deepavali, Christmas) last about a week and aren't listed.

- Checked 2026-12-14 against KPDN's "Barang-barang Kawalan" page (kpdn.gov.my, undated) and the data since Nov 2025.
- Left out on purpose: wheat flour (KPDN lists RM1.35/kg, but the packed flour PriceCatcher tracks sells at RM2.89 to RM3.80, so it isn't that product); local rice "SST 5%" (a flat RM26.00/10kg in the data, but not on KPDN's list, and only 32 to 121 shops report it); chicken (a controlled good for supply, with no price); eggs (price control ended in 2025).
- The site warns at build time if an item's typical price no longer equals `price_rm`, which may mean the control changed. Check KPDN when that happens.
