"""Merch pipeline tests with simulated OpenAI, S3, Printify and Shopify."""
import base64
import io
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from app.merch import catalog, composer, designer, media, pipeline, printify_client, shopify_client, store


def _art(size=(600, 720)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([50, 50, size[0] - 50, size[1] - 50], fill=(255, 0, 120, 255))
    return im


class MerchPipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ep = SimpleNamespace(
            id="ep_1", title="Test Episode", user_id=None, merch_punchline="", merch_listing={},
            merch_mockup_url=None, selected_concept={},
            script={"scenes": [{"dialogue": [{"character": "gary", "text": "This meeting could have been a crashout"}]}]},
        )
        self.state = SimpleNamespace(episodes={"ep_1": self.ep}, save=MagicMock())
        patches = [
            patch.object(store, "_pg_ok", return_value=False),
            patch.object(store, "_JSON_PATH", os.path.join(self.tmp.name, "merch.json")),
            patch.object(store, "_ready", False),
            patch.object(media, "MERCH_MEDIA_DIR", os.path.join(self.tmp.name, "media")),
            patch.object(media.storage, "s3_enabled", return_value=False),
            patch.object(pipeline, "state_manager", self.state),
            patch.object(pipeline, "public_title", return_value="Test Episode"),
            patch.object(composer, "PRINT_LONG_SIDE", 800),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        pipeline._JOBS.clear()
        pipeline._REFRESHED.clear()
        store.invalidate_live_products()

    def _drop(self, line="Meeting crashout"):
        self.ep.merch_punchline = line
        return pipeline.create_drop(self.ep)

    def _designed(self):
        drop = self._drop()
        with patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")):
            return pipeline.design_drop(drop["id"])

    def _connect(self, **kwargs):
        created, patches = self._printify(**kwargs)
        spot = [{"position": "back", "width": 1000, "height": 1200},
                {"position": "front", "width": 1000, "height": 1200}]
        variants = [{"id": 10 + i, "options": {"color": c, "size": z}, "placeholders": spot}
                    for i, (c, z) in enumerate([("Black", "M"), ("Black", "L"), ("White", "M"),
                                                ("White", "L"), ("Navy", "M")])]

        def blueprint(b):
            return {"id": b, "title": f"Blank {b}", "brand": "Gildan", "model": "1", "image": f"https://img/{b}.jpg"}

        patches += [
            patch.object(pipeline, "stores_ready", return_value=True),
            patch.object(printify_client, "get_blueprint", side_effect=blueprint),
            patch.object(printify_client, "list_blueprints",
                         return_value=[{**blueprint(900), "title": "Cotton Tote Bag"}, blueprint(901)]),
            patch.object(printify_client, "list_providers", return_value=[
                {"id": 5, "title": "Other"}, {"id": 99, "title": "Printify Choice"},
                {"id": 6, "title": "Stitch", "decoration_methods": ["embroidery"]}]),
            patch.object(printify_client, "list_variants", return_value=variants),
            patch.object(printify_client, "variant_costs", return_value={(1382, 99): {10: 1000, 11: 1200}}),
            patch.object(printify_client, "provider_location", return_value={"city": "Miami", "country": "US"}),
            patch.object(printify_client, "shipping", return_value={
                "handling_time": {"value": 10, "unit": "day"},
                "profiles": [{"variant_ids": [10], "first_item": {"cost": 399}, "additional_items": {"cost": 209},
                              "countries": ["US"]}]}),
            patch.object(printify_client, "delete_product", side_effect=lambda pid: created.pop(pid)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return created

    def _previews(self, ids=("oversized-tee", "hoodie"), **choice):
        picked = {"colors": ["Black"], "sizes": ["M", "L"], "price": 30, **choice}
        with self._sync_jobs():
            return pipeline.create_previews(self.ep, {i: dict(picked) for i in ids})

    def _ready_to_publish(self, **kwargs):
        drop = self._designed()
        store.save_connections({"shopify_shop": "demo", "shopify_store_domain": "shop.example.com"})
        created = self._connect(**kwargs)
        self.assertEqual(self._previews()["status"], "preview")
        self.assertEqual(pipeline.approve_episode_design(self.ep)["status"], "ready")
        return drop["id"], created

    def _client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.merch import routes

        app = FastAPI()
        app.include_router(routes.router)
        for p in (patch.object(routes, "_episode", return_value=self.ep),
                  patch.object(routes, "get_current_user", return_value=SimpleNamespace(id=1))):
            p.start()
            self.addCleanup(p.stop)
        return TestClient(app)

    def test_connect_finds_shop_and_masks_token(self):
        token = "eyJ" + "x" * 900 + "WXYZ"
        shops = [{"id": 1, "title": "Other", "sales_channel": "etsy"},
                 {"id": 42, "title": "My Store", "sales_channel": "shopify"}]
        with patch.object(printify_client, "list_shops", return_value=shops), \
                patch("app.publish.tokens.set_shopify_connected"):
            saved = pipeline.connect_stores({"printify_token": token})
        self.assertTrue(saved["printify_connected"])
        self.assertEqual(saved["printify_shop_id"], "42")
        self.assertEqual(saved["printify_token_masked"], "••••...WXYZ")
        self.assertNotIn("printify_token", saved)

    def test_routes_run_the_merch_flow(self):
        self._designed()
        created = self._connect()
        client = self._client()
        with self._sync_jobs():
            card = client.get("/ui/merch/ep_1/card").text
            self.assertIn("<h5>Products Preview</h5>", card)
            page = client.get("/ui/merch/ep_1/catalog")
            self.assertIn('value="oversized-tee"', page.text)
            self.assertIn('name="colors-hoodie"', page.text)
            self.assertIn(">Colors<", page.text)
            self.assertIn(">Sizes<", page.text)
            self.assertIn("merch-swatch-pick", page.text)
            self.assertIn('title="Black"', page.text)
            self.assertIn("data-merch-color", page.text)
            self.assertIn("merch-choice-card", page.text)
            self.assertIn("Selling price", page.text)
            self.assertNotIn("merch-pick-card", page.text)
            self.assertNotIn('name="sizes-hoodie"', page.text)
            self.assertNotIn("Preview color", page.text)
            self.assertNotIn(">Black</span>", page.text)
            bad = client.post("/ui/merch/ep_1/previews", data={"blank_id": "hoodie", "price-hoodie": "20000"})
            self.assertEqual(bad.headers["HX-Retarget"], "#merch-picker-error")
            done = client.post("/ui/merch/ep_1/previews", data={
                "blank_id": ["oversized-tee", "hoodie"],
                "colors-oversized-tee": ["Black"], "price-oversized-tee": "25.50",
                "colors-hoodie": ["White"], "price-hoodie": "60",
            })
            self.assertIn("Review previews", done.text)
            self.assertNotIn("Check each preview", done.text)
            self.assertIn(">Approve</button>", done.text)
            self.assertIn("merch-preview-card", done.text)
            self.assertIn("data-merch-review-color", done.text)
            self.assertIn("merch-swatch-pick", done.text)
            self.assertIn(">Colors<", done.text)
            self.assertIn(">Sizes<", done.text)
            self.assertIn('title="White"', done.text)
            self.assertNotIn("Preview color", done.text)
            self.assertIn("merch-preview-grid", done.text)
            self.assertIn("data-merch-remove-product", done.text)
            self.assertNotIn("merch-preview-shots", done.text)
            by_bp = {c["blueprint_id"]: c for c in created.values()}
            self.assertEqual(by_bp[1382]["variant_ids"], [10, 11, 12, 13])
            self.assertEqual(by_bp[1382]["price_cents"], 2550)
            self.assertEqual(by_bp[77]["variant_ids"], [10, 11, 12, 13])
            approved = client.post("/ui/merch/ep_1/approve")
            self.assertIn('data-approved="1"', approved.text)
            live = client.post("/ui/merch/ep_1/publish")
            self.assertIn("<h5>Live Products</h5>", live.text)
            self.assertIn("merch-live-card", live.text)
            self.assertIn("merch-swatch-pick", live.text)
            self.assertIn(">Sizes<", live.text)
            self.assertNotIn("<h5>Products Preview</h5>", live.text)
            self.assertIn("Live on Shopify", live.text)
            self.assertNotIn("data-merch-remove-product", live.text)

    def test_setup_adds_edits_and_removes_raw_products(self):
        self._connect()
        client = self._client()
        self.assertIn("T-shirt", client.get("/ui/merch-setup").text)
        self.assertIn("Cotton Tote Bag", client.get("/ui/merch-setup/search?q=tote").text)
        editor = client.get("/ui/merch-setup/editor?blueprint_id=900").text
        self.assertIn("Add Blank 900", editor)
        self.assertNotIn("Stitch", editor)
        form = {"blueprint_id": "900", "provider_id": "99", "label": "Tote", "category": "Bags",
                "price": "24", "colors": ["Navy"], "sizes": ["M"]}
        self.assertIn("Saved Tote.", client.post("/ui/merch-setup/save", data=form).text)
        self.assertEqual(catalog.get("raw-900")["variant_ids"], [14])
        self.assertIn("already in your list", client.post("/ui/merch-setup/save", data=form).text)
        client.post("/ui/merch-setup/save", data={**form, "blank_id": "raw-900", "price": "26"})
        self.assertEqual(catalog.get("raw-900")["retail_price_usd"], 26.0)
        self.assertIn("Product removed.", client.post("/ui/merch-setup/remove", data={"blank_id": "raw-900"}).text)
        with self.assertRaises(ValueError):
            catalog.get("raw-900")

    def test_setup_shows_catalog_details_and_cost(self):
        self._connect()
        client = self._client()
        page = client.get("/ui/merch-setup").text
        self.assertIn("$15.31–$17.31", page)
        self.assertIn("$16.69–$18.69", page)
        self.assertIn("Not available yet", page)
        details = client.get("/ui/merch-setup/details?blank_id=oversized-tee").text
        self.assertIn("Miami, US", details)
        self.assertIn("$3.99", details)
        self.assertIn("Up to 10 days", details)
        self.assertIn("Total expenses", details)
        self.assertIn("Net profit", details)
        self.assertEqual(catalog._paragraphs("<p>Soft &amp; warm</p><p>Cotton</p>"), ["Soft & warm", "Cotton"])
        self.assertTrue(catalog.pricing({10: 1000}, [10], 8)["loss"])
        priced = catalog.pricing({10: 1000, 11: 1200}, [10, 11], 34, 3.99)
        self.assertEqual(priced["expenses"], "$15.31–$17.31")
        self.assertEqual(priced["profit"], "$16.69–$18.69")

    def test_raw_products_are_grouped_with_defaults(self):
        self._connect()
        store.save_blank({"id": "pf-old", "label": "Old", "printify_blueprint_id": 1,
                          "printify_provider_id": 99, "enabled": True})
        rows = catalog.views()
        self.assertEqual([g["label"] for g in catalog.grouped(rows)],
                         ["T-shirts", "Hoodies", "Sweatshirts", "Mugs", "Caps"])
        tee = next(r for r in rows if r["id"] == "oversized-tee")
        self.assertEqual(tee["available"]["colors"], ["Black", "White", "Navy"])
        self.assertEqual(sorted(tee["chosen_colors"]), ["Black", "White"])
        self.assertEqual(tee["print_position"], "front")
        self.assertEqual(catalog.category_of("Crewneck Sweatshirt"), "Sweatshirts")
        self.assertEqual([p["id"] for p in catalog.providers(1)], [99, 5])

    def test_design_waits_for_approval(self):
        drop = self._drop()
        with self.assertRaises(ValueError):
            pipeline.publish_drop(drop["id"])
        with patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")):
            drop = pipeline.design_drop(drop["id"])
        self.assertEqual(drop["status"], "designed")
        with self.assertRaises(ValueError):
            pipeline.publish_drop(drop["id"])
        self.assertTrue(media.is_media_url(drop["design_url"]))
        self.assertFalse(drop["cap_design_url"])
        self.assertEqual(self.ep.merch_mockup_url, drop["design_preview_url"])
        self.assertEqual(drop["products"], [])

    def test_previews_keep_a_mockup_for_each_color(self):
        self._designed()
        created = self._connect()
        real = printify_client.create_product.side_effect

        def create(**kwargs):
            product = real(**kwargs)
            colors = {10: "Black", 11: "Black", 12: "White", 13: "White", 14: "Navy"}
            product["variants"] = [
                {"id": vid, "title": f"M / {colors.get(vid, 'Black')}", "is_enabled": True}
                for vid in kwargs.get("variant_ids") or []
            ]
            product["images"] = [
                {"src": f"https://img/{product['id']}-{color}.jpg", "is_default": True,
                 "variant_ids": [vid for vid in kwargs.get("variant_ids") or [] if colors.get(vid) == color]}
                for color in dict.fromkeys(colors.get(vid, "Black") for vid in kwargs.get("variant_ids") or [])
            ]
            return product

        printify_client.create_product.side_effect = create
        self._previews(("oversized-tee",), colors=["White"])
        stored = next(p for p in store.list_drop_products(pipeline.episode_drop("ep_1")["id"]) if p["blank_id"] == "oversized-tee")
        self.assertEqual([shot["color"] for shot in stored["mockup_urls"]], ["Black", "White"])
        tee = next(p for p in pipeline.episode_design_view(self.ep)["products"] if p["blank_id"] == "oversized-tee")
        self.assertEqual(tee["review_color"], "White")
        self.assertEqual([shot["color"] for shot in tee["mockups"]], ["White"])
        self.assertEqual(len(created), 1)
        pipeline.set_review_color(self.ep, stored["id"], "Black")
        tee = next(p for p in pipeline.episode_design_view(self.ep)["products"] if p["blank_id"] == "oversized-tee")
        self.assertEqual(tee["review_color"], "Black")
        self.assertEqual([shot["color"] for shot in tee["mockups"]], ["Black"])
        self.assertEqual(tee["mockup_url"], "https://img/" + stored["printify_product_id"] + "-Black.jpg")

    def test_preview_cards_show_every_merch_product_color(self):
        self._designed()
        created = self._connect()
        real = printify_client.create_product.side_effect

        def create(**kwargs):
            product = real(**kwargs)
            colors = {10: "Black", 11: "Black", 12: "White", 13: "White", 14: "Navy"}
            product["variants"] = [
                {"id": vid, "title": f"M / {colors.get(vid, 'Black')}", "is_enabled": True}
                for vid in kwargs.get("variant_ids") or []
            ]
            product["images"] = [
                {"src": f"https://img/{product['id']}-{color}.jpg", "is_default": True,
                 "variant_ids": [vid for vid in kwargs.get("variant_ids") or [] if colors.get(vid) == color]}
                for color in dict.fromkeys(colors.get(vid, "Black") for vid in kwargs.get("variant_ids") or [])
            ]
            return product

        def set_variants(product, variant_ids, price_cents, reprice=False):
            colors = {10: "Black", 11: "Black", 12: "White", 13: "White", 14: "Navy"}
            updated = {
                **created[product["id"]],
                "variant_ids": list(variant_ids),
                "variants": [
                    {"id": vid, "title": f"M / {colors.get(vid, 'Black')}", "is_enabled": True}
                    for vid in variant_ids
                ],
                "images": [
                    {"src": f"https://img/{product['id']}-{color}.jpg", "is_default": True,
                     "variant_ids": [vid for vid in variant_ids if colors.get(vid) == color]}
                    for color in dict.fromkeys(colors.get(vid, "Black") for vid in variant_ids)
                ],
            }
            created[product["id"]] = updated
            return updated

        printify_client.create_product.side_effect = create
        self._previews(("oversized-tee",), colors=["White"])
        stored = next(p for p in store.list_drop_products(pipeline.episode_drop("ep_1")["id"]) if p["blank_id"] == "oversized-tee")
        store.save_drop_product({**stored, "variant_ids": [10, 11], "mockup_urls": [{"color": "Black", "url": "https://img/black.jpg"}]})
        card = self._client().get("/ui/merch/ep_1/card").text
        self.assertIn('title="Black"', card)
        self.assertIn('title="White"', card)
        self.assertIn(">Sizes<", card)
        self.assertIn(">M<", card)
        self.assertNotIn(">White</span>", card)
        tee = next(p for p in pipeline.episode_design_view(self.ep)["products"] if p["blank_id"] == "oversized-tee")
        self.assertEqual(tee["colors"], ["Black", "White"])
        self.assertEqual(tee["sizes"], ["M", "L"])
        with patch.object(printify_client, "wait_until_unlocked", side_effect=lambda pid: created[pid]), \
                patch.object(printify_client, "set_variants", side_effect=set_variants):
            pipeline.set_review_color(self.ep, stored["id"], "White")
        fresh = next(p for p in store.list_drop_products(pipeline.episode_drop("ep_1")["id"]) if p["id"] == stored["id"])
        self.assertEqual(sorted(fresh["variant_ids"]), [10, 11, 12, 13])
        self.assertEqual(fresh["review_color"], "White")

    def test_previews_create_drafts_from_raw_products(self):
        drop = self._designed()
        store.save_drop_product({"drop_id": drop["id"], "blank_id": "cap", "status": "designed"})
        created = self._connect()
        self.assertEqual(pipeline.episode_design_view(self.ep)["products"], [])
        with self.assertRaises(ValueError):
            self._previews(())
        with self.assertRaises(ValueError):
            self._previews(("missing",))
        with self.assertRaises(ValueError):
            pipeline.approve_episode_design(self.ep)
        result = self._previews()
        self.assertEqual(result["status"], "preview")
        self.assertEqual(sorted(c["blueprint_id"] for c in created.values()), [77, 1382])
        self.assertTrue(all(c["variant_ids"] == [10, 11, 12, 13] and c["price_cents"] == 3000 for c in created.values()))
        self.assertTrue(all(p["review_color"] == "Black" for p in pipeline._selected_products(result)))
        self.assertTrue(all(c["position"] == "front" and catalog.GENERATED_TAG in c["tags"] for c in created.values()))
        self.assertTrue(all(c["title"].endswith(("T-shirt", "Hoodie")) for c in created.values()))
        self.assertEqual(printify_client.upload_image.call_count, 1)
        self.assertTrue(printify_client.upload_image.call_args.kwargs["data"])
        printify_client.publish_product.assert_not_called()
        self.assertFalse(pipeline.publish_episode_design(self.ep))
        view = pipeline.episode_design_view(self.ep)
        self.assertTrue(view["reviewing"])
        self.assertTrue(all(p["mockup_url"].startswith("https://img/") for p in view["products"]))
        self.assertTrue(all(p["mockups"] for p in view["products"]))
        self.assertEqual({p["print_file_url"] for p in view["products"]}, {drop["design_url"]})

    def test_editing_replaces_only_changed_drafts(self):
        self._designed()
        created = self._connect()
        self._previews(("oversized-tee", "hoodie", "cap"))
        before = {c["blueprint_id"]: pid for pid, c in created.items()}
        pipeline.edit_selection(self.ep)
        same = {"colors": ["Black"], "sizes": ["M", "L"], "price": 30}
        with self._sync_jobs():
            pipeline.create_previews(self.ep, {"oversized-tee": same, "hoodie": {**same, "price": 40}})
        after = {c["blueprint_id"]: pid for pid, c in created.items()}
        self.assertEqual(sorted(after), [77, 1382])
        self.assertEqual(after[1382], before[1382])
        self.assertNotEqual(after[77], before[77])
        self.assertEqual(printify_client.upload_image.call_count, 2)

    def test_failed_create_can_be_retried(self):
        self._designed()
        created = self._connect()
        real = printify_client.create_product.side_effect

        def flaky(**kwargs):
            if kwargs["blueprint_id"] == 77:
                raise printify_client.PrintifyError("down")
            return real(**kwargs)

        printify_client.create_product.side_effect = flaky
        self.assertEqual(self._previews()["status"], "create_failed")
        self.assertTrue(pipeline.episode_design_view(self.ep)["selecting"])
        printify_client.create_product.side_effect = real
        self.assertEqual(self._previews()["status"], "preview")
        self.assertEqual(len(created), 2)

    def test_dashboard_sales(self):
        from app.merch import sales

        self._connect()
        orders = [
            {"status": "fulfilled", "line_items": [{"quantity": 2, "metadata": {"price": 2500}}]},
            {"status": "canceled", "line_items": [{"quantity": 1, "metadata": {"price": 9999}}]},
        ]
        sales._cache.update(at=0.0, value=None)
        with patch.object(printify_client, "list_orders", return_value=orders):
            page = self._client().get("/ui/dashboard/merch-sales").text
        sales._cache.update(at=0.0, value=None)
        self.assertIn("$50.00", page)
        self.assertIn("1 order · 2 items sold", page)

    def _sync_jobs(self):
        def run(drop_id, message, work, before=None):
            if before:
                before()
            return work()
        return patch.object(pipeline, "_start_job", side_effect=run)

    def test_design_uses_the_chosen_settings(self):
        self.ep.merch_punchline = "Meeting crashout"
        view = pipeline.episode_design_view(self.ep)
        self.assertEqual(view["design_form"]["values"]["punchline"], "Meeting crashout")
        self.assertEqual(view["design_form"]["values"]["character_id"], "gary")
        self.assertIsNone(pipeline.episode_drop("ep_1"))
        form = {"punchline": "New line here", "character_id": "chloe", "pose": "custom",
                "pose_custom": "Holding a trophy", "template": "round-badge", "description": "Mostly purple"}
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")) as gen:
            done = self._client().post("/ui/merch/ep_1/design", data=form)
        self.assertEqual(done.status_code, 200)
        self.assertEqual(gen.call_args.args[1:], ("New line here", "chloe"))
        self.assertEqual(gen.call_args.kwargs["pose"], "Holding a trophy")
        self.assertIn("round badge", gen.call_args.kwargs["template"])
        self.assertEqual(gen.call_args.kwargs["description"], "Mostly purple")
        self.assertEqual(self.ep.merch_punchline, "New line here")
        view = pipeline.episode_design_view(self.ep)
        self.assertIsNone(view["design_form"])
        self.assertTrue(view["can_redesign"])
        again = pipeline.episode_design_view(self.ep, editing=True)["design_form"]["values"]
        self.assertEqual((again["pose"], again["pose_custom"], again["template"]), ("custom", "Holding a trophy", "round-badge"))

    def test_none_and_all_character_choices(self):
        self.ep.merch_punchline = "Meeting crashout"
        options = pipeline.episode_design_view(self.ep)["design_form"]["characters"]
        self.assertEqual([o["label"] for o in options[:2]], ["None", "All"])
        form = {"punchline": "Meeting crashout", "character_id": "none", "pose": "custom", "template": "round-badge"}
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")) as gen:
            drop = pipeline.generate_episode_design(self.ep, form)
            self.assertEqual(gen.call_args.args[2], "none")
            self.assertEqual(gen.call_args.kwargs["pose"], "")
            self.assertNotIn("character", gen.call_args.kwargs["template"])
            page = self._client().get("/ui/merch/ep_1/card?edit=1").text
            self.assertIn('data-merch-choice="pose" hidden', page)
            self.assertEqual(pipeline._product_title(drop, {"label": "Tee"}), "Crash Out 'Meeting crashout' Tee")
            self.assertEqual(pipeline._collection_handles(drop, {"retail_price_usd": 30}, {}), ["text"])
            drop = pipeline.generate_episode_design(self.ep, {**form, "character_id": "all", "pose": "shrug"})
            drop = pipeline.choose_designs(self.ep, [pipeline.gallery_of(drop)[-1]["id"]])
        self.assertEqual(gen.call_args.args[2], "all")
        self.assertIn("shrugging", gen.call_args.kwargs["pose"])
        self.assertIn("the group", gen.call_args.kwargs["template"])
        self.assertEqual(pipeline._collection_handles(drop, {"retail_price_usd": 30}, {}), ["group"])
        self.assertEqual(catalog.shop_tag({"product_type": "T-shirts", "label": "T-shirt"}), "Apparel")
        self.assertEqual(catalog.shop_tag({"product_type": "Mugs", "label": "Mug"}), "Drinkware")
        self.assertEqual(catalog.shop_tag({"product_type": "Posters", "label": "Die-Cut Magnets"}), "Stickers & Magnets")
        self.assertEqual(catalog.shop_tag({"product_type": "Caps", "label": "Cap"}), "Accessories")
        self.assertIn("Apparel", pipeline._tags(drop, ["group"], {"product_type": "Hoodies"}))

    def test_none_and_all_renders(self):
        ep = SimpleNamespace(id="ep_1", user_id=None)
        good = MagicMock(status_code=200)
        good.json.return_value = {"data": [{"b64_json": base64.b64encode(composer.encode(_art())).decode()}]}
        with patch.object(designer.artwork, "_record_usage"), \
                patch.object(designer.requests, "post", return_value=good) as post:
            designer._render(ep, "k", "Hello there", "none")
            self.assertTrue(post.call_args.args[0].endswith("/images/generations"))
            prompt = post.call_args.kwargs["json"]["prompt"]
            self.assertIn("text-only", prompt)
            self.assertNotIn("model sheet", prompt)
            designer._render(ep, "k", "Hello there", "all")
        self.assertTrue(post.call_args.args[0].endswith("/images/edits"))
        files = [f[1][0] for f in post.call_args.kwargs["files"]]
        prompt = post.call_args.kwargs["data"]["prompt"]
        for cid, name, _ in composer.cast():
            self.assertIn(f"{cid}.png", files)
            self.assertIn(f"official model sheet of {name}", prompt)
        self.assertIn("group portrait", prompt)
        for choice in ("none", "all"):
            self.assertEqual(composer.compose_fallback("Hello there", choice).size, (1500, 1800))

    def test_punchline_suggestions_load_into_the_design_form(self):
        from app.merch import suggestions

        self.ep.merch_punchline = "Meeting crashout"
        client = self._client()
        self.assertIn("/ui/merch/ep_1/punchlines", client.get("/ui/merch/ep_1/card").text)
        with patch("app.studio.artwork.api_key_for", return_value=""), patch("app.state.state_manager", MagicMock()):
            loaded = client.get("/ui/merch/ep_1/punchlines", params={"current": "Meeting crashout"}).text
        self.assertEqual(loaded.count("<option"), 4)
        self.assertIn("Custom…", loaded)
        self.assertEqual(len(self.ep.script[suggestions.KEY]), 3)
        self.assertNotIn("/ui/merch/ep_1/punchlines", client.get("/ui/merch/ep_1/card").text)

    def test_stored_connection_error_is_readable_and_dismissable(self):
        drop = self._designed()
        raw = "HTTPSConnectionPool(host='api.openai.com', port=443): Max retries exceeded with url: /v1/images/edits"
        store.save_drop({**drop, "error_message": raw})
        view = pipeline.episode_design_view(self.ep)
        self.assertEqual(view["error"], "Could not reach OpenAI. Check the internet connection and try again.")
        self.assertTrue(view["can_dismiss"])
        page = self._client().post("/ui/merch/ep_1/dismiss-error").text
        self.assertNotIn("Could not reach OpenAI", page)
        self.assertEqual(store.get_drop(drop["id"])["error_message"], "")
        store.save_drop({**drop, "status": "design_failed", "error_message": "boom"})
        self.assertEqual(pipeline.dismiss_error(self.ep)["error_message"], "boom")

    def test_pose_and_template_choices_show_images(self):
        from app.merch import design_options

        self.ep.merch_punchline = "Meeting crashout"
        folder = os.path.join(self.tmp.name, "options")
        with patch.object(design_options, "MERCH_OPTIONS_DIR", folder):
            client = self._client()
            self.assertNotIn("data-merch-choice-menu", client.get("/ui/merch/ep_1/card").text)
            os.makedirs(os.path.join(folder, "pose"))
            _art((128, 128)).save(design_options.image_path("pose", "shrug"), "WEBP")
            page = client.get("/ui/merch/ep_1/card").text
        self.assertEqual(page.count("data-merch-choice-menu"), 1)
        self.assertIn("/static/assets/merch-options/pose/shrug.webp", page)
        self.assertIn('data-value="custom"', page)

    def test_empty_merch_line_makes_a_character_only_design(self):
        self.ep.merch_punchline = "Meeting crashout"
        form = {"punchline": "", "character_id": "chloe", "template": "round-badge"}
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")) as gen:
            self._client().post("/ui/merch/ep_1/design", data=form)
        self.assertEqual(gen.call_args.args[1:], ("", "chloe"))
        self.assertNotIn("lettering", gen.call_args.kwargs["template"])
        drop = pipeline.episode_drop("ep_1")
        self.assertEqual(drop["punchline"], "")
        self.assertEqual(self.ep.merch_punchline, "Meeting crashout")
        self.assertEqual(pipeline._product_title(drop, {"label": "Tee"}), "Chloe Crash Out Tee")
        self.assertEqual(pipeline.episode_design_view(self.ep)["punchline"], "Chloe design")
        again = pipeline.episode_design_view(self.ep, editing=True)["design_form"]
        self.assertEqual(again["values"]["punchline"], "")
        self.assertTrue(again["punchlines"]["custom"])
        with self.assertRaisesRegex(ValueError, "merch line or choose a character"):
            pipeline.generate_episode_design(self.ep, {**form, "character_id": "none"})
        for cid in ("chloe", "all"):
            prompt = designer.build_prompt("", cid)
            self.assertIn("character-only", prompt)
            self.assertNotIn("punchline", prompt)
            self.assertEqual(composer.compose_fallback("", cid).size, (1500, 1800))

    def test_invalid_design_settings_are_refused(self):
        good = {"punchline": "Meeting crashout", "character_id": "gary"}
        for bad in ({"punchline": "no"}, {"character_id": "nobody"}, {"pose": "custom"}, {"template": "x"}):
            with self.assertRaises(ValueError):
                pipeline.generate_episode_design(self.ep, {**good, **bad})
        page = self._client().post("/ui/merch/ep_1/design", data={**good, "punchline": "no", "description": "Keep me"})
        self.assertIn("5 to 60 characters", page.text)
        self.assertIn("Keep me", page.text)
        self.assertIsNone(pipeline.episode_drop("ep_1"))

    def test_failed_redesign_keeps_image_and_settings(self):
        drop = self._designed()
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=RuntimeError("boom")):
            after = pipeline.generate_episode_design(self.ep, {"punchline": "Another line", "character_id": "chloe"})
        self.assertEqual((after["status"], after["design_url"], after["punchline"], after["character_id"]),
                         ("designed", drop["design_url"], "Meeting crashout", "gary"))
        self.assertEqual(self.ep.merch_punchline, "Meeting crashout")

    def test_view_states(self):
        drop = self._designed()
        view = pipeline.episode_design_view(self.ep)
        self.assertEqual([d["url"] for d in view["designs"]], [drop["design_url"]])
        self.assertTrue(view["selecting"])
        store.save_drop({**drop, "status": "design_failed", "error_message": "boom"})
        view = pipeline.episode_design_view(self.ep)
        self.assertTrue(view["design_form"])
        self.assertEqual(view["error"], "boom")
        store.save_drop_product({"drop_id": drop["id"], "blank_id": "hoodie", "printify_product_id": "x"})
        self.assertIsNotNone(pipeline.episode_design_view(self.ep, editing=True)["design_form"])
        store.save_drop({**drop, "status": "pending_sync"})
        self.assertIsNone(pipeline.episode_design_view(self.ep, editing=True)["design_form"])

    def test_another_image_is_kept_beside_the_first(self):
        drop = self._designed()
        first = drop["design_url"]
        with patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")):
            after = pipeline.design_drop(drop["id"])
        gallery = pipeline.gallery_of(after)
        self.assertEqual(len(gallery), 2)
        self.assertEqual(after["design_url"], first)
        self.assertTrue(media.read(first))
        self.assertTrue(media.read(gallery[1]["url"]))
        self.assertEqual([row["selected"] for row in gallery], [True, False])
        view = pipeline.episode_design_view(self.ep)
        self.assertEqual([d["url"] for d in view["designs"]], [first, gallery[1]["url"]])
        self.assertTrue(view["can_choose"])
        card = self._client().get("/ui/merch/ep_1/card").text
        self.assertIn("Use selected images", card)
        self.assertIn(gallery[1]["url"], card)
        chosen = pipeline.choose_designs(self.ep, [row["id"] for row in gallery])
        self.assertEqual([row["selected"] for row in pipeline.gallery_of(chosen)], [True, True])
        self._connect()
        self._previews(("oversized-tee",))
        products = pipeline._selected_products(store.get_drop(drop["id"]))
        self.assertEqual(len(products), 2)
        self.assertEqual({p["print_file_url"] for p in products}, {first, gallery[1]["url"]})
        card = self._client().get("/ui/merch/ep_1/card").text
        self.assertEqual(card.count('class="merch-option merch-choice-card merch-preview-card"'), 1)
        self.assertEqual(card.count('data-merch-slide data-product-id='), 2)
        self.assertIn("data-merch-slide-next", card)
        self.assertIn("data-merch-slide-prev", card)
        self.assertIn("Add More Products", card)

    def test_failed_regeneration_keeps_previous_design(self):
        drop = self._designed()
        with patch.object(designer, "generate", side_effect=RuntimeError("boom")):
            after = pipeline.design_drop(drop["id"])
        self.assertEqual(after["status"], "designed")
        self.assertEqual(after["design_url"], drop["design_url"])
        self.assertEqual(len(pipeline.gallery_of(after)), 1)

    def test_episode_publish_waits_for_stores(self):
        drop = self._designed()
        with patch.object(pipeline, "stores_ready", return_value=True):
            self.assertFalse(pipeline.publish_episode_design(self.ep))
        self._connect()
        self._previews()
        pipeline.approve_episode_design(self.ep)
        with patch.object(pipeline, "stores_ready", return_value=False), \
                patch.object(pipeline, "start_publish_job") as start:
            self.assertFalse(pipeline.publish_episode_design(self.ep))
            start.assert_not_called()
        with patch.object(pipeline, "stores_ready", return_value=True), \
                patch.object(pipeline, "start_publish_job") as start:
            self.assertTrue(pipeline.publish_episode_design(self.ep))
            start.assert_called_once_with(drop["id"], recheck=False)

    def test_interrupted_job_is_recovered(self):
        drop = store.save_drop({**self._drop(), "status": "designing"})
        self.assertEqual(pipeline.recover_interrupted(drop)["status"], "design_failed")

    def _printify(self, confirm=True, fail_publish=False):
        created = {}

        counter = iter(range(1, 1000))

        def create(**kwargs):
            pid = f"pf{next(counter)}"
            images = [{"src": f"https://img/{pid}.jpg", "is_default": True, "variant_ids": list(kwargs.get("variant_ids") or [])}]
            created[pid] = {
                **kwargs, "id": pid, "images": images,
                "variants": [{"id": vid, "title": "M / Black", "is_enabled": True} for vid in kwargs.get("variant_ids") or []],
            }
            return created[pid]

        def publish(pid):
            if fail_publish:
                raise printify_client.PrintifyError("publish down")
            if confirm:
                created[pid]["external"] = {"id": "99", "handle": "https://shop.example.com/products/tee"}

        return created, [
            patch.object(pipeline, "printify_configured", return_value=True),
            patch.object(pipeline, "shopify_configured", return_value=True),
            patch.object(pipeline, "add_product_to_collections"),
            patch.object(pipeline, "set_product_metafields"),
            patch.object(pipeline, "product_details", return_value={"handle": "tee", "onlineStoreUrl": "https://shop.example.com/products/tee"}),
            patch.object(printify_client, "upload_image", return_value={"id": "img1", "width": 600, "height": 720}),
            patch.object(printify_client, "get_upload", return_value={"id": "img1", "width": 600, "height": 720}),
            patch.object(printify_client, "create_product", side_effect=create),
            patch.object(printify_client, "get_product", side_effect=lambda pid: created[pid]),
            patch.object(printify_client, "publish_product", side_effect=publish),
            patch.object(printify_client, "wait_for_shopify_product", side_effect=lambda pid: created[pid]),
        ]

    def test_publish_live(self):
        drop_id, created = self._ready_to_publish()
        result = pipeline.publish_drop(drop_id)
        self.assertEqual(result["status"], "live")
        self.assertEqual(len(created), 2)
        self.assertEqual(printify_client.publish_product.call_count, 2)
        self.assertEqual(printify_client.upload_image.call_count, 1)
        self.assertEqual(self.ep.merch_listing["store_permalink"], "https://shop.example.com/products/tee")
        self.assertEqual(len(store.live_products_by_episode()["ep_1"]), 2)
        self.assertTrue(media.read(result["design_preview_url"]))

    def test_add_more_products_to_live_merch(self):
        drop_id, created = self._ready_to_publish()
        pipeline.publish_drop(drop_id)
        client = self._client()
        self.assertIn("Add More Products", client.get("/ui/merch/ep_1/card").text)
        add_card = client.get("/ui/merch/ep_1/card?add=1").text
        self.assertIn("Add more products", add_card)
        self.assertNotIn("Find a new product in the Printify catalog", add_card)
        picker = client.get("/ui/merch/ep_1/catalog?add=1").text
        self.assertNotIn('value="hoodie"', picker)
        self.assertIn('value="mug"', picker)

        real = printify_client.create_product.side_effect
        printify_client.create_product.side_effect = printify_client.PrintifyError("down")
        with self._sync_jobs():
            page = client.post("/ui/merch/ep_1/previews", data={
                "adding": "1", "blank_id": "mug", "colors-mug": ["White"],
                "sizes-mug": ["L"], "price-mug": "19"}).text
            self.assertIn("Retry previews", page)
            self.assertNotIn("Edit selection", page)
            printify_client.create_product.side_effect = real
            page = client.post("/ui/merch/ep_1/retry-previews").text
            self.assertIn("Draft in Printify", page)
            self.assertEqual(len(created), 3)
            self.assertEqual(pipeline.discard_added(self.ep)["status"], "live")
            self.assertEqual(len(created), 2)
            pipeline.create_previews(self.ep, {"mug": {"colors": ["White"], "sizes": ["L"], "price": 19}}, adding=True)
            with self.assertRaises(ValueError):
                pipeline.edit_selection(self.ep)
            client.post("/ui/merch/ep_1/publish")
        drop = store.get_drop(drop_id)
        self.assertEqual(drop["status"], "live")
        self.assertEqual(len(pipeline._selected_products(drop)), 3)
        self.assertEqual(printify_client.publish_product.call_count, 3)

    def test_retry_does_not_duplicate(self):
        drop_id, created = self._ready_to_publish(fail_publish=True)
        self.assertEqual(pipeline.publish_drop(drop_id)["status"], "failed")

        def ok(pid):
            created[pid]["external"] = {"id": "5", "handle": "tee"}

        printify_client.publish_product.side_effect = ok
        self.assertEqual(pipeline.publish_drop(drop_id)["status"], "live")
        self.assertEqual(len(created), 2)

    def test_pending_sync_and_recheck(self):
        drop_id, created = self._ready_to_publish(confirm=False)
        self.assertEqual(pipeline.publish_drop(drop_id)["status"], "pending_sync")
        self.assertIn("Shopify has not confirmed", self._client().get("/ui/merch/ep_1/card").text)
        pipeline._JOBS[drop_id] = {"status": "running", "message": "Publishing…", "error": ""}
        page = self._client().get("/ui/merch/ep_1/card").text
        self.assertIn('class="merch-publishing"', page)
        self.assertIn("Publishing</span>", page)
        pipeline._JOBS.clear()
        for info in created.values():
            info["external"] = {"id": "7", "handle": "/products/tee"}
        self.assertEqual(pipeline.publish_drop(drop_id, recheck=True)["status"], "live")

    def test_preview_refresh_keeps_a_newer_status(self):
        drop_id, created = self._ready_to_publish()
        product = store.list_drop_products(drop_id)[0]
        stale = {**product, "mockup_urls": [], "status": "pending_sync"}
        store.save_drop_product({**product, "status": "live"})
        blank = next(b for b in store.list_blanks() if b["id"] == product["blank_id"])
        pipeline._preview_product(stale, blank)
        fresh = next(p for p in store.list_drop_products(drop_id) if p["id"] == product["id"])
        self.assertEqual(fresh["status"], "live")

    def _updates(self, created):
        def update(method, path, **kwargs):
            product = created[path.split("/")[-1].removesuffix(".json")]
            product.update(kwargs["json"])
            return product
        return patch.object(printify_client, "_request", side_effect=update)

    def test_live_merch_options_can_be_edited(self):
        drop_id, created = self._ready_to_publish()
        pipeline.publish_drop(drop_id)
        client = self._client()
        card = client.get("/ui/merch/ep_1/card").text
        self.assertIn("Generate another image", card)
        self.assertLess(card.index("Add More Products"), card.index("card?options=1"))
        self.assertIn("Edit products", client.get("/ui/merch/ep_1/card?options=1").text)
        editor = client.get("/ui/merch/ep_1/catalog?options=1").text
        self.assertIn('name="colors-hoodie" value="Black" data-merch-color checked', editor)
        self.assertIn(">Colors<", editor)
        self.assertIn(">Sizes<", editor)
        self.assertNotIn("Preview color", editor)
        self.assertNotIn('name="sizes-hoodie"', editor)
        self.assertNotIn('value="mug"', editor)
        self.assertNotIn("data-merch-remove", editor)
        same = {"options": "1", "blank_id": ["hoodie"], "colors-hoodie": ["Black"], "price-hoodie": "30"}
        with self._sync_jobs(), patch.object(printify_client, "_shop_id", return_value="1"), \
                self._updates(created), patch.object(printify_client, "republish_variants") as again:
            empty = client.post("/ui/merch/ep_1/previews", data=same)
            self.assertEqual(empty.headers["HX-Retarget"], "#merch-picker-error")
            page = client.post("/ui/merch/ep_1/previews", data={
                **same, "colors-hoodie": ["White"], "price-hoodie": "35"}).text
        self.assertIn("Live on Shopify", page)
        again.assert_called_once()
        hoodie = next(p for p in store.list_drop_products(drop_id) if p["blank_id"] == "hoodie")
        self.assertEqual(hoodie["variant_ids"], [10, 11, 12, 13])
        self.assertEqual(hoodie["review_color"], "White")
        self.assertEqual(hoodie["retail_price_usd"], 35)
        sent = {v["id"]: v for v in created[hoodie["printify_product_id"]]["variants"]}
        self.assertTrue(sent[10]["is_enabled"])
        self.assertEqual(sent[12]["price"], 3500)
        self.assertEqual(store.get_drop(drop_id)["status"], "live")

    def test_draft_options_can_be_edited_and_removed(self):
        drop_id, created = self._ready_to_publish()
        with self._sync_jobs(), patch.object(printify_client, "_shop_id", return_value="1"), \
                self._updates(created), patch.object(printify_client, "republish_variants") as again:
            with self.assertRaises(ValueError):
                pipeline.edit_options(self.ep, {}, {"hoodie", "oversized-tee"})
            result = pipeline.edit_options(
                self.ep, {"hoodie": {"colors": ["White"], "price": 30}}, {"oversized-tee"})
        again.assert_not_called()
        self.assertEqual(result["status"], "preview")
        hoodie = pipeline._selected_products(store.get_drop(drop_id))[0]
        self.assertEqual(hoodie["variant_ids"], [10, 11, 12, 13])
        self.assertEqual(hoodie["review_color"], "White")
        self.assertEqual(len(created), 1)

    def test_preview_card_can_remove_one_draft(self):
        drop_id, created = self._ready_to_publish()
        client = self._client()
        card = client.get("/ui/merch/ep_1/card").text
        self.assertIn("data-merch-remove-product", card)
        tee = next(p for p in store.list_drop_products(drop_id) if p["blank_id"] == "oversized-tee")
        hoodie = next(p for p in store.list_drop_products(drop_id) if p["blank_id"] == "hoodie")
        removed = client.post("/ui/merch/ep_1/remove-product", data={"product_id": tee["id"]})
        self.assertNotIn("oversized-tee", [p["blank_id"] for p in pipeline._selected_products(store.get_drop(drop_id))])
        self.assertIn("merch-preview-card", removed.text)
        self.assertNotIn("data-merch-remove-product", removed.text)
        last = client.post("/ui/merch/ep_1/remove-product", data={"product_id": hoodie["id"]})
        self.assertIn("Keep at least one product.", last.text)
        self.assertEqual(len(pipeline._selected_products(store.get_drop(drop_id))), 1)
        self.assertEqual(len(created), 1)

    def test_mixed_merch_can_be_edited(self):
        drop_id, created = self._ready_to_publish()
        pipeline.publish_drop(drop_id)
        with self._sync_jobs():
            pipeline.create_previews(self.ep, {"mug": {"colors": ["White"], "sizes": ["L"], "price": 19}}, adding=True)
        pipeline.approve_episode_design(self.ep)
        client = self._client()
        card = client.get("/ui/merch/ep_1/card").text
        self.assertIn("Generate another image", card)
        self.assertIn("card?options=1", card)
        self.assertIn("<h5>Products Preview</h5>", card)
        self.assertIn("<h5>Live Products</h5>", card)
        self.assertIn("merch-live-card", card)
        self.assertIn("1 product", card)
        self.assertNotIn("3 products", card)
        self.assertIn("data-merch-discard", card)
        self.assertIn("Removing…", card)
        self.assertIn("data-merch-new", card)
        self.assertLess(card.index("Remove new products"), card.index("Add More Products"))
        self.assertLess(card.index("Add More Products"), card.index('aria-label="Edit products"'))
        self.assertLess(card.index("Products Preview"), card.index("data-merch-new"))
        self.assertLess(card.index("data-merch-new"), card.index("Live Products"))
        self.assertIn("<h6>Live Products</h6>", client.get("/ui/merch/ep_1/catalog?options=1").text)
        form = {"punchline": "Meeting crashout", "character_id": "gary"}
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=RuntimeError("boom")):
            self.assertEqual(pipeline.generate_episode_design(self.ep, form)["status"], "ready")
        with self._sync_jobs(), patch.object(printify_client, "_shop_id", return_value="1"), self._updates(created), \
                patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")), \
                patch.object(printify_client, "republish_print") as reprint, \
                patch.object(printify_client, "republish_variants") as again:
            kept = pipeline.generate_episode_design(self.ep, form)
            self.assertEqual(kept["status"], "ready")
            self.assertEqual(len(pipeline.gallery_of(kept)), 2)
            self.assertEqual(reprint.call_count, 0)
            mug = next(p for p in store.list_drop_products(drop_id) if p["blank_id"] == "mug")
            self.assertNotEqual(mug["print_file_url"], pipeline.gallery_of(kept)[1]["url"])
            after = pipeline.choose_designs(self.ep, [pipeline.gallery_of(kept)[1]["id"]])
            self.assertEqual(after["status"], "preview")
            self.assertEqual(reprint.call_count, 2)
            mug = next(p for p in store.list_drop_products(drop_id) if p["blank_id"] == "mug")
            self.assertEqual((mug["status"], mug["print_file_url"]), ("created", after["design_url"]))
            result = pipeline.edit_options(self.ep, {
                "hoodie": {"colors": ["White"], "price": 30},
                "mug": {"colors": ["White"], "price": 19}})
            self.assertEqual(result["status"], "preview")
            again.assert_not_called()
            hoodie = next(p for p in store.list_drop_products(drop_id) if p["blank_id"] == "hoodie")
            self.assertEqual(hoodie["review_color"], "White")
            self.assertEqual(pipeline.edit_options(self.ep, {}, {"mug"})["status"], "live")
        self.assertEqual(printify_client.publish_product.call_count, 2)

    def test_live_print_can_be_replaced(self):
        drop_id, created = self._ready_to_publish()
        before = pipeline.publish_drop(drop_id)
        client = self._client()
        self.assertIn("Design settings", client.get("/ui/merch/ep_1/card?edit=1").text)
        form = {"punchline": "Meeting crashout", "character_id": "gary"}
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=RuntimeError("boom")):
            failed = pipeline.generate_episode_design(self.ep, form)
        self.assertEqual((failed["status"], failed["design_url"]), ("live", before["design_url"]))

        printify_client.upload_image.return_value = {"id": "img2", "width": 600, "height": 720}
        printify_client.get_upload.return_value = {"id": "img2", "width": 600, "height": 720}
        with self._sync_jobs(), patch.object(printify_client, "_shop_id", return_value="1"), self._updates(created), \
                patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")), \
                patch.object(printify_client, "republish_print",
                             side_effect=[None, printify_client.PrintifyError("down"), None]) as again:
            kept = pipeline.generate_episode_design(self.ep, form)
            self.assertEqual((kept["status"], kept["design_url"]), ("live", before["design_url"]))
            self.assertEqual(len(pipeline.gallery_of(kept)), 2)
            after = pipeline.choose_designs(self.ep, [pipeline.gallery_of(kept)[1]["id"]])
            self.assertEqual(after["status"], "failed")
            self.assertNotEqual(after["design_url"], before["design_url"])
            self.assertEqual(pipeline.publish_drop(drop_id)["status"], "live")
        self.assertEqual(again.call_count, 3)
        self.assertEqual(len(created), 2)
        for product in store.list_drop_products(drop_id):
            self.assertEqual(product["print_file_url"], after["design_url"])
            self.assertEqual(product["variant_ids"], [10, 11, 12, 13])
            area = created[product["printify_product_id"]]["print_areas"][0]
            self.assertEqual(area["placeholders"][0]["images"][0]["id"], "img2")

    def test_print_file_is_resized_to_the_product_area(self):
        art = Image.new("RGBA", (400, 800), (0, 0, 0, 0))
        ImageDraw.Draw(art).rectangle([40, 40, 360, 760], fill=(255, 0, 120, 255))
        fitted = composer.resize_for_print(art, 1500, 600)
        self.assertEqual(fitted.size, (1500, 600))
        box = fitted.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box[0], 0)
        self.assertGreaterEqual(box[1], 0)
        self.assertLessEqual(box[2], 1500)
        self.assertLessEqual(box[3], 600)
        self.assertLess(box[2] - box[0], 1500)
        drop = self._designed()
        self._connect()
        uploaded = []

        def capture(name, data=None, url=""):
            uploaded.append(composer.decode(data).size)
            return {"id": "img1", "width": 600, "height": 720}

        with patch.object(printify_client, "upload_image", side_effect=capture):
            self._previews(("oversized-tee",))
        self.assertEqual(uploaded, [(1000, 1200)])
        self.assertEqual(len(pipeline._selected_products(store.get_drop(drop["id"]))), 1)


