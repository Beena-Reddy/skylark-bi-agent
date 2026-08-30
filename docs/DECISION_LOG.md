# Decision Log — Monday.com Business Intelligence Agent

## The survey that drove everything

Before writing code I profiled both files. Six findings shaped the whole build.

**The two boards cannot be joined on client.** They were masked independently.
Work Orders uses `WOCOMPANY_002` numbered 1–52; Deals uses `COMPANY089` numbered
1–200. Different schemes, so client code is not a key. That leaves deal name —
and deal names are codenames that repeat. "Sasuke" is two unrelated Deals
records: a ₹1.76 crore Mining deal under OWNER_001 and a ₹6.1 lakh Powerline
deal under OWNER_002, plus one Work Order. 45 names appear on more than one
Deals record; 52 of 58 Work Order names match something on Deals.

**61% of Won deals have no value.** 101 of 165. Open deals are 96% populated by
contrast. Answering "what did we close" from the Deals board would understate
reality by roughly two-thirds.

**Deal Stage contradicts Deal Status at scale.** 70 deals marked Won still sit
at "A. Lead Generated"; 19 more sit at "Project Completed", which breaks the
lettered A–O convention the other 16 stages follow. 9 Dead deals sit at
"Proposal Sent".

**Work Orders money is clean.** 145 distinct amounts, GST at exactly 1.18 across
all 169 populated rows, no negatives in order value. 11 negative receivables
(over-billing or credit notes).

**Structural defects in both files.** Work Orders has a blank first row, so the
header is on row 2 — a raw import produces 38 columns named "Column 1" onward.
Four columns are 100% empty. Deals has two rows at index 50 and 179 where header
text was pasted into the data.

**Vocabulary drift.** `BIlled` beside `Billed`. "Dec" beside "December".
Sector vocabularies differ across boards. `Quantities as per PO` mixes 19 units
with bare numbers.

---

## Key assumptions

1. **Deal name is a match key, not an identifier.** Cross-board answers join on
   normalised name and state their confidence. When a name is ambiguous the
   agent returns every candidate rather than picking one. This is the single
   largest assumption in the build; with access to the unmasked data it would be
   replaced by a real foreign key.

2. **Revenue means Work Orders, not Deals.** The system prompt routes all money
   questions to the Work Orders board and explicitly forbids quoting revenue
   from Deals. Four bases are exposed — booked, billed, collected, receivable —
   because in a business with 50.7% of booked value still uninvoiced, treating
   them as one number is the difference between a healthy quarter and a cash
   problem.

3. **Deal Status is authoritative; Deal Stage is advisory.** Status drives
   won/lost. Stage is used only for funnel position, and the disagreement is
   reported when a question touches both.

4. **The Indian financial year, April to March.** "This quarter" resolves
   against it. Amounts are formatted in lakh and crore.

5. **"Tender" is not a sector.** It appears in the sector column on 5 records
   but describes procurement route. It is mapped out of sector breakdowns and
   the exclusion is reported rather than silent.

6. **Quantities are never summed.** 19 incompatible units means a total would be
   meaningless. They are surfaced per record only.

---

## Trade-offs

**Direct GraphQL API over MCP.** The brief allowed either. A thin API client is
deterministic, unit-testable without a running server, and adds no second moving
part to a Streamlit Cloud deployment. The cost is that I gave up MCP's ready-made
tool surface and wrote pagination and retry myself — about 120 lines. With more
time I would expose this agent's own tools *as* an MCP server so other clients
could use them.

**Semantic role mapping over hardcoded columns, and over full LLM introspection.**
monday.com generates column ids at import time, so they differ per account and
cannot be hardcoded even in principle. Asking the model to interpret the schema
on every query would have been more flexible and considerably slower, more
expensive, and non-deterministic. The middle path — fetch the schema live, match
titles to roles with regex — keeps the brief's "no hardcoded data" requirement
while keeping the analytics deterministic. Currently 46 of 46 columns map. If a
title changes, one regex changes.

