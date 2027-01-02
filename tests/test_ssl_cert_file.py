"""A CA file named by `ssl_cert_file` in config.ini is trusted by the fetches of the Manager (#1618).

Each case runs the real functions in a child process, against a local HTTPS server that holds a
127.0.0.1 certificate from a throwaway CA. The child has no SSL_CERT_FILE and no proxy, so the CA
can be trusted only through config.ini. Nothing leaves 127.0.0.1. A child is needed because
`download_url` and the prestartup script replace the default HTTPS context of their process.

The prestartup script cannot be imported without ComfyUI, so its `read_config` and
`check_bypass_ssl` are taken out of the file as they are.
"""
import asyncio
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
import types
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from _install_flags_testutil import REPO_ROOT, import_reader
from legacy_html_testutil import PACKAGE, load_functions

FILE_BYTES = b"ssl-cert-file-bytes"
LIST = {"list": []}
VERSIONS = [{"version": "1.0.0"}]
VERSION_TO_INSTALL = {"id": "a-nodepack", "version": "1.0.0"}
FETCHED = {
    "agent": {"fetched": FILE_BYTES.decode()},
    "basic": {"fetched": FILE_BYTES.decode()},
    "cnr": {"fetched": VERSIONS},
    "cnr_install": {"fetched": "1.0.0"},
    "get_data": {"fetched": LIST},
    "download_url": {"fetched": FILE_BYTES.decode()},
}
URLOPEN_FETCHED = {"urlopen": {"fetched": FILE_BYTES.decode()}}
REJECTED = {
    "agent": ("URLError", "SSLCertVerificationError"),
    "basic": ("SSLError", "NoneType"),
    "cnr": ("SSLError", "NoneType"),
    "cnr_install": ("SSLError", "NoneType"),
    "get_data": ("ClientConnectorCertificateError", "NoneType"),
    "download_url": ("URLError", "SSLCertVerificationError"),
    "urlopen": ("URLError", "SSLCertVerificationError"),
}

OPENSSL_CONFIG = """
[req]
distinguished_name = dn
prompt = no
[dn]
CN = ComfyUI-Manager ssl_cert_file test CA
[ca]
basicConstraints = critical, CA:TRUE
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
"""
LEAF_EXTENSIONS = """
[leaf]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = IP:127.0.0.1
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid, issuer
"""


def attempt(fetch):
    try:
        return {"fetched": fetch()}
    except Exception as e:
        return {"error": type(e).__name__, "reason": type(getattr(e, "reason", None)).__name__, "text": str(e)}


def fetch_in_child(reader, url, settings, folder):
    def torchvision_download_url(url, folder, filename):
        with urllib.request.urlopen(url) as response, open(os.path.join(folder, filename), "wb") as f:
            f.write(response.read())

    sys.modules["torchvision"] = types.ModuleType("torchvision")
    sys.modules["torchvision.datasets"] = types.ModuleType("torchvision.datasets")
    sys.modules["torchvision.datasets.utils"] = types.SimpleNamespace(download_url=torchvision_download_url)

    sys.path.insert(0, REPO_ROOT)
    core = import_reader(reader)
    from comfyui_manager.common import cnr_utils, context, manager_downloader, manager_util

    with open(context.manager_config_path, "w", encoding="utf-8") as config:
        config.write(settings)
    core.get_config()
    cnr_utils.base_url = url
    file_url = url + "/file.bin"

    def saved(name):
        with open(os.path.join(folder, name), "rb") as f:
            return f.read().decode()

    def agent():
        manager_downloader.download_url_with_agent(file_url, os.path.join(folder, "agent.bin"))
        return saved("agent.bin")

    def basic():
        manager_downloader.basic_download_url(file_url, folder, "basic.bin")
        return saved("basic.bin")

    def cnr():
        return cnr_utils.all_versions_of_node("a-nodepack")

    def cnr_install():
        return cnr_utils.install_node("a-nodepack").version

    def get_data():
        return asyncio.run(manager_util.get_data(url + "/data.json", silent=True))

    def download_url():
        manager_downloader.download_url(file_url, folder, "download_url.bin")
        return saved("download_url.bin")

    return {fetch.__name__: attempt(fetch) for fetch in (agent, basic, cnr, cnr_install, get_data, download_url)}


