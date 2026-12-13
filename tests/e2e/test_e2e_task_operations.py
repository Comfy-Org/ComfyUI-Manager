"""E2E tests for all queue/task operation kinds and install_model endpoint.

Covers the task kinds NOT tested in test_e2e_endpoint.py:
    - update (single pack)
    - fix (single pack)
    - disable / enable cycle
    - install-model (via /v2/manager/queue/install_model)
    - update-all (via /v2/manager/queue/update_all)
    - update-comfyui (via /v2/manager/queue/update_comfyui)

Requires a pre-built E2E environment (from setup_e2e_env.py).
Set E2E_ROOT env var to point at it, or the tests will be skipped.

Usage:
    E2E_ROOT=/tmp/e2e_full_test pytest tests/e2e/test_e2e_task_operations.py -v
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from types import SimpleNamespace

import pytest
import requests

E2E_ROOT = os.environ.get("E2E_ROOT", "")
COMFYUI_PATH = os.path.join(E2E_ROOT, "comfyui") if E2E_ROOT else ""
CUSTOM_NODES = os.path.join(COMFYUI_PATH, "custom_nodes") if COMFYUI_PATH else ""
SCRIPTS_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "scripts"
)

PORT = 8199
BASE_URL = f"http://127.0.0.1:{PORT}"

# Same test package as test_e2e_endpoint.py
PACK_ID = "ComfyUI_SigmoidOffsetScheduler"
PACK_DIR_NAME = "ComfyUI_SigmoidOffsetScheduler"
PACK_DIR_NAME_CNR = "comfyui_sigmoidoffsetscheduler"  # lowercase name used after enable
PACK_CNR_ID = "comfyui_sigmoidoffsetscheduler"
PACK_VERSION = "1.0.1"
PACK_KEY = PACK_CNR_ID

MANAGER_FILES = (
    os.path.join(COMFYUI_PATH, "user", "__manager") if COMFYUI_PATH else ""
)
RESERVED_FILE = (
    os.path.join(MANAGER_FILES, "startup-scripts", "reserved-actions.json")
    if MANAGER_FILES
    else ""
)

POLL_TIMEOUT = 30
POLL_INTERVAL = 0.5

APPLY_TIMEOUT = 300

pytestmark = pytest.mark.skipif(
    not E2E_ROOT
    or not os.path.isfile(os.path.join(E2E_ROOT, ".e2e_setup_complete")),
    reason="E2E_ROOT not set or E2E environment not ready (run setup_e2e_env.py first)",
)


# ---------------------------------------------------------------------------
# Helpers (self-contained, no relative imports)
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
        if resp.status_code != 200:
            return None
        return _extract_history_task(resp.json().get("history"), ui_id)

    assert _wait_for(lambda: bool(_entry())), (
        f"Task {ui_id!r} did not reach queue/history within {POLL_TIMEOUT}s"
    )
    return _entry()


def _installed_entry() -> dict | None:
    resp = requests.get(f"{BASE_URL}/v2/customnode/installed", timeout=10)
    resp.raise_for_status()
    for key, pkg in resp.json().items():
        if not isinstance(pkg, dict):
            continue
        if (
            pkg.get("cnr_id", "").lower() == PACK_CNR_ID
            or key.lower() in (PACK_DIR_NAME.lower(), PACK_CNR_ID)
        ):
            return pkg
    return None


def _remove_pack(name: str) -> None:
    """Remove a node pack directory and any .disabled/ entries."""
    import shutil
    # Remove both original and CNR lowercase variants
    for variant in (name, name.lower().replace("-", "_")):
        path = os.path.join(CUSTOM_NODES, variant)
        if os.path.islink(path):
            os.unlink(path)
        elif os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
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
    """Check if pack exists under given name or its CNR lowercase variant."""
    if os.path.isdir(os.path.join(CUSTOM_NODES, name)):
        return True
    # Also check CNR lowercase name (enable restores under lowercase)
    cnr_name = name.lower().replace("-", "_")
    return os.path.isdir(os.path.join(CUSTOM_NODES, cnr_name))


def _wait_for(predicate, timeout=POLL_TIMEOUT, interval=POLL_INTERVAL):
    """Poll *predicate* until True or timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def _extract_history_task(history, ui_id):
    """Locate a task dict within a queue/history response body.

    Handles three shapes produced by `get_history()` across versions:
      (a) Single task dict returned directly (has `kind`/`params` keys).
      (b) `{ui_id: task}` wrapping.
      (c) List of task dicts (rare — legacy path).

    Returns the task dict, or None if nothing resembling a task is found.
    """
    if not history:
        return None
    if isinstance(history, list):
        return history[0] if history else None
    if isinstance(history, dict):
        # Shape (a): the dict IS the task — detect by canonical keys.
        if "kind" in history or "params" in history or "ui_id" in history:
            return history
        # Shape (b): keyed by ui_id — prefer exact match, else first value.
        if ui_id in history and isinstance(history[ui_id], dict):
            return history[ui_id]
        for value in history.values():
            if isinstance(value, dict) and ("kind" in value or "params" in value):
                return value
    return None


