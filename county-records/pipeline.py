"""Daily county public-records pipeline: fetch, keep raw evidence, normalize, emit only new or changed records.

Usage:
  python pipeline.py counties/oh_stark.json      # one daily run
  python pipeline.py                              # self-check, no network
Cron (6am daily):  0 6 * * *  cd /path/to/county-records && python pipeline.py counties/oh_stark.json
"""
import csv
import json
import os
import re
import sqlite3
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import certifi

HERE = Path(__file__).parent
OUT = HERE / "output"
COLUMNS = ["change", "changed_fields", "flags", "record_type", "case_number", "parcel", "address", "city", "state", "zip",
           "filing_date", "sale_date", "status", "appraised", "judgment", "cancelled_date", "plaintiff", "source_url"]
CTX = ssl.create_default_context(cafile=certifi.where())


def fetch_pages(cfg: dict, raw_dir: Path, run_id: str) -> list[dict]:
    """Page through the county's query endpoint. Every response is saved as evidence before parsing."""
    rows, offset, page = [], 0, 1
    while True:
        q = {"where": cfg["where"], "outFields": "*", "returnGeometry": "false", "orderByFields": "OBJECTID",
             "resultOffset": offset, "resultRecordCount": cfg["page_size"], "f": "json"}
        url = cfg["url"] + "?" + urllib.parse.urlencode(q)
        req = urllib.request.Request(url, headers={"User-Agent": "county-records-pipeline/1.0"})
        body = urllib.request.urlopen(req, timeout=60, context=CTX).read()
        (raw_dir / f"{run_id}_page_{page}.json").write_bytes(body)
        data = json.loads(body)
        if "error" in data:
            raise RuntimeError(f"source returned an error: {data['error']}")
        rows += [f["attributes"] for f in data.get("features", [])]
        if not data.get("exceededTransferLimit"):
            return rows
        offset += cfg["page_size"]
        page += 1


def normalize(attrs: dict, cfg: dict) -> dict:
    f, tz = cfg["fields"], ZoneInfo(cfg["timezone"])
    r = {k: attrs.get(src) for k, src in f.items()}
    for k in cfg["date_fields"]:  # source dates are epoch ms at local midnight
        r[k] = datetime.fromtimestamp(r[k] / 1000, tz).date().isoformat() if r.get(k) else ""
    addr = re.sub(r"\s+", " ", (r["address"] or "").strip())
    zip_ = re.search(r"\b(\d{5})(?:-\d{4})?\s*$", addr)
    r["zip"] = zip_.group(1) if zip_ else ""
    r["address"] = addr  # kept as the county writes it; .title() mangles "27TH" and "OH"
    r["parcel"] = (r["parcel"] or "").strip()
    r["case_number"] = (r["case_number"] or "").strip()
    r["state"] = cfg["state"]
    r["record_type"] = cfg["record_types"].get(r.pop("sale_type") or "", "other")
    r["source_url"] = cfg["public_page"]
    today = datetime.now(tz).date().isoformat()
    r["flags"] = "filing date in the future, likely a county typo" if r["filing_date"] > today else ""
    return r


def key(r: dict) -> str:
    return f"{r['case_number']}|{r['parcel']}"


def diff(conn: sqlite3.Connection, county: str, records: list[dict], watch: list[str], today: str) -> list[dict]:
    """Compare against what we've already delivered. New keys and changed watched fields come back; the rest is dropped."""
    conn.execute("CREATE TABLE IF NOT EXISTS seen (county TEXT, key TEXT, fields TEXT, first_seen TEXT, last_seen TEXT,"
                 " PRIMARY KEY (county, key))")
    out, batch = [], {}
    for r in records:
        batch[key(r)] = r  # same case+parcel twice in one pull: keep the last
    for k, r in batch.items():
        now = {w: r[w] for w in watch}
        row = conn.execute("SELECT fields FROM seen WHERE county=? AND key=?", (county, k)).fetchone()
        if row is None:
            out.append(r | {"change": "new", "changed_fields": ""})
            conn.execute("INSERT INTO seen VALUES (?,?,?,?,?)", (county, k, json.dumps(now), today, today))
            continue
        before = json.loads(row[0])
        moved = [f"{w}: {before.get(w)} -> {now[w]}" for w in watch if before.get(w) != now[w]]
        if moved:
            out.append(r | {"change": "changed", "changed_fields": "; ".join(moved)})
        conn.execute("UPDATE seen SET fields=?, last_seen=? WHERE county=? AND key=?", (json.dumps(now), today, county, k))
    conn.commit()
    return out


