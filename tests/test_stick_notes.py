#!/usr/bin/env python3
"""Stick write-up notes load cleanly and helpers pick the cheapest in-stock variant."""
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Importing build.py runs fx_rate() (network with cache fallback) and loads data files.
import build


class StickNotes(unittest.TestCase):
    def test_ten_models_with_required_fields(self):
        notes = json.loads((ROOT / "data/stick_notes.json").read_text())
        expected = {
            "ccm-ribcor-trigger-10-pro",
            "warrior-covert-qr6-pro",
            "bauer-nexus-tracer",
            "bauer-vapor-flylite",
            "bauer-pulse-2",
            "ccm-jetspeed-ft9-pro",
            "ccm-tacks-xf-pro",
            "warrior-covert-qr7-pro",
            "warrior-alpha-lx3-pro",
            "true-hzrdus-9x4",
        }
        self.assertEqual(set(notes), expected)
        for slug, note in notes.items():
            with self.subTest(slug=slug):
                self.assertIn("title", note)
                self.assertIn("Twig Deals", note["title"])
                self.assertNotIn("Twig Hockey", note["title"] + note["description"] + note["body"])
                wc = len(note["body"].split())
                self.assertGreaterEqual(wc, 120, wc)
                self.assertLessEqual(wc, 200, wc)
                self.assertTrue(note["sources"])
                self.assertTrue(all("twigdeals.com" not in s["url"] for s in note["sources"]))

    def test_stick_about_renders_section_and_sources(self):
        html = build.stick_about("bauer-vapor-flylite", "Bauer", "Vapor FlyLite")
        self.assertIn('class="prose stick-about"', html)
        self.assertIn("About the Bauer Vapor FlyLite", html)
        self.assertIn("Twitch Taper", html)
        self.assertIn("Sources:", html)
        self.assertIn('rel="noopener"', html)
        self.assertEqual("", build.stick_about("no-such-model", "X", "Y"))

    def test_cheapest_and_filter_ignore_oos_and_pro_stock(self):
        vs = [
            {"available": 1, "pro_stock": 0, "currency": "USD", "price": 199.0, "size": "Junior", "flex": "40", "curve_n": "P29", "model_slug": "a", "brand": "A", "model": "One", "store": "hockeymonkey"},
            {"available": 1, "pro_stock": 0, "currency": "USD", "price": 59.97, "size": "Junior", "flex": "40", "curve_n": "P29", "model_slug": "b", "brand": "B", "model": "Two", "store": "icewarehouse"},
            {"available": 0, "pro_stock": 0, "currency": "USD", "price": 10.0, "size": "Junior", "flex": "40", "curve_n": "P29", "model_slug": "c", "brand": "C", "model": "Out", "store": "hockeymonkey"},
            {"available": 1, "pro_stock": 1, "currency": "USD", "price": 20.0, "size": "Junior", "flex": "40", "curve_n": "P29", "model_slug": "d", "brand": "D", "model": "Pro", "store": "hockeymonkey"},
            {"available": 1, "pro_stock": 0, "currency": "CAD", "price": 69.95, "size": "Junior", "flex": "40", "curve_n": "P29", "model_slug": "e", "brand": "E", "model": "North", "store": "justhockey"},
        ]
        got = build.filter_variants(vs, size="Junior", flex=40, curve="P29")
        self.assertEqual(len(got), 5)  # filter is shape-only; cheapest applies stock rules
        self.assertEqual(build.cheapest(got, "USD")["price"], 59.97)
        self.assertEqual(build.cheapest(got, "CAD")["price"], 69.95)
        html = build.offer_pair(build.cheapest(got, "USD"), build.cheapest(got, "CAD"))
        self.assertIn("$59.97 USD", html)
        self.assertIn("$69.95 CAD", html)
        self.assertIn("/sticks/b/", html)

    def test_display_name_avoids_brand_duplication_and_styles_lines(self):
        self.assertEqual(build.display_name("Bauer", "Bauer X"), "Bauer X")
        self.assertEqual(build.display_name("Bauer", "Bauer X 900"), "Bauer X 900")
        self.assertEqual(build.display_name("True", "Hzrdus 9X4"), "True HZRDUS 9X4")
        self.assertEqual(build.display_name("True", "Hzrdus 7X5"), "True HZRDUS 7X5")
        self.assertEqual(build.display_name("Bauer", "Ag5nt Proto R"), "Bauer AG5NT Proto R")
        self.assertEqual(build.display_name("Bauer", "Vapor FlyLite"), "Bauer Vapor FlyLite")
        self.assertEqual(build.display_model("Hzrdus 9X4"), "HZRDUS 9X4")
        self.assertEqual(build.display_model("Bauer X"), "Bauer X")
        # slugs are unchanged
        self.assertEqual(build.slug("Bauer Bauer X"), "bauer-bauer-x")



if __name__ == "__main__":
    unittest.main()
