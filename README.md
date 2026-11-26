# Portfolio pieces

Four small working demos I use as samples for AI automation work. Each one runs on Claude. They share `llm.py`, which uses the Anthropic API when `ANTHROPIC_API_KEY` is set and otherwise the local `claude` CLI.

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
streamlit run docs-qa/app.py
python doc-workflow/workflow.py doc-workflow/input/coach_jordan.json
python lead-enrichment/enrich.py lead-enrichment/leads.csv
python county-records/pipeline.py county-records/counties/oh_stark.json
```

Running a script with no arguments runs its self-check. The store, coach and agency names are made up for the demos. The six companies in the lead demo are real public sites.

Screenshots are in `screenshots/`. The text under each heading below is what goes on Upwork and Contra.

---

## Help-docs assistant that shows its sources

Skills: Python, Streamlit, Claude API, RAG, Prompt Engineering

Most internal Q&A bots fail for one reason: people can't see where an answer came from, so they stop trusting it. I built this one around that.

You ask a question, and it searches a store's policy docs. The answer cites a source number after every sentence. Next to it, you see the exact passages it used, with your search words highlighted. Ask something the docs don't cover ("Do you ship to Australia?") and it says it couldn't find it instead of making something up. If the model writes an answer without real citations, the app throws the answer away.

Search is BM25, which is fine for a few hundred pages. A bigger document set would get embeddings and a reranker. The retrieval and citation logic have tests.

## Intake form to finished client brief

Skills: Python, Claude API, AI Automation, Workflow Automation, Google Docs

Built for agencies that run the same research on every new client. A coach fills in an intake form, and out comes a formatted brief: who the client is (with the coach's exact words next to what they mean for marketing), pains, objections, voice rules and five ad hooks.

The cleanup step runs in code, not in the model. It strips template example text from the form and leaves the coach's answers word for word. Before anything is saved, the run checks four things: every section is filled, the coach's banned words don't appear, blank answers are listed as "still missing" instead of guessed, and there are no em dashes. If any check fails, there's no document and you get a message saying why.

In the sample run, the coach left pricing blank. The brief flags it instead of inventing a price.

## Lead research from a list of domains

Skills: Python, Web Scraping, Claude API, Lead Generation, Data Enrichment

Give it company domains. It reads each homepage, writes one line on what the company does, scores fit against an ICP from 1 to 5 with the reason, and drafts an opening line based on something actually on their site.

Scores only use what the homepage states, so headcount usually comes back as unknown. That's on purpose: a made-up "250 employees" is worse than a blank. Sites are fetched in parallel. When one blocks scrapers (Gusto did in the sample), it gets its own row saying so and the batch keeps going. It writes a CSV for the CRM and a readable report.

I built versions of this at FrontlineIQ, where I wrote the Python agents behind their prospect research.

## Daily county records pipeline

Skills: Python, Web Scraping, Data Extraction, ETL Pipeline, API Integration

Pulls Stark County, Ohio's published sheriff-sale records every day (bank foreclosures and delinquent-tax sales) from the county's public data server and hands over only what's new or changed since the last run. Raw responses are saved before parsing, so any row can be traced to its source. Each record is keyed on case number plus parcel. A record comes back only if it's new, or if its sale date, status or amounts moved, and the row says exactly what changed.

It fails loudly rather than shipping a bad file: zero records, missing case numbers or a request error all trigger an alert. Rows that look wrong get a note. The first live run found seven cases with 2106 filing dates, which are typos for 2016. A new county on the same kind of platform is one JSON config file. Details are in `county-records/README.md`.
