"""One-parcel fact sheet for appraisal pre-pro: every field carries its source URL, fetch time and raw response file.

Usage:
  python parcel_report.py                                         # self-check on saved responses, no network
  python parcel_report.py counties/fl_orange_parcel.json          # live: pick a commercial parcel by land-use query
  python parcel_report.py counties/fl_orange_parcel.json 292308013900540   # live: a known subject parcel
"""
import csv
import html
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import certifi

HERE = Path(__file__).parent
OUT = HERE / "output"
SAMPLES = HERE / "samples" / "fl_orange"
CTX = ssl.create_default_context(cafile=certifi.where())
SQFT_PER_ACRE = 43560


def blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def http_getter(cfg: dict, raw_dir: Path):
    """Live fetch. The response is written to raw/ before anything parses it."""
    tz, index = ZoneInfo(cfg["timezone"]), {}

    def get(name: str, params: dict) -> tuple[dict, dict]:
        url = cfg["sources"][name]["url"] + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": cfg["user_agent"]})
        body = urllib.request.urlopen(req, timeout=60, context=CTX).read()
        key = name if "PARCEL" in params["where"] else name + "_lookup"
        raw = raw_dir / f"{len(index) + 1:02d}_{key}.json"
        raw.write_bytes(body)
        index[key] = {"url": url, "fetched_at": datetime.now(tz).isoformat(timespec="seconds"), "raw_file": f"raw/{raw.name}"}
        (raw_dir / "index.json").write_text(json.dumps(index, indent=1))  # which URL and time produced each raw file
        return json.loads(body), index[key]
    return get


def query(cfg: dict, get, name: str, where: str, out_fields="*", order_by=None, limit=None) -> tuple[list[dict], dict]:
    q = {"where": where, "outFields": out_fields, "returnGeometry": "false", "f": "json"}
    if order_by:
        q["orderByFields"] = order_by
    if limit:
        q["resultRecordCount"] = limit
    data, meta = get(name, q)
    if "error" in data:
        raise RuntimeError(f"{name} returned an error: {data['error']}")
    return [f["attributes"] for f in data.get("features", [])], meta


def pull(cfg: dict, get, parcel: str | None) -> tuple[str, dict]:
    """At most one lookup query, then the one parcel from each source. Nothing else is requested."""
    if parcel is None:
        lk = cfg["lookup"]
        rows, _ = query(cfg, get, lk["source"], lk["where"], "PARCEL", lk["order_by"], 1)
        if not rows:
            raise RuntimeError("lookup query returned no parcel; the land-use filter or the layer may have changed")
        parcel = rows[0]["PARCEL"]
    if not re.fullmatch(r"\d{15}", parcel or ""):
        raise RuntimeError(f"parcel id {parcel!r} is not a 15-digit Orange County parcel number")
    got = {}
    for name, src in cfg["sources"].items():
        rows, meta = query(cfg, get, name, f"PARCEL = '{parcel}'", order_by=src.get("order_by"))
        if not rows and not src.get("optional"):
            raise RuntimeError(f"{src['label']} returned nothing for parcel {parcel}")
        got[name] = (rows[0] if rows else None, meta)
    return parcel, got


def value(cfg: dict, rec: dict, attr, kind: str, src: str):
    if isinstance(attr, list):
        parts = [str(rec[a]).strip() for a in attr if not blank(rec[a])]
        return ", ".join(parts) or None
    v = rec[attr]
    if blank(v):
        return None
    if kind == "date":  # epoch ms; OCPA stores local midnight, the county copy stores UTC midnight
        return datetime.fromtimestamp(v / 1000, ZoneInfo(cfg["sources"][src]["date_tz"])).date().isoformat()
    if kind == "number":
        v = float(v)
        return int(v) if v.is_integer() else round(v, 4)
    return str(v).strip()