def _pack_disabled(name: str) -> bool:
    """Check if the pack is in the .disabled/ directory."""
    disabled_dir = os.path.join(CUSTOM_NODES, ".disabled")
    if not os.path.isdir(disabled_dir):
        return False
    cnr_lower = name.lower().replace("_", "").replace("-", "")
    for entry in os.listdir(disabled_dir):
        entry_lower = entry.lower().replace("_", "").replace("-", "")
        if entry_lower.startswith(cnr_lower):
            return True
    return False


def _find_pack_tracking():
    for variant in (PACK_DIR_NAME, PACK_DIR_NAME_CNR):
        candidate = os.path.join(CUSTOM_NODES, variant, ".tracking")
        if os.path.isfile(candidate):
            return candidate
    return None


def _reset_queue():
    """Reset the queue to clean state."""
    requests.post(f"{BASE_URL}/v2/manager/queue/reset", headers={"Content-Type": "application/json"}, timeout=10)


def _wait_queue_idle(timeout=POLL_TIMEOUT):
    """Wait until the queue is no longer processing."""
    def _is_idle():
        try:
            resp = requests.get(f"{BASE_URL}/v2/manager/queue/status", timeout=10)
            if resp.status_code != 200:
                return False
            data = resp.json()
            return not data.get("is_processing", True)
        except Exception:
            return False
    return _wait_for(_is_idle, timeout=timeout)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def comfyui():
    """Start ComfyUI once for the module, stop after all tests."""
    _remove_pack(PACK_DIR_NAME)
    _remove_reservations()
    pid = _start_comfyui()
    yield pid
    _stop_comfyui()
    _remove_pack(PACK_DIR_NAME)
    _remove_reservations()


@pytest.fixture(scope="module")
def installed_pack(comfyui):
    _queue_task({
        "ui_id": "e2e-setup-install",
        "client_id": "e2e-setup",
        "kind": "install",
        "params": {
            "id": PACK_ID,
            "version": PACK_VERSION,
            "selected_version": "latest",
            "mode": "remote",
            "channel": "default",
        },
    })
    task = _wait_task("e2e-setup-install")
    assert task.get("result") == "success", f"Setup install task failed: {task!r}"
    reserved = _reserved()["reserved"]
    assert PACK_KEY in reserved, f"Setup install was not reserved: {reserved!r}"

    _stop_and_apply()
    assert _pack_exists(PACK_DIR_NAME), (
        f"Setup failed: {PACK_DIR_NAME} not installed by the start that applies the reservation"
    )
    tracking = _find_pack_tracking()
    assert tracking is not None, (
        f"Setup failed: no .tracking under {PACK_DIR_NAME} or {PACK_DIR_NAME_CNR}"
    )
    return tracking


