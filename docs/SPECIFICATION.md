# Grocery scraper: behavioral specification for a Rust rewrite

Revision: 2026-10-01. Reference implementation: commit
`5653ff0457559402dcfcf37ef45f7abbe557b8f8`.

This document specifies the locally inspected implementation, not the live
behavior of external websites. No live scraping is required to validate a port.
“Compatibility” below means preserving existing data, product identities, output
paths and user-visible behavior. Proposed improvements are explicitly separated
from compatibility requirements. The Python sources and tests remain the oracle
for edge cases; the accompanying `reference-tables.json` freezes their declarative
rules and `acceptance-cases.json` supplies language-neutral examples.

## 1. Scope and boundaries

The system collects Czech grocery promotions from Kupi.cz, keeps store snapshots
and cumulative observations, optionally backfills aggregate historical prices,
produces a price report, and generates a static comparison website with nutrition
information. Four stores and twelve food categories are supported. Produce-only
statements in the existing README are outdated.

The rewrite covers the production pipeline: `run.py`, `scrapers/*.py`,
`merge_discounts.py`, `report.py`, `kupi_history.py`, `backfill_kupi_all.py`,
`nutrition.py`, and `build_site.py`. The root `common.py` is an import shim, not a
second implementation. Research utilities are optional, separately scoped in §10.
The frontend can remain HTML/CSS/JavaScript emitted by Rust; rewriting browser
interaction into Rust or WebAssembly is unnecessary for behavioral parity.

## 2. Operations and filesystem contract

Resolve all data paths relative to the configured project/data root, independent
of process working directory. Existing Python scripts use their own file location.
A Rust executable should accept an explicit root rather than depend on its install
directory. The following subcommand names are a proposed interface; their behavior
is required, their spelling is not an existing CLI contract.

| Proposed operation | Reference | Reads | Writes |
| --- | --- | --- | --- |
| `scrape` | `run.py` | Kupi listings, existing history | four store CSVs, history, merged CSV |
| `scrape --store NAME` | individual store script | same, for one store | its snapshot and history |
| `merge` | `merge_discounts.py` | Lidl, Tesco, Albert, Billa snapshots, in that order | `all_discounts.csv` |
| `report` | `report.py` | `history.csv` | `price_report.csv` |
| `backfill` | `kupi_history.py` | history, existing graph CSV, Kupi graph endpoint | `kupi_price_history.csv` |
| `backfill --resume` | `backfill_kupi_all.py` | same | graph CSV with checkpoints |
| `build` | `build_site.py` | history, graph CSV, nutrition files, image cache, `veg.png` | `site/index.html`, product pages, images |
| `nutrition refresh` | nutrition lookup functions, no current standalone CLI | requested keys, nutrition cache, remote sources | nutrition cache |

Scrape runs stores sequentially: Albert, Billa, Lidl, Tesco, then merges. It does
not run the report or graph backfill. Build uses history, not `all_discounts.csv`.
Build reads cached nutrition only (`fetch_missing=False` for both lookup modes),
but may download missing product images. Root `index.html` is not the build output.
Do not delete stale generated pages during compatibility builds: Python does not.

## 3. Data contracts

### 3.1 Offers

Store snapshots, history and merged output use UTF-8 CSV with a header, comma
delimiter, CSV quoting and these **19 columns in exactly this order**:

```text
store,category,product_id,product_name,canonical_product_name,price,old_price,currency,unit_price,price_per_kg,price_per_piece,loyalty_required,loyalty_program,loyalty_price,discount_label,date_range,url,image_url,scraped_at
```

| Field | Meaning |
| --- | --- |
| store/category | configured Czech store name/category label |
| product_id | opaque Kupi identifier; preserve as string |
| product_name | source title plus source package amount |
| canonical_product_name | canonical comparison key (§5) |
| price | displayed offer price; optional numeric cell |
| old_price | inferred from percentage, not necessarily a directly observed regular price |
| currency | `Kč` |
| unit_price | source reference text, preserved after whitespace cleanup |
| price_per_kg/price_per_piece | normalized prices; empty if unavailable |
| loyalty_required | CSV `True` or `False`; readers accept true/1/yes/y ignoring case/space |
| loyalty_program | configured program only for club offers, otherwise empty |
| loyalty_price | displayed price for club offers, otherwise empty |
| discount_label | percentage, optional loyalty program, original validity text, joined by spaces |
| date_range | ISO start/end joined with ` - `; one date if one endpoint is missing |
| url | leaflet URL preferred, then history link, then category URL |
| image_url | resolved source product image URL |
| scraped_at | Europe/Prague ISO timestamp with seconds and UTC offset |

