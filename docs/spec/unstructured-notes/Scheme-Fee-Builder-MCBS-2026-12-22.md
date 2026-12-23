# Scheme Fee Builder — MCBS ingestion ideation (2026-12-22)

**Status:** Ideation only. Non-authoritative. Nothing here is an implementation-driving requirement until promoted into numbered specs (see `00-overview.md`, "Ideation notes").

**Confidentiality:** The source documents examined (a Mastercard MCBS pricing guide and Mastercard billing extracts) are proprietary and must never enter this repository. This note records **structure only**. It deliberately contains no real rates, event names, event descriptions, customer names, ICA numbers or real event IDs. Event IDs shown are placeholders (`2XX1234`, `TXX1234`).

---

## 1. The idea

High-fidelity modelling needs real scheme fee schedules (Mastercard first, Visa later) in the Payment Scheme agent's config. The proprietary inputs cannot ship with Payments Mogul, so the product ships a **toolset** instead. A user who holds the documents can:

1. Load MCBS pricing guides; they are parsed and stored in a **local reference catalogue**.
2. Load their own Mastercard billing files; these show what **really applies** to a practical program and are linked to the reference.
3. Produce a **fee template** for World Builder that populates scheme fee configuration and connects each fee to the in-game intents that trigger it.
4. Import the template into **any world**.

Candidate homes: a standalone utility, or a module of World Builder (`74-world-builder-config-designer.md`).

---

## 2. Source material examined

| Source | What it was | How it was examined |
|---|---|---|
| Pricing guide | "Mastercard Consolidated Billing System — Pricing Guide" for one country, one edition (August 2026), PDF | Text-layer extraction with `pypdf` (already installed), line-level regex probes. About 16 s for the whole document. |
| Billing file | Small sample of billing lines pasted as text | Read as text. Delimiters had been lost (see section 4), so column boundaries are inferred. |

All counts below come from that single guide edition and from heuristic regexes. Treat them as orders of magnitude, not as contract values.

---

## 3. Pricing guide structure

### 3.1 Document level

- 874 pages, A4, about 1.4 MB, about 1.2 million characters of text.
- Machine-generated report (iText producer), so layout is highly regular.
- Text layer present on every page. No OCR needed.
- No bookmarks/outline, not a tagged PDF, not encrypted.
- Every page ends with a footer line `N of <total>`.
- Cover page carries title, country, edition date and a generation timestamp. These identify the edition.

Top-level sections:

| Pages | Section | Content |
|---|---|---|
| 1 | Cover | Title, country, edition date |
| 2–6 | General Information | Purpose; overview; billing process; fee presentation; collection process; billing correction policy; adjustment events; definition of domestic / intra-regional / inter-regional |
| 7–872 | Billing Events by Service ID | The catalogue proper |
| 873–874 | Notices | Proprietary-rights and trademark notices |

Concepts defined in General Information that the model will need:

- Fees are **flat**, **variable** or **tiered**.
- Rates are **quantity-based** (applied to an item count) or **amount-based** (applied to volume; basis points are amount-based).
- Billing frequency is daily, weekly, monthly or quarterly.
- Collection is by account drawdown or through clearing.
- **Adjustment events** follow the convention `2` + service code + `0000`, optionally with a suffix letter that selects the invoice type. They carry waivers and corrections.
- Domestic / intra-regional / inter-regional classification depends on issuer, acquirer and merchant location.

### 3.2 Service sections

- The catalogue is grouped by **service ID**: two alphanumeric characters.
- Each service opens with a heading line `<Service name> - <ID>` followed by a prose description of the service.
- 144 such headings (143 distinct IDs), ordered by ID.

### 3.3 Billing event entry grammar

Each entry has the same shape:

```
<EVENT_ID>    <Event name> <SERVICE_ID>
<description paragraph(s)>
[Tier Event ID <TIER_ID> [(<label>)] rates apply.]
[The minimum charge for this event is <CCY> <amount>.]
[tier table(s)]
[The following rates apply:
 <column header>
 <rate rows>]
```

