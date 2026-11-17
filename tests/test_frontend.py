"""Real-browser regression tests for the generated static dashboard.

These tests exercise the inline JavaScript in a real Chromium instance. They
build a temporary deterministic site fixture and serve it over localhost, so no
live Kupi, nutrition, or image service is contacted.
"""

from contextlib import ExitStack
from datetime import date as real_date, datetime, timedelta, timezone
import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import build_site
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright
from scrapers.common import FIELDNAMES, write_csv


class date(real_date):
    """Fixed fixture build day; no dependence on the CI runner's calendar."""
    @classmethod
    def today(cls):
        return cls(2026, 11, 2)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def history_row(**overrides: object) -> dict[str, object]:
    today = date.today()
    value: dict[str, object] = {field: "" for field in FIELDNAMES}
    value.update(
        store="Albert",
        product_id="apple-1",
        product_name="Jablka Gala 1 kg",
        canonical_product_name="jablka",
        price="29.9",
        currency="Kč",
        unit_price="29,90 Kč / 1 kg",
        price_per_kg="29.9",
        date_range=f"{today.isoformat()} - {(today + timedelta(days=2)).isoformat()}",
        url="https://example.test/apple",
        image_url="https://example.test/apple.jpg",
        scraped_at=f"{today.isoformat()}T06:00:00+02:00",
    )
    value.update(overrides)
    return value


class DashboardBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = TemporaryDirectory()
        root = Path(cls.tempdir.name)
        history = root / "history.csv"
        site_dir = root / "site"
        products_dir = site_dir / "products"
        image_dir = site_dir / "img"
        image_dir.mkdir(parents=True)
        shutil.copyfile(build_site.ROOT / "veg.png", image_dir / "veg.png")
        write_csv(
            history,
            [
                history_row(store="Billa", date_range="2000-01-01 - 2000-01-02"),
                history_row(category="Tržnice u Alberta", is_coupon=True),
                history_row(
                    category="Tržnice u Alberta",
                    product_id="apple-1",
                    price="24.9",
                    unit_price="24,90 Kč / 1 kg",
                    price_per_kg="24.9",
                    date_range=f"{(date.today() + timedelta(days=3)).isoformat()} - {(date.today() + timedelta(days=5)).isoformat()}",
                    scraped_at=f"{date.today().isoformat()}T06:01:00+02:00",
                ),
                history_row(
                    store="Tesco",
                    is_coupon=False,
                    product_id="apple-2",
                    price="34.9",
                    unit_price="34,90 Kč / 1 kg",
                    price_per_kg="34.9",
                ),
                history_row(
                    product_id="bread-1",
                    product_name="Chléb",
                    canonical_product_name="chleb",
                    category="Albertovo pekařství",
                    price="29.9",
                    unit_price="29,90 Kč / 1 kg",
                    price_per_kg="29.9",
                ),
                history_row(
                    store="Tesco",
                    product_id="bread-2",
                    product_name="Chléb",
                    canonical_product_name="chleb",
                    category="Pekárna",
                ),
            ],
        )
        write_csv(root / "albert.csv", [history_row()])
        write_csv(root / "tesco.csv", [history_row(store="Tesco")])
        write_csv(root / "billa.csv", [history_row(store="Billa", scraped_at="2000-01-01T06:00:00+01:00")])
        status_file = root / "refresh_status.json"
        status_file.write_text(json.dumps({"started_at": "2026-11-02T06:00:00+01:00", "merge": {"status": "merged"},
            "retailers": {"Billa": {"status": "failed", "error": "ConnectionError: offline <source>"}}}))
        nutrition = {
            "jablka": {
                "status": "found",
                "source": "fixture",
                "values": {
                    "Calories": {"value": 52, "unit": "kcal"},
                    "Carbs": {"value": 14, "unit": "g"},
                    "Fiber": {"value": 2.4, "unit": "g"},
                    "Vitamin C": {"value": 4.6, "unit": "mg"},
                },
            }
        }
        cls.patches = ExitStack()
        cls.patches.enter_context(patch.object(build_site, "date", date))
        cls.patches.enter_context(patch.object(build_site, "REFRESH_STATUS_PATH", status_file, create=True))
        cls.patches.enter_context(patch.object(build_site, "HISTORY_CSV", history))
        cls.patches.enter_context(patch.object(build_site, "SITE_DIR", site_dir))
        cls.patches.enter_context(patch.object(build_site, "IMG_DIR", image_dir))
        cls.patches.enter_context(patch.object(build_site, "PRODUCTS_DIR", products_dir))
        cls.patches.enter_context(patch.object(build_site, "INDEX_HTML", site_dir / "index.html"))
        cls.patches.enter_context(patch.object(build_site, "get_many", return_value=nutrition))
        cls.patches.enter_context(patch.object(build_site, "cache_image", return_value="img/veg.png"))
        cls.patches.enter_context(patch.object(build_site, "get_many_exact", return_value={
            "exact:Jablka Gala 1 kg": {
                "status": "found",
                "source": "Open Food Facts",
                "source_product": "Apple Gala",
                "source_url": "https://example.test/off/123",
                "provenance": "exact_match",
                "values": {
                    "Calories": {"value": 52, "unit": "kcal"},
                    "Carbs": {"value": 14, "unit": "g"},
                    "Fiber": {"value": 2.4, "unit": "g"},
                    "Vitamin C": {"value": 4.6, "unit": "mg"},
                },
            },
            "exact:Chléb": {
                "status": "not_found",
                "query": "Chléb",
                "values": {},
            },
        }))
        products_exact_dir = site_dir / "products" / "exact"
        cls.patches.enter_context(patch.object(build_site, "PRODUCTS_EXACT_DIR", products_exact_dir))
        site_dir.mkdir(parents=True, exist_ok=True)
        (site_dir / "index.html").write_text(build_site.build(), encoding="utf-8")

        handler = partial(QuietHandler, directory=str(site_dir))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

        cls.playwright = sync_playwright().start()
        # --no-sandbox: CI runners execute as root, where Chromium's sandbox
        # cannot start. --disable-dev-shm-usage avoids the small /dev/shm on
        # shared runners. Both are safe for local runs too.
        cls.browser: Browser = cls.playwright.chromium.launch(
            args=["--no-sandbox", "--disable-dev-shm-usage"]
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join(timeout=5)
        cls.patches.close()
        cls.tempdir.cleanup()

    def setUp(self) -> None:
        self.context: BrowserContext = self.browser.new_context(viewport={"width": 1440, "height": 1000})
        self.page: Page = self.context.new_page()
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.page.on("console", lambda message: self.console_errors.append(message.text) if message.type == "error" else None)
        self.page.on("pageerror", lambda exception: self.page_errors.append(str(exception)))

    def tearDown(self) -> None:
        self.context.close()

    def assert_browser_clean(self) -> None:
        self.assertEqual(self.console_errors, [], f"console errors: {self.console_errors}")
        self.assertEqual(self.page_errors, [], f"page errors: {self.page_errors}")

    def test_albert_pdf_exact_evidence_is_readable_and_price_stays_unadorned(self):
        info = dict(raw_name='Česká chuť Vejce z podestýlky M 18 ks',
                    pretty='Česká chuť Vejce z podestýlky M', store='Albert',
                    canonical_product_name='vejce', product_id='albert-pdf-44sm_akcni_letak-p1-test',
                    image_url='', val=44.9, date_range='2026-10-29 - 2026-11-03',
                    unit_price='2.5 Kč / 1 ks', discount_label='5 bal. / den',
                    url='https://view.publitas.com/90263/3470643/pdfs/evidence.pdf#page=1')
        build_site.write_exact_product_pages({}, {'albert_pdf_regression': info})
        self.page.goto(self.base_url + '/products/exact/albert_pdf_regression.html')
        evidence = self.page.locator('.offer-evidence')
        self.assertTrue(evidence.is_visible())
        self.assertIn('Partial leaflet coverage', evidence.inner_text())
        self.assertIn('5 bal. / den', evidence.inner_text())
        self.assertIn('2.5 Kč / 1 ks', evidence.inner_text())
        self.assertEqual(self.page.locator('.discount-price').inner_text(), '44.9')
        self.assertEqual(evidence.get_by_role('link').get_attribute('href'), info['url'])
        self.assertGreater(evidence.bounding_box()['width'], 500)
        self.assertEqual(self.page.locator('#discountTable .offer-evidence').count(), 0)
        self.assert_browser_clean()

    def test_store_count_excludes_expired_history_only_retailer(self):
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        self.assertIn('2 stores with displayed offers', self.page.locator('.meta').first.inner_text())
        self.assertEqual(self.page.locator('#t .ppcell[data-store="Billa"]').count(), 0)
        self.assert_browser_clean()

    def test_freshness_distinguishes_build_data_failure_and_stale_timeline(self):
        browser_day = date.today() + timedelta(days=3)
        self.page.clock.install(time=datetime.combine(browser_day, datetime.min.time(), tzinfo=timezone.utc))
        for path in ('index.html', 'products/jablka.html', 'products/exact/jablka_gala_1_kg__albert.html'):
            self.page.goto(f"{self.base_url}/{path}", wait_until="networkidle")
            panel = self.page.locator('#refreshFreshness')
            self.assertEqual(panel.count(), 1, 'Every page must disclose snapshot freshness')
            self.assertIn('Site built:', panel.inner_text())
            self.assertIn('not a data refresh', panel.inner_text())
            self.assertIn(f'Timeline anchored to {date.today().isoformat()}', panel.inner_text())
            self.assertIn('not current', self.page.locator('#timelineStaleWarning').inner_text())
            billa = panel.locator('[data-retailer="Billa"]')
            self.assertIn('failed', billa.inner_text())
            self.assertIn('2000-01-01', billa.inner_text())
            self.assertIn('offline <source>', billa.inner_text())
            self.assertIn('stale', billa.inner_text().lower())
            self.assertIn('unknown', panel.locator('[data-retailer="Lidl"]').inner_text())
            self.assert_browser_clean()

    def test_coupon_status_is_visible_on_each_discount_and_product_page(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        self.assertEqual(self.page.locator('#t .coupon-badge[data-is-coupon="true"]').inner_text(), "Coupon: Yes")
        self.assertEqual(self.page.locator('#t .coupon-badge[data-is-coupon="false"]').inner_text(), "Coupon: No")
        self.assertEqual(self.page.locator('#t .coupon-badge[data-is-coupon="unknown"]').count(), 3)
        self.page.goto(f"{self.base_url}/products/jablka.html", wait_until="networkidle")
        self.assertEqual(self.page.locator('.discount-price .coupon-badge').count(), 3)
        self.assert_browser_clean()

    def test_dashboard_theme_filter_ranking_and_date_controls(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        self.assertEqual(self.page.locator("#t tbody tr").count(), 2)
        apple_row = self.page.locator('#t tbody tr:has(a[href="products/jablka.html"])')
        self.assertEqual(apple_row.locator('.ppcell[data-store="Albert"]').count(), 2)
        self.assertEqual(
            apple_row.locator('.ppcell[data-store="Albert"]').evaluate_all(
                "cells => new Set(cells.map(cell => cell.dataset.line)).size"
            ),
            2,
        )

        self.page.get_by_role("button", name="Light").click()
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "light")
        self.assertEqual(self.page.evaluate("localStorage.getItem('grocery-theme')"), "light")
        self.page.reload(wait_until="networkidle")
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "light")

        tesco_chip = self.page.locator('.legend .chip[data-store="Tesco"]')
        tesco_chip.click()
        self.assertNotIn("off", tesco_chip.get_attribute("class") or "")
        self.assertIn("off", self.page.locator('.legend .chip[data-store="Albert"]').get_attribute("class") or "")
        self.assertEqual(
            self.page.locator('.ppcell[data-store="Albert"].muted').count(),
            self.page.locator('.ppcell[data-store="Albert"]').count(),
        )

        self.page.get_by_text("Rank by nutrient", exact=True).click()
        self.assertFalse(self.page.locator("#rankingCard").is_hidden())
        self.page.locator("#rankingCategory").select_option(index=0)
        self.page.locator("#rankingNutrient").select_option(index=0)
        self.assertGreater(self.page.locator("#rankingTable tbody tr").count(), 0)
        self.assertEqual(
            self.page.locator("#rankingTable .ranking-product span").all_text_contents(),
            ["Jablka Gala 1 kg", "Jablka Gala 1 kg", "Jablka Gala 1 kg"],
        )

        self.page.locator("#t .dcell .day:visible").first.click()
        self.assertGreater(self.page.locator("#t .day.sel").count(), 0)
        self.assert_browser_clean()

    def test_filters_survive_a_page_reload(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")

        self.page.get_by_role("button", name="Nutrition only").click()
        self.page.get_by_text("Hide irrelevant", exact=True).click()
        self.page.get_by_text("Rank by nutrient", exact=True).click()
        self.page.locator('.legend .chip[data-store="Tesco"]').click()

        self.page.reload(wait_until="networkidle")

        self.assertTrue(self.page.locator("#nutritionFilter").get_attribute("aria-pressed") == "true")
        self.assertIn("on", self.page.get_by_text("Hide irrelevant", exact=True).get_attribute("class") or "")
        self.assertIn("on", self.page.get_by_text("Rank by nutrient", exact=True).get_attribute("class") or "")
        self.assert_browser_clean()

    def test_main_date_column_keeps_the_full_timeline_visible(self) -> None:
        # 900px is the dashboard's maximum desktop width, where all four table
        # columns must coexist without collapsing the two-week timeline.
        self.page.set_viewport_size({"width": 900, "height": 1000})
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        metrics = self.page.locator("#t tbody .dcell").first.evaluate(
            """cell => {
                const timeline = cell.querySelector('.timeline');
                const cellBox = cell.getBoundingClientRect();
                const timelineBox = timeline.getBoundingClientRect();
                return {
                    cellWidth: cellBox.width,
                    timelineWidth: timelineBox.width,
                    timelineRight: timelineBox.right,
                    cellRight: cellBox.right,
                    overflowing: timeline.scrollWidth > cell.clientWidth,
                };
            }"""
        )
        self.assertFalse(metrics["overflowing"], metrics)
        self.assertLessEqual(metrics["timelineRight"], metrics["cellRight"] + 4, metrics)

        mobile = self.browser.new_context(viewport={"width": 390, "height": 844})
        page = mobile.new_page()
        errors: list[str] = []
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda exception: errors.append(str(exception)))
        page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        mobile_metrics = page.locator("#t tbody .dcell").first.evaluate(
            """cell => {
                const timeline = cell.querySelector('.timeline');
                const wrap = document.querySelector('.table-scroll');
                return {
                    clipped: timeline.scrollWidth > cell.clientWidth,
                    scrollable: wrap.scrollWidth > wrap.clientWidth,
                };
            }"""
        )
        self.assertFalse(mobile_metrics["clipped"], mobile_metrics)
        self.assertTrue(mobile_metrics["scrollable"], mobile_metrics)
        self.assertEqual(errors, [])
        mobile.close()
        self.assert_browser_clean()

    def test_mobile_theme_controls_left_and_action_controls_right_on_one_row(self) -> None:
        mobile = self.browser.new_context(viewport={"width": 390, "height": 844})
        page = mobile.new_page()
        errors: list[str] = []
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda exception: errors.append(str(exception)))
        page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        controls = page.locator(".controls").bounding_box()
        theme = page.locator("#themeSwitch").bounding_box()
        actions = page.locator(".toggles").bounding_box()

        self.assertIsNotNone(controls)
        self.assertIsNotNone(theme)
        self.assertIsNotNone(actions)
        self.assertLess(abs(theme["x"] - controls["x"]), 2)
        self.assertLess(abs((actions["x"] + actions["width"]) - (controls["x"] + controls["width"])), 2)
        self.assertLess(abs(theme["y"] - actions["y"]), 2)
        self.assertEqual(errors, [])
        mobile.close()

    def test_product_search_filters_and_persists(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        search = self.page.locator("#productSearch")
        search.fill("jablka")
        self.page.wait_for_timeout(250)
        apples = self.page.locator('#t tbody tr:has(a[href="products/jablka.html"])')
        bread = self.page.locator('#t tbody tr:has(a[href="products/chleb.html"])')
        self.assertEqual(apples.evaluate("row => getComputedStyle(row).display"), "table-row")
        self.assertEqual(bread.evaluate("row => getComputedStyle(row).display"), "none")
        self.page.reload(wait_until="networkidle")
        self.assertEqual(self.page.locator("#productSearch").input_value(), "jablka")
        self.assertEqual(bread.evaluate("row => getComputedStyle(row).display"), "none")
        self.assert_browser_clean()

    def test_produce_category_includes_native_albert_labels_and_ranking(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        self.assertEqual(self.page.locator("#categoryFilter").input_value(), "Ovoce a zelenina")
        albert = self.page.locator('#t .ppcell[data-store="Albert"]:visible')
        self.assertEqual(albert.count(), 2, "Albert produce must not vanish under its retailer category name")
        self.assertEqual(self.page.locator('#t .dcell[data-store="Albert"]:visible').count(), 2)
        self.page.get_by_text("Rank by nutrient", exact=True).click()
        self.assertEqual(self.page.locator('#rankingTable tbody tr').count(), 3)
        self.assert_browser_clean()

    def test_saved_retailer_category_restores_to_shared_category(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        for source, target, shown, hidden in (
            ("Albertovo pekařství", "Pečivo", "chleb", "jablka"),
            ("Pekárna", "Pečivo", "chleb", "jablka"),
            ("Tržnice u Alberta", "Ovoce a zelenina", "jablka", "chleb"),
        ):
            with self.subTest(source=source):
                self.page.evaluate("category => localStorage.setItem('grocery-filters', JSON.stringify({category}))", source)
                self.page.reload(wait_until="networkidle")
                self.assertEqual(self.page.locator("#categoryFilter").input_value(), target)
                self.assertEqual(self.page.evaluate("JSON.parse(localStorage.getItem('grocery-filters')).category"), target)
                self.assertTrue(self.page.locator(f'#t a[href="products/{shown}.html"]').is_visible())
                self.assertFalse(self.page.locator(f'#t a[href="products/{hidden}.html"]').is_visible())
        self.assert_browser_clean()

    def test_category_dropdown_filters_offer_lines(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        self.assertEqual(self.page.locator("#categoryFilter").count(), 1)
        self.page.locator("#categoryFilter").select_option(label="Pečivo")
        bread = self.page.locator('#t tbody tr:has(a[href="products/chleb.html"])')
        apples = self.page.locator('#t tbody tr:has(a[href="products/jablka.html"])')
        self.assertEqual(bread.evaluate("row => getComputedStyle(row).display"), "table-row")
        self.assertEqual(bread.locator('.ppcell:visible').count(), 2)
        self.assertEqual(bread.locator('.dcell:visible').count(), 2)
        self.assertEqual(bread.locator('.ppcell:visible').evaluate_all("cells => cells.map(c => c.dataset.sourceCategory).sort()"),
                         ["Albertovo pekařství", "Pekárna"])
        self.assertEqual(apples.evaluate("row => getComputedStyle(row).display"), "none")
        self.page.locator("#categoryFilter").select_option(label="Ovoce a zelenina")
        self.assertEqual(apples.evaluate("row => getComputedStyle(row).display"), "table-row")
        self.assert_browser_clean()

    def test_nutrition_filter_shows_only_products_with_nutrition_data(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        apples = self.page.locator('#t tbody tr:has(a[href="products/jablka.html"])')
        bread = self.page.locator('#t tbody tr:has(a[href="products/chleb.html"])')

        self.page.get_by_role("button", name="Nutrition only").click()
        self.assertIn("on", self.page.locator("#nutritionFilter").get_attribute("class") or "")
        self.assertIn("nutrition-only", self.page.locator("#t").get_attribute("class") or "")
        self.assertEqual(apples.evaluate("row => getComputedStyle(row).display"), "table-row")
        self.assertEqual(bread.evaluate("row => getComputedStyle(row).display"), "none")

        self.page.get_by_role("button", name="Nutrition only").click()
        self.assertNotIn("on", self.page.locator("#nutritionFilter").get_attribute("class") or "")
        self.assertNotIn("nutrition-only", self.page.locator("#t").get_attribute("class") or "")
        self.assertEqual(apples.evaluate("row => getComputedStyle(row).display"), "table-row")
        self.assert_browser_clean()

    def test_product_detail_nutrition_mode_persists(self) -> None:
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        href = self.page.locator('#t a.product-link[href="products/jablka.html"]').get_attribute("href")
        self.assertIsNotNone(href)
        self.page.goto(f"{self.base_url}/{href}", wait_until="networkidle")
        self.assertEqual(
            self.page.locator("#discountTable thead th").all_text_contents(),
            ["Name", "Store", "Price", "Discount days"],
        )
        self.assertEqual(
            self.page.locator("#discountTable tbody .discount-produce").all_text_contents(),
            ["Jablka Gala 1 kg", "Jablka Gala 1 kg", "Jablka Gala 1 kg"],
        )

        self.page.locator('#nutritionMode [data-mode="rda"]').click()
        self.assertEqual(
            self.page.locator("#nutritionMode button.active").get_attribute("data-mode"),
            "rda",
        )
        self.assertEqual(
            self.page.locator(".mode-rda").first.evaluate("element => getComputedStyle(element).display"),
            "inline",
        )
        self.assertEqual(self.page.evaluate("localStorage.getItem('grocery-nutrition-mode')"), "rda")
        self.assert_browser_clean()

    def test_exact_variant_page_shows_provenance_and_unavailable_state(self) -> None:
        # Grouped page links each exact variant to its own page.
        self.page.goto(f"{self.base_url}/index.html", wait_until="networkidle")
        href = self.page.locator('#t a.product-link[href="products/jablka.html"]').get_attribute("href")
        assert href is not None
        self.page.goto(f"{self.base_url}/{href}", wait_until="networkidle")
        self.assertIsNotNone(self.page.locator('a.exact-link[href="exact/jablka_gala_1_kg__albert.html"]').first.get_attribute("href"))

        # Exact variant page shows the exact manufacturer source link.
        self.page.goto(f"{self.base_url}/products/exact/jablka_gala_1_kg__albert.html", wait_until="networkidle")
        self.assertEqual(
            self.page.locator("p.muted").filter(has_text="Source:").all_inner_texts(),
            ["Source: Open Food Facts — Apple Gala · exact entry"],
        )
        self.assertEqual(
            self.page.locator('a[href="https://example.test/off/123"]').all_inner_texts(),
            ["Apple Gala"],
        )

        # Unmatched SKU page shows the provenance-correct unavailable state (no fallback).
        self.page.goto(f"{self.base_url}/products/exact/chléb__albert.html", wait_until="networkidle")
        self.assertIn(
            "Nutrition data unavailable",
            self.page.locator("p.muted").inner_text(),
        )
        self.assert_browser_clean()


if __name__ == "__main__":
    unittest.main()