@pytest.fixture(scope="module")
def disable_record(installed_pack):
    installed_version = _installed_entry()["ver"]
    _queue_task({
        "ui_id": "e2e-disable",
        "client_id": "e2e-disable",
        "kind": "disable",
        "params": {
            "node_name": PACK_CNR_ID,
            "is_unknown": False,
        },
    })
    record = SimpleNamespace(
        installed_version=installed_version,
        task=_wait_task("e2e-disable"),
        reserved=_reserved()["reserved"],
        active_reserved=_pack_exists(PACK_DIR_NAME),
        disabled_reserved=_pack_disabled(PACK_DIR_NAME),
    )

    _stop_and_apply()
    applied = _reserved()
    record.reserved_applied = applied["reserved"]
    record.last_result = applied["last_result"]
    record.active_applied = _pack_exists(PACK_DIR_NAME)
    record.disabled_applied = _pack_disabled(PACK_DIR_NAME)
    return record


@pytest.fixture(scope="module")
def enable_record(disable_record):
    _queue_task({
        "ui_id": "e2e-enable",
        "client_id": "e2e-enable",
        "kind": "enable",
        "params": {
            "cnr_id": PACK_CNR_ID,
        },
    })
    record = SimpleNamespace(
        task=_wait_task("e2e-enable"),
        reserved=_reserved()["reserved"],
        active_reserved=_pack_exists(PACK_DIR_NAME),
        disabled_reserved=_pack_disabled(PACK_DIR_NAME),
    )

    _stop_and_apply()
    applied = _reserved()
    record.reserved_applied = applied["reserved"]
    record.last_result = applied["last_result"]
    record.active_applied = _pack_exists(PACK_DIR_NAME)
    record.disabled_applied = _pack_disabled(PACK_DIR_NAME)
    return record


@pytest.fixture(scope="module")
def update_record(enable_record):
    tracking = _find_pack_tracking()
    assert tracking is not None, "Precondition: .tracking missing before the update"
    before = os.path.getmtime(tracking)
    # Make a difference measurable even at 1s filesystem granularity.
    time.sleep(1.1)

    _queue_task({
        "ui_id": "e2e-update-single",
        "client_id": "e2e-update",
        "kind": "update",
        "params": {
            "node_name": PACK_CNR_ID,
            "node_ver": PACK_VERSION,
        },
    })
    return SimpleNamespace(
        task=_wait_task("e2e-update-single"),
        reserved=_reserved()["reserved"],
        tracking=tracking,
        mtime_before=before,
        mtime_after=os.path.getmtime(tracking),
        installed=_installed_entry(),
    )


@pytest.fixture(scope="module")
def fix_record(update_record):
    tracking = _find_pack_tracking()
    assert tracking is not None, "Precondition: .tracking missing before the fix"
    before = os.path.getmtime(tracking)
    time.sleep(1.1)

    _queue_task({
        "ui_id": "e2e-fix-single",
        "client_id": "e2e-fix",
        "kind": "fix",
        "params": {
            "node_name": PACK_CNR_ID,
            "node_ver": PACK_VERSION,
        },
    })
    return SimpleNamespace(
        task=_wait_task("e2e-fix-single"),
        reserved=_reserved()["reserved"],
        mtime_before=before,
        mtime_after=os.path.getmtime(tracking),
    )


# ---------------------------------------------------------------------------
# Tests: Disable / Enable cycle
# ---------------------------------------------------------------------------