An empty cell represents missing data, not zero. Preserve existing numeric text
when reading/re-emitting historical rows: identity keys use string values.
Python emits float strings such as `29.9`, not fixed `29.90`, for scraped CSVs;
the report and normalized HTML prices use two decimal places. Unknown legacy
columns are discarded by history/merge normalization. The README's wider CSV
schema is not the actual writer schema.

### 3.2 Aggregate graph history

```text
product_id,canonical_product_name,product_name,observed_date,series,price,currency,unit,store_logo_url,source
```

`series` is `lowest_discount`, `average_discount`, or `regular_price`;
`source=kupi_graph`. These are aggregate daily graph points, not exact store
offers. Never mix them into `history.csv` or infer a store from a logo.

### 3.3 Report

```text
canonical_product_name,best_store,best_price,best_unit,best_date_range,dropped_count,increased_count
```

Missing history produces a header-only report. Best price is formatted with two
decimals; unit is `/kg` or `/ks`. Counts are integers.

### 3.4 Nutrition

`nutrition_cache.json` is an object keyed by canonical product, plus an `exact`
object whose keys are `exact:<raw retail label>`. A representative entry is:

```json
{
  "status": "found",
  "query": "apple",
  "source": "USDA FoodData Central",
  "source_product": "Apples, raw, with skin",
  "values": {"Protein": {"value": 0.26, "unit": "g"}},
  "schema_version": 13
}
```

Statuses include `found`, `not_found`, `error`, and legacy exact-cache
`not_found_exact`. Optional fields: `updated_at`, `source_url`, `provenance`,
`nutridata_curated`, `error`, and source-specific metadata. Preserve provenance
and units. Nutrients are per 100 g; missing is distinct from measured zero.
Cache reads tolerate missing, unreadable, invalid JSON or non-object files as
empty. Writes use UTF-8 indented JSON and a temporary file renamed over the cache.

Curated input is `nutridata_nonproduce_nutrition.json`, keyed by canonical name.
Accept only records with `status=ok` and at least one numeric nutrient. Map
`energy_kj`, `carbohydrates_g`, `fats_g`, `proteins_g`, `fiber_g`, `sugar_g`,
`sodium_mg` to Energy, Carbs, Fat, Protein, Fiber, Sugars, Sodium respectively.
Retain source name/URL and `exact_match` versus `category_proxy`; set
`nutridata_curated=true`. The other NutriData JSON files are research artifacts,
not automatically loaded production inputs.

## 4. Kupi scraping

Store configurations and category label/slug pairs are frozen in
`reference-tables.json`. Category URL is
`https://www.kupi.cz/slevy/<category slug>/<store slug>`.

1. GET pages with browser-like User-Agent and Czech Accept-Language, timeout 20 s.
   Page 1 uses the base URL; pages 2–15 append `page=N` using `?` or `&`.
2. Build a product lookup from `.product--wrap[data-product-id]`. Title comes
   from `.product_name h2 a[title]`; amount from `.product_name h2 .nowrap`.
   Resolve name/image links against `https://www.kupi.cz`. Images prefer
   `data-src` over `src`.
3. Parse `.discount_row[data-product][data-discount]`. Match the configured
   store as a case-insensitive substring of `.discounts_shop_name a` text.
   Deduplicate `(product_id, discount_id)` across pages within one category.
4. Read `.discount_price_value`, `.discount_percentage`, `.price_per_unit`,
   `.discount_amount`, `.discounts_validity`. Unit reference falls back to
   amount text with leading `/` stripped. Missing product name falls back to ID.
   Loyalty is detected by the exact substring `Platí pro členy klubu`.
5. Price parser takes the first decimal number directly followed by `Kč`,
   accepting comma or dot decimal. Whitespace cleanup replaces NBSP and collapses
   whitespace. Discount percentage accepts a leading hyphen or en dash.
   Infer old price as `round(price/(1-percent/100), 2)`; missing/zero inputs or
   percentage ≥100 give missing old price.
