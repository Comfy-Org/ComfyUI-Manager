"""A configured ssl_cert_file is trusted by the Manager download paths (#1618).

Each case runs in a child process against a local HTTPS server holding a
127.0.0.1 certificate from a throwaway CA. The child clears SSL_CERT_FILE
and proxy variables first, so the only way the configured CA can be trusted
is the config.ini option itself. Nothing leaves 127.0.0.1.
"""
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import warm_python
from manager_test_utils import GLOB_DIR

FILE_BYTES = b"ssl-cert-file-bytes"
DATA_JSON = {"list": []}

OPENSSL_CONFIG = """
[req]
distinguished_name = dn
prompt = no
[dn]
CN = ComfyUI-Manager ssl test CA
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
subjectAltName = IP:127.0.0.1,DNS:localhost
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid, issuer
"""


@pytest.fixture(scope="module")
def certdir(tmp_path_factory):
    if shutil.which("openssl") is None:
        pytest.skip("the openssl command is needed to create the test certificates")
    path = tmp_path_factory.mktemp("ssl-cert-file")
    config = path / "openssl.cnf"
    config.write_text(OPENSSL_CONFIG, encoding="utf-8")

    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=path, check=True, capture_output=True)

    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
            "-config", str(config), "-extensions", "ca", "-keyout", "ca.key", "-out", "ca.pem")
    ext = path / "leaf.ext"
    ext.write_text(LEAF_EXTENSIONS, encoding="utf-8")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
            "-config", str(config), "-keyout", "leaf.key", "-out", "leaf.csr")
    openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-set_serial", "1", "-days", "2", "-extfile", str(ext), "-extensions", "leaf",
            "-out", "leaf.pem")
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
            "-config", str(config), "-extensions", "ca", "-keyout", "other-ca.key", "-out", "other-ca.pem")
    return path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/nodes/test-node/install":
            body, content_type = b'{"id": "test-node", "version": "1.0.0"}', "application/json"
        elif self.path.startswith("/nodes/"):
            body, content_type = b'{"ok": true}', "application/json"
        elif self.path.startswith("/data.json"):
            body, content_type = json.dumps(DATA_JSON).encode(), "application/json"
        else:
            body, content_type = FILE_BYTES, "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def server_url(certdir):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(str(certdir / "leaf.pem"), str(certdir / "leaf.key"))
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"https://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


CHILD = r'''
import asyncio, json, logging, os, sys, types
logged = []
class Logged(logging.Handler):
    def emit(self, record):
        logged.append(record.getMessage())
logging.getLogger().addHandler(Logged())
for name in list(os.environ):
    if name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "COMFYUI_MANAGER_ARIA2_SERVER") or name.lower().endswith("_proxy"):
        del os.environ[name]
tmp = sys.argv[4]
stub = types.ModuleType("folder_paths")
stub.get_user_directory = lambda: tmp
stub.get_system_user_directory = lambda *a, **k: os.path.join(tmp, "sysuser")
sys.modules["folder_paths"] = stub
glob_dir, url, ca_file = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, glob_dir)
import manager_core
import manager_util
config_path = os.path.join(tmp, "config.ini")
with open(config_path, "w") as f:
    f.write("[default]\n")
    if ca_file:
        f.write("ssl_cert_file = " + ca_file + "\n")
    if sys.argv[5] == "bypass_ssl":
        f.write("bypass_ssl = True\n")
manager_core.manager_config_path = config_path
manager_core.cached_config = None
cfg = manager_core.get_config()
out = {
    "settings_ssl_cert_file": cfg.get("ssl_cert_file", "<ABSENT>"),
    "util_ssl_cert_file": getattr(manager_util, "ssl_cert_file", "<ABSENT>"),
    "logged": [line for line in logged if "ssl_cert_file" in line],
}

def attempt(name, fn):
    try:
        out[name] = {"ok": True, "value": fn()}
    except Exception as e:
        entry = {"ok": False, "error_type": type(e).__module__ + "." + type(e).__qualname__, "error": type(e).__name__ + ": " + str(e)[:300]}
        reason = getattr(e, "reason", None)
        if reason is not None:
            entry["reason_type"] = type(reason).__module__ + "." + type(reason).__qualname__
        out[name] = entry

dest_agent = os.path.join(tmp, "agent.bin")
def via_agent():
    manager_core.manager_downloader.download_url_with_agent(url + "/file.bin", dest_agent)
    return open(dest_agent, "rb").read().decode()

def via_basic():
    destdir = os.path.join(tmp, "basic")
    manager_core.manager_downloader.basic_download_url(url + "/file.bin", destdir, "basic.bin")
    return open(os.path.join(destdir, "basic.bin"), "rb").read().decode()

def via_cnr():
    import cnr_utils
    cnr_utils.base_url = url
    return cnr_utils.all_versions_of_node("test-node")

def via_cnr_install():
    import cnr_utils
    cnr_utils.base_url = url
    return cnr_utils.install_node("test-node").version

def via_get_data():
    return asyncio.run(manager_util.get_data(url + "/data.json", silent=True))

stub_tv = types.ModuleType("torchvision")
stub_datasets = types.ModuleType("torchvision.datasets")
stub_utils = types.ModuleType("torchvision.datasets.utils")
def fake_download_url(url, folder, filename):
    import urllib.request
    os.makedirs(folder, exist_ok=True)
    with urllib.request.urlopen(url) as r, open(os.path.join(folder, filename), "wb") as f:
        f.write(r.read())
stub_utils.download_url = fake_download_url
sys.modules["torchvision"] = stub_tv
sys.modules["torchvision.datasets"] = stub_datasets
sys.modules["torchvision.datasets.utils"] = stub_utils

def via_download_url():
    destdir = os.path.join(tmp, "download_url")
    manager_core.manager_downloader.download_url(url + "/file.bin", destdir, "download_url.bin")
    return open(os.path.join(destdir, "download_url.bin"), "rb").read().decode()

attempt("agent", via_agent)
attempt("basic", via_basic)
attempt("cnr", via_cnr)
attempt("cnr_install", via_cnr_install)
attempt("get_data", via_get_data)
attempt("download_url", via_download_url)
print(json.dumps(out))
'''


