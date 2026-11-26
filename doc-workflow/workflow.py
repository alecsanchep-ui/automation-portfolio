"""Intake form -> AI synthesis -> quality gates -> branded client document.

Usage: python workflow.py input/coach_jordan.json
"""
import html
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from llm import ask  # noqa: E402

BLANK = "Not provided by the coach"
REQUIRED = ["summary", "avatar", "pains", "objections", "voice_do", "voice_dont", "hooks", "gaps"]


def clean_form(form: dict) -> dict:
    """Strip template example text without touching the coach's own words."""
    out = {}
    for q, a in form.items():
        a = re.sub(r"\s*Example answer:\s*'[^']*'\s*", " ", a or "").strip()
        out[q] = a or BLANK
    return out


def synthesize(client: str, form: dict) -> dict:
    qa = "\n".join(f"Q: {q}\nA: {a}" for q, a in form.items())
    raw = ask(
        f"Coach intake form for {client}:\n\n{qa}",
        system=(
            "You write a client avatar & messaging brief for a marketing agency. Use only the coach's answers; "
            "never invent facts. Keep the coach's exact phrases in quotes when you use them. "
            f"If an answer is '{BLANK}' or too vague to use, list it under gaps instead of guessing. "
            "Write hooks in the coach's own voice and never use their banned words. Plain words, varied sentence length, "
            "no em dashes, no 'not X, it's Y' framing, no ', highlighting/ensuring...' tails.\n"
            "Return ONLY JSON with keys: summary (2-3 sentences), "
            "avatar (list of {attribute, coach_said, insight}), pains (list of strings), "
            "objections (list of {objection, response}), voice_do (list), voice_dont (list), "
            "hooks (list of 5 ad hooks), gaps (list of strings)."
        ),
    )
    return json.loads(raw[raw.find("{"): raw.rfind("}") + 1])


def check(brief: dict, form: dict) -> list[str]:
    """Quality gates. Any problem stops the run instead of shipping a partial doc."""
    problems = [f"missing or empty section: {k}" for k in REQUIRED if not brief.get(k)]
    banned = [w.strip().lower() for w in form.get("Words you never use", "").split(",") if w.strip()]
    for h in brief.get("hooks", []):
        problems += [f"hook uses banned word '{w}': {h}" for w in banned if w in h.lower()]
    text = json.dumps(brief, ensure_ascii=False)
    if "\u2014" in text:
        problems.append("em dash in client-facing text")
    blanks = [q for q, a in form.items() if a == BLANK]
    gaps = " ".join(brief.get("gaps", [])).lower()
    problems += [f"blank answer not flagged as a gap: {q}" for q in blanks if not any(w in gaps for w in tokens(q))]
    return problems


def tokens(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", s.lower()) if len(w) > 3]


def render(client: str, brief: dict) -> str:
    e = html.escape
    rows = "".join(
        f"<tr><td>{e(r['attribute'])}</td><td class=q>{e(r['coach_said'])}</td><td>{e(r['insight'])}</td></tr>"
        for r in brief["avatar"]
    )
    objections = "".join(f"<tr><td>{e(o['objection'])}</td><td>{e(o['response'])}</td></tr>" for o in brief["objections"])
    li = lambda xs: "".join(f"<li>{e(x)}</li>" for x in xs)  # noqa: E731
    return f"""<!doctype html><html><head><meta charset=utf-8><title>{e(client)}: avatar and messaging brief</title>
<style>
body{{font:15px/1.55 Georgia,serif;color:#1f2430;max-width:860px;margin:40px auto;padding:0 24px}}
header{{display:flex;justify-content:space-between;align-items:center;border-bottom:4px solid #2f6f5e;padding-bottom:12px}}
.logo{{font:600 20px Georgia,serif;color:#2f6f5e}} .meta{{font:13px system-ui;color:#667}}
h1{{font-size:28px;margin:28px 0 6px}} h2{{font:600 21px Georgia,serif;color:#24302b;margin-top:36px;padding-bottom:4px;border-bottom:1px solid #cfd8d3}}
table{{width:100%;border-collapse:collapse;font:14px/1.45 system-ui}} th{{background:#2f6f5e;color:#fff;text-align:left;padding:8px}}
td{{border-bottom:1px solid #dde3e0;padding:8px;vertical-align:top}} td.q{{font-style:italic;color:#3d4a44}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:24px}} .gap{{background:#fff6e5;border-left:4px solid #e0a100;padding:10px 14px}}
.hooks li{{margin:6px 0;font-size:16px}}
</style></head><body>
<header><span class=logo>Fieldnote Studio</span><span class=meta>Avatar and messaging brief, {date.today():%B %-d, %Y}</span></header>
<h1>{e(client)}</h1><p>{e(brief['summary'])}</p>
<h2>Who the client is</h2><table><tr><th>Attribute</th><th>Coach's words</th><th>What it means for marketing</th></tr>{rows}</table>
<h2>What hurts</h2><ul>{li(brief['pains'])}</ul>
<h2>Objections, and how the coach answers them</h2><table><tr><th>Objection</th><th>How the coach answers it</th></tr>{objections}</table>
<h2>Voice</h2><div class=cols><div><b>Sounds like</b><ul>{li(brief['voice_do'])}</ul></div><div><b>Never</b><ul>{li(brief['voice_dont'])}</ul></div></div>
<h2>Ad hooks in the coach's voice</h2><ol class=hooks>{li(brief['hooks'])}</ol>
<h2>Still missing from the form</h2><div class=gap><ul>{li(brief['gaps'])}</ul></div>
</body></html>"""


def run(path: str) -> Path:
    data = json.loads(Path(path).read_text())
    form = clean_form(data["form"])
    print("1/4 form cleaned:", sum(a == BLANK for a in form.values()), "blank answer(s) flagged")
    brief = synthesize(data["client"], form)
    print("2/4 synthesis done")
    problems = check(brief, form)
    if problems:
        sys.exit("3/4 QUALITY GATE FAILED, no document produced:\n- " + "\n- ".join(problems))
    print("3/4 quality gates passed")
    out = Path(__file__).parent / "output" / (Path(path).stem + "_brief.html")
    out.write_text(render(data["client"], brief))
    (out.with_suffix(".json")).write_text(json.dumps(brief, indent=2))
    print("4/4 saved", out)
    return out


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run(sys.argv[1])
    else:  # self-check for the non-LLM logic
        f = clean_form({"A": "real answer Example answer: 'template'", "Price and offer": "", "Words you never use": "hustle, level up"})
        assert f["A"] == "real answer" and f["Price and offer"] == BLANK
        bad = {k: ["x"] for k in REQUIRED} | {"hooks": ["Stop the hustle \u2014 now"], "gaps": ["nothing"]}
        p = check(bad, f)
        assert any("hustle" in x for x in p) and any("Price" in x for x in p) and any("dash" in x for x in p), p
        assert check({k: ["x"] for k in REQUIRED} | {"hooks": ["fine"], "gaps": ["price not given"]}, f) == []
        print("ok")