def build(cfg: dict, got: dict, today: str) -> tuple[list[dict], list[dict]]:
    for name, (rec, _) in got.items():  # a missing column means the layer changed shape, not that the parcel lacks data
        needed = {a for f in cfg["fields"] if f[1] == name for a in (f[2] if isinstance(f[2], list) else [f[2]])}
        needed |= {c.split(".")[1] for chk in cfg["cross_checks"] for c in chk[1:3] if c.startswith(name + ".")}
        if rec is not None and (gone := sorted(needed - rec.keys())):
            raise RuntimeError(f"{cfg['sources'][name]['label']} no longer returns {gone}; parser needs updating")

    rows, exc = [], []
    for name, src, attr, *kind in cfg["fields"]:
        rec, meta = got.get(src, (None, {}))
        v = value(cfg, rec, attr, kind[0] if kind else "text", src) if rec else None
        rows.append({"field": name, "value": "" if v is None else v, "source_url": meta.get("url", ""),
                     "fetched_at": meta.get("fetched_at", ""), "raw_file": meta.get("raw_file", "")})
        if v is None:
            why = cfg["not_published"].get(name) or (f"{cfg['sources'][src]['label']} has no record for this parcel"
                                                     if rec is None else f"{cfg['sources'][src]['label']} {attr} is empty")
            exc.append({"kind": "missing", "field": name, "detail": why, "raw_file": meta.get("raw_file", "")})
    by = {r["field"]: r for r in rows}

    def flag(kind, field, detail):
        exc.append({"kind": kind, "field": field, "detail": detail, "raw_file": by.get(field, {}).get("raw_file", "")})

    for label, a, b, *kind in cfg["cross_checks"]:
        (sa, fa), (sb, fb) = a.split("."), b.split(".")
        ra, rb = got[sa][0], got[sb][0]
        if ra is None or rb is None:
            continue
        k = kind[0] if kind else "text"
        va, vb = value(cfg, ra, fa, k, sa), value(cfg, rb, fb, k, sb)
        if va != vb:
            exc.append({"kind": "disagrees", "field": label, "raw_file": f"{got[sa][1]['raw_file']}, {got[sb][1]['raw_file']}",
                        "detail": f"{cfg['sources'][sa]['label']} says {va}, {cfg['sources'][sb]['label']} says {vb}"})

    p = got["ocpa_parcels"][0]
    if p["LAND_QTY_CODE"] != "S" and by["land_area_sqft"]["value"] != "":
        by["land_area_sqft"]["value"] = ""  # LAND_QTY is in front feet or acres for some parcels; don't relabel it
        flag("suspicious", "land_area_sqft", f"land quantity unit is {p['LAND_QTY_CODE']!r}, not square feet; left blank")
    sqft, acres = by["land_area_sqft"]["value"], by["land_area_acres"]["value"]
    if sqft != "" and acres != "" and abs(acres * SQFT_PER_ACRE - sqft) > 0.01 * sqft:
        flag("suspicious", "land_area_acres", f"{acres} acres is {acres * SQFT_PER_ACRE:,.0f} sq ft, land line says {sqft:,}")
    year = by["year_built"]["value"]
    if year != "" and year > int(today[:4]):
        flag("suspicious", "year_built", f"year built {year} is in the future")
    if (by["building_value"]["value"] or 0) > 0 and not by["building_gross_area_sqft"]["value"]:
        flag("suspicious", "building_gross_area_sqft", "building has market value but gross area is 0 or empty")
    if (by["assessed_value"]["value"] or 0) > (by["just_market_value"]["value"] or 0):
        flag("suspicious", "assessed_value", "assessed value is higher than just value")
    if by["last_sale_date"]["value"] and by["last_sale_date"]["value"] > today:
        flag("suspicious", "last_sale_date", "sale date is in the future")
    price, just = by["last_sale_price"]["value"], by["just_market_value"]["value"]
    if price and just and not 0.67 < price / just < 1.5:  # Florida values as of Jan 1, so a later sale isn't in the roll yet
        flag("note", "last_sale_price", f"sold for {price / just:.2f}x the just value (${price:,} vs ${just:,})")
    if got["ocpa_sales"][0] is None:
        flag("missing", "last_sale_date", "OCPA's sales layer starts in 2022; an older sale needs the parcel page or deed")
    return rows, exc


