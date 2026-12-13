"""E2E tests for git-clone-based node installation via ComfyUI Manager API.

Starts a real ComfyUI instance and installs custom nodes by URL (nightly mode):
the server reserves the install, and the next start clones it.

Requires a pre-built E2E environment (from setup_e2e_env.py).
Set E2E_ROOT env var to point at it, or the tests will be skipped.

Supply-chain safety policy:
    Only install from verified, controllable authors (ltdrdata).

Usage:
    E2E_ROOT=/tmp/e2e_full_test pytest tests/e2e/test_e2e_git_clone.py -v
"""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
import requests

E2E_ROOT = os.environ.get("E2E_ROOT", "")
COMFYUI_PATH = os.path.join(E2E_ROOT, "comfyui") if E2E_ROOT else ""
CUSTOM_NODES = os.path.join(COMFYUI_PATH, "custom_nodes") if COMFYUI_PATH else ""

PORT = 8198  # Different port from endpoint tests to avoid conflicts
BASE_URL = f"http://127.0.0.1:{PORT}"

REPO_TEST1 = "https://github.com/ltdrdata/nodepack-test1-do-not-install"
PACK_TEST1 = "nodepack-test1-do-not-install"
PACK_KEY = PACK_TEST1

RESERVED_FILE = (
    os.path.join(COMFYUI_PATH, "user", "__manager", "startup-scripts", "reserved-actions.json")
    if COMFYUI_PATH
    else ""
)

POLL_TIMEOUT = 60
POLL_INTERVAL = 1.0

APPLY_TIMEOUT = 300

