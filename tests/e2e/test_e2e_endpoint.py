"""E2E tests for ComfyUI Manager HTTP API endpoints (install/uninstall).

Starts a real ComfyUI instance, exercises the task-queue-based install
and uninstall endpoints, then verifies the results via the installed-list
endpoint and filesystem checks.

Requires a pre-built E2E environment (from setup_e2e_env.sh).
Set E2E_ROOT env var to point at it, or the tests will be skipped.

Install test methodology follows the main comfyui-manager test suite
(tests/glob/test_queue_task_api.py):
    - Uses a CNR-registered package with proper version-based install
    - Verifies .tracking file for CNR installs
    - Checks installed-list API with cnr_id matching
    - Cleans up .disabled/ directory entries

Usage:
    E2E_ROOT=/tmp/e2e_full_test pytest tests/e2e/test_e2e_endpoint.py -v
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest
import requests

E2E_ROOT = os.environ.get("E2E_ROOT", "")
COMFYUI_PATH = os.path.join(E2E_ROOT, "comfyui") if E2E_ROOT else ""
CUSTOM_NODES = os.path.join(COMFYUI_PATH, "custom_nodes") if COMFYUI_PATH else ""
MANAGER_FILES = (
    os.path.join(COMFYUI_PATH, "user", "__manager") if COMFYUI_PATH else ""
)
RESERVED_FILE = (
    os.path.join(MANAGER_FILES, "startup-scripts", "reserved-actions.json")
    if MANAGER_FILES
    else ""
)
SCRIPTS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "scripts"
)

PORT = 8199
BASE_URL = f"http://127.0.0.1:{PORT}"

# CNR-registered package with multiple versions, no heavy dependencies.
# Same test package used by the main comfyui-manager test suite.
PACK_ID = "ComfyUI_SigmoidOffsetScheduler"
PACK_DIR_NAME = "ComfyUI_SigmoidOffsetScheduler"
PACK_CNR_ID = "comfyui_sigmoidoffsetscheduler"
PACK_VERSION = "1.0.1"
PACK_KEY = PACK_CNR_ID

# Polling configuration for async task completion
POLL_TIMEOUT = 30       # max seconds to wait for an operation
POLL_INTERVAL = 0.5     # seconds between polls

APPLY_TIMEOUT = 300

# A fresh environment has no cache of the Registry list. Manager fetches the
# list when the server starts, and an install is refused until it is cached.
REGISTRY_TIMEOUT = 300

pytestmark = pytest.mark.skipif(
    not E2E_ROOT
    or not os.path.isfile(os.path.join(E2E_ROOT, ".e2e_setup_complete")),
    reason="E2E_ROOT not set or E2E environment not ready (run setup_e2e_env.sh first)",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _start_comfyui(startup_timeout: int = 120) -> int:
    env = {
        **os.environ,
        "E2E_ROOT": E2E_ROOT,
        "PORT": str(PORT),
        "TIMEOUT": str(startup_timeout),
    }
    r = subprocess.run(
        ["bash", os.path.join(SCRIPTS_DIR, "start_comfyui.sh")],
        capture_output=True,
        text=True,
        timeout=startup_timeout + 120,
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Failed to start ComfyUI:\n{r.stderr}")
    for part in r.stdout.strip().split():
        if part.startswith("COMFYUI_PID="):
            return int(part.split("=")[1])
    raise RuntimeError(f"Could not parse PID from start_comfyui output:\n{r.stdout}")


def _stop_comfyui():
    """Stop ComfyUI."""
    env = {**os.environ, "E2E_ROOT": E2E_ROOT, "PORT": str(PORT)}
    subprocess.run(
        ["bash", os.path.join(SCRIPTS_DIR, "stop_comfyui.sh")],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


def _stop_and_apply() -> int:
    _stop_comfyui()
    return _start_comfyui(startup_timeout=APPLY_TIMEOUT)


def _queue_task(task: dict) -> None:
    """Queue a task and start the worker."""
    resp = requests.post(
        f"{BASE_URL}/v2/manager/queue/task",
        json=task,
        timeout=10,
    )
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


def _in_installed_list(installed: dict) -> bool:
    return any(
        pkg.get("cnr_id", "").lower() == PACK_CNR_ID
        for pkg in installed.values()
        if isinstance(pkg, dict) and pkg.get("cnr_id")
    )


def _custom_nodes_listing() -> list[str]:
    return sorted(os.listdir(CUSTOM_NODES))


def _remove_pack(name: str) -> None:
    """Remove a node pack directory and any .disabled/ entries."""
    # Active directory
    path = os.path.join(CUSTOM_NODES, name)
    if os.path.islink(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    # .disabled/ entries (CNR versioned + nightly)
    disabled_dir = os.path.join(CUSTOM_NODES, ".disabled")
    if os.path.isdir(disabled_dir):
        cnr_lower = name.lower().replace("_", "").replace("-", "")
        for entry in os.listdir(disabled_dir):
            entry_lower = entry.lower().replace("_", "").replace("-", "")
            if entry_lower.startswith(cnr_lower):
                entry_path = os.path.join(disabled_dir, entry)
                if os.path.isdir(entry_path):
                    shutil.rmtree(entry_path, ignore_errors=True)


def _pack_exists(name: str) -> bool:
    return os.path.isdir(os.path.join(CUSTOM_NODES, name))


def _has_tracking(name: str) -> bool:
    """Check if the pack has a .tracking file (CNR install marker)."""
    return os.path.isfile(os.path.join(CUSTOM_NODES, name, ".tracking"))


def _wait_for(predicate, timeout=POLL_TIMEOUT, interval=POLL_INTERVAL):
    """Poll *predicate* until it returns True or *timeout* seconds elapse.

    Returns True if predicate was satisfied, False on timeout.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def _registry_list_is_cached() -> bool:
    cache = os.path.join(COMFYUI_PATH, "user", "__manager", "cache")
    return os.path.isdir(cache) and any(name.endswith("_nodes.json") for name in os.listdir(cache))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def comfyui():
    """Start ComfyUI once for the module, stop after all tests."""
    _remove_pack(PACK_DIR_NAME)
    _remove_reservations()
    pid = _start_comfyui()
    try:
        assert _wait_for(_registry_list_is_cached, timeout=REGISTRY_TIMEOUT), (
            f"Manager did not cache the Registry list within {REGISTRY_TIMEOUT}s; an install fails without it"
        )
        yield pid
    finally:
        _stop_comfyui()
        _remove_pack(PACK_DIR_NAME)
        _remove_reservations()


