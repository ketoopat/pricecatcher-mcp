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