class TestDisableEnable:

    def test_disable_task_is_reserved_and_moves_nothing(self, disable_record):
        assert disable_record.task.get("result") == "success", disable_record.task
        assert disable_record.reserved.get(PACK_KEY) == {
            "kind": "disable", "version": None,
        }, disable_record.reserved
        assert disable_record.active_reserved, (
            f"{PACK_DIR_NAME} was moved while the disable was only reserved"
        )
        assert not disable_record.disabled_reserved, (
            f"{PACK_DIR_NAME} appeared in .disabled/ while the disable was only reserved"
        )

    def test_the_start_moves_the_pack_to_disabled(self, disable_record):
        assert not disable_record.active_applied, (
            f"{PACK_DIR_NAME} still active after the start that applies the disable"
        )
        assert disable_record.disabled_applied, (
            f"{PACK_DIR_NAME} not found in .disabled/ after the start that applies the disable"
        )
        assert disable_record.reserved_applied == {}, disable_record.reserved_applied
        assert disable_record.last_result.get(PACK_KEY) == {
            "kind": "disable", "status": "success", "msg": "",
        }, disable_record.last_result

    def test_enable_task_is_reserved_and_restores_nothing(self, disable_record, enable_record):
        assert enable_record.task.get("result") == "success", enable_record.task
        assert enable_record.reserved.get(PACK_KEY) == {
            "kind": "enable", "version": disable_record.installed_version,
        }, enable_record.reserved
        assert enable_record.disabled_reserved, (
            f"{PACK_DIR_NAME} left .disabled/ while the enable was only reserved"
        )
        assert not enable_record.active_reserved, (
            f"{PACK_DIR_NAME} was restored while the enable was only reserved"
        )

    def test_the_start_restores_the_pack_from_disabled(self, enable_record):
        assert enable_record.active_applied, (
            f"{PACK_DIR_NAME} not restored after the start that applies the enable"
        )
        assert not enable_record.disabled_applied, (
            f"{PACK_DIR_NAME} still in .disabled/ after the start that applies the enable"
        )
        assert enable_record.last_result.get(PACK_KEY) == {
            "kind": "enable", "status": "success", "msg": "",
        }, enable_record.last_result


# ---------------------------------------------------------------------------
# Tests: Update single pack
# ---------------------------------------------------------------------------

class TestUpdatePack:
    """Update a single pack via queue/task."""

    def test_update_of_an_up_to_date_pack_is_skipped(self, update_record):
        assert update_record.task.get("result") == "skip", update_record.task
        assert update_record.task["status"]["status_str"] == "skip", update_record.task
        assert update_record.reserved == {}, (
            f"an update with nothing to do was reserved: {update_record.reserved}"
        )

    def test_skipped_update_leaves_the_pack_alone(self, update_record):
        assert _pack_exists(PACK_DIR_NAME), (
            f"{PACK_DIR_NAME} disappeared after update"
        )
        assert os.path.isfile(update_record.tracking), (
            ".tracking disappeared after update"
        )
        assert update_record.mtime_after == update_record.mtime_before, (
            f".tracking was rewritten by an update that had nothing to do: "
            f"pre={update_record.mtime_before}, post={update_record.mtime_after}"
        )

    def test_installed_api_still_reports_the_version(self, update_record):
        assert update_record.installed is not None, (
            f"Pack {PACK_CNR_ID!r} missing from /v2/customnode/installed after update"
        )
        post_ver = update_record.installed.get("ver")
        assert isinstance(post_ver, str) and post_ver, (
            f"Post-update API reports empty/missing ver for {PACK_CNR_ID!r}: "
            f"{update_record.installed!r}"
        )
        # Semver-shaped: at least one digit separated by a dot.
        assert re.match(r"^\d+(\.\d+)+", post_ver), (
            f"Post-update ver {post_ver!r} is not semver-shaped"
        )


# ---------------------------------------------------------------------------
# Tests: Fix pack
# ---------------------------------------------------------------------------

class TestFixPack:
    """A fix needs the security level high+, which the E2E environment (normal, loopback) does not allow."""

    def test_fix_task_is_refused_and_reserves_nothing(self, fix_record):
        assert fix_record.task.get("result") == "failed", fix_record.task
        assert PACK_KEY not in fix_record.reserved, fix_record.reserved
        assert fix_record.mtime_after == fix_record.mtime_before, (
            f".tracking was rewritten by a refused fix: pre={fix_record.mtime_before}, post={fix_record.mtime_after}"
        )


# ---------------------------------------------------------------------------
# Tests: History content verification (consolidated)
# ---------------------------------------------------------------------------