def urlopen_after_prestartup(url, settings, folder):
    config_path = os.path.join(folder, "config.ini")
    with open(config_path, "w", encoding="utf-8") as config:
        config.write(settings)
    prestartup = load_functions(PACKAGE / "prestartup_script.py", {"read_config", "check_bypass_ssl"},
                                {"manager_config_path": config_path, "os": os})
    prestartup["read_config"]()
    prestartup["check_bypass_ssl"]()

    def urlopen():
        with urllib.request.urlopen(url + "/file.bin") as response:
            return response.read().decode()

    return {"urlopen": attempt(urlopen)}


@pytest.fixture(scope="module")
def certdir(tmp_path_factory):
    if shutil.which("openssl") is None:
        pytest.skip("the openssl command is needed to create the test certificates")
    path = tmp_path_factory.mktemp("ssl-cert-file")
    config = path / "openssl.cnf"
    config.write_text(OPENSSL_CONFIG, encoding="utf-8")
    (path / "leaf.ext").write_text(LEAF_EXTENSIONS, encoding="utf-8")

    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=path, check=True, capture_output=True)

    for name in ("ca", "other-ca"):
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", str(config),
                "-extensions", "ca", "-keyout", f"{name}.key", "-out", f"{name}.pem")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=127.0.0.1", "-config", str(config),
            "-keyout", "leaf.key", "-out", "leaf.csr")
    openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-set_serial", "1",
            "-days", "2", "-extfile", "leaf.ext", "-extensions", "leaf", "-out", "leaf.pem")
    return path


class Served(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path == "/nodes/a-nodepack/install":
            body = json.dumps(VERSION_TO_INSTALL).encode()
        elif self.path.startswith("/nodes/"):
            body = json.dumps(VERSIONS).encode()
        elif self.path == "/data.json":
            body = json.dumps(LIST).encode()
        else:
            body = FILE_BYTES
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def server_url(certdir):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Served)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(str(certdir / "leaf.pem"), str(certdir / "leaf.key"))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{server.server_port}"
    server.shutdown()


def run(child, url, folder, ca_file=None, bypass_ssl=False):
    settings = "[default]\n" + (f"ssl_cert_file = {ca_file}\n" if ca_file else "") + ("bypass_ssl = True\n" if bypass_ssl else "")
    env = {key: value for key, value in os.environ.items()
           if not key.lower().endswith("_proxy") and key not in ("SSL_CERT_FILE", "SSL_CERT_DIR", "COMFYUI_MANAGER_ARIA2_SERVER")}
    done = subprocess.run([sys.executable, __file__, child, url, settings, str(folder)],
                          env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1]), done.stdout + done.stderr


def fetch(*args, **kwargs):
    return run(*args, **kwargs)[0]


def assert_rejected(result):
    assert {name: (entry.get("error"), entry.get("reason")) for name, entry in result.items()} == {name: REJECTED[name] for name in result}
    for entry in result.values():
        assert "certificate verify failed" in entry["text"].lower()


readers = pytest.mark.parametrize("reader", ["glob", "legacy"])


@readers
def test_configured_ca_file_is_trusted_by_all_download_paths(reader, certdir, server_url, tmp_path):
    assert fetch(reader, server_url, tmp_path, certdir / "ca.pem") == FETCHED


@readers
def test_untrusted_certificate_is_still_rejected_without_a_configured_ca(reader, server_url, tmp_path):
    assert_rejected(fetch(reader, server_url, tmp_path))


@readers
def test_certificate_of_a_ca_that_is_not_in_the_configured_file_is_rejected(reader, certdir, server_url, tmp_path):
    assert_rejected(fetch(reader, server_url, tmp_path, certdir / "other-ca.pem"))


@readers
def test_bypass_ssl_accepts_the_certificate_that_the_configured_ca_file_rejects(reader, certdir, server_url, tmp_path):
    assert fetch(reader, server_url, tmp_path, certdir / "other-ca.pem", bypass_ssl=True) == FETCHED


