"""The TLS adapter against requests/urllib3, over a real local TLS socket.

A throw-away certificate is generated here and a server bound to 127.0.0.1 on
an ephemeral port answers one request; nothing leaves the machine. This is
the check that the adapter's overrides still line up with the installed
requests and urllib3 (init_poolmanager, proxy_manager_for).
"""
import datetime
import http.server
import ipaddress
import ssl
import threading

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from core import tls_trust


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    directory = tmp_path_factory.mktemp("tls")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "synthetic-test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([
                x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = directory / "cert.pem", directory / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"synthetic"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert_file), str(key_file))
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"https://127.0.0.1:{httpd.server_address[1]}/", str(cert_file)
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def _session():
    # Nothing from the machine (proxy variables, CA bundle variables) may change the result.
    session = requests.Session()
    session.trust_env = False
    return session


def _trusting(cert_file):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cert_file)
    return context


def test_a_request_verifies_against_the_adapters_context(server):
    url, cert_file = server
    session = _session()
    session.mount("https://", tls_trust._SystemTrustAdapter(_trusting(cert_file)))
    assert session.get(url, timeout=10).content == b"synthetic"


def test_the_same_server_is_refused_without_that_trust(server):
    url, _ = server
    with pytest.raises(requests.exceptions.SSLError):
        _session().get(url, timeout=10)


def test_a_wrong_hostname_is_still_refused_with_the_context(server):
    url, cert_file = server
    session = _session()
    session.mount("https://", tls_trust._SystemTrustAdapter(_trusting(cert_file)))
    # The certificate names only the IP; this name reaches the same server.
    wrong = url.replace("127.0.0.1", "localhost")
    with pytest.raises(requests.exceptions.SSLError):
        session.get(wrong, timeout=5)


def test_the_proxy_manager_gets_the_context_too(server):
    _, cert_file = server
    context = _trusting(cert_file)
    adapter = tls_trust._SystemTrustAdapter(context)
    manager = adapter.proxy_manager_for("http://127.0.0.1:9")
    assert manager.connection_pool_kw.get("ssl_context") is context
    assert manager.proxy_ssl_context is context


def test_the_pool_manager_got_the_context(server):
    _, cert_file = server
    context = _trusting(cert_file)
    adapter = tls_trust._SystemTrustAdapter(context)
    assert adapter.poolmanager.connection_pool_kw.get("ssl_context") is context