6. Stop on a page with no unseen matching discounts. Failure on page 1 fails
   that category; failure on a later page retains previously collected pages.
7. Fetch all categories for a store, continuing after category request failures.
   If no rows result, preserve the previous snapshot and do not modify history.
   If some rows result, replace the snapshot with those rows—even when another
   category failed. Deduplicate the store snapshot using the merge key in §6,
   with the last row for a key winning. Then append history.

No automatic retries or concurrent requests exist in the production scraper.
Transient errors may therefore yield a partial nonempty snapshot; see §12.

### Validity parsing

Use Europe/Prague's current date. Numeric Czech dates and Czech month names are
supported (month-name table in the registry). Infer the current year; if a parsed
date is more than 180 days before today, advance it to next year.
`dnes končí` gives missing start/today end; `zítra končí` gives today/tomorrow;
`platí do` gives today/parsed end. A spaced hyphen/en-dash range parses both
endpoints; otherwise start defaults to today and end is parsed from the text.
Invalid recognized calendar dates can currently raise an error; unrecognized
text returns an empty endpoint. This distinction needs an explicit decision
before adopting a more forgiving parser.

## 5. Product identity and units

### Canonicalization

Lowercase, Unicode NFKD-normalize and remove combining accents; remove numeric
quantities with kg/g/ks/ml/l units; replace non-ASCII letters/digits/spaces with
spaces. Apply the canonical-word, descriptor and store-word registries.
Preserve first occurrence order while deduplicating canonical words.

If `kompot` is a token, join all nonnumeric tokens with underscores immediately
(including brand/store tokens). Otherwise skip store tokens and numeric tokens.
If no canonical words match, join remaining non-store, nonnumeric tokens. With
recognized produce words, other unrecognized words generally disappear.

Special cases: cherry and keříková tomatoes → `rajcata_cherry`; watermelon →
`meloun_vodni`; red cabbage → `zeli_cervene`; red pepper → `paprika_cervena`;
white pepper → `paprika`. Avocado sauce/marinade/dressing/dip stems retain a
separate prepared-food key. Fresh avocado keys distinguish ordinary, bio,
ready-to-eat and bio ready-to-eat variants using the source substring rules.
See acceptance examples and the source for the exact avocado signals.

The site recanonicalizes raw names even when a stored canonical column differs.
The report uses the stored column. Do not silently unify these two behaviors.

### Unit normalization

For a source reference `P Kč / Q U`, default omitted Q to 1:
kg → P/Q; g → P*1000/Q; ks → P/Q. Reject zero quantity; round to two decimals.
In scraping, a positive **trailing** package g/kg weight overrides source kg
price if missing or different from calculated package price by more than 0.2.
An override clears the piece price. A matching source price stays unchanged.

Site normalization has two layers:

* `normalized_offer_value`: any bounded g/kg quantity in the name, not just
  trailing, takes precedence; divide the supplied regular/loyalty price by that
  weight and return /kg. Otherwise use the next rule.
* `normalized`: stored /kg first, then stored /ks, then trailing name l/ml
  volume, then source l/ml reference, then generic price. Generic fallback is
  /kg if a kg quantity appears in the name, otherwise /ks; it does not divide
  by that kg quantity. Missing price gives no value/unit.

For name volume, price per litre is total price divided by litres. For source
volume reference, divide the **reference price** by reference litres (never the
pack total by reference litres). The report only checks stored kg then piece
price; it does not implement the site's volume or weight fallback.

Keep units explicit in Rust types. Historical/report behavior sometimes compares
mixed units numerically; correcting that is a separate behavior change (§12).
Python uses binary floating point and ties-to-even `round`; a decimal-money
implementation must pass boundary parity cases rather than assume identical
rounding. Sorting historical price strings is lexicographic, not numeric.

## 6. Persistence and identity keys

| Context | Key | Winner/order |
| --- | --- | --- |
| listing pagination | product ID, discount ID | first unseen within category |
| snapshot / merge | store, category, product ID, price, unit_price, date_range, URL | snapshot last; merge first |
| history | store, category, product ID, date_range, price, unit_price, full scraped_at | existing unless new row supplies previously missing image |
| graph | all graph columns except source | latest insertion for exact string key |

