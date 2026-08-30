# Skylark BI

A conversational business intelligence agent that answers founder-level
questions from two monday.com boards — a sales funnel and a work order tracker —
and is honest about how much each answer can be trusted.

```
"How's our pipeline looking for the energy sector this quarter?"

  Renewables has Rs 2.56 crore across 8 open deals, and it is the
  strongest sector on delivery too — 51 work orders, Rs 9.35 crore
  booked, 70.6% completed.

  One thing to weigh: all 8 of those open deals have passed their
  expected close date. And 54 of the 111 Renewables deals are marked
  Won without a deal value recorded, so the won figure is a floor.
```

---

## Setup

### 1. Import the boards

Import these two files into monday.com as separate boards:

| File | Board name | Rows |
|---|---|---|
| `data/IMPORT_Work_Orders.csv` | **Work Orders** | 176 |
| `data/IMPORT_Deals.csv` | **Deals** | 344 |

Use these rather than the original spreadsheets. The Work Orders export has a
blank first row, so the real header sits on row 2 — importing it raw gives you
38 columns named "Column 1" through "Column 38". The Deals export has two rows
where header text was pasted into the data. Both are fixed in the files above,
and nothing else was changed: the inconsistent casing, nulls and contradictions
are still there, because handling them is the agent's job.

On the column mapping screen, set money columns to **Numbers**, dates to
**Date**, and everything else to **Text**. If monday.com refuses a Date column
because the formats are inconsistent, set it to Text — the parser handles both.

### 2. Configure

```bash
cp .env.example .env
```

Fill in four values:

| Key | Where to get it |
|---|---|
| `MONDAY_API_TOKEN` | monday.com → avatar (bottom left) → Developers → My Access Tokens |
| `MONDAY_BOARD_WORK_ORDERS` | The number in the board URL: `/boards/7412998031` |
| `MONDAY_BOARD_DEALS` | Same, for the Deals board |
| `GOOGLE_API_KEY` | https://aistudio.google.com → Get API key (free, no card) |

To use Groq instead, set `LLM_PROVIDER=groq` and `GROQ_API_KEY` from
https://console.groq.com. Both providers are free and neither asks for a card.

Verify the monday.com token before running anything:

```bash
curl -X POST https://api.monday.com/v2 \
  -H "Authorization: $MONDAY_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query": "query { boards (limit: 20) { id name items_count } }"}'
```

`items_count` should read 176 and 344. If either is 0, the import dropped rows.

### 3. Run

```bash
pip install -r requirements.txt
streamlit run app.py
```

### 4. Deploy

Push to GitHub, then at https://share.streamlit.io: **New app** → pick the repo
→ main file `app.py` → **Advanced settings → Secrets** → paste the contents of
`.streamlit/secrets.toml.example` with your real values → Deploy.

Secrets go in that box, never in the repository. `.gitignore` already excludes
`.env` and `.streamlit/secrets.toml`.

---

## Architecture

```
             ┌──────────────────────────────────────────┐
   question  │  app.py — Streamlit chat                 │
  ──────────▶│  renders answer + caveats + tool trace   │
             └────────────────┬─────────────────────────┘
                              │
             ┌────────────────▼─────────────────────────┐
             │  agent.py — bounded tool-calling loop    │
             │  system prompt routes board choice,      │
             │  governs clarifying questions            │
             └───────┬──────────────────────┬───────────┘
                     │                      │
      ┌──────────────▼────────┐   ┌─────────▼──────────────────┐
      │  llm/ — provider      │   │  tools.py — 9 tool schemas │
      │  gemini │ groq        │   │  + safe dispatcher         │
      └───────────────────────┘   └─────────┬──────────────────┘
                                            │
                            ┌───────────────▼─────────────────┐
                            │  analytics.py  briefing.py      │
                            │  quality.py                     │
                            └───────────────┬─────────────────┘
                                            │
                            ┌───────────────▼─────────────────┐
                            │  datasource.py — fetch + cache  │
                            │  schema.py — role mapping       │
                            │  normalize.py — cleaning        │
                            └───────────────┬─────────────────┘
                                            │
                            ┌───────────────▼─────────────────┐
                            │  monday_client.py — GraphQL v2  │
                            │  pagination, retry, rate limits │
                            └─────────────────────────────────┘
```

**`monday_client.py`** — GraphQL API v2 over `httpx`. Cursor pagination through
`items_page`, exponential backoff on 429 and 5xx, and specific messages for the
failures that actually happen (bad token, wrong board id, complexity budget
exhausted). Board structure is read at runtime, never assumed.

**`schema.py`** — maps whatever column titles the board has onto semantic roles
(`sector`, `order_value_ex`, `close_date_expected`). monday.com generates column
ids at import time, so they differ per account and cannot be hardcoded; titles
come from the spreadsheet header and are stable. Rename a column on the board and
you add one regex here rather than touching the analytics. Currently maps 12/12
Deals columns and 34/34 Work Orders columns, with zero unmapped — a test asserts
this, because a column that stops mapping makes a question silently unanswerable.

**`normalize.py`** — the cleaning layer. Dates across seven formats plus Excel
serials, `dayfirst=True` because this is Indian data. Money with `Rs`, `₹`,
commas, lakh/crore shorthand and accounting negatives. Month names where "Dec"
and "December" must mean the same thing. Stage letters split from stage labels.
Sector aliasing. Junk rows detected by content rather than position. Two rules:
never silently drop a row, and record every transformation so the agent can
report it.

**`quality.py`** — recomputes data issues from the live board every load, so a
caveat disappears on its own when someone fixes the underlying data.

**`analytics.py`** — the nine tools, as plain functions returning dicts. Numbers
never pass through the language model on their way out of pandas. Every function
that can be distorted by missing data returns a `caveats` list.

**`agent.py`** — bounded tool-calling loop, six rounds maximum. Bounded rather
than open-ended because free tiers meter requests per minute, and because a
confused model otherwise loops.

**`llm/`** — thin provider adapters behind one interface. Gemini and Groq are
interchangeable via one config value.

---

## Testing

```bash
USE_LOCAL_FIXTURE=1 python -m pytest tests/ -q
```

58 tests, no network required. They run against the real CSV fixtures in `data/`
rather than mocks, so a regression in the cleaning layer surfaces as a wrong
number rather than a passing test.

`USE_LOCAL_FIXTURE` exists for tests and offline UI work only. It defaults to
off and is not present in the deployment secrets template — the deployed app
always queries monday.com.

---

## What the agent knows about the data

The survey behind these rules is in `docs/DECISION_LOG.md`. The headlines:

- **The boards cannot be joined reliably.** They were masked independently:
  Work Orders uses `WOCOMPANY_002` (1–52), Deals uses `COMPANY089` (1–200).
  Client code is unusable as a key. Deal name is the only link, and 45 names
  appear on more than one Deals record. Cross-board answers say so.
- **Revenue comes from Work Orders, never Deals.** 61% of Won deals have no
  value recorded. Work Orders money is clean — GST at exactly 1.18 on all 169
  populated rows.
- **Deal Stage is stale.** 70 deals are marked Won while sitting at an early
  funnel stage. Status is trusted for won/lost, stage only for funnel position.
- **"Tender" is not a sector.** It is a procurement route sitting in the sector
  column on 5 records; including it would corrupt every sector comparison.
- **Quantities are not comparable.** `Quantities as per PO` mixes 19 units
  (HA, KM, TOWERS, MW, SITES…) with bare numbers, so they are never summed.
