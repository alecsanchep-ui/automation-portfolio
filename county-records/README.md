# County public-records pipeline

A daily job that pulls a county's published sheriff-sale records, keeps the raw responses as evidence, normalizes them, and outputs only records that are new or have changed since the last run. The working example is Stark County, Ohio, whose sheriff publishes civil sales (bank foreclosures and delinquent-tax sales) on the county's public ArcGIS server. No login, no captcha, no scraping around anything.

```bash
pip install certifi
python pipeline.py                         # self-check, no network
python pipeline.py counties/oh_stark.json  # one daily run
```

Cron, once a day at 6am:

```
0 6 * * *  cd /path/to/county-records && python pipeline.py counties/oh_stark.json
```

## What a run produces

Everything goes in `output/<county>/<date>/`:

- `raw/` holds every page the county returned, saved before parsing, so any record can be traced back to its source.
- `new_or_changed.csv` has one row per new or changed record: record type, case number, parcel, address, zip, filing date, sale date, status, appraised value, judgment, and the source URL. Changed rows say what moved, for example `sale_date: 2026-12-14 -> 2026-12-28`.
- `ghl_upserts.jsonl` holds the GoHighLevel contact upsert body for each row, tagged by record type and county.
- `report.html` is a readable version of the same rows.
- `run_log.jsonl` has one line per run with records found, new, changed, and any error.

`output/state.db` remembers what has already been delivered. Each record is keyed on case number plus parcel. A record comes back only if it is new, or if its status, sale date, appraised value, judgment or cancelled date changed. Running twice in one day adds nothing and overwrites nothing.

## When something goes wrong

The run fails loudly instead of handing over a bad file. It fails if the source returns zero records, if more than 10% of records are missing a case number or parcel (that usually means the source changed its fields), or if any request errors out. A failure goes to the run log and to `ALERT_WEBHOOK` if one is set, for example a Slack or GoHighLevel webhook, and the process exits non-zero so cron or a monitor sees it.

Records that parse but look wrong get a note instead of being dropped. The first live run turned up seven Stark County cases with filing dates in the year 2106, which are almost certainly typos for 2016. Those rows are marked "filing date in the future, likely a county typo".

## Adding a county

A county is one JSON file in `counties/`: the query URL, a filter, a map from the county's field names to ours, and which fields to watch for changes. A county on the same kind of platform needs only a new config. A county that publishes PDFs or HTML tables needs its own `fetch` function that returns the same list of dicts; everything after that is shared.

## Not included

The GoHighLevel push writes the exact request bodies but doesn't send them without an API key, because it was built without a live sandbox. Probate isn't in this source. Hillsborough County, Florida publishes daily probate and foreclosure filing CSVs that would slot in as a second county.

## Orange County, FL parcel report

`parcel_report.py` is the first step of an appraiser's pre-pro: it pulls one commercial parcel from public records and writes a fact sheet where every value says which query it came from, when it was fetched, and which saved response holds it. The example is an industrial warehouse in Orlando, picked by land-use code (office, store or warehouse codes, improved, sold for over $1M) instead of by hand.

```bash
python parcel_report.py                                                    # self-check on saved responses, no network
python parcel_report.py counties/fl_orange_parcel.json                     # live, picks a parcel by land-use query
python parcel_report.py counties/fl_orange_parcel.json 292308013900540     # live, a known subject parcel
```

A run makes four requests at most: one lookup to find a parcel, then that parcel from three layers.

### Sources and terms

- OCPA parcels, `vgispublic.ocpafl.org/server/rest/services/DYNAMIC/Dynamic_Parcels/MapServer/3`: the Orange County Property Appraiser's own public ArcGIS layer. Owner, address, land use code, zoning, land area, building area, year built, values.
- OCPA sales, `.../DYNAMIC/Dynamic_Layers/MapServer/14`: deed, price, grantor and the land use description. It only goes back to 2022.
- Orange County open data parcels, `ocgis4.ocfl.net/arcgis/rest/services/AGOL_Open_Data/MapServer/56`: the county's weekly copy of the same roll. Used to cross-check the OCPA values.

All three are public with no login, captcha or key. Neither host has a robots.txt, and I didn't find an OCPA terms page that restricts automated access to these layers (Florida parcel data is public record under Chapter 119). I kept it polite anyway: a generic User-Agent, one parcel per run, no paging through the roll.

### What the output shows

`output/fl_orange/<date>/` holds `raw/` (every response, saved before parsing, plus `index.json` mapping each file to its URL and fetch time), `parcel_<id>.csv` with one row per field (field, value, source_url, fetched_at, raw_file), and `report.html`, the same thing as a one-page sheet with the exceptions at the top.

The 2026-12-02 run pulled parcel 292308013900540, 4531 36th St (land use 4800, industrial warehouse). It filled 31 of 33 fields and listed 3 exceptions. The legal description is missing because no public layer carries it, so it has to come from the parcel page or the deed. The tax year of the values is missing because the layer never states it. And the October 2026 sale at $2,698,000 is 1.67x the $1,617,465 just value. That's expected (Florida values as of January 1, so the roll hasn't seen the sale) but an appraiser should see it before keying either number.

The cross-check between OCPA and the county copy found no disagreements, after one fix. OCPA stores dates as local midnight and the county copy stores UTC midnight, so converting both to Eastern time made the October 23 sale read October 22 in the county layer. Each source now has its own date timezone in the config.

Anything missing stays blank and goes on the exceptions list. Values that disagree between layers, a year built in the future, or a building with value but no area are flagged too. If a source returns nothing for the parcel, or drops a column the report reads, the run stops with exit code 1 and a message saying which.

### Not built yet

Entering the facts into VALCRE and filing the documents in SharePoint aren't built. I haven't confirmed VALCRE API access, so the CSV is laid out as the hand-off. CoStar isn't used because its terms restrict automated access.