class MerchPartsTest(unittest.TestCase):
    def test_edited_punchline_survives_script_approval(self):
        from app.agents import agent_m_orchestrator as orch

        script = {"merch_punchline_trigger": "My Own Line", "merch_punchline_edited": True}
        ep = SimpleNamespace(id="ep_1", script=script, selected_concept={"episode_name": "Pitch Title"},
                             merch_punchline="My Own Line", status="", current_gateway=2, gate_history=[])
        state = SimpleNamespace(episodes={"ep_1": ep}, save=MagicMock())
        with patch.object(orch, "state_manager", state), \
                patch("app.infra.notifications.resolve_stale_notifications"), \
                patch.object(orch.orchestrator, "validate_script_qa", return_value=(True, "")), \
                patch.object(orch.orchestrator, "log"):
            orch.orchestrator.approve_gateway("ep_1", 2, {"script": script})
        self.assertEqual(ep.merch_punchline, "My Own Line")

    def test_s3_storage_writes_no_local_file(self):
        client = MagicMock()
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(media, "MERCH_MEDIA_DIR", tmp), \
                patch.object(media.storage, "s3_enabled", return_value=True), \
                patch.object(media.storage.s3_service, "_s3_client", client):
            url = media.save("drop_x", "main", b"png")
            self.assertEqual(os.listdir(tmp), [])
            self.assertTrue(client.put_object.call_args.kwargs["Key"].startswith("outputs/merch/drop_x/"))
            client.get_object.return_value = {"Body": io.BytesIO(b"png")}
            self.assertEqual(media.read(url), b"png")
            client.put_object.side_effect = RuntimeError("denied")
            with self.assertRaises(media.MediaError):
                media.save("drop_x", "main", b"png")

    def test_media_path_validation(self):
        self.assertFalse(media.is_media_path("merch/../secret.png"))
        self.assertFalse(media.is_media_url("/outputs/episodes/a.png"))

    def test_printify_upload_endpoint(self):
        with patch.object(printify_client, "_request", return_value={"id": "1"}) as req:
            printify_client.upload_image("a.png", url="https://s3/a.png")
        self.assertEqual(req.call_args.args[1], "/uploads/images.json")
        self.assertEqual(req.call_args.kwargs["json"]["url"], "https://s3/a.png")

    def test_prompt_includes_design_choices(self):
        prompt = designer.build_prompt("Hello there", "gary", pose="shrugging", template="a round badge",
                                       description="Mostly purple")
        for part in ("Pose: shrugging.", "Layout template: a round badge.", "Mostly purple"):
            self.assertIn(part, prompt)
        self.assertIn("Choose the pose", designer.build_prompt("Hello there", "gary"))

    def test_placement_fits_area(self):
        spot = printify_client.placements("i", 1000, 2000, 1000, 1000)[0]
        self.assertEqual(spot["scale"], 0.5)
        self.assertEqual(len(printify_client.placements("i", 1000, 1200, 2700, 1140, wrap=True)), 2)

    def test_solid_background_removed(self):
        im = Image.new("RGBA", (400, 400), (0, 255, 0, 255))
        ImageDraw.Draw(im).rectangle([100, 100, 300, 300], fill=(200, 0, 0, 255))
        out = composer.remove_solid_background(im)
        self.assertEqual(out.getpixel((5, 5))[3], 0)
        self.assertEqual(out.getpixel((200, 200))[3], 255)

    def test_text_check_regenerates_once(self):
        ep = SimpleNamespace(id="ep_1", user_id=None)
        with patch.object(designer.artwork, "api_key_for", return_value="k"), \
                patch.object(designer, "_render", return_value=_art()) as render, \
                patch.object(designer, "read_text", side_effect=["MEETNG CRASHOT", "MEETING CRASHOUT"]), \
                patch.object(composer, "PRINT_LONG_SIDE", 800):
            _, source, note = designer.generate(ep, "Meeting crashout", "gary")
        self.assertEqual(render.call_count, 2)
        self.assertEqual((source, note), ("ai", ""))

    def test_opaque_image_is_retried_then_rejected(self):
        ep = SimpleNamespace(id="ep_1", user_id=None)
        opaque = Image.linear_gradient("L").resize((200, 200)).convert("RGBA")
        with patch.object(designer, "_render", side_effect=[opaque, _art()]) as render:
            self.assertTrue(composer.has_transparency(designer._render_transparent(ep, "k", "Hello", "gary")))
            self.assertEqual(render.call_count, 2)
        with patch.object(designer, "_render", return_value=opaque), self.assertRaises(RuntimeError):
            designer._render_transparent(ep, "k", "Hello", "gary")

    def test_render_falls_back_without_transparency(self):
        ep = SimpleNamespace(id="ep_1", user_id=None, script={}, selected_concept={})
        bad = SimpleNamespace(status_code=400, text="Transparent background is not supported")
        good = MagicMock(status_code=200)
        good.json.return_value = {"data": [{"b64_json": base64.b64encode(composer.encode(_art())).decode()}]}
        with patch.object(designer.artwork, "_record_usage"), \
                patch.object(designer, "_request", side_effect=[bad, good]) as req:
            designer._render(ep, "k", "Hello", "gary")
        self.assertFalse(req.call_args.args[4])

    def test_connection_failures_are_retried(self):
        import socket
        import requests
        from app.merch import network

        with patch("socket.getaddrinfo", side_effect=socket.gaierror(11001, "getaddrinfo failed")):
            try:
                requests.post("https://api.openai.com/v1/images/edits", timeout=5)
            except requests.ConnectionError as exc:
                offline = exc
        self.assertTrue(network.not_connected(offline))
        self.assertFalse(network.not_connected(requests.ConnectionError("reset")))
        good = MagicMock(status_code=200)
        with patch.object(network, "DELAYS", (0, 0)), patch.object(network, "_down_until", 0.0):
            with patch.object(designer.requests, "post", side_effect=[offline, good]) as post:
                self.assertIs(designer._request("k", [], "p", "1024x1024", True), good)
            self.assertEqual(post.call_count, 2)
            with patch.object(designer.requests, "post", side_effect=offline) as post:
                with self.assertRaisesRegex(RuntimeError, "Could not reach OpenAI"):
                    designer._request("k", [], "p", "1024x1024", True)
                self.assertEqual(post.call_count, 3)
                with self.assertRaises(RuntimeError):
                    designer._request("k", [], "p", "1024x1024", True)
                self.assertEqual(post.call_count, 4)

    def test_shopify_creates_missing_collection(self):
        calls = []

        def fake(query, variables=None):
            calls.append(query)
            if "collectionByIdentifier" in query:
                return {"collectionByIdentifier": None}
            if "collectionCreate" in query:
                return {"collectionCreate": {"collection": {"id": "gid://c/1"}, "userErrors": []}}
            return {}

        with patch.object(shopify_client, "graphql", side_effect=fake):
            self.assertEqual(shopify_client.add_product_to_collections("gid://p/1", ["gary"]), ["gary"])
        self.assertTrue(any("collectionCreate" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