**Deterministic analytics, model-authored prose.** Numbers never pass through
the language model on their way out of pandas. The model chooses which tool to
call and writes the sentence around the result. This is why the agent cannot
hallucinate a revenue figure: it has no arithmetic to do.

**Bounded agent loop, six rounds.** An unbounded ReAct loop answers more
elaborate questions. It also burns free-tier rate limit and can spin. Six rounds
covers every question I tested; beyond that the agent answers with what it has
and says the answer is partial.

**Streamlit over a React front end.** The deliverable is a testable hosted link
on a six-hour budget, not a design portfolio. Streamlit gets a conversational UI,
a secrets manager and free permanent hosting for a fraction of the code. The cost
is limited layout control — visible in the caveat styling, which needed injected
CSS.

**Gemini free tier over a paid model.** No card, no credit balance, native
function calling. Prompts on the free tier may be used to improve Google's
models, which is acceptable for masked sample data in a hiring exercise and
would not be for live company boards — a real deployment moves to a paid tier.
The provider sits behind an adapter; Groq is a one-line switch.

**Fixing the files before import, but only structurally.** The blank header row
and pasted header rows would have broken the import outright. Everything else —
casing drift, nulls, contradictions — was left intact, because handling it is
what the brief is testing. Pre-cleaning would have been marking my own homework.

---

## How I interpreted "help prepare data for leadership updates"

An executive asking for an update does not want a chat transcript. They want the
five things they would have asked for anyway, assembled in one pass, with an
explicit statement of how far to trust each number.

So the briefing is a single deterministic artifact, not a conversation:

- **Where we stand** — open pipeline, booked, billed, collected.
- **Sector performance** — top three by order value, plus any sector converting
  below 40% on five or more deals, because underperformance is the part nobody
  volunteers.
- **What is at risk** — work orders past their end date and not complete, open
  deals past their expected close date, outstanding receivables, unbilled value.
- **Needs a decision** — generated from the highest-severity data quality
  findings, not from the metrics. If 61% of Won deals have no value, that *is*
  the decision the leadership team needs to make.
- **How much to trust this** — the full audit, in the document rather than
  behind a link.

It is computed, not model-authored, so it is reproducible and quotable in a board
pack. It downloads as markdown for pasting into a deck.

The design decision I would defend hardest: **the confidence section is not
optional and not collapsible**. A founder who reads "Rs 12.67 crore billed"
without reading "only 50.7% of booked value has been invoiced" has been misled by
the interface. Surfacing that is the whole point of putting an agent between a
person and a messy board.

Running against the real data, the briefing currently surfaces ₹8.41 crore of
work orders past their end date, ₹3.63 crore outstanding, and ₹12.30 crore
booked but never invoiced. None of those were questions anyone asked. That is
what the feature is for.

---

## What I would do differently with more time

**Resolve the join properly.** Fuzzy-match on the tuple of name, sector and
value range to produce a confidence-scored link, and surface a review queue for
ambiguous pairs. Right now the agent is honest about the ambiguity but cannot
resolve it.

**Write back to monday.com.** The brief scoped this read-only, but the data
quality findings are directly actionable — 70 deals with a stale stage is a
one-click fix if the agent can propose the update and a human approves it.

**Trend rather than snapshot.** Every figure is current-state. Snapshotting
nightly would let the agent answer "is the pipeline better than last month",
which is the question a founder actually asks.

**Expose the tools as an MCP server**, so the same analytics work from any MCP
client rather than only this UI.

**Push the clarifying-question logic further.** It currently triggers on
ambiguous revenue bases, undefined periods and ambiguous names. It should also
notice when a filter would return a sample too small to be meaningful and say so
before answering.

**Evaluation harness.** Twenty canonical founder questions with expected figures,
run on every change. The unit tests cover the analytics; they do not cover
whether the agent picks the right tool.
