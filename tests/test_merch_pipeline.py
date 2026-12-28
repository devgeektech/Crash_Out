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
        store.invalidate_live_products()

    def _drop(self, line="Meeting crashout"):
        self.ep.merch_punchline = line
        return pipeline.create_drop(self.ep)

    def _designed(self):
        drop = self._drop()
        with patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")):
            return pipeline.design_drop(drop["id"])

    def _ready_to_publish(self):
        drop = self._designed()
        for blank in store.list_blanks():
            store.save_blank({**blank, "printify_blueprint_id": 1, "printify_provider_id": 2, "variant_ids": [10, 11]})
        store.save_connections({"shopify_shop": "demo", "shopify_store_domain": "shop.example.com"})
        pipeline.approve_episode_design(self.ep)
        return drop["id"]

    def test_default_products(self):
        blanks = store.list_blanks(enabled_only=True)
        self.assertEqual([b["label"] for b in blanks], ["T-shirt", "Hoodie", "Sweatshirt", "Mug", "Cap"])
        self.assertTrue(all(b["colors"] == "Black, White" for b in blanks))

    def test_design_waits_for_approval(self):
        drop = self._drop()
        with self.assertRaises(ValueError):
            pipeline.publish_drop(drop["id"])
        with patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")):
            drop = pipeline.design_drop(drop["id"])
        self.assertEqual(drop["status"], "designed")
        with self.assertRaises(ValueError):
            pipeline.publish_drop(drop["id"])
        self.assertEqual(pipeline.approve_episode_design(self.ep)["status"], "ready")
        self.assertTrue(media.is_media_url(drop["design_url"]))
        self.assertFalse(drop["cap_design_url"])
        self.assertEqual(self.ep.merch_mockup_url, drop["design_preview_url"])
        self.assertEqual(len(drop["products"]), 5)
        self.assertEqual({p["print_file_url"] for p in drop["products"]}, {drop["design_url"]})

    def _sync_jobs(self):
        def run(drop_id, message, work, before=None):
            if before:
                before()
            return work()
        return patch.object(pipeline, "_start_job", side_effect=run)

    def test_episode_design_uses_episode_punchline_once(self):
        self.ep.merch_punchline = "Meeting crashout"
        with self._sync_jobs(), patch.object(designer, "generate", side_effect=lambda *a, **k: (_art(), "ai", "")) as gen:
            first = pipeline.ensure_episode_design(self.ep)
            again = pipeline.ensure_episode_design(self.ep)
            self.assertEqual(gen.call_count, 1)
            self.assertEqual(first["id"], again["id"])
            self.assertEqual(first["punchline"], "Meeting crashout")
            self.assertEqual(first["character_id"], "gary")

            self.ep.merch_punchline = "New line here"
            self.assertEqual(pipeline.episode_design_view(self.ep)["action"], "")
            changed = pipeline.ensure_episode_design(self.ep)
        self.assertEqual(changed["id"], first["id"])
        self.assertEqual(changed["punchline"], "New line here")
        self.assertEqual(len(store.list_drops("ep_1")), 1)

    def test_view_states(self):
        self.assertEqual(pipeline.episode_design_view(self.ep)["action"], "Create merch image")
        drop = self._designed()
        view = pipeline.episode_design_view(self.ep)
        self.assertEqual([d["url"] for d in view["designs"]], [drop["design_url"]])
        self.assertEqual(view["action"], "")
        self.assertTrue(view["can_approve"])
        store.save_drop({**drop, "status": "design_failed", "error_message": "boom"})
        view = pipeline.episode_design_view(self.ep)
        self.assertEqual((view["action"], view["error"]), ("Try again", "boom"))

    def test_failed_regeneration_keeps_previous_design(self):
        drop = self._designed()
        with patch.object(designer, "generate", side_effect=RuntimeError("boom")):
            after = pipeline.design_drop(drop["id"])
        self.assertEqual(after["status"], "design_failed")
        self.assertEqual(after["design_url"], drop["design_url"])

    def test_episode_publish_waits_for_stores(self):
        drop = self._designed()
        with patch.object(pipeline, "stores_ready", return_value=True):
            self.assertFalse(pipeline.publish_episode_design(self.ep))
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

        def create(**kwargs):
            pid = f"pf{len(created) + 1}"
            created[pid] = {"id": pid, "images": [{"src": f"https://img/{pid}.jpg", "is_default": True}], **kwargs}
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
        drop_id = self._ready_to_publish()
        created, patches = self._printify()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        result = pipeline.publish_drop(drop_id)
        self.assertEqual(result["status"], "live")
        self.assertEqual(len(created), 5)
        self.assertEqual(printify_client.upload_image.call_count, 1)
        self.assertEqual(self.ep.merch_listing["store_permalink"], "https://shop.example.com/products/tee")
        self.assertEqual(len(store.live_products_by_episode()["ep_1"]), 5)
        self.assertTrue(media.read(result["design_preview_url"]))

    def test_retry_does_not_duplicate(self):
        drop_id = self._ready_to_publish()
        created, patches = self._printify(fail_publish=True)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(pipeline.publish_drop(drop_id)["status"], "failed")

        def ok(pid):
            created[pid]["external"] = {"id": "5", "handle": "tee"}

        printify_client.publish_product.side_effect = ok
        self.assertEqual(pipeline.publish_drop(drop_id)["status"], "live")
        self.assertEqual(len(created), 5)

    def test_pending_sync_and_recheck(self):
        drop_id = self._ready_to_publish()
        created, patches = self._printify(confirm=False)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(pipeline.publish_drop(drop_id)["status"], "pending_sync")
        for info in created.values():
            info["external"] = {"id": "7", "handle": "/products/tee"}
        self.assertEqual(pipeline.publish_drop(drop_id, recheck=True)["status"], "live")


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

    def test_placement_fits_area(self):
        spot = printify_client.placements("i", 1000, 2000, 1000, 1000)[0]
        self.assertEqual(spot["scale"], 0.5)
        self.assertEqual(len(printify_client.placements("i", 1000, 1200, 2700, 1140, wrap=True)), 2)

    def test_catalog_matching(self):
        spot = [{"position": "front", "decoration_method": "dtg", "width": 100, "height": 120}]
        variants = [
            {"id": 1, "options": {"color": "Black", "size": "M"}, "placeholders": spot},
            {"id": 2, "options": {"color": "White", "size": "XXL"}, "placeholders": spot},
            {"id": 3, "options": {"color": "Red", "size": "M"}, "placeholders": spot},
            {"id": 4, "options": {"color": "Black", "size": "M"},
             "placeholders": [{"position": "front", "decoration_method": "embroidery"}]},
        ]
        self.assertEqual(catalog.match_variants(variants, "Black, White", "M, 2XL"), [1, 2])
        self.assertEqual(catalog.missing_colors(variants, [1], "Black, White"), ["White"])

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
