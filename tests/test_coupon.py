"""Coupon provenance survives CSV/history and stays attached to individual offers."""

from contextlib import ExitStack
from datetime import date, timedelta
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

import build_site
from scrapers.common import (
    FIELDNAMES,
    append_history,
    coupon_status,
    merge_csvs,
    write_csv,
)


def offer(status):
    row = dict.fromkeys(FIELDNAMES, "")
    row.update(
        store="Tesco",
        category="Ovoce a zelenina",
        product_id="apple",
        product_name="Jablka Gala 1 kg",
        canonical_product_name="jablka",
        price="29.9",
        price_per_kg="29.9",
        unit_price="29,90 Kč / 1 kg",
        loyalty_required=True,
        image_url="https://example.test/apple.jpg",
        is_coupon=status,
        date_range=f"{date.today().isoformat()} - {(date.today() + timedelta(days=2)).isoformat()}",
        scraped_at=f"{date.today().isoformat()}T06:00:00+01:00",
    )
    return row


class CouponTests(unittest.TestCase):
    def test_explicit_boolean_and_unknown_are_distinct(self):
        for value in (True, "true", "True", "1"):
            self.assertIs(coupon_status(value), True)
        for value in (False, "false", "False", "0"):
            self.assertIs(coupon_status(value), False)
        for value in ("", None, "not supplied"):
            self.assertIsNone(coupon_status(value))

    def test_csv_merge_and_history_keep_coupon_and_ordinary_offer(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = root / "offers.csv"
            history = root / "history.csv"
            write_csv(snapshot, [offer(True), offer(False), offer("")])
            self.assertEqual(len(merge_csvs([snapshot], root / "merged.csv")), 3)
            self.assertEqual(
                len(append_history(history, [offer(True), offer(False), offer("")])), 3
            )
            self.assertEqual(
                len(append_history(history, [offer(True), offer(False), offer("")])), 3
            )

    def test_badges_follow_each_offer_on_dashboard_details_and_ranking(self):
        with TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            write_csv(root / "history.csv", [offer(True), offer(False), offer("")])
            for name, value in {
                "HISTORY_CSV": root / "history.csv",
                "SITE_DIR": root / "site",
                "IMG_DIR": root / "site/img",
                "PRODUCTS_DIR": root / "site/products",
                "PRODUCTS_EXACT_DIR": root / "site/products/exact",
                "KUPI_PRICE_HISTORY_CSV": root / "no-kupi.csv",
            }.items():
                stack.enter_context(patch.object(build_site, name, value))
            stack.enter_context(
                patch.object(build_site, "cache_image", return_value="")
            )
            stack.enter_context(
                patch.object(
                    build_site,
                    "get_many",
                    return_value={
                        "jablka": {
                            "status": "found",
                            "values": {"Calories": {"value": 52, "unit": "kcal"}},
                        }
                    },
                )
            )
            stack.enter_context(
                patch.object(build_site, "get_many_exact", return_value={})
            )
            html = build_site.build()
            soup = BeautifulSoup(html, "html.parser")
            badges = soup.select("#t .ppcell .coupon-badge")
            self.assertCountEqual(
                [b.text for b in badges],
                ["Coupon: Yes", "Coupon: No", "Coupon: Unknown"],
            )
            detail = BeautifulSoup(
                (root / "site/products/jablka.html").read_text(), "html.parser"
            )
            self.assertEqual(len(detail.select(".discount-price .coupon-badge")), 3)
            exact = BeautifulSoup(
                next((root / "site/products/exact").glob("*.html")).read_text(),
                "html.parser",
            )
            self.assertNotIn("Coupon:", exact.get_text())
            ranking = json.loads(re.search(r"const rankingData = (.*);", html)[1])
            self.assertCountEqual(
                [r["is_coupon"] for r in ranking], [True, False, None]
            )
            self.assertTrue(all("Coupon:" in r["couponBadge"] for r in ranking))