def write_csv(path: Path, rows: list[dict], exc: list[dict]):
    cols = ["field", "value", "source_url", "fetched_at", "raw_file"]
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        w.writerows(rows)
        w.writerows({"field": f"exception: {e['kind']}", "value": f"{e['field']}: {e['detail']}", "source_url": "",
                     "fetched_at": "", "raw_file": e["raw_file"]} for e in exc)


def write_html(path: Path, cfg: dict, rows: list[dict], exc: list[dict]):
    e = lambda v: html.escape(str(v))  # noqa: E731
    by = {r["field"]: r["value"] for r in rows}
    money = {"land_value", "building_value", "extra_features_value", "just_market_value", "assessed_value",
             "taxable_value", "taxes", "prior_year_just_value", "last_sale_price"}
    labels = {s["url"]: s["label"] for s in cfg["sources"].values()}

    def shown(r):
        v = r["value"]
        if v == "":
            return "<span class=gap>not found</span>"
        if r["field"] in money:
            return f"${v:,.0f}"
        return f"{v:,}" if isinstance(v, (int, float)) and "year" not in r["field"] else e(v)

    def source(r):
        if not r["source_url"]:
            return "<small>no public layer</small>"
        name = labels[r["source_url"].split("?")[0]]
        return (f"<a href=\"{e(r['source_url'])}\">{e(name)}</a><br><small>{e(r['fetched_at'])} &middot; "
                f"{e(r['raw_file'])}</small>")
    trs = "".join(f"<tr><th scope=row>{e(r['field'].replace('_', ' '))}</th><td class=v>{shown(r)}</td>"
                  f"<td>{source(r)}</td></tr>" for r in rows)
    lis = "".join(f"<li><b>{e(x['field'].replace('_', ' '))}</b> <span class=k>{e(x['kind'])}</span><br>{e(x['detail'])}</li>"
                  for x in exc)
    path.write_text(
        f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Parcel {e(by['parcel_id'])}</title><style>"
        "body{font:15px/1.5 Georgia,serif;margin:32px auto;max-width:920px;padding:0 20px;color:#1d2327;background:#fcfcfa}"
        "h1{font-size:26px;margin:0}h2{font:600 15px/1.3 system-ui;margin:28px 0 8px}"
        "p.sub{font-family:system-ui;color:#566069;margin:4px 0 0}"
        "ol{font:14px/1.45 system-ui;padding-left:20px;margin:0}li{margin:0 0 8px}.k{color:#9b2f1f;font-size:12px}"
        "table{border-collapse:collapse;width:100%;font:13.5px/1.4 system-ui}"
        "th,td{text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid #dde0e3;vertical-align:top}"
        "th{font-weight:400;color:#566069;width:30%}td.v{font-variant-numeric:tabular-nums;font-weight:600;width:32%}"
        "small{color:#7b848b;overflow-wrap:anywhere}a{color:#1d4f6e}.gap{color:#9b2f1f;font-weight:400}"
        "footer{font:12px/1.5 system-ui;color:#7b848b;margin-top:24px}</style>"
        f"<h1>{e(by['site_address'])}</h1>"
        f"<p class=sub>Parcel {e(by['parcel_id'])}, {e(by['land_use_code'])} {e(by['land_use_description'])}, "
        f"owned by {e(by['owner'])}</p>"
        f"<h2>{len(exc)} exceptions to check before entry</h2><ol>{lis or '<li>None</li>'}</ol>"
        f"<h2>Fields</h2><table>{trs}</table>"
        f"<footer>Built from {e(cfg['county'])} public ArcGIS layers. Each value links to the exact query that returned "
        "it; the raw response is saved under raw/. Blank means the source didn't have it; nothing is estimated.</footer>")