- 2,383 entries; 2,376 unique event IDs (7 IDs appear twice).
- Event ID: starts with `2`, 6–11 characters, uppercase alphanumeric. Most are 7 (about 60%), then 8 and 9 (about 20% each); a few are 10–11.
- The gap between ID and name is a run of non-breaking spaces. Normalise NBSP to space before matching.
- About half of the descriptions state a billing frequency in prose (monthly and weekly most often, then quarterly, one-time, daily, annual).

### 3.4 Flat rate tables

- Introduced by the literal line `The following rates apply:`; the next line is the column header.
- 1,694 entries have one. Exactly four column layouts occur:

| Column header | Tables | Row shape |
|---|---|---|
| `Issuer Rate` | about 1,016 | issuer country, rate |
| `Customer Rate` | about 377 | customer country, rate |
| `Acquirer Issuer Rate` | about 264 | acquirer region, issuer country, rate |
| `Acquirer Rate` | about 43 | acquirer country/region, rate |

- Cells are separated by runs of three or more spaces.
- A rate cell is `<CCY> <decimal>` or the literal `Variable` (about 196 cells).
- Currency is almost always USD; a small number of rates are in the local currency.
- The two-dimension layout is a matrix: one row per acquirer region (domestic plus the other regions) for the guide's issuer country.

### 3.5 Tier tables

- 550 entries reference a tier event; together they hold 656 tier tables.
- Most have one table. Some have several (one per transaction scope), up to 18 in a single entry.
- Title line: `<Kind> Tier for <scope>:` where kind is one of:
  - `Progressive` (about 308)
  - `Flat` (about 226)
  - `Standard` (about 103)
- Scope is `transactions` or a combination of Domestic / Intra-Region / Inter-Region (7 variants).
- Column header: `Tier   Tier Ending Value   Rate`.
- Rows: `<tier number>   <ending value>   <CCY> <rate>`. The last row of every table has the ending value `Greater than <N>`.
- 247 entries state a minimum charge; 3 state a maximum charge.
- The guide's General Information does **not** define the three tier kinds. Their exact semantics are an open question (section 9).

### 3.6 Entries without a rate

- 141 entries have neither a flat table nor a tier table. They are variable fees or fees described only in prose.
- A handful list exemptions, or define their quantity as the sum of other events using a wildcard pattern over the event ID (product-code positions replaced by `**`). These are best kept as text, not parsed.

### 3.7 Irregularities a parser must handle

- **Wrapped headers:** about 12% of entries (291) wrap the event name, so the service ID lands alone on a later line before the description.
- **Page breaks:** about 37 tables are split by a page footer. Stripping footer lines first makes them contiguous.
- **Duplicate IDs:** 7 event IDs have two entries.
- **Several tables per entry:** both flat and tier tables can repeat within one entry.

### 3.8 Probe patterns (for reproduction)

```
page footer        ^\d+ of \d+$
entry start        ^(2[0-9A-Z]{5,11})\s{3,}(.*)$
service id tail    \s([0-9A-Z]{2})$            (same line, or a standalone later line when wrapped)
service heading    ^.+ - [0-9A-Z]{2}$
flat table intro   ^The following rates apply:$
rate cell          ([A-Z]{3}) (-?[\d,]*\.?\d+)$   |   Variable
tier reference     Tier Event ID (T[0-9A-Z]{5,11})
tier title         ^(Progressive|Flat|Standard) Tier for (.+):$
tier header        ^Tier\s{2,}Tier Ending Value\s{2,}Rate
minimum charge     The minimum charge for this event is ([A-Z]{3}) ([\d,.]+)
```

---

## 4. Billing file structure

The sample had lost its delimiters (tabs flattened to spaces), so it could not be split into columns reliably. The column list below is read from the header row; boundaries are inferred. **A raw delimited export is required** before the billing parser can be specified.

Columns, in order:

1. `id` *
2. `VENDOR` *
3. `DOCUMENT TYPE`
4. `INVOICE NUMBER`
5. `CURRENCY`
6. `BILLING CYCLE DATE`
7. `INVOICE ICA`
8. `ACTIVITY ICA`
9. `BILLABLE ICA`
10. `COLLECTION METHOD`
11. `SERVICE CODE`
12. `SERVICE CODE DESCRIPTION`
13. `PERIOD START DATE`
14. `PERIOD END DATE`
15. `ORIGINAL INVOICE NUMBER`
16. `EVENT ID`
17. `EVENT DESCRIPTION`
18. `AFFILIATE`
19. `UOM`
20. `QUANTITY`
21. `AMOUNT`
22. `RATE`
23. `CHARGE`
24. `TAX CHARGE`
25. `TOTAL CHARGE`
26. `VAT CHARGE`
27. `VAT CURRENCY`
28. `VAT CODE`
29. `VAT RATE`
30. `SBF EXPLANATORY TEXT`
31. `FEE TYPE` *
32. `CATEGORY` *
33. `SUBCATEGORY` *
34. `NOTES` *
35. `Quarter` *
36. `BILLING MONTH` *

Columns marked * look like the holder's own enrichment, not native MCBS fields. This is an inference to confirm against a raw export.

Observed value conventions:

- `UOM` is `Q` (quantity-based) or `A` (amount-based). This matches the guide's two rate bases.
- `SERVICE CODE` is the guide's two-character service ID.
- `DOCUMENT TYPE` had two values, and `COLLECTION METHOD` two values, across the sample.
- Billing cycle dates are `DD/MM/YYYY`; weekly cycles are visible.
- More than one billing currency appears across programs.
- Some numeric cells carry thousands separators.
- Invoice numbers had been damaged into scientific notation by a spreadsheet. The tool must take raw exports.
- The explanatory-text column is free-form and can contain BIN, project and contact references. Treat it as sensitive; do not copy it into templates.

---

## 5. Linking billing lines to the guide

- **Tier event IDs.** Every guide entry ID starts with `2`, but most billing lines carry an ID starting with `T`. These are **tier event IDs**. The guide cites them inside the base event (`Tier Event ID TXX1234 rates apply.`).
  - 488 distinct tier IDs in the guide.
  - 437 map to exactly one base event. In most cases the tier ID is the base ID with the leading `2` replaced by `T`.
  - 51 are shared by several base events (up to 17). A billing line on a shared tier ID is therefore ambiguous as to base event.
  - The catalogue needs an index: tier event ID → base event(s).
- **Sample coverage.** Of 13 distinct event IDs in the sample, 4 matched a guide entry directly, 7 resolved through the tier index and 2 were not in this guide.
- **Country and edition.** The guide is per country and per edition, so codes can match while rates do not. The sample programs' countries were not confirmed against the guide's country, and billed rates were **not** compared with guide rates. The tool must pair billing with the guide for the same country, and ideally the edition in force at the billing date.
- **Rate variants.** One event ID can be billed at several rates, distinguished in the billing description (for example a "Domestic" variant). In the guide these are rows of the acquirer-region matrix. The join key is event ID **plus** that dimension.
- **Blended rates.** For tier events the billing `RATE` is a blended result that changes from cycle to cycle, and for some it is just charge divided by quantity on a fixed charge. The billing file alone cannot recover the schedule; the guide's tier table is required.
- **What each source contributes:**
  - Guide: meaning, rate basis, schedule, tiers, minimum charge, frequency.
  - Billing: which events apply to a program, observed quantity or volume per period, observed charge, share of total cost.

---

## 6. Parsing approach assessment

Approaches considered for the guide:

| Approach | Verdict |
|---|---|
| Deterministic text-layer extraction with a line grammar | **Sufficient for the whole document.** Regular layout, complete text layer. |
| PDF outline / tagged structure | Not available in this document. |
| Table extractors (pdfplumber, Camelot, PyMuPDF tables) | Not needed; tables are recoverable from text lines. |
| Layout-model converters (Docling, Marker, MinerU) | Not needed; heavy and version-sensitive. |
| LLM over retrieved snippets | Not needed for extraction. Possible optional, reviewed step for proposing fee-driver mappings. Sending proprietary text to a hosted model is a licence question. |
| Cloud document services / OCR | Not needed; would send the document off the machine. |

Consequence: the guide can be parsed **in full** into a structured catalogue, not just looked up code by code. `pypdf` was enough for the probe; a faster library is an implementation choice.