def run_child(url, ca_file, bypass_ssl=False):
    env = {k: v for k, v in os.environ.items()
           if k not in ("SSL_CERT_FILE", "SSL_CERT_DIR", "COMFYUI_MANAGER_ARIA2_SERVER") and not k.lower().endswith("_proxy")}
    with tempfile.TemporaryDirectory(prefix="cm_ssl_cert_") as tmp:
        done = warm_python.run(CHILD, str(GLOB_DIR), url, str(ca_file or ""), tmp, "bypass_ssl" if bypass_ssl else "", timeout=180, env=env)
        assert done.returncode == 0, done.stderr[-3000:]
        return json.loads(done.stdout.strip().splitlines()[-1])


def assert_fetched_by_all_download_paths(result):
    assert result["agent"] == {"ok": True, "value": FILE_BYTES.decode()}, result
    assert result["basic"] == {"ok": True, "value": FILE_BYTES.decode()}, result
    assert result["cnr"] == {"ok": True, "value": {"ok": True}}, result
    assert result["cnr_install"] == {"ok": True, "value": "1.0.0"}, result
    assert result["get_data"] == {"ok": True, "value": DATA_JSON}, result
    assert result["download_url"] == {"ok": True, "value": FILE_BYTES.decode()}, result


def test_configured_ca_file_is_trusted_by_all_download_paths(certdir, server_url):
    result = run_child(server_url, certdir / "ca.pem")
    assert result["settings_ssl_cert_file"] == str(certdir / "ca.pem"), result
    assert result["util_ssl_cert_file"] == str(certdir / "ca.pem"), result
    assert_fetched_by_all_download_paths(result)


def assert_rejected_by_the_certificate(result):
    expected_types = {
        "agent": "URLError",
        "basic": "SSLError",
        "cnr": "SSLError",
        "cnr_install": "SSLError",
        "get_data": "ClientConnectorCertificateError",
        "download_url": "URLError",
    }
    for name in expected_types:
        entry = result[name]
        assert entry["ok"] is False, (name, result)
        assert entry["error_type"].endswith(expected_types[name]), (name, result)
        assert "certificate verify failed" in entry["error"].lower(), (name, result)
        if name in ("agent", "download_url"):
            assert entry.get("reason_type", "").endswith("SSLCertVerificationError"), (name, result)


def test_untrusted_certificate_is_still_rejected_without_a_configured_ca(server_url):
    assert_rejected_by_the_certificate(run_child(server_url, None))


def test_certificate_of_a_ca_that_is_not_in_the_configured_file_is_rejected(certdir, server_url):
    assert_rejected_by_the_certificate(run_child(server_url, certdir / "other-ca.pem"))


def test_bypass_ssl_accepts_the_certificate_that_the_configured_ca_file_rejects(certdir, server_url):
    assert_fetched_by_all_download_paths(run_child(server_url, certdir / "other-ca.pem", bypass_ssl=True))


UNLOADABLE = [
    "a file that does not exist", "an empty file", "a file without a certificate", "a folder",
    pytest.param("a file that cannot be read", marks=pytest.mark.skipif(
        sys.platform == "win32" or os.geteuid() == 0, reason="needs a file that its owner cannot read")),
]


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