def ghl_payload(r: dict) -> dict:
    """GoHighLevel contact upsert body. Sent only when GHL_API_KEY is set; otherwise saved for review."""
    return {"locationId": os.environ.get("GHL_LOCATION_ID", ""), "address1": r["address"], "city": r["city"],
            "state": r["state"], "postalCode": r["zip"], "source": "county-records",
            "tags": [r["record_type"], f"county:{r['state']}-{r['city']}".lower(), f"change:{r['change']}"]}


def report(day: Path, county: str, log: dict):
    """Readable summary of today's delivery, built from the day's CSV so reruns are included."""
    import html
    e = lambda v: html.escape(str(v or ""))  # noqa: E731
    rows = list(csv.DictReader(open(day / "new_or_changed.csv"))) if (day / "new_or_changed.csv").exists() else []
    rows.sort(key=lambda r: (not r["sale_date"], bool(r["flags"]), r["sale_date"]))  # upcoming sales first, suspect rows last
    money = lambda v: f"${float(v):,.0f}" if v and float(v) else ""  # noqa: E731
    label = {"foreclosure": "Foreclosure", "tax_delinquent": "Tax delinquent", "other": "Other sale"}
    trs = "".join(
        f"<tr class={e(r['record_type'])}><td>{e(label.get(r['record_type'], r['record_type']))}"
        f"<br><small>{e(r['change'])}</small></td><td>{e(r['address'])}</td><td>{e(r['parcel'])}<br>"
        f"<small>{e(r['case_number'])}</small></td><td class=n>{e(r['sale_date']) or '<small>none set</small>'}</td>"
        f"<td>{e(r['status'])}</td><td class=n>{money(r['appraised'])}</td><td class=n>{money(r['judgment'])}</td>"
        f"<td class=flag>{e(r['flags'] or r['changed_fields'])}</td></tr>" for r in rows)
    (day / "report.html").write_text(
        f"<!doctype html><meta charset=utf-8><title>{e(county)} records, {day.name}</title><style>"
        "body{font:14px/1.45 Georgia,serif;margin:28px 36px;color:#22252a;background:#fdfcf9}"
        "h1{font-size:24px;margin:0 0 4px}p{color:#555b63;margin:0 0 18px;font-family:system-ui}"
        "table{border-collapse:collapse;width:100%;font:13px/1.4 system-ui}"
        "th{text-align:left;padding:6px 8px;border-bottom:2px solid #22252a;font-weight:600}"
        "td{padding:7px 8px;border-bottom:1px solid #e2dfd6;vertical-align:top}td.n{font-variant-numeric:tabular-nums;white-space:nowrap}"
        "small{color:#7a7f86}tr.foreclosure td:first-child{border-left:3px solid #8b3a2b}"
        "tr.tax_delinquent td:first-child{border-left:3px solid #b3862d}tr.other td:first-child{border-left:3px solid #9aa0a6}"
        "td.flag{color:#8b3a2b;max-width:220px}td:nth-child(3){max-width:150px;overflow-wrap:anywhere}</style>"
        f"<h1>{e(county)}: new and changed records, {day.name}</h1>"
        f"<p>{log.get('records_found', 0)} records pulled from the county's public sheriff-sale data. "
        f"{len(rows)} delivered today; anything already delivered and unchanged is left out.</p>"
        "<table><tr><th>Type</th><th>Address</th><th>Parcel / case</th><th>Sale date</th><th>Status</th>"
        f"<th>Appraised</th><th>Judgment</th><th>Notes</th></tr>{trs}</table>")