History converts known fields to strings, keeps previous observations and adds
new keys. An image backfill replaces the **whole** matching row, not just the
image field. Sort history by store/date_range/product_name/price. Repeated daily
scrapes are preserved; even two different timestamps on the same day are distinct.
The current history algorithm does not clean up preexisting duplicate rows.

Merge reads all four snapshots; a missing input raises an error. Discard unknown
columns, deduplicate by the key above and sort by canonical name/store/date
range/product name/price. No scraped timestamp participates in merge identity.

## 7. Aggregate history and report

Graph request: POST `https://www.kupi.cz/graph`, form field `graph[product]`,
20 s timeout. Select the latest lexical scraped timestamp representative of
every nonempty observed product ID. Parse the JSON value following
`var graph_data = `; missing/malformed payload yields no points. Parse embedded
point strings `[timestamp_ms, numeric_price, logo_url]` from `low`, `avg`, `bef`
in that order. Convert milliseconds to a calendar date in Europe/Prague.
Retain raw graph unit and logo text; normal backfill recanonicalizes product names.

Normal backfill merges existing rows, skips failed requests and delays 0.15 s
after successful requests. Sort graph output by canonical name/date/series.
Resume mode skips IDs having any existing graph row, checkpoints every 100
successful fetches and delays after failures too. It uses the stored canonical
column (or empty), unlike normal backfill. IDs returning zero rows cannot be
recognized as done after restart because no durable completion marker exists.

An active offer has end ≥ today and start ≤ today+14 days, with inclusive bounds.
Missing/malformed end is retained unconditionally; missing/malformed start does
not prevent retention when the end is valid. This includes soon-to-start offers.
Single ISO date means the same start/end. Split ranges only on literal ` - `.
Site/report use the host's `date.today()`, unlike Prague-aware scrape dates.

Report baseline is the latest scrape calendar day strictly before today,
globally across all stores. For that day, choose the lowest raw package price
for each `(store, product_id)`. Current rows are all active history rows, without
the site's presentation deduplication. Group by stored canonical column. Best
offer is the numeric minimum of stored kg-or-piece values; first wins ties.
For each current row compare raw package price to baseline: absolute delta
<0.005 is unchanged; otherwise dropped/increased. Percentage is delta/previous
*100, unless previous=0; no baseline gives unchanged with missing delta/percent.
Counts count rows, so repeat observations may contribute repeatedly.

## 8. Nutrition lookup and cache policy

Generic pipeline: curated NutriData first; otherwise resolve query from exact
aliases, then first ordered substring alias, then key with underscores replaced
by spaces. Explicit unsupported salad mixes and any `kompot_` key produce a
definitive miss without requests.

USDA search is primary: query with `raw` appended if absent, data type
`SR Legacy,Foundation`, page size 50, timeout 15 s, API key from `USDA_API_KEY`
or `DEMO_KEY`. Candidate must contain `raw`, reject processed-food markers and
match query tokens, excluding raw/colour/sweet/flesh/generic mushroom tokens.
Ignore query tokens of length ≤2 and the registered optional terms. Each other
token must match a substring, its trailing-s-stripped form, or its first five
letters when its length is >4. Further gates distinguish grape fruit/leaves, sweet potato, lemon
juice, strawberry preparations, pepper colours and mushroom types. Prefer
matching grape fruit, then greatest mapped nutrient count; first wins ties.

USDA Vitamin A IU is ignored; direct RAE is used. Map nutrient labels using the
ordered registry. Calories supplied in kJ are divided by 4.184 and rounded.
Open Food Facts extraction uses only recognized `_100g` fields, nonnegative
values, two-decimal rounding and source unit when present.

If USDA fails to yield a profile, search Open Food Facts, page size 20, timeout
15 s. Reject processed markers, require query match, choose greatest extracted
nutrient count. After an OFF failure/miss, retry USDA; after an OFF success with
an alias query or fewer than five nonzero micronutrient labels, retry USDA too.
Any successful USDA second pass replaces the whole OFF profile. Never blend
branded macros with a generic USDA profile. Repeated USDA calls are existing
behavior, not a requirement for a new optimized transport implementation if
observable lookup outcomes remain equivalent under fixed responses.