def run(cfg_path: str, parcel: str | None = None) -> int:
    cfg = json.loads(Path(cfg_path).read_text())
    today = datetime.now(ZoneInfo(cfg["timezone"])).date().isoformat()
    day = OUT / cfg["slug"] / today
    (day / "raw").mkdir(parents=True, exist_ok=True)
    try:
        parcel, got = pull(cfg, http_getter(cfg, day / "raw"), parcel)
        rows, exc = build(cfg, got, today)
    except Exception as err:  # a half-filled fact sheet is worse than none: stop and say why
        print(f"FAILED: {type(err).__name__}: {err}", file=sys.stderr)
        return 1
    write_csv(day / f"parcel_{parcel}.csv", rows, exc)
    write_html(day / "report.html", cfg, rows, exc)
    filled = sum(r["value"] != "" for r in rows)
    print(json.dumps({"parcel": parcel, "fields_filled": filled, "fields_missing": len(rows) - filled,
                      "exceptions": len(exc), "out": str(day)}))
    return 0


def self_check():
    """Rebuild the report from responses saved on a live run (samples/), then break them on purpose."""
    cfg = json.loads((HERE / "counties" / "fl_orange_parcel.json").read_text())
    saved = {p.stem.split("_", 1)[1]: json.loads(p.read_text()) for p in sorted(SAMPLES.glob("0*_*.json"))}
    meta = json.loads((SAMPLES / "index.json").read_text())

    def offline(overrides=None):
        def get(name, params):
            key = name if "PARCEL" in params["where"] else name + "_lookup"
            data = json.loads(json.dumps(saved[key]))
            for f in data.get("features", []):
                f["attributes"].update((overrides or {}).get(name, {}))
            return data, meta[key]
        return get

    parcel, got = pull(cfg, offline(), None)
    rows, exc = build(cfg, got, "2026-12-02")
    by = {r["field"]: r for r in rows}
    assert parcel == "292308013900540", parcel
    assert by["site_address"]["value"] == "4531 36TH ST, ORLANDO, 32811", by["site_address"]
    assert by["land_use_code"]["value"] == "4800" and by["land_use_description"]["value"] == "IND WAREHOUSE I"
    assert by["land_area_sqft"]["value"] == 41261 and by["building_gross_area_sqft"]["value"] == 12720
    assert by["last_sale_date"]["value"] == "2026-10-23" and by["last_sale_price"]["value"] == 2698000
    assert by["just_market_value"]["raw_file"].startswith("raw/") and by["owner"]["source_url"].startswith("https://")
    kinds = {(x["kind"], x["field"]) for x in exc}
    assert ("missing", "legal_description") in kinds, exc
    assert not any(k == "disagrees" for k, _ in kinds), exc  # sale date agrees once each layer's timezone is applied
    assert ("note", "last_sale_price") in kinds and len(exc) == 3, exc

    _, bad = pull(cfg, offline({"ocpa_parcels": {"AYB": 2031, "GROSS_AREA": 0}}), None)
    _, exc2 = build(cfg, bad, "2026-12-02")
    fields = {(x["kind"], x["field"]) for x in exc2}
    assert ("suspicious", "year_built") in fields and ("suspicious", "building_gross_area_sqft") in fields, exc2
    assert ("disagrees", "year built") in fields, exc2

    saved["ocpa_parcels"]["features"] = []
    try:
        pull(cfg, offline(), None)
        raise AssertionError("empty parcel response should fail")
    except RuntimeError as err:
        assert "returned nothing" in str(err)
    try:
        pull(cfg, offline(), "1 OR 1=1")
        raise AssertionError("bad parcel id should fail")
    except RuntimeError as err:
        assert "15-digit" in str(err)
    print("ok")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
    self_check()