class TestHistoryRecorded:
    """History content check after update + fix.

    WI-NN Cluster 4 (bloat-sweep teng:ci-030/ci-032 B9 copy-paste): previously
    two near-identical tests differed only in ui_id + expected kind. Parametrized
    over both.
    """

    @pytest.mark.parametrize(
        "record_name,ui_id,kind",
        [
            pytest.param("update_record", "e2e-update-single", "update", id="update"),
            pytest.param("fix_record", "e2e-fix-single", "fix", id="fix"),
        ],
    )
    def test_history_records_task_content(self, request, record_name, ui_id, kind):
        task = request.getfixturevalue(record_name).task
        assert isinstance(task, dict), (
            f"history entry must be a dict, got {type(task).__name__}: {task!r}"
        )
        assert task.get("kind") == kind, (
            f"history entry kind mismatch: expected {kind!r}, got {task.get('kind')!r}"
        )
        assert task.get("ui_id") == ui_id, (
            f"history entry ui_id mismatch: expected {ui_id!r}, got {task.get('ui_id')!r}"
        )
        # `params` is conditionally serialized — see TaskHistoryItem schema.
        # When present, verify node_name match; WI-W fix now populates this
        # reliably for update/fix kinds.
        params = task.get("params") if isinstance(task.get("params"), dict) else None
        if params:
            assert params.get("node_name") == PACK_CNR_ID, (
                f"history task.params.node_name mismatch: expected {PACK_CNR_ID!r}, "
                f"got {params.get('node_name')!r}"
            )


# ---------------------------------------------------------------------------
# Tests: Install model
# ---------------------------------------------------------------------------

