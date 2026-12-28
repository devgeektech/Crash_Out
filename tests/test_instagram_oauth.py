"""Instagram OAuth connect and disconnect, with Meta and storage mocked."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import config
from app.publish import instagram_local_relay, instagram_oauth, oauth_routes, tokens

FIELDS = (
    "instagram_app_id", "instagram_app_secret", "instagram_config_id", "instagram_access_token",
    "instagram_user_id", "instagram_account_username", "instagram_system_user_id",
    "instagram_publish_connected", "instagram_redirect_uri", "instagram_local_redirect_uri",
)


def _resp(payload, status=200):
    r = MagicMock(status_code=status, content=b"{}")
    r.json.return_value = payload
    return r


def _graph(url, params=None, timeout=None):
    if url.endswith("/oauth/access_token"):
        return _resp({"access_token": "tok"})
    if url.endswith("/me/assigned_instagram_accounts"):
        return _resp({"data": [{"id": "111", "username": "first"}, {"id": "222", "username": "second"}]})
    if url.endswith("/debug_token"):
        return _resp({"data": {"scopes": ["instagram_basic", "instagram_content_publish"]}})
    if url.endswith("/me"):
        return _resp({"id": "sys", "client_business_id": "biz"})
    raise AssertionError(url)


class InstagramOAuthTest(unittest.TestCase):
    def setUp(self):
        saved = {f: getattr(config, f) for f in FIELDS}
        self.addCleanup(lambda: [setattr(config, f, v) for f, v in saved.items()])
        env = patch.dict(os.environ, {f.upper(): "" for f in FIELDS})
        env.start()
        self.addCleanup(env.stop)
        for f in FIELDS:
            setattr(config, f, "")
        config.instagram_app_id = "123"
        config.instagram_app_secret = "secret"
        config.instagram_config_id = "456"
        config.instagram_redirect_uri = "https://admin.example.com/oauth/instagram/callback"
        config.instagram_local_redirect_uri = "https://localhost:8443/oauth/instagram/callback"

        self.env_writes = {}
        p = patch.object(tokens, "set_key", side_effect=lambda _p, k, v: self.env_writes.__setitem__(k, v))
        p.start()
        self.addCleanup(p.stop)
        for target, kw in (
            ("app.db.is_postgres", {"return_value": False}),
            ("app.publish.account_store.is_postgres", {"return_value": False}),
            ("app.auth.middleware.get_current_user", {"return_value": SimpleNamespace(id=1)}),
        ):
            p = patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)

        app = FastAPI()
        app.include_router(oauth_routes.router)
        self.client = TestClient(app, base_url="https://admin.example.com", follow_redirects=False)

    def _start(self):
        r = self.client.get("/oauth/instagram/start?next=/settings")
        self.assertEqual(r.status_code, 302)
        return parse_qs(urlparse(r.headers["location"]).query)

    def test_connect_and_disconnect(self):
        q = self._start()
        self.assertEqual(q["config_id"], ["456"])
        self.assertEqual(q["prompt"], ["login"])
        self.assertEqual(q["redirect_uri"], ["https://admin.example.com/oauth/instagram/callback"])
        with patch.object(instagram_oauth.requests, "get", side_effect=_graph):
            r = self.client.get("/oauth/instagram/callback", params={"code": "c", "state": q["state"][0]})
        self.assertIn("Connected as @first", r.text)
        self.assertTrue(tokens.instagram_is_connected())
        self.assertEqual(config.instagram_user_id, "111")

        with patch("app.publish.account_store.clear_instagram_tokens") as cleared:
            tokens.clear_instagram_connection(user_id=1)
        cleared.assert_called_once()
        self.assertFalse(tokens.instagram_is_connected())
        self.assertEqual(config.instagram_access_token, "")
        self.assertEqual(self.env_writes["INSTAGRAM_ACCESS_TOKEN"], "")
        self.assertEqual(config.instagram_app_secret, "secret")

    def test_database_storage_keeps_token_out_of_env(self):
        with patch("app.db.is_postgres", return_value=True), \
             patch("app.publish.account_store.clear_instagram_tokens"), \
             patch("app.publish.account_store.upsert_account") as upsert:
            tokens.save_instagram_connection(
                access_token="tok", accounts=[{"id": "1", "username": "a"}, {"id": "2", "username": "b"}],
                user_id=1, app_id="123", app_secret="secret",
            )
        self.assertEqual([c.kwargs["make_active"] for c in upsert.call_args_list], [False, True])
        self.assertEqual(upsert.call_args_list[-1].kwargs["external_user_id"], "1")
        self.assertEqual(self.env_writes["INSTAGRAM_ACCESS_TOKEN"], "")

    def test_bad_state_is_rejected(self):
        self._start()
        with patch.object(instagram_oauth.requests, "get") as get:
            r = self.client.get("/oauth/instagram/callback", params={"code": "c", "state": "wrong"})
        get.assert_not_called()
        self.assertIn("Instagram connect failed", r.text)

    def test_missing_config_id(self):
        config.instagram_config_id = ""
        r = self.client.get("/oauth/instagram/start")
        self.assertIn("login configuration ID", r.text)

    def test_no_shared_account(self):
        def graph(url, params=None, timeout=None):
            if url.endswith("/me/assigned_instagram_accounts"):
                return _resp({"data": []})
            return _graph(url, params, timeout)
        with patch.object(instagram_oauth.requests, "get", side_effect=graph):
            with self.assertRaises(instagram_oauth.InstagramOAuthError):
                instagram_oauth.exchange_instagram_code("c", redirect_uri="https://x/cb")

    def test_local_login_uses_local_https_listener(self):
        local = TestClient(self.client.app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        with patch.object(instagram_local_relay, "start_local_relay") as started:
            r = local.get("/oauth/instagram/start")
        started.assert_called_once()
        q = parse_qs(urlparse(r.headers["location"]).query)
        self.assertEqual(q["redirect_uri"], ["https://localhost:8443/oauth/instagram/callback"])

        location = instagram_local_relay.relay_location(f"/oauth/instagram/callback?code=c&state={q['state'][0]}")
        target = urlparse(location)
        self.assertEqual((target.netloc, target.path), ("127.0.0.1:8000", "/oauth/instagram/callback"))

        with patch.object(instagram_oauth.requests, "get", side_effect=_graph) as get:
            done = local.get(f"{target.path}?{target.query}")
        self.assertIn("Connected as @first", done.text)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["redirect_uri"], q["redirect_uri"][0])

    def test_proxied_server_uses_production_callback(self):
        proxied = TestClient(self.client.app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        with patch.object(instagram_local_relay, "start_local_relay") as started:
            r = proxied.get("/oauth/instagram/start", headers={"x-forwarded-proto": "https"})
        started.assert_not_called()
        q = parse_qs(urlparse(r.headers["location"]).query)
        self.assertEqual(q["redirect_uri"], ["https://admin.example.com/oauth/instagram/callback"])

    def test_tampered_relay_state_is_ignored(self):
        state = instagram_oauth.new_instagram_state("localhost", 8000)
        self.assertEqual(instagram_oauth.local_relay_target(state), "http://localhost:8000/oauth/instagram/callback")
        self.assertIsNone(instagram_oauth.local_relay_target(state.replace(".8000.", ".9000.")))
        with patch.object(instagram_oauth.time, "time", return_value=10**12):
            self.assertIsNone(instagram_oauth.local_relay_target(state))

    def test_crash_out_app_has_default_config_id(self):
        config.instagram_config_id = ""
        config.instagram_app_id = "1877136729970201"
        self.assertEqual(self._start()["config_id"], ["1155736340715465"])


if __name__ == "__main__":
    unittest.main()