@pytest.mark.parametrize("kind", UNLOADABLE)
def test_ssl_cert_file_that_cannot_be_loaded_is_reported_and_ignored(kind, server_url, tmp_path):
    ca_file = unloadable_ca_file(kind, tmp_path)
    result = run_child(server_url, ca_file)
    assert result["settings_ssl_cert_file"] == "", result
    assert result["util_ssl_cert_file"] == "", result
    assert len(result["logged"]) == 1 and result["logged"][0].startswith(ignored(ca_file)), result
    assert_rejected_by_the_certificate(result)


def test_bypass_ssl_with_an_ssl_cert_file_that_cannot_be_loaded_reports_it_and_fetches(server_url, tmp_path):
    ca_file = unloadable_ca_file("a file without a certificate", tmp_path)
    result = run_child(server_url, ca_file, bypass_ssl=True)
    assert len(result["logged"]) == 1 and result["logged"][0].startswith(ignored(ca_file)), result
    assert_fetched_by_all_download_paths(result)


def test_ssl_cert_file_value_with_a_percent_is_read_verbatim(certdir, server_url, tmp_path):
    percent_dir = tmp_path / "ca%dir"
    percent_dir.mkdir()
    ca_file = percent_dir / "ca.pem"
    shutil.copy(certdir / "ca.pem", ca_file)
    result = run_child(server_url, ca_file)
    assert result["settings_ssl_cert_file"] == str(ca_file), result
    assert result["agent"]["ok"] is True, result


PRESTARTUP_CHILD = r'''
import ast, configparser, json, os, sys, urllib.request
for name in list(os.environ):
    if name in ("SSL_CERT_FILE", "SSL_CERT_DIR") or name.lower().endswith("_proxy"):
        del os.environ[name]
source, url, settings = sys.argv[1:4]
check = next(node for node in ast.parse(open(source, encoding="utf-8").read()).body
             if isinstance(node, ast.FunctionDef) and node.name == "check_bypass_ssl")
config = configparser.ConfigParser(strict=False, interpolation=None)
config.read_string(settings)
scope = {"default_conf": config["default"], "manager_config_path": "config.ini", "os": os}
exec(compile(ast.Module(body=[check], type_ignores=[]), source, "exec"), scope)
scope["check_bypass_ssl"]()
try:
    print(json.dumps({"fetched": urllib.request.urlopen(url + "/file.bin").read().decode()}))
except Exception as e:
    print(json.dumps({"error": type(e).__name__, "reason": type(getattr(e, "reason", None)).__name__}))
'''


def urlopen_after_prestartup(url, ca_file, bypass_ssl=False):
    settings = f"[default]\nssl_cert_file = {ca_file}\n" + ("bypass_ssl = True\n" if bypass_ssl else "")
    env = {k: v for k, v in os.environ.items()
           if k not in ("SSL_CERT_FILE", "SSL_CERT_DIR") and not k.lower().endswith("_proxy")}
    done = warm_python.run(PRESTARTUP_CHILD, str(GLOB_DIR.parent / "prestartup_script.py"), url, settings, timeout=60, env=env)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1]), "Using the configured CA certificate file" in done.stdout


FETCHED_BY_URLLIB = {"fetched": FILE_BYTES.decode()}
REJECTED_BY_URLLIB = {"error": "URLError", "reason": "SSLCertVerificationError"}


def test_prestartup_makes_the_configured_ca_file_the_default_of_urllib(certdir, server_url):
    assert urlopen_after_prestartup(server_url, certdir / "ca.pem") == (FETCHED_BY_URLLIB, True)


def test_prestartup_leaves_urllib_rejecting_the_certificate_of_a_ca_that_is_not_in_the_file(certdir, server_url):
    assert urlopen_after_prestartup(server_url, certdir / "other-ca.pem") == (REJECTED_BY_URLLIB, True)


def test_prestartup_with_bypass_ssl_accepts_the_certificate_that_the_configured_ca_file_rejects(certdir, server_url):
    assert urlopen_after_prestartup(server_url, certdir / "other-ca.pem", bypass_ssl=True) == (FETCHED_BY_URLLIB, False)


def test_prestartup_with_bypass_ssl_does_not_read_an_ssl_cert_file_that_cannot_be_loaded(server_url, tmp_path):
    ca_file = unloadable_ca_file("a file without a certificate", tmp_path)
    assert urlopen_after_prestartup(server_url, ca_file, bypass_ssl=True) == (FETCHED_BY_URLLIB, False)


@pytest.mark.parametrize("kind", UNLOADABLE)
def test_prestartup_leaves_the_default_of_urllib_when_the_ca_file_cannot_be_loaded(kind, server_url, tmp_path):
    assert urlopen_after_prestartup(server_url, unloadable_ca_file(kind, tmp_path)) == (REJECTED_BY_URLLIB, False)