@pytest.fixture(scope="module")
def install_record(comfyui):
    _remove_pack(PACK_DIR_NAME)
    before = _custom_nodes_listing()

    _queue_task({
        "ui_id": "e2e-install",
        "client_id": "e2e-install",
        "kind": "install",
        "params": {
            "id": PACK_ID,
            "version": PACK_VERSION,
            "selected_version": "latest",
            "mode": "remote",
            "channel": "default",
        },
    })
    task = _wait_task("e2e-install")
    record = SimpleNamespace(
        task=task,
        listing_before=before,
        listing_reserved=_custom_nodes_listing(),
        reserved=_reserved()["reserved"],
        installed_reserved=_installed_list(),
    )

    _stop_and_apply()
    applied = _reserved()
    record.reserved_applied = applied["reserved"]
    record.last_result = applied["last_result"]
    record.installed_applied = _installed_list()
    record.exists_applied = _pack_exists(PACK_DIR_NAME)
    record.tracking_applied = _has_tracking(PACK_DIR_NAME)
    return record


@pytest.fixture(scope="module")
def uninstall_record(install_record):
    assert _pack_exists(PACK_DIR_NAME), "Precondition: the install must be applied first"
    _queue_task({
        "ui_id": "e2e-uninstall",
        "client_id": "e2e-uninstall",
        "kind": "uninstall",
        "params": {
            "node_name": PACK_CNR_ID,
        },
    })
    task = _wait_task("e2e-uninstall")
    record = SimpleNamespace(
        task=task,
        exists_reserved=_pack_exists(PACK_DIR_NAME),
        reserved=_reserved()["reserved"],
        installed_reserved=_installed_list(),
    )

    _stop_and_apply()
    applied = _reserved()
    record.reserved_applied = applied["reserved"]
    record.last_result = applied["last_result"]
    record.exists_applied = _pack_exists(PACK_DIR_NAME)
    record.installed_applied = _installed_list()
    return record


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestEndpointInstallUninstall:
    """Install and uninstall via HTTP endpoints on a running ComfyUI.

    Follows the same methodology as tests/glob/test_queue_task_api.py in
    the main comfyui-manager repo: CNR version-based install, .tracking
    verification, installed-list API check.
    """

    def test_install_task_is_reserved(self, install_record):
        assert install_record.task["result"] == "success", install_record.task
        assert install_record.task["status"]["status_str"] == "success", install_record.task
        action = install_record.reserved.get(PACK_KEY)
        assert action is not None, (
            f"{PACK_KEY} not reserved after a successful install task: {install_record.reserved}"
        )
        assert action["kind"] == "install", action
        assert re.match(r"^\d+(\.\d+)+", action["version"] or ""), action

    def test_reserved_install_changes_nothing_on_disk(self, install_record):
        assert install_record.listing_reserved == install_record.listing_before, (
            "custom_nodes changed while the install was only reserved"
        )
        assert not _in_installed_list(install_record.installed_reserved), (
            f"{PACK_CNR_ID} is listed as installed while its install is only "
            f"reserved: {list(install_record.installed_reserved)}"
        )

    def test_the_start_installs_the_reserved_pack(self, install_record):
        assert install_record.exists_applied, (
            f"{PACK_DIR_NAME} not found in custom_nodes after the restart that applies the reservation"
        )
        assert install_record.tracking_applied, f"{PACK_DIR_NAME} missing .tracking (not a CNR install?)"
        assert install_record.reserved_applied == {}, (
            f"the reservation outlived the start that applied it: {install_record.reserved_applied}"
        )
        assert install_record.last_result.get(PACK_KEY) == {
            "kind": "install", "status": "success", "msg": "",
        }, install_record.last_result

    def test_installed_list_shows_pack(self, install_record):
        """GET /v2/customnode/installed includes the installed pack."""
        assert _in_installed_list(install_record.installed_applied), (
            f"{PACK_CNR_ID} not found in installed list: "
            f"{list(install_record.installed_applied)}"
        )

    def test_uninstall_task_is_reserved_and_keeps_the_pack(self, uninstall_record):
        assert uninstall_record.task["result"] == "success", uninstall_record.task
        assert uninstall_record.reserved.get(PACK_KEY) == {
            "kind": "uninstall", "version": None,
        }, uninstall_record.reserved
        assert uninstall_record.exists_reserved, (
            f"{PACK_DIR_NAME} was deleted while the uninstall was only reserved"
        )
        assert _in_installed_list(uninstall_record.installed_reserved), (
            f"{PACK_CNR_ID} left /v2/customnode/installed while the uninstall "
            f"was only reserved: {list(uninstall_record.installed_reserved)}"
        )

    def test_the_start_uninstalls_the_pack(self, uninstall_record):
        """The restart applies the uninstall -> pack removed from disk AND absent from API.

        WI-N strengthening: previously FS-only (`not _pack_exists`). The API
        `installed` endpoint is the authoritative contract surface: a pack is
        "uninstalled" only when both the filesystem entry is gone AND the
        Manager's in-memory installed-index no longer lists its cnr_id.
        Defeats a regression where the FS delete succeeds but the installed
        cache still reports the pack (e.g. cache-invalidation bug).
        """
        assert not uninstall_record.exists_applied, (
            f"{PACK_DIR_NAME} still exists after the restart that applies the uninstall"
        )
        assert uninstall_record.last_result.get(PACK_KEY) == {
            "kind": "uninstall", "status": "success", "msg": "",
        }, uninstall_record.last_result
        assert not _in_installed_list(uninstall_record.installed_applied), (
            f"FS delete succeeded but {PACK_CNR_ID} still present in "
            f"/v2/customnode/installed — cache-invalidation regression. "
            f"Keys: {list(uninstall_record.installed_applied)}"
        )


class TestEndpointStartup:
    """Verify ComfyUI startup with unified resolver."""

    def test_startup_resolver_ran(self, comfyui):
        """Startup log contains unified resolver output."""
        log_path = os.path.join(E2E_ROOT, "logs", "comfyui.log")
        with open(log_path) as f:
            log = f.read()
        assert "[UnifiedDepResolver]" in log
        assert "startup batch resolution succeeded" in log