Generic cache version is 13. Reuse found/definitive misses only when version,
query and candidate validity agree. Refresh transient errors, old version,
Vitamin A IU, query mismatch, processed/unrelated OFF/USDA candidates, and old
`Open Food Facts + USDA FoodData Central` entries. Curated entries are frozen.
`fetch_missing=False` performs no remote nutrition requests and no refresh.
Curated overlays are returned in memory; they are saved only if a lookup also
changes the cache. Preserve that distinction when comparing file outputs.

Exact pipeline: first curated records whose source name equals the raw label
case-insensitively, then OFF search requiring case-insensitive equality or the
entire label as a substring of product name. No generic fallback. OFF success
has `provenance=exact_match`, source product and product API URL. A curated exact
hit returns its existing provenance unchanged. Exact cache reuses found/misses
without generic version/query checks, unless entry contains an error. Errors
are retryable. The nested namespace is distinct from generic product keys.

## 9. Static website contract

### Build model

Parse timestamps as ISO, convert aware values to UTC for comparison, accept
legacy naive forms, and use minimum datetime when invalid. Track store count
from all history. Summary last run is greatest scraped date substring. Empty
states distinguish missing history, empty history, and no active offers.

For active rows apply loyalty price if required and available. Collapse by
`(recanonicalized product, category, store, product ID or raw name, normalized
value as string, unit)` retaining latest timestamp. **Date range and URL are not
in this first key**: a newer same-price observation can replace an older window.
Then collapse visually identical lines using product/category/store/value/unit/
date_range, again retaining newest timestamp. Preserve differing prices from
one store and keep price/date lines aligned by unique offer-line IDs.

Canonical detail pages cover active product groups. Exact pages cover all
nonempty raw names in history, even expired offers, taking latest per label/store.
Slug lowercases, preserves Unicode alphanumerics/underscores, converts each
whitespace character to underscore, removes other punctuation, strips outer
underscores, defaults to `product`. If a label appears in several stores, suffix
`__<store slug>`; otherwise use its base slug. Paths:

```text
site/index.html
site/products/<canonical>.html
site/products/exact/<label slug>[__<store slug>].html
site/img/<product ID><source extension>
```

Exact nutrition is selected by the base raw-label slug even for store-suffixed
pages. Canonical pages show normalized prices to two decimals with units; exact
pages show the latest raw/loyalty package price without appended unit. Preserve
source URLs, explicit category-average/exact-entry labels, and the unavailable
state rather than substituting generic nutrition on an exact page.

### Images, nutrition display and trends

Missing URLs or no-image/no_image/no_img/placeholder markers use `img/veg.png`.
New images are fetched with 20 s timeout, scaled without cropping to fit 220×220,
centered on white, encoded RGB JPEG quality 90; source extension is retained even
if its bytes become JPEG. Failures use fallback. Existing images are not downloaded
again, though `cache_image` can re-encode them. Temporary raw files are removed.
Product nutrition display and ranking are suppressed if the selected source
image is missing/placeholder, even when nutrition exists; this is current behavior.

Nutrition groups: calories/macros, vitamins, minerals. Zero values display a dash;
missing omega-3/6 get zero placeholders in the macro view. Modes are raw, percent
RDA and axis. Use reference RDA table, convert compatible g/mg/µg units, reject
Vitamin A IU comparison. Percent RDA is rounded integer; axis clamps 0–100.
The display percentage helper does not reject every unknown unit: it applies
its listed conversions then calculates a percentage. Ranking's RDA-in-unit
helper is stricter and returns missing for unsupported unit combinations.
Omega values without RDA scale relative to greatest omega value on that page.
These are application reference values, not personalized dietary advice.

Trends use daily local minima per canonical product and unit from all history,
including expired offers. Graph context uses only lowest_discount, valid dates
≤ today, and recognized units `1 kg`, `100 g`, `1 ks`, `1 pc`, `1 piece`.
Keep minimum graph value per day; local value overrides graph value that day.
Choose kg trend if active kg offers exist, otherwise ks; litre-only products do
not currently get a trend. Never mix kg and piece prices in a sparkline.

### Browser behavior

Preserve these interactions; rendered HTML need not be byte-identical:

* Light/Dark/System theme persists as `grocery-theme`; system follows OS.
* Dashboard defaults to the produce category when present; all-category selection
  is available. Search ignores case/accents; category filters individual lines.