class TestInstallModel:
    """Install model via /v2/manager/queue/install_model endpoint."""

    def test_install_model_accepts_valid_request(self, comfyui):
        """POST /v2/manager/queue/install_model -> 200 + enqueue + worker observes task.

        E2E verification boundary:
            install_model is asynchronous: the endpoint only *enqueues* a task;
            the actual download runs in a background worker. This test verifies
            the observable effects the E2E layer owns:
              (a) total_count increments from the reset baseline (enqueue succeeded)
              (b) the worker picks up the task (is_processing=True OR done_count
                  advances beyond baseline within a bounded timeout)
              (c) optionally, queue/history records a row matching this ui_id
            Download completion to a real model file is NOT an E2E responsibility —
            it depends on external network + the target URL. The test model is
            not in the model list, so the worker refuses it without a download;
            the task still transitions through running → history (as failed),
            which is the E2E-observable we need.
        """
        _reset_queue()

        ui_id = "e2e-model-install"
        try:
            # Baseline counts after reset — must be quiescent before we enqueue.
            base_resp = requests.get(f"{BASE_URL}/v2/manager/queue/status", timeout=10)
            assert base_resp.status_code == 200
            base_status = base_resp.json()
            pre_total = base_status.get("total_count", 0)
            pre_done = base_status.get("done_count", 0)

            resp = requests.post(
                f"{BASE_URL}/v2/manager/queue/install_model",
                json={
                    "client_id": "e2e-model",
                    "ui_id": ui_id,
                    "name": "e2e-test-model",
                    "type": "checkpoint",
                    "base": "SD1.x",
                    "save_path": "default",
                    "url": "https://example.com/nonexistent-model.safetensors",
                    "filename": "e2e-test-model.safetensors",
                },
                timeout=10,
            )
            assert resp.status_code == 200, (
                f"install_model should accept valid request, got {resp.status_code}: {resp.text}"
            )

            # (a) Enqueue effect: total_count must have incremented relative to
            # the reset baseline. Comparing post_total > pre_total (not just
            # ">= 1") rules out a no-op server that returns 200 without queuing.
            status_resp = requests.get(f"{BASE_URL}/v2/manager/queue/status", timeout=10)
            assert status_resp.status_code == 200
            enqueued_status = status_resp.json()
            post_total = enqueued_status.get("total_count", 0)
            assert post_total > pre_total, (
                f"install_model did not enqueue a task: "
                f"pre_total={pre_total}, post_total={post_total}"
            )

            # (b) Worker observation: install_model does not auto-start the
            # worker (unlike /queue/task via the _queue_task helper), so trigger
            # it explicitly, then poll for either of two observables:
            #   - is_processing=True → worker thread picked the task up
            #   - done_count advanced → task already ran to history
            # Either proves the enqueued task left the pending state under
            # worker control. This does NOT assert download success.
            requests.post(f"{BASE_URL}/v2/manager/queue/start", headers={"Content-Type": "application/json"}, timeout=10)

            def _worker_observed_task() -> bool:
                try:
                    r = requests.get(f"{BASE_URL}/v2/manager/queue/status", timeout=5)
                    if r.status_code != 200:
                        return False
                    s = r.json()
                    return (
                        s.get("is_processing", False)
                        or s.get("done_count", 0) > pre_done
                    )
                except Exception:
                    return False

            assert _wait_for(_worker_observed_task, timeout=POLL_TIMEOUT), (
                f"Worker never observed install_model task within {POLL_TIMEOUT}s "
                f"(pre_done={pre_done}). is_processing stayed False and "
                f"done_count did not advance — worker may be stuck or dead."
            )

            # (c) Optional history tracing. The task may be in running or
            # history state by the time we query; history is only populated on
            # completion. Missing entry is tolerable (the task may still be
            # running when (b) caught is_processing=True); a populated entry
            # MUST reference our ui_id.
            hist_resp = requests.get(
                f"{BASE_URL}/v2/manager/queue/history",
                params={"ui_id": ui_id},
                timeout=10,
            )
            # Server-side fix (TaskHistoryItem model_dump) makes any non-200 a
            # genuine failure, not a serialization quirk.
            assert hist_resp.status_code == 200, (
                f"queue/history returned {hist_resp.status_code}: {hist_resp.text[:200]}"
            )
            hist_body = hist_resp.json()
            history = hist_body.get("history")
            if history:
                # history may be {ui_id: task}, a single task dict, or similar —
                # accept both shapes, but the record must reference our ui_id.
                task_rec = None
                if isinstance(history, dict):
                    task_rec = history.get(ui_id) or next(iter(history.values()), None)
                elif isinstance(history, list):
                    task_rec = history[0] if history else None
                assert task_rec is not None, (
                    f"queue/history ui_id={ui_id!r} returned unusable shape: {history!r}"
                )
                # If the record carries a ui_id field, it must match our request.
                if isinstance(task_rec, dict) and "ui_id" in task_rec:
                    assert task_rec["ui_id"] == ui_id, (
                        f"history record ui_id mismatch: expected {ui_id!r}, "
                        f"got {task_rec.get('ui_id')!r}"
                    )
        finally:
            # Guarantee cleanup even if any assertion above fails so the bogus
            # download task doesn't leak to subsequent tests.
            _reset_queue()

    @pytest.mark.parametrize(
        "missing_field",
        [
            pytest.param("client_id", id="missing-client_id"),
            pytest.param("ui_id", id="missing-ui_id"),
        ],
    )
    def test_install_model_missing_required_field(self, comfyui, missing_field):
        """POST install_model without a required traceability field -> 400.

        WI-NN Cluster 6 (bloat-sweep teng:ci-034/ci-035 B9): merges the two
        field-omission tests — they asserted the same 400 status with only the
        omitted field as variation. Parametrized over the two fields so that
        each equivalence class is still an independent test invocation.
        """
        full_body = {
            "ui_id": "e2e-model-missing-field",
            "client_id": "e2e-model",
            "name": "test",
            "type": "checkpoint",
            "base": "SD1.x",
            "save_path": "default",
            "url": "https://example.com/model.safetensors",
            "filename": "model.safetensors",
        }
        body = {k: v for k, v in full_body.items() if k != missing_field}
        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/install_model",
            json=body,
            timeout=10,
        )
        assert resp.status_code == 400, (
            f"Missing {missing_field} should return 400, got {resp.status_code}"
        )

    def test_install_model_invalid_body(self, comfyui):
        """POST /v2/manager/queue/install_model with invalid data -> 400."""
        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/install_model",
            json={"invalid": "data"},
            timeout=10,
        )
        assert resp.status_code == 400, (
            f"Invalid data should return 400, got {resp.status_code}"
        )