pytestmark = pytest.mark.skipif(
    not E2E_ROOT or not os.path.isfile(os.path.join(E2E_ROOT, ".e2e_setup_complete")),
    reason="E2E_ROOT not set or E2E environment not ready",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_comfyui_proc: subprocess.Popen | None = None
_log_file = None


def _venv_python() -> str:
    if sys.platform == "win32":
        return os.path.join(E2E_ROOT, "venv", "Scripts", "python.exe")
    return os.path.join(E2E_ROOT, "venv", "bin", "python")


def _cm_cli_path() -> str:
    if sys.platform == "win32":
        return os.path.join(E2E_ROOT, "venv", "Scripts", "cm-cli.exe")
    return os.path.join(E2E_ROOT, "venv", "bin", "cm-cli")


def _ensure_cache():
    """Run cm-cli update-cache (blocking) to populate Manager cache before tests.

    Timeout is generous (600s): update-cache downloads the full DB lists
    over the network and routinely exceeds 120s on slow links, which used
    to fail the whole module at setup.
    """
    env = {**os.environ, "COMFYUI_PATH": COMFYUI_PATH}
    r = subprocess.run(
        [_cm_cli_path(), "update-cache"],
        capture_output=True, text=True, timeout=600, env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(f"update-cache failed:\n{r.stderr}")


def _start_comfyui(ready_timeout: int = 120) -> int:
    global _comfyui_proc, _log_file  # noqa: PLW0603
    log_dir = os.path.join(E2E_ROOT, "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "comfyui.log")
    # Open the log file for the subprocess. We must keep this fd open while
    # the process runs, but MUST close it on any exit path to avoid handle
    # leaks (particularly on Windows where open handles block rmtree).
    log_file = open(log_path, "w")  # noqa: SIM115
    _log_file = log_file

    def _read_tail() -> str:
        with open(log_path) as f:
            return f.read()[-2000:]

    # With a session, the Manager asks for its restart with <session>.reboot and exit 0 instead of
    # re-executing itself, which on Windows starts a process that this harness would not own.
    session = os.path.join(log_dir, "comfyui-session")
    env = {
        **os.environ,
        "COMFYUI_PATH": COMFYUI_PATH,
        "PYTHONUNBUFFERED": "1",
        "__COMFY_CLI_SESSION__": session,
    }
    command = [_venv_python(), "-u", os.path.join(COMFYUI_PATH, "main.py"),
               "--listen", "127.0.0.1", "--port", str(PORT),
               "--cpu", "--enable-manager"]
    if os.path.exists(session + ".reboot"):
        os.remove(session + ".reboot")
    try:
        _comfyui_proc = subprocess.Popen(command, stdout=log_file, stderr=subprocess.STDOUT, env=env)
        deadline = time.monotonic() + ready_timeout
        while time.monotonic() < deadline:
            try:
                r = requests.get(f"{BASE_URL}/system_stats", timeout=2)
                if r.status_code == 200:
                    return _comfyui_proc.pid
            except requests.ConnectionError:
                pass
            if _comfyui_proc.poll() is not None:
                if _comfyui_proc.returncode != 0 or not os.path.exists(session + ".reboot"):
                    log_file.close()
                    raise RuntimeError(
                        f"ComfyUI exited with code {_comfyui_proc.returncode}:\n{_read_tail()}"
                    )
                os.remove(session + ".reboot")
                _comfyui_proc = subprocess.Popen(command, stdout=log_file, stderr=subprocess.STDOUT, env=env)
            time.sleep(1)
        raise RuntimeError(
            f"ComfyUI did not start within {ready_timeout}s. Log:\n{_read_tail()}"
        )
    except Exception:
        # Ensure log_file handle is released on any failure
        try:
            log_file.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def _stop_comfyui():
    """Stop ComfyUI process."""
    global _comfyui_proc, _log_file  # noqa: PLW0603
    if _comfyui_proc is None:
        return
    _comfyui_proc.terminate()
    try:
        _comfyui_proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        _comfyui_proc.kill()
    _comfyui_proc = None
    if _log_file is not None:
        _log_file.close()
        _log_file = None


def _stop_and_apply() -> int:
    _stop_comfyui()
    return _start_comfyui(ready_timeout=APPLY_TIMEOUT)


def _queue_task(task: dict) -> None:
    """Queue a Manager task and start the worker."""
    resp = requests.post(f"{BASE_URL}/v2/manager/queue/task", json=task, timeout=10)
    resp.raise_for_status()
    requests.post(f"{BASE_URL}/v2/manager/queue/start", headers={"Content-Type": "application/json"}, timeout=10)


def _reserved() -> dict:
    resp = requests.get(f"{BASE_URL}/v2/manager/reserved", timeout=10)
    resp.raise_for_status()
    return resp.json()


def _remove_reservations() -> None:
    if RESERVED_FILE and os.path.isfile(RESERVED_FILE):
        os.remove(RESERVED_FILE)


def _wait_task(ui_id: str) -> dict:
    def _entry():
        resp = requests.get(
            f"{BASE_URL}/v2/manager/queue/history",
            params={"ui_id": ui_id},
            timeout=10,
        )
        return resp.json().get("history") if resp.status_code == 200 else None

    assert _wait_for(lambda: bool(_entry())), (
        f"Task {ui_id!r} did not reach queue/history within {POLL_TIMEOUT}s"
    )
    return _entry()


def _installed_list() -> dict:
    resp = requests.get(f"{BASE_URL}/v2/customnode/installed", timeout=10)
    resp.raise_for_status()
    return resp.json()


def _remove_pack(name: str) -> None:
    """Remove a node pack from custom_nodes.

    On Windows, file locks (antivirus, git handles) can prevent immediate
    deletion. Strategy: retry rmtree, then fall back to rename (moves the
    directory out of the resolver's scan path so stale deps don't leak).
    """
    path = os.path.join(CUSTOM_NODES, name)
    if os.path.islink(path):
        os.unlink(path)
        return
    if not os.path.isdir(path):
        return
    for attempt in range(3):
        try:
            shutil.rmtree(path)
            return
        except OSError:
            if attempt < 2:
                time.sleep(1)
    # Fallback: rename out of custom_nodes so resolver won't scan it
    import uuid
    trash = os.path.join(CUSTOM_NODES, f".trash_{uuid.uuid4().hex[:8]}")
    try:
        os.rename(path, trash)
        shutil.rmtree(trash, ignore_errors=True)
    except OSError:
        shutil.rmtree(path, ignore_errors=True)


def _pack_exists(name: str) -> bool:
    return os.path.isdir(os.path.join(CUSTOM_NODES, name))


def _read_log() -> str:
    """What the running server wrote; each start writes the log anew."""
    with open(os.path.join(E2E_ROOT, "logs", "comfyui.log")) as f:
        return f.read()


def _wait_for(predicate, timeout=POLL_TIMEOUT, interval=POLL_INTERVAL):
    """Poll predicate until True or timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def comfyui():
    """Populate cache, start ComfyUI, stop after all tests."""
    _remove_pack(PACK_TEST1)
    _remove_reservations()
    _ensure_cache()
    pid = _start_comfyui()
    yield pid
    _stop_comfyui()
    _remove_pack(PACK_TEST1)
    _remove_reservations()


@pytest.fixture(scope="module")
def install_record(comfyui):
    _remove_pack(PACK_TEST1)
    assert not _pack_exists(PACK_TEST1), (
        f"Failed to clean {PACK_TEST1} — file locks may be holding the directory"
    )

    _queue_task({
        "ui_id": "e2e-nightly-install",
        "client_id": "e2e-nightly",
        "kind": "install",
        "params": _INSTALL_PARAMS,
    })
    record = SimpleNamespace(
        task=_wait_task("e2e-nightly-install"),
        reserved=_reserved()["reserved"],
        exists_reserved=_pack_exists(PACK_TEST1),
        log_reserved=_read_log(),
    )

    _stop_and_apply()
    applied = _reserved()
    record.reserved_applied = applied["reserved"]
    record.last_result = applied["last_result"]
    record.log_applied = _read_log()
    record.exists_applied = _pack_exists(PACK_TEST1)
    git_dir = os.path.join(CUSTOM_NODES, PACK_TEST1, ".git")
    record.git_dir_applied = os.path.isdir(git_dir)
    record.git_config_applied = None
    if os.path.isfile(os.path.join(git_dir, "config")):
        record.git_config_applied = configparser.ConfigParser()
        record.git_config_applied.read(os.path.join(git_dir, "config"))
    return record


@pytest.fixture(scope="module")
def uninstall_record(install_record):
    assert _pack_exists(PACK_TEST1), "Precondition: the clone must be applied first"
    _queue_task({
        "ui_id": "e2e-nightly-uninst",
        "client_id": "e2e-nightly",
        "kind": "uninstall",
        "params": {
            "node_name": PACK_TEST1,
        },
    })
    record = SimpleNamespace(
        task=_wait_task("e2e-nightly-uninst"),
        reserved=_reserved()["reserved"],
        exists_reserved=_pack_exists(PACK_TEST1),
        installed_reserved=_installed_list(),
    )

    _stop_and_apply()
    applied = _reserved()
    record.reserved_applied = applied["reserved"]
    record.last_result = applied["last_result"]
    record.exists_applied = _pack_exists(PACK_TEST1)
    record.installed_applied = _installed_list()
    return record


# ---------------------------------------------------------------------------
# Tests: nightly (URL) install via Manager API, cloned by the next start
#
# Single sequential test to avoid autouse cleanup races. The task queue
# is async so we poll for completion between steps.
# ---------------------------------------------------------------------------

_INSTALL_PARAMS = {
    "id": PACK_TEST1,
    "selected_version": "nightly",
    "mode": "remote",
    "channel": "default",
    "repository": REPO_TEST1,
    "version": "1.0.0",
}


class TestNightlyInstallCycle:
    """Full nightly install/verify/uninstall cycle in one test class."""

    def test_01_nightly_install_is_reserved(self, install_record):
        assert install_record.task["result"] == "success", install_record.task
        assert install_record.reserved.get(PACK_KEY) == {
            "kind": "install", "version": "nightly",
        }, install_record.reserved
        assert not install_record.exists_reserved, (
            f"{PACK_TEST1} was cloned while its install was only reserved"
        )

    def test_02_the_start_clones_the_requested_repo(self, install_record):
        """The restart clones the reserved repo AND .git/config remote.origin.url matches.

        WI-N strengthening: previously only `pack_exists + .git/ dir`. The
        `.git/` directory alone proves *some* git artifact exists but NOT
        that the clone targeted the requested URL — a regression where the
        manager clones the wrong repo (or a cached stale one) would still
        pass the old test. We now parse `.git/config` and assert the
        `[remote "origin"] url = ...` line matches REPO_TEST1 (with or
        without `.git` suffix — git accepts both forms).
        """
        assert install_record.exists_applied, (
            f"{PACK_TEST1} not cloned by the start that applies the reservation"
        )
        assert install_record.reserved_applied == {}, install_record.reserved_applied
        assert install_record.last_result.get(PACK_KEY) == {
            "kind": "install", "status": "success", "msg": "",
        }, install_record.last_result

        # Verify .git directory exists (git clone, not zip download)
        assert install_record.git_dir_applied, "No .git directory — not a git clone"

        # Parse .git/config for [remote "origin"] url and cross-check against
        # the requested repo URL. Git stores either `REPO` or `REPO.git`.
        cp = install_record.git_config_applied
        assert cp is not None, ".git/config missing — corrupted clone?"
        origin_section = 'remote "origin"'
        assert origin_section in cp, (
            f"[{origin_section}] section missing from .git/config: sections={cp.sections()!r}"
        )
        remote_url = cp[origin_section].get("url", "").rstrip("/")
        acceptable = {REPO_TEST1, REPO_TEST1 + ".git", REPO_TEST1.rstrip("/"), REPO_TEST1.rstrip("/") + ".git"}
        assert remote_url in acceptable or remote_url.rstrip(".git") == REPO_TEST1.rstrip(".git"), (
            f".git/config remote.origin.url mismatch — expected one of "
            f"{sorted(acceptable)}, got {remote_url!r}. The clone targeted "
            f"the wrong repository!"
        )

    def test_03_no_module_error(self, install_record):
        """Neither the server that took the request nor the start that cloned logs a ModuleNotFoundError."""
        for stage, log in (("the request", install_record.log_reserved), ("the clone", install_record.log_applied)):
            assert "ModuleNotFoundError" not in log, (
                f"ModuleNotFoundError in the server log of {stage}"
            )

    def test_04_nightly_uninstall_is_reserved(self, uninstall_record):
        assert uninstall_record.task["result"] == "success", uninstall_record.task
        assert uninstall_record.reserved.get(PACK_KEY) == {
            "kind": "uninstall", "version": None,
        }, uninstall_record.reserved
        assert uninstall_record.exists_reserved, (
            f"{PACK_TEST1} was deleted while the uninstall was only reserved"
        )
        assert PACK_TEST1 in uninstall_record.installed_reserved, (
            f"{PACK_TEST1!r} left /v2/customnode/installed while the uninstall "
            f"was only reserved: {list(uninstall_record.installed_reserved)}"
        )

    def test_05_the_start_uninstalls_the_pack(self, uninstall_record):
        """The restart removes the pack from disk AND from the API installed-index.

        WI-N strengthening: previously FS-only. The installed-index API is the
        authoritative Manager contract; FS-deletion alone is insufficient to
        call the operation "uninstalled". Cross-check that the pack key is
        absent from `/v2/customnode/installed` response.
        """
        assert not uninstall_record.exists_applied, (
            f"{PACK_TEST1} still exists after the start that applies the uninstall"
        )
        assert uninstall_record.last_result.get(PACK_KEY) == {
            "kind": "uninstall", "status": "success", "msg": "",
        }, uninstall_record.last_result

        # API cross-check: pack must be absent from /v2/customnode/installed.
        # Nightly packs appear keyed by directory name (no cnr_id for git-URL installs),
        # so membership check uses the pack's dir name.
        installed = uninstall_record.installed_applied
        assert PACK_TEST1 not in installed, (
            f"FS delete succeeded but {PACK_TEST1!r} still present in "
            f"/v2/customnode/installed — cache-invalidation regression. "
            f"Keys: {list(installed.keys())}"
        )
        # Defensive: also check by aux_id / cnr_id in case of schema variation.
        for pkg_key, pkg in installed.items():
            if isinstance(pkg, dict):
                assert (
                    pkg.get("cnr_id") != PACK_TEST1
                    and pkg.get("aux_id") != PACK_TEST1
                ), (
                    f"Installed entry {pkg_key!r} still references {PACK_TEST1!r} "
                    f"via cnr_id/aux_id: {pkg!r}"
                )


class TestGitBackendLine:
    def test_server_log_has_the_line(self, comfyui):
        with open(os.path.join(E2E_ROOT, "logs", "comfyui.log")) as f:
            log = f.read()

        assert "Using GitPython backend" in log or "Using pygit2 backend" in log

    def test_cm_cli_does_not_write_the_line(self, comfyui):
        r = subprocess.run([_cm_cli_path(), "--help"], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "COMFYUI_PATH": COMFYUI_PATH})

        assert r.returncode == 0, r.stderr
        assert "Using GitPython backend" not in r.stdout + r.stderr
        assert "Using pygit2 backend" not in r.stdout + r.stderr

    def test_cm_cli_writes_no_empty_line_before_the_output_of_its_command(self, comfyui):
        r = subprocess.run([_cm_cli_path(), "simple-show", "snapshot-list"], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "COMFYUI_PATH": COMFYUI_PATH})

        assert r.returncode == 0, r.stderr
        assert not r.stdout.startswith("\n")