* Store legend click isolates a store; clicking that sole store again restores
  all stores. Price/date
  lines must stay paired when a store has multiple offers.
* Nutrition-only hides products without displayed nutrition. Hide irrelevant
  changes dimmed unmatched offers into hidden ones. Sorting remains functional.
* Fourteen date cells from build-day today are visible, week gaps at Monday.
  Date selection supports range/single-date controls and drag interaction.
* `grocery-filters` stores hiddenStores, category, search, hideIrrelevant,
  nutritionOnly, rankingVisible, rankingCategory, rankingNutrient,
  rangeStartOffset and rangeEndOffset. Offsets restore relative to build-day today.
* Ranking shows top ten lowest costs for 100% reference intake. Nutrient amount
  per basis is value-per-100g × factor: kg factor 10, piece factor weight/100.
  Cost is normalized basis price × RDA / nutrient amount. Include positive prices
  and positive nutrient amounts with compatible RDA; omit litre offers and pieces
  lacking explicit or registered estimated edible weight. Mark estimates `~Ng`.
  Respect search/category; store/date exclusions apply when hide irrelevant is on,
  otherwise they are dimmed. Use exact retail label for ranking display.
* Canonical pages offer previous/next navigation, raw-label links, current
  discounts and display-only date squares. Store chips/price clicks toggle store
  state, but store chips/date squares remain fully visible. Exact pages show
  provenance or “Nutrition data unavailable — no exact manufacturer label found.”
* Nutrition mode persists as `grocery-nutrition-mode`, default axis.
* At 900 px the full timeline fits; at 390 px controls share one row and table
  scrolls horizontally without clipping timeline. Browser tests must report no
  console/page errors.

Escape all source-derived HTML and attributes; embedded JSON must escape `</`
to prevent closing a script element. Relative links and nested image paths must
work when hosted under a GitHub Pages subpath.

## 10. Optional research tooling

`retailer_manufacturer_nutrition.py` discovers at most 20 same-domain candidate
links per configured retailer/manufacturer search, parses Product JSON-LD name
(heading/title fallback) and nutrition-table rows, and accepts candidates through
its distinctive-token/optional-brand gate. It is not called by production build.

`nutrition_source_harness.py` tries validated 8/12/13/14-digit EAN against OFF v2
first, then supplied retailer/manufacturer URLs in order. Require source identity
and parsed nonnegative values. Short labels require every meaningful token;
longer labels allow one missing token, with optional brand substring gating.
Returns cache-ready exact provenance or deterministic not_found. Weight helpers
exist but these acceptance gates do not actually enforce weight equality.

`dairy_research.py`, `health_research.py`, `all_products_research.py` use
`hermes_tools.web_search` and Ferpotravina matching, not declared core dependencies.
`nd_run_*` and hidden `.nd_*` batches depend on an injected `js()` browser executor,
authenticated NutriData browser state, and hard-coded former `/home/arch` paths.
Port curated output files, not those machine paths. A Rust research subsystem
needs separately chosen search/auth adapters; do not add it to the minimum port.

## 11. Rust implementation and validation plan

Suggested boundaries: typed offer/graph/nutrition models; pure normalization and
identity rules; CSV/JSON repositories; Kupi listing/graph clients; nutrition
adapters; report calculator; site view models and templates. Inject clock,
timezone, root, HTTP transport and delays. Keep ordered rule tables ordered;
HashMap iteration must not change first-match/tie outcomes. A decimal type is
reasonable for money only after differential rounding validation.

Deliver in stages:

1. Load existing CSV/JSON without data loss; implement registries, dates, names,
   units and keys. Pass `acceptance-cases.json` and common-module regressions.
2. Port listing parsing and persistence with captured HTML/mocked HTTP, including
   pagination, duplicates, empty responses and partial failures.
3. Port graph parsing/backfill and report; compare normalized CSV records against
   Python on fixed clocks and identical response fixtures.
4. Port nutrition cache and lookup policies using mocked USDA/OFF responses.
   Verify no requests in cached-only mode, source priorities and exact boundaries.
5. Generate site view models, reuse/port templates and browser JS; run browser
   interaction tests against Rust-generated fixture output.