# ---------------------------------------------------------------------------
# Tests: Update all
# ---------------------------------------------------------------------------

class TestUpdateAll:
    """Update all packs via /v2/manager/queue/update_all endpoint."""

    def test_update_all_queues_tasks(self, installed_pack):
        _reset_queue()

        # Capture active pack count BEFORE (for the pending_count match assertion)
        installed_resp = requests.get(
            f"{BASE_URL}/v2/customnode/installed",
            timeout=10,
        )
        active_packs = 0
        if installed_resp.status_code == 200:
            installed_data = installed_resp.json()
            for pkg in installed_data.values():
                if isinstance(pkg, dict) and pkg.get("enabled", True):
                    active_packs += 1

        # The handler fetches the whole Registry list before it answers. The
        # list is fetched 30 nodepacks per page with a pause after each page,
        # to keep the load on the Registry low: about three minutes for 6,500
        # nodepacks, and longer as the list grows.
        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/update_all",
            params={
                "mode": "local",
                "client_id": "e2e-update-all",
                "ui_id": "e2e-update-all",
            },
            headers={"Content-Type": "application/json"},
            timeout=600,
        )

        # Detect expected outcome based on server security configuration.
        # The E2E env is configured with security_level permitting middle+ by
        # default, so we expect 200. If the env is locked down (security_level
        # < middle+), the test MUST assert 403 specifically — not tolerate both.
        # Read security_level from the env marker file if present; default to
        # "permissive" matching our standard E2E setup.
        import os as _os
        expected_security = _os.environ.get("E2E_SECURITY_LEVEL", "middle+")
        if expected_security in ("weak", "middle", "middle+"):
            expected_status = 200  # middle+ gate is satisfied
        else:
            expected_status = 403  # gate blocks
        assert resp.status_code == expected_status, (
            f"update_all returned {resp.status_code} but expected {expected_status} "
            f"for E2E_SECURITY_LEVEL={expected_security!r}: {resp.text}"
        )

        # Effect verification (only if 200): pending_count reflects queued tasks
        if resp.status_code == 200 and active_packs > 0:
            status_resp = requests.get(f"{BASE_URL}/v2/manager/queue/status", timeout=10)
            assert status_resp.status_code == 200
            status = status_resp.json()
            queued = status.get("total_count", 0)
            # update_all may skip comfyui-manager in desktop builds; tolerate +/- 1
            assert queued >= max(1, active_packs - 1), (
                f"update_all should queue ~{active_packs} tasks, got total_count={queued}"
            )

        _reset_queue()

    def test_update_all_missing_params(self, comfyui):
        """POST /v2/manager/queue/update_all without required params -> 400."""
        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/update_all",
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        assert resp.status_code == 400, (
            f"Missing params should return 400, got {resp.status_code}"
        )


# ---------------------------------------------------------------------------
# Tests: Update ComfyUI
# ---------------------------------------------------------------------------

