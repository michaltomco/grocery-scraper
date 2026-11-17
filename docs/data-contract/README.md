# Grocery data contract v1 — draft

Purpose: give the replacement website one category vocabulary and trustworthy
comparison groups across retailers. This is a proposed contract and acceptance
specification, not an implemented importer, classifier or new website.

The old website is a prototype, not the compatibility target. Preserve its raw
observations and useful history; rebuild classification and presentation from
those observations. Existing local prototype changes remain unpublished.

## Browsing and comparison

Use the same internal category IDs for every shop. Start with two browsing levels
from `taxonomy.v1.json`, with Czech display labels and stable language-independent
IDs. Show only populated categories. A parent filter includes its descendants.

Product families provide the rows inside a category. For example, under
Ovoce a zelenina → Ovoce, show Jablka, Hrušky and Jahody, with shops as columns.
Within a row, comparable offers share a comparison profile and verified unit.
Each cell shows normalized price, pack size, dates, and coupon/membership status.
Missing offers remain missing; they do not mean zero price or out of stock.
A cheapest-price highlight only considers offers eligible for the selected store,
date and membership/coupon settings. Unknown eligibility is excluded from that
highlight but may be shown separately. Explicitly show partial/stale source coverage.

Suggested default: remember the visitor's last category; otherwise show all food
with category summaries rather than silently hiding everything outside produce.
Use form, organic status, retailer, coupon and membership as separate filters.
Non-food remains in raw data but outside this food taxonomy; household and pet
catalogues can be added later without forcing them into a food category.

## Separate concepts

| Record | Meaning | Identity |
| --- | --- | --- |
| CollectionRun | One source capture/import attempt and its coverage | Unique run ID |
| SourceRecord | Immutable original payload/text with evidence pointers | Source + run + record locator |
| RetailProduct | Retailer's exact product/pack, when distinguishable | Internal ID; retailer SKU/GTIN when verified |
| ProductFamily | Comparable kind of food, such as apple or apple juice | Controlled family ID |
| Classification | Versioned category, form, attributes and reasons | Product/observation + classification version |
| ComparisonProfile | Which characteristics must agree for price comparison | Controlled, versioned profile ID |
| Offer | Price/promotion and eligibility, potentially covering many products | Internal offer ID; verified source promotion ID when available |
| OfferObservation | What was seen about an offer at a particular time | Offer + source record |
| SourceCategoryMembership | Original retailer paths and their provenance | Source record/product + source category ID/path |

A category is classification metadata, not an offer identifier. Correcting a
category must not create another discount or erase price history. Keep separate
retailer products separate even when they share a comparison profile.

## Core fields and rules

### CollectionRun and SourceRecord

- `run_id`, `source_id`, `retailer_id`, `started_at`, `finished_at`: UTC timestamps
  with timezone; source-specific original timestamps may also be retained.
- `status`: running, finished, interrupted or failed.
- `coverage`: observed count, expected count (nullable), expected-count meaning,
  completed sections, missing sections, and independent-verification flag.
- `collector_version` and source app/version when available.
- Source record: `raw_name`, original payload or private artifact reference,
  original category paths, observed time, stable source ID if present, and quality
  findings. Keep XML/OCR evidence references rather than account credentials.
- Field provenance records `source_record_id`, extraction method (structured text,
  API, OCR, derived or reviewed), and relevant evidence locator. Confidence alone
  is not proof. A corrected interpretation never overwrites original evidence.

Coverage and record validity are independent: a partial run can contain valid
individual offers; a complete list can contain unusable prices or descriptions.

### Product and classification

- `retail_product_id`, `retailer_id`, `source_product_id` (nullable),
  `gtin` (nullable), raw name and brand/variant when actually known.
- `product_family_id`, `category_id`, `form`, `preparation`, verified attributes,
  `classification_version`, `classification_method`, and evidence/reason.
- `form` is a consumer-facing product state, independent of storage temperature.
  Store temperature separately when known. Frozen and fresh fruit remain in the
  same browsing category and different comparison profiles.
- Pack information: decimal quantity + unit, pack count, and basis (net, drained,
  or unknown). An amount found in a conflicting description is not trusted.
- `comparison_profile_id` is nullable. A known category does not establish that a
  product is safe to compare with every other product in that category.
- Attributes such as organic or gluten-free are true/false/unknown; omission is
  unknown. Plant-based products browse by function, with their plant-based
  attribute retained. Plant drinks belong under drinks; peanut butter is a nut
  spread, not dairy butter.

Comparison profiles specify their required equality fields and permitted units.
For example, fresh whole apples can be compared across brands/pack sizes per kg;
frozen strawberries use a different profile. Yogurt profiles distinguish dairy
from plant base and plain from flavoured products, with fat/sweetening variants
separated where material. Unsupported variant details leave the profile unresolved.
Gala and Golden Delicious may share the broad apple comparison row while retaining
variety labels and a visitor-controlled variety filter. This is comparison of
alternatives, not a claim of identical SKUs. Organic status remains visible and
can restrict comparison rather than being silently discarded.

### Offer

- `offer_id`, `retailer_id`, optional `retail_product_id`, and source identity basis.
- `kind`: product_price, percentage_discount, amount_discount or multibuy.
- `scope_kind`: product, explicit_product_set, category, brand or basket.
  Broader discounts have explicit eligibility/scope rules; they are not fake SKUs.