Existing test inventory is in `reference-tables.json`. Map every existing test
to a Rust assertion or retained browser test; do not require the Python runtime
for the final Rust pipeline. Additional parity cases needed: pagination cap and
later-page failure, partial category replacement, two same-day timestamps,
string-sort and rounding boundaries, new-year/DST conversion, graph checkpoints,
same-label multi-store slug links, missing images suppressing nutrition, and
malformed/missing file behavior.

Use a frozen test date and small local fixtures; run neither live scrapers nor
build against production files during validation. Full-file output comparison
must normalize CSV line endings and optional JSON formatting, but not keys,
dates, prices, source identities or units. For HTML compare behavior/DOM and
links; image validation checks decoded dimensions/padding, not JPEG byte parity.
External site markup/API changes require fresh fixtures before declaring parity.

## 12. Known mismatches and decisions for the rewrite

These are observed limitations, not fixes made by this specification:

| Issue | Compatibility behavior / possible later change |
| --- | --- |
| README omits Billa/categories and has obsolete schema/history key | use code contracts above; update descriptive documentation |
| refresh workflow says it refreshes nutrition | build uses cached-only lookups; expose explicit refresh operation |
| refresh workflow repeats the checkout `with` mapping | review workflow validity during deployment migration |
| partial category success replaces whole snapshot | preserve initially; consider per-category atomic replacement later |
| host date vs Prague scrape clock, UTC day grouping of aware timestamps | preserve documented distinction or choose one timezone with reviewed migration |
| mixed-unit best-price/report comparisons | preserve initially; introduce unit-specific winners separately |
| image availability gates nutrition | preserve initially; decouple only as an intentional UI behavior change |
| exact lookup accepts full-label substring and curated category proxies | preserve provenance; stricter SKU/EAN policy is a separate change |
| Czech table aliases with ASCII-only research normalization | some accented alias matches may fail; freeze test behavior before fixing |
| slug collisions and stale pages | no collision resolution/cleanup currently; add with URL migration plan |
| malformed recognized dates, invalid numeric values | failure policies differ by function; introduce stricter typed validation explicitly |
| cache_image can re-encode existing JPEGs | avoid accidental asset churn when deciding image cache parity |

## 13. Deployment and inspection evidence

Current CI locks dependencies with uv, runs unittest including Chromium tests,
and builds `site/` for Pages on main pushes. Refresh is scheduled hourly in UTC
but gates to hour 06 Europe/Prague; manual dispatch bypasses the time gate. It
scrapes/builds and commits snapshots, merged/history CSV, nutrition cache and
images; graph backfill and report are not part of that workflow.

This specification was derived from source, test assertions and workflow files.
The full suite was attempted with `uv run --offline python -m unittest discover
-s tests -v`, but environment setup failed because locked Playwright 1.62.0 was
not cached. Consequently this revision does not claim a passing runtime suite.
The machine-readable examples are extracted from literal existing assertions;
registry snapshots are extracted from source syntax without executing network
or build code. No production data files were refreshed.

## 14. Source and test map

| Contract | Source | Regression evidence |
| --- | --- | --- |
| listing parsing, names, units, dates, CSV keys | [scrapers/common.py](../scrapers/common.py) | [test_common.py](../tests/test_common.py) |
| store metadata | [scrapers/](../scrapers/) | store-brand/category tests in test_common |
| graph parsing and backfill | [kupi_history.py](../kupi_history.py), [resume backfill](../backfill_kupi_all.py) | [test_kupi_history.py](../tests/test_kupi_history.py) |
| report | [report.py](../report.py) | [test_report.py](../tests/test_report.py) |
| generic/exact cache lookups | [nutrition.py](../nutrition.py) | [test_nutrition.py](../tests/test_nutrition.py) |
| view models, routes, rendering | [build_site.py](../build_site.py) | [test_build_site.py](../tests/test_build_site.py) |
| interactive behavior | inline scripts in build_site.py | [test_frontend.py](../tests/test_frontend.py) |
| research candidate discovery | [retailer collector](../retailer_manufacturer_nutrition.py) | [collector tests](../tests/test_retailer_manufacturer_nutrition.py) |
| research EAN/page identity | [nutrition_source_harness.py](../nutrition_source_harness.py) | [harness tests](../tests/test_nutrition_source_harness.py) |

Supporting files: [reference tables and full test inventory](reference-tables.json),
[language-neutral acceptance examples](acceptance-cases.json).