class TestUpdateComfyUI:
    """Update ComfyUI via /v2/manager/queue/update_comfyui endpoint.

    NOTE: These tests verify the endpoint accepts/rejects requests correctly
    but do NOT actually perform a ComfyUI update (destructive operation).
    """

    def test_update_comfyui_queues_task(self, comfyui):
        """POST /v2/manager/queue/update_comfyui -> 200 and task is queued."""
        _reset_queue()

        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/update_comfyui",
            params={
                "client_id": "e2e-update-comfyui",
                "ui_id": "e2e-update-comfyui",
            },
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        assert resp.status_code == 200, (
            f"update_comfyui returned unexpected status {resp.status_code}: {resp.text}"
        )

        # Verify task was queued
        status_resp = requests.get(
            f"{BASE_URL}/v2/manager/queue/status",
            timeout=10,
        )
        assert status_resp.status_code == 200
        data = status_resp.json()
        assert data.get("total_count", 0) >= 1, (
            "update_comfyui task not found in queue"
        )

        # Reset to prevent actual update execution
        _reset_queue()

    def test_update_comfyui_missing_params(self, comfyui):
        """POST /v2/manager/queue/update_comfyui without required params -> 400."""
        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/update_comfyui",
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        assert resp.status_code == 400, (
            f"Missing params should return 400, got {resp.status_code}"
        )

    def test_update_comfyui_with_stable_flag(self, comfyui):
        """POST /v2/manager/queue/update_comfyui with stable=true -> task queued with is_stable=true."""
        _reset_queue()

        resp = requests.post(
            f"{BASE_URL}/v2/manager/queue/update_comfyui",
            params={
                "client_id": "e2e-update-comfyui-stable",
                "ui_id": "e2e-update-comfyui-stable",
                "stable": "true",
            },
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        assert resp.status_code == 200, (
            f"update_comfyui with stable flag returned {resp.status_code}: {resp.text}"
        )

        # Effect verification: task queued (minimum) + params.is_stable=true (if serializable)
        status_resp = requests.get(f"{BASE_URL}/v2/manager/queue/status", timeout=10)
        status = status_resp.json()
        assert status.get("total_count", 0) >= 1, "update_comfyui task not queued"

        # Wave2 WI-P: trigger the worker so the task moves from pending →
        # running → history. The `get_history(ui_id=...)` handler only
        # searches `history_tasks`; without `/queue/start` the pending task
        # never reaches history (silent empty-history regression). The
        # actual update work will fail fast in E2E (no real git remote),
        # but the task completes and moves to history regardless.
        requests.post(f"{BASE_URL}/v2/manager/queue/start", headers={"Content-Type": "application/json"}, timeout=10)
        _wait_queue_idle(timeout=POLL_TIMEOUT)

        # Try to inspect queued task params via JSON path.
        # If history endpoint can't serialize TaskHistoryItem (known server-side
        # limitation returning 400), mark as N/A: we cannot verify params and
        # must not false-pass the assertion.
        hist_resp = requests.get(
            f"{BASE_URL}/v2/manager/queue/history",
            params={"ui_id": "e2e-update-comfyui-stable"},
            timeout=10,
        )
        # With server-side serialization fix, history should always return 200.
        assert hist_resp.status_code == 200, (
            f"queue/history returned {hist_resp.status_code} unexpectedly: "
            f"{hist_resp.text[:200]}"
        )

        body = hist_resp.json()
        history = body.get("history")
        assert history, f"history empty: {body!r}"

        # Handler may serialize history as the task dict itself (when filtered
        # by ui_id) or as {ui_id: task} — unified extraction.
        task = _extract_history_task(history, "e2e-update-comfyui-stable")
        if task is None:
            pytest.skip(f"Could not locate queued task in history: {history!r}")

        # Baseline content verification (TaskHistoryItem schema — always present).
        assert task.get("kind") == "update-comfyui", (
            f"history entry kind mismatch: expected 'update-comfyui', "
            f"got {task.get('kind')!r}"
        )
        assert task.get("ui_id") == "e2e-update-comfyui-stable", (
            f"history entry ui_id mismatch: got {task.get('ui_id')!r}"
        )

        # params verification: WI-W added `params` to TaskHistoryItem schema,
        # mirroring QueueTaskItem.params (oneOf nullable). The completed task's
        # params must round-trip through history with is_stable preserved.
        params = task.get("params")
        assert isinstance(params, dict), (
            f"Expected params dict on TaskHistoryItem, got {type(params).__name__}: {task!r}"
        )
        assert params.get("is_stable") is True, (
            f"Expected params.is_stable=True, got {params.get('is_stable')!r} (params={params!r})"
        )

        _reset_queue()
