"""Local HTTPS listener for Instagram OAuth.

Meta only redirects to HTTPS. On a development machine this listener receives that
redirect and hands it to the regular HTTP server on the same machine.
"""
from __future__ import annotations

import datetime
import ipaddress
import logging
import os
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List
from urllib.parse import parse_qs, urlencode, urlparse

from app.config import config
from app.paths import LOCAL_TLS_CERT, LOCAL_TLS_DIR, LOCAL_TLS_KEY
from app.publish.instagram_oauth import CALLBACK_PATH, InstagramOAuthError, local_relay_target

logger = logging.getLogger("app.publish.instagram_local_relay")

_lock = threading.Lock()
_servers: List[ThreadingHTTPServer] = []


def local_redirect_uri() -> str:
    return (config.instagram_local_redirect_uri or "").strip()


def ensure_certificate() -> None:
    """Create a certificate valid only for localhost, once per machine."""
    if os.path.isfile(LOCAL_TLS_CERT) and os.path.isfile(LOCAL_TLS_KEY):
        return
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Crash Out local Instagram login")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_encipherment=True, content_commitment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    os.makedirs(LOCAL_TLS_DIR, exist_ok=True)
    with open(LOCAL_TLS_KEY, "wb") as fh:
        fh.write(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ))
    os.chmod(LOCAL_TLS_KEY, 0o600)
    with open(LOCAL_TLS_CERT, "wb") as fh:
        fh.write(cert.public_bytes(serialization.Encoding.PEM))


def relay_location(path: str) -> str:
    """Where to send a request that reached the HTTPS listener, or "" to refuse it."""
    parsed = urlparse(path)
    if parsed.path != CALLBACK_PATH:
        return ""
    query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    target = local_relay_target(query.get("state"))
    if not target:
        return ""
    keep = {k: query[k] for k in ("code", "state", "error", "error_description") if query.get(k)}
    return f"{target}?{urlencode(keep)}"


class _Handler(BaseHTTPRequestHandler):
    timeout = 15

    def do_GET(self) -> None:
        location = relay_location(self.path)
        if location:
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"This Instagram login expired. Go back to Crash Out and click Connect again."
        self.send_response(400)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass  # The request line carries the OAuth code.


class _TLSServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, context: ssl.SSLContext):
        self.context = context
        super().__init__(address, _Handler)

    def finish_request(self, request, client_address) -> None:
        # Handshake in the worker thread so an idle browser connection cannot block others.
        request.settimeout(15)
        try:
            tls = self.context.wrap_socket(request, server_side=True)
        except OSError:
            return
        try:
            self.RequestHandlerClass(tls, client_address, self)
        except OSError:
            pass
        finally:
            tls.close()


class _TLSServer6(_TLSServer):
    address_family = socket.AF_INET6


def start_local_relay() -> str:
    """Start the listener if needed and return the redirect URI to give Meta."""
    uri = local_redirect_uri()
    parsed = urlparse(uri)
    if parsed.scheme != "https" or parsed.hostname not in {"localhost", "127.0.0.1"} or parsed.path != CALLBACK_PATH:
        raise InstagramOAuthError(
            f"INSTAGRAM_LOCAL_REDIRECT_URI must look like https://localhost:8443{CALLBACK_PATH}."
        )
    port = parsed.port or 443
    with _lock:
        if _servers:
            return uri
        try:
            ensure_certificate()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(LOCAL_TLS_CERT, LOCAL_TLS_KEY)
            _servers.append(_TLSServer(("127.0.0.1", port), context))
        except (OSError, ImportError) as exc:
            logger.warning("Local Instagram relay could not start: %s", exc)
            raise InstagramOAuthError(
                f"Could not start the local HTTPS listener on port {port}. Free that port and try again."
            ) from None
        if socket.has_ipv6:
            try:
                _servers.append(_TLSServer6(("::1", port), context))
            except OSError:
                pass
        for server in _servers:
            threading.Thread(target=server.serve_forever, daemon=True, name="instagram-local-relay").start()
    logger.info("Local Instagram HTTPS listener on port %d", port)
    return uri


def stop_local_relay() -> None:
    with _lock:
        while _servers:
            server = _servers.pop()
            server.shutdown()
            server.server_close()
