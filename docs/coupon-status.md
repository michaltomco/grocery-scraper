# Coupon status on discounts

The shared CSV schema includes `is_coupon`, independent of `loyalty_required`:

- `True`: the source explicitly identifies the discount as a coupon.
- `False`: the source explicitly identifies it as an offer without a coupon.
- Empty: unknown. Legacy snapshots without this column also remain unknown.

The dashboard, product pages and nutrition ranking show `Coupon: Yes`,
`Coupon: No`, or `Coupon: Unknown` beside the price. Membership prices are not
assumed to be coupons. Existing scrapers do not infer coupon status from the
absence of coupon wording, so existing offers normally show Unknown until a
source/importer supplies a verified value. This change does not import the
Android lab's exports or publish the website.

Coupon status participates in snapshot/history and dashboard deduplication, so
otherwise identical coupon and ordinary discounts remain separate offers.
