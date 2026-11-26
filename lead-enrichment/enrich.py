"""Enrich a list of company domains: read each homepage, then AI-qualify against an ICP.

Usage: python enrich.py leads.csv
"""
import csv
import html
import json
import re
import ssl
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from llm import ask  # noqa: E402

try:  # python.org builds on macOS ship without root certs
    import certifi
    SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL = ssl.create_default_context()

ICP = "B2B SaaS companies with 50-1000 employees that sell to other businesses and run an outbound sales team."
FIELDS = ["domain", "company", "what_they_do", "customer", "icp_fit", "reason", "opener", "error"]


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        self._skip += tag in ("script", "style", "noscript", "svg")

    def handle_endtag(self, tag):
        self._skip -= tag in ("script", "style", "noscript", "svg") and self._skip > 0

    def handle_data(self, d):
        if not self._skip and d.strip():
            self.parts.append(d.strip())


def page_text(raw: str, limit: int = 6000) -> str:
    p = _Text()
    p.feed(raw)
    return re.sub(r"\s+", " ", " ".join(p.parts))[:limit]


def fetch(domain: str) -> str:
    req = urllib.request.Request(f"https://{domain}", headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=20, context=SSL) as r:
        return page_text(r.read().decode("utf-8", "ignore"))


def qualify(domain: str, text: str) -> dict:
    raw = ask(
        f"Domain: {domain}\nHomepage text:\n{text}",
        system=(
            f"You qualify sales leads. Our ICP: {ICP}\nUse only the homepage text; if something isn't stated, say 'unknown'. "
            "Return ONLY JSON: company, what_they_do (one sentence), customer (who they sell to), "
            "icp_fit (1-5), reason (one sentence), opener (one-sentence cold email opener referencing "
            "something specific from their homepage, no flattery, no em dashes)."
        ),
    )
    return json.loads(raw[raw.find("{"): raw.rfind("}") + 1])


def enrich_one(domain: str) -> dict:
    row = {"domain": domain}
    try:
        row |= qualify(domain, fetch(domain))
    except Exception as e:  # one bad site shouldn't stop the batch
        row["error"] = ("Site blocks automated requests (403)" if "403" in str(e) else f"{type(e).__name__}: {e}")[:200]
    return row


def run(path: str):
    domains = [r["domain"].strip() for r in csv.DictReader(open(path)) if r["domain"].strip()]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(enrich_one, domains))
    rows.sort(key=lambda r: -int(r.get("icp_fit") or 0))
    out = Path(__file__).parent / "output"
    with open(out / "enriched.csv", "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    report(rows, out / "enriched.html")
    print(f"{sum(not r.get('error') for r in rows)}/{len(rows)} enriched -> {out/'enriched.csv'}")


def report(rows: list[dict], path: Path):
    e = lambda v: html.escape(str(v or ""))  # noqa: E731
    trs = "".join(
        f"<tr><td><b>{e(r.get('company'))}</b><br><small>{e(r['domain'])}</small></td><td class=fit>{e(r['icp_fit']) + '/5' if r.get('icp_fit') else ''}</td>"
        f"" + (f"<td colspan=3 style='color:#8a4b2a'>Skipped: {e(r['error'])}</td></tr>" if r.get('error') else
        f"<td>{e(r.get('what_they_do'))}</td><td>{e(r.get('reason'))}</td><td><i>{e(r.get('opener'))}</i></td></tr>")
        for r in rows
    )
    path.write_text(
        "<!doctype html><meta charset=utf-8><title>Enriched leads</title><style>body{font:14px/1.45 system-ui;margin:24px 32px;color:#1f2430}"
        "table{border-collapse:collapse;width:100%}th{background:#1f3a5f;color:#fff;text-align:left;padding:8px}"
        "td{border-bottom:1px solid #e3e6ea;padding:8px;vertical-align:top}.fit{font:700 18px system-ui;color:#1f3a5f}</style>"
        f"<h2>{len(rows)} domains, scored against our ICP</h2><p style='max-width:70ch;color:#4a5260'>{e(ICP)} Scores use only what each homepage says, so headcount usually counts as unknown.</p>"
        "<table><tr><th>Company</th><th>Fit</th><th>What they do</th><th>Why that score</th><th>Opening line</th></tr>"
        f"{trs}</table>"
    )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run(sys.argv[1])
    else:  # self-check for the non-LLM logic
        t = page_text("<html><style>.x{}</style><script>var a=1</script><h1>Plan  sprints</h1><p>for teams</p></html>")
        assert t == "Plan sprints for teams", t
        assert enrich_one("invalid.invalid")["error"]
        print("ok")