def alert(msg: str):
    print("ALERT:", msg, file=sys.stderr)
    hook = os.environ.get("ALERT_WEBHOOK")  # Slack/Discord/GHL webhook URL
    if hook:
        req = urllib.request.Request(hook, json.dumps({"text": msg}).encode(), {"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20, context=CTX)


def run(cfg_path: str) -> dict:
    cfg = json.loads(Path(cfg_path).read_text())
    today = datetime.now(ZoneInfo(cfg["timezone"])).date().isoformat()
    day = OUT / cfg["slug"] / today
    run_id = datetime.now().strftime("%H%M%S")
    (day / "raw").mkdir(parents=True, exist_ok=True)
    log = {"county": cfg["county"], "run_id": run_id, "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": False}
    try:
        raw = fetch_pages(cfg, day / "raw", run_id)
        records = [normalize(a, cfg) for a in raw]
        log["records_found"] = len(records)
        if not records:
            raise RuntimeError("source returned zero records; site or filter may have changed")
        bad = [r for r in records if not r["case_number"] or not r["parcel"]]
        if len(bad) > len(records) * 0.1:
            raise RuntimeError(f"{len(bad)} of {len(records)} records missing case number or parcel; parser likely broken")
        with sqlite3.connect(OUT / "state.db") as conn:
            changes = diff(conn, cfg["slug"], records, cfg["watch"], today)
        log |= {"new": sum(c["change"] == "new" for c in changes), "changed": sum(c["change"] == "changed" for c in changes)}
        out_csv = day / "new_or_changed.csv"  # one file per day; reruns append, never overwrite
        first = not out_csv.exists()
        with open(out_csv, "a", newline="") as fh:
            w = csv.DictWriter(fh, COLUMNS, extrasaction="ignore")
            if first:
                w.writeheader()
            w.writerows(changes)
        with open(day / "ghl_upserts.jsonl", "a") as fh:
            fh.writelines(json.dumps(ghl_payload(c)) + "\n" for c in changes)
        report(day, cfg["county"], log)
        log["ok"] = True
    except Exception as e:  # any failure is a failed day: log it and alert, never fail silently
        log["error"] = f"{type(e).__name__}: {e}"
        alert(f"{cfg['county']} run failed: {log['error']}")
    with open(day / "run_log.jsonl", "a") as fh:
        fh.write(json.dumps(log) + "\n")
    print(json.dumps(log))
    return log


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(0 if run(sys.argv[1])["ok"] else 1)
    # self-check: normalization + new/changed detection, no network
    cfg = json.loads((HERE / "counties" / "oh_stark.json").read_text())
    a = {"CASE_NUMBER": "2025CV02515 ", "PARCEL_NUMBERS": "02-42433   ", "LOCATION": "440 37TH STREET N.W., CANTON, OHIO 44709",
         "CITY": "Canton", "SALE_TYPE": "Bank Foreclosure", "COURT_FILING_DATE": 1774497600000,
         "PENDING_SALE_DATE": 1797224400000, "SALE_STATUS": "Not Sold", "APPRAISED_VALUE": 75000.0,
         "JUDGEMENT_AMOUNT": 160866.88, "CANCELLED_DATE": None, "PLAINTIFF": "Bank"}
    r = normalize(a, cfg)
    assert r["parcel"] == "02-42433" and r["zip"] == "44709" and r["record_type"] == "foreclosure", r
    assert r["sale_date"] == "2026-12-14" and r["filing_date"] == "2026-03-26", r
    db = sqlite3.connect(":memory:")
    assert [c["change"] for c in diff(db, "t", [r, r], cfg["watch"], "d1")] == ["new"]  # in-batch dupes collapse
    assert diff(db, "t", [r], cfg["watch"], "d2") == []  # unchanged next day: nothing emitted
    moved = normalize(a | {"PENDING_SALE_DATE": 1798434000000}, cfg)
    c = diff(db, "t", [moved], cfg["watch"], "d3")
    assert c[0]["change"] == "changed" and "sale_date: 2026-12-14 -> 2026-12-28" in c[0]["changed_fields"], c
    typo = normalize(a | {"COURT_FILING_DATE": 4301956800000}, cfg)  # 2106-04-29, seen in the live data
    assert typo["flags"] and not r["flags"], typo
    print("ok")