- `price`: decimal amount represented as a string + ISO currency (`CZK`).
  Ordinary and member prices can be separate price options on the same promotion
  when source identity is established; otherwise retain distinct observations.
- `original_price` and discount amounts/percentages retain their evidence. Never
  fabricate a product price from a basket discount or a rounded percentage.
- `unit_price`: decimal amount + currency + reference unit (kg, l, piece) and
  basis/evidence. Compute only from compatible, verified quantity information.
  Multipacks use verified pack count; drained and net quantities are not equivalent.
  No assumed kg↔l conversion, and no comparison of price/kg with price/l.
- Inclusive `valid_from`/`valid_to` dates (nullable) in retailer-local date context;
  `observed_at` and freshness are separate. Unknown dates are not invented.
- `is_coupon`, `membership_required`, `activation_required`: boolean or null.
  Coupon source, membership eligibility and activation are different facts.
- `coupon_active`: boolean or null, captured at an observation time and account
  scope; never a global product fact. Collection must not activate or redeem.
- Store IDs/formats, minimum spend, required quantity, point cost, usage limits,
  exclusions, combinability and raw terms. Unknown combinability remains unknown;
  do not stack discounts or compute an effective price without sufficient evidence.
- Duplicate coupon instances retain separate instance references. If the app
  exposes only list positions, identify the copy within that run; never pretend
  those positions are stable identifiers across future runs.
- `audience`: public, account_scoped or unknown, plus publication review state.
  Authentication alone does not prove personalization. Account-specific activation
  state and private capture evidence are not public website fields.

## Classification decision order

1. Use verified product type/form from structured attributes or unambiguous text.
   Product type takes precedence over ingredient/flavour words.
2. Map specific source category IDs through a versioned source-to-internal mapping.
3. Use broad source categories as supporting evidence; preserve contradictions.
4. Resolve ambiguous products through review. Allow `unclassified` or an unresolved
   comparison profile rather than forcing a confident-looking match.

Retailer navigation is not authoritative: Tesco places fresh juice below produce;
Kupi observations have placed peanut butter below dairy. Promotional collections
such as Top výběr become campaign metadata, and Kupóny is an offer section.
“Zdravá výživa” does not establish a product type or a verified health property.
A broad path such as Trvanlivé must be split using product-level evidence; it
cannot map every member to one narrow category. Preserve many source memberships
while assigning one primary internal browsing category per product/version.

Classification must precede name simplification for comparison. The existing
ingredient-word canonicalizer cannot generate v1 product identities. Examples:
Džus jablko → apple juice, Jogurt jahoda → fruit yogurt, and Smoothie jahoda banán
→ smoothie. Fruit ingredients never make these fresh-fruit products. Nutrition
matches also use type/form and retain exact-match versus proxy provenance.

## Collector adapters

| Existing source | Importable evidence | Gaps to preserve |
| --- | --- | --- |
| Prototype CSV sources | Names, prices, dates, loyalty, source categories; is_coupon when supplied | Legacy coupon status unknown; grouping/categories require reclassification |
| Tesco Android Offers | Names, terms, packs, formats, categories and category IDs; verified prices | Synthetic lab IDs include price/date and are not stable product IDs; unresolved prices remain null |
| Lidl Android | Product-associated prices, labels, packs; some OCR dates/original prices | Partial coverage, missing categories and uncertain image-derived fields |
| BILLA Android | Coupon instances, raw terms, point costs, discount scope and eligible-product names | Artwork prices unverified; Panko description conflicts; no food taxonomy exposed |

An app's category IDs are source IDs, not global IDs. Preserve source paths and
observed/inherited membership provenance. Do not materialize BILLA's 81 eligible
product names as individually priced offers. An adapter must mark confirmed
coupon records `is_coupon=true`, rather than deriving it from membership.

## Publication projections

The frontend consumes derived, validated views rather than collector-specific CSV:

- Category tree: internal IDs, parents, translated labels and populated counts.
- Comparison view: category/family/profile rows, eligible offers by retailer,
  normalized unit prices, labels, dates and coverage/freshness indicators.
- Offer detail: exact pack, raw terms, source, restrictions and verification state.

Retain raw data and history when rebuilding these views. Taxonomy migrations keep
old IDs as redirects/aliases where meanings agree; changed meanings receive new
IDs. Reclassification can update current views without rewriting historical
source claims. Product matching and offer identity have separate confidence and
review state; a shared category/family never proves the same product or coupon.

## Acceptance and delivery order

`comparison-profiles.v1.json` defines example comparison constraints.
`classification-cases.v1.json` defines expected outcomes under stated fixture
evidence. It is not a list of facts inferable from product names alone. Important
boundaries include fresh/frozen/dried fruit, juice, yogurt, smoothies, nut butter,
plant drinks and broad coupon scopes. Matching across shops must include positive
same-group cases and negative “looks similar” cases.

1. Agree the draft categories and comparison rules using real product examples.
2. Build adapters that preserve source evidence and explicit unknowns.
3. Implement deterministic type/form rules and reviewed mappings; evaluate against
   the acceptance cases and a separately labelled real-data sample. Avoid tuning
   and measuring on the same examples. Fresh-produce leakage is a blocking defect.
4. Reclassify prototype history into a new derived dataset and inspect changes.
5. Build the new category/family-by-store website on that dataset.

No framework or deployment decision is required to agree this contract. JSON is
an interchange format; relational storage can represent the same entities and
many-to-many relationships without tying collectors to the frontend.