Caveat: this holds for the machine-generated pricing guide. Other document families (for example the narrative MCBS manual, or Visa equivalents) need their own probe before assuming the same.

---

## 7. Proposed shape: four artefacts

1. **Reference catalogue.** Parsed guides keyed by scheme, country, edition and event ID. Holds name, service ID, description, rate rows, tier tables, minimum charge, tier event ID, page number, document date and hash. Schema should be scheme-neutral so Visa can be added as another source adapter.
2. **Program fee profile.** Derived from billing files. Per event: observed quantity or volume per period, charge, share of total cost, and the link to the catalogue entry (or an "unresolved" / "ambiguous" marker).
3. **Fee template.** A portable fragment of `fee_sequences` for the scheme's product. It references **named trigger slots and roles**, not a particular world's intent IDs, consistent with the role-based reuse principle in `33-transaction-pipeline.md`.
4. **Import contract.** Bind slots to the target world's intents and roles, merge into the scheme product's pipeline profile, then run the normal validation path.

Supporting outputs: a coverage report (events found, unresolved, ambiguous; share of billed cost covered by mapped fees).

---

## 8. Gaps against current specs

- **Fee drivers** (`40-yaml-config.md`): only `count_cost`, `amount_percentage` and an undefined `formula_ref`. Needed: tiers accumulated over a billing period, minimum and maximum charges.
- **Triggers**: fees fire only on intent IDs or prior fees. Per-card or per-account assessments, fixed periodic fees and one-off fees have no trigger.
- **Intent attributes**: rates depend on domestic versus cross-border, acquirer region and card product. The fee `filter` field is marked "future". Under ADR-0003, pops would have to generate intents carrying those attributes.
- **Intent families**: only purchase and refund exist. Authorisations, chargebacks and similar would be separate families.
- **Billing cadence**: date-policy tokens cover day and month, not weekly or quarterly cycles.
- **Fee taxonomy**: `21-fee-economics.md` is still a stub, yet it is the target every event must map to.
- **World Builder scope**: `74-world-builder-config-designer.md` (`v0_viewer`) is read-first and file-in/file-out. This extension adds persistent storage and authoring and needs its own phase.
- **Stack**: a PDF library and a persistent local store are additions that need an ADR.
- **Validation**: new stable codes would be needed for template import (unbound slot, unknown role, unsupported driver).

---

## 9. Open decisions (with current leaning)

| Decision | Leaning |
|---|---|
| Standalone utility or World Builder module | Module inside the World Builder service, with catalogue and linking also runnable headlessly. Import needs the builder's knowledge of intents and roles. |
| Fidelity: one fee per billed event, or bundles | Keep event-level lines in the template; allow bundling of small ones (for example one fixed scheme overhead per period). |
| Rate source: guide rate or observed billing rate | Carry both; user chooses. Observed rates reflect waivers and adjustments. |
| Events with no in-game trigger yet | Keep as parked lines in the template; report coverage as a share of billed cost. |
| Template confidentiality | Templates contain rates derived from proprietary documents. Keep local by default; ship only synthetic examples and fixtures. |
| Storage location for catalogue and profiles | Outside the repository, user-local. Technology to be decided by ADR. |
| Tier kind semantics (Progressive / Flat / Standard) | Unknown from the guide. Resolve from the MCBS manual or by reconciling against billing data. |
| Handling shared tier event IDs | Unknown. May need the billing description or service code to disambiguate, or modelling at tier-event level. |

---

## 10. Next steps

1. Obtain a raw delimited billing export covering at least one full quarter for one program, plus the guide for that program's country.
2. Classify that program's billed events by driver type (per transaction, share of volume, per card, fixed periodic, one-off) and by share of cost. This shows which schema extensions matter and which events can be bundled or ignored, and gives `21-fee-economics.md` an empirical basis.
3. Draft numbered specs in this order: reference catalogue and guide ingestion; billing ingestion and linking; fee template format; import contract.
4. Amend `40`, `33`, `21`, `50` and `74` for the gaps in section 8, and record ADRs for the PDF library and the local store.

No implementation should start from this note.
