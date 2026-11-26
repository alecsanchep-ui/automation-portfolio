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