@readers
def test_ssl_cert_file_value_with_a_percent_is_read_verbatim(reader, certdir, server_url, tmp_path):
    ca_file = tmp_path / "ca%dir" / "ca.pem"
    ca_file.parent.mkdir()
    shutil.copy(certdir / "ca.pem", ca_file)

    assert fetch(reader, server_url, tmp_path, ca_file) == FETCHED


UNLOADABLE = [
    "a file that does not exist", "an empty file", "a file without a certificate", "a folder",
    pytest.param("a file that cannot be read", marks=pytest.mark.skipif(
        sys.platform == "win32" or os.geteuid() == 0, reason="needs a file that its owner cannot read")),
]
USING = "Using the configured CA certificate file"


def unloadable_ca_file(kind, folder):
    path = folder / "unloadable-ca.pem"
    if kind == "an empty file":
        path.write_bytes(b"")
    elif kind == "a file without a certificate":
        path.write_text("not a certificate\n", encoding="utf-8")
    elif kind == "a folder":
        path.mkdir()
    elif kind == "a file that cannot be read":
        path.write_bytes(b"")
        path.chmod(0)
    return path


def ignored(ca_file):
    return f"[ComfyUI-Manager] ssl_cert_file = '{ca_file}' in config.ini cannot be loaded as CA certificates and is ignored: "


@readers
@pytest.mark.parametrize("kind", UNLOADABLE)
def test_ssl_cert_file_that_cannot_be_loaded_is_reported_once_and_ignored(reader, kind, server_url, tmp_path):
    ca_file = unloadable_ca_file(kind, tmp_path)

    result, output = run(reader, server_url, tmp_path, ca_file)

    assert_rejected(result)
    assert output.count(ignored(ca_file)) == 1


@readers
def test_bypass_ssl_with_an_ssl_cert_file_that_cannot_be_loaded_reports_it_once_and_fetches(reader, server_url, tmp_path):
    ca_file = unloadable_ca_file("a file without a certificate", tmp_path)

    result, output = run(reader, server_url, tmp_path, ca_file, bypass_ssl=True)

    assert result == FETCHED
    assert output.count(ignored(ca_file)) == 1


def prestartup(*args, **kwargs):
    result, output = run("prestartup", *args, **kwargs)
    return result, USING in output


def test_prestartup_makes_the_configured_ca_file_the_default_of_urllib(certdir, server_url, tmp_path):
    assert prestartup(server_url, tmp_path, certdir / "ca.pem") == (URLOPEN_FETCHED, True)


@pytest.mark.parametrize("ca_file", [None, "other-ca.pem"], ids=["no ssl_cert_file", "a file without the CA of the server"])
def test_prestartup_leaves_urllib_rejecting_a_certificate_that_is_not_trusted(ca_file, certdir, server_url, tmp_path):
    result, using = prestartup(server_url, tmp_path, ca_file and certdir / ca_file)

    assert_rejected(result)
    assert using == bool(ca_file)


def test_prestartup_with_bypass_ssl_accepts_the_certificate_that_the_configured_ca_file_rejects(certdir, server_url, tmp_path):
    assert prestartup(server_url, tmp_path, certdir / "other-ca.pem", bypass_ssl=True) == (URLOPEN_FETCHED, False)


def test_prestartup_with_bypass_ssl_does_not_read_an_ssl_cert_file_that_cannot_be_loaded(server_url, tmp_path):
    ca_file = unloadable_ca_file("a file without a certificate", tmp_path)

    assert prestartup(server_url, tmp_path, ca_file, bypass_ssl=True) == (URLOPEN_FETCHED, False)


@pytest.mark.parametrize("kind", UNLOADABLE)
def test_prestartup_leaves_the_default_of_urllib_when_the_ca_file_cannot_be_loaded(kind, server_url, tmp_path):
    result, using = prestartup(server_url, tmp_path, unloadable_ca_file(kind, tmp_path))

    assert_rejected(result)
    assert not using


if __name__ == "__main__":
    child, *arguments = sys.argv[1:]
    print(json.dumps(urlopen_after_prestartup(*arguments) if child == "prestartup" else fetch_in_child(child, *arguments)))
