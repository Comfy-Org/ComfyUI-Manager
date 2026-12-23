"""What the tests share: the Chromium of a file, and the workers of `pytest -n auto`."""
import json
import os
import random
import sys
import time
from pathlib import Path

import pytest

# The Manager takes the folder of ComfyUI from COMFYUI_PATH and, without it, from the file that Python was started
# with (comfyui_manager/common/context.py). `python -m pytest` is started with pytest's own file. A worker of
# pytest-xdist is started with none, which ends the import of the Manager, so it gets the file that a run without
# workers has: the tests meet the same Manager either way.
_main = sys.modules["__main__"]
if not hasattr(_main, "__file__"):
    _main.__file__ = str(Path(pytest.__file__).with_name("__main__.py"))


@pytest.fixture(scope="module")
def browser():
    """One Chromium for the tests of a file; every test opens a page of its own in it.

    It is closed with the file: while it is open, Playwright has an event loop running in this thread, and the
    tests that call asyncio.run() cannot run beside one.
    """
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip("install Chromium with: playwright install chromium")
        instance = driver.chromium.launch()
        yield instance
        instance.close()


# `pytest -n auto` (pytest-xdist) runs on the cores that nothing else is using.
#
# The number of workers follows what was selected: a selection that the last runs did in a few seconds
# runs in this process, a longer one gets a worker for every WORKER_SECONDS of it, and never more than
# PYTEST_WORKERS_MAX (a quarter of the cores). While the tests run, every worker but the first waits before
# a test for as long as the machine has fewer idle cores than PYTEST_CORES_RESERVED (a quarter of the
# cores), so the run shrinks when other work arrives and grows back when it leaves. No worker waits longer
# than LONGEST_WAIT seconds for one test, so a machine that stays busy slows the run and does not stop it.
CORES = os.cpu_count() or 1
WORKERS_MAX = int(os.environ.get("PYTEST_WORKERS_MAX") or max(1, CORES // 4))
CORES_RESERVED = float(os.environ.get("PYTEST_CORES_RESERVED") or CORES / 4)
WORKER_SECONDS = 15
SECONDS_OF_AN_UNKNOWN_FILE = 3
LONGEST_WAIT = 120
SECONDS_BY_FILE = "manager/seconds-by-file"
TESTS = Path(__file__).resolve().parent


class IdleCores:
    """How many cores were idle since the last look, from /proc/stat; where there is none, from the load average."""

    def __init__(self):
        self.before = self.read()
        self.known = None

    @staticmethod
    def read():
        try:
            with open("/proc/stat") as stat:
                fields = [int(field) for field in stat.readline().split()[1:9]]
        except OSError:
            return None
        return fields[3] + fields[4], sum(fields)

    def now(self):
        if self.before is None:
            return CORES - os.getloadavg()[0] if hasattr(os, "getloadavg") else None
        idle, total = self.read()
        ticks = total - self.before[1]
        if ticks >= 0.2 * CORES * os.sysconf("SC_CLK_TCK"):
            self.known = CORES * (idle - self.before[0]) / ticks
            self.before = idle, total
        return self.known


def _name_in_the_record(file):
    file = file.resolve()
    return file.relative_to(TESTS).as_posix() if file.is_relative_to(TESTS) else file.as_posix()


def _recorded(config):
    """What the last runs took, by file. pytest asks for the workers before its cache is there, so the file is read as it is."""
    try:
        return json.loads((config.rootpath / config.getini("cache_dir") / "v" / SECONDS_BY_FILE).read_text())
    except (OSError, ValueError):
        return {}


def seconds_of_the_selection(config):
    recorded = _recorded(config)
    seconds = 0.0
    for arg in config.args:
        path, _, node = str(arg).partition("::")
        path = Path(path)
        files = sorted(path.rglob("test_*.py")) if path.is_dir() else [path]
        for file in files:
            spent, cases = recorded.get(_name_in_the_record(file), (SECONDS_OF_AN_UNKNOWN_FILE, 1))
            seconds += spent / max(cases, 1) if node else spent
    narrowed = config.option.keyword or config.option.markexpr or getattr(config.option, "lf", False)
    return seconds / 10 if narrowed else seconds


@pytest.hookimpl(optionalhook=True)  # pytest-xdist may not be installed
def pytest_xdist_auto_num_workers(config):
    wanted = min(WORKERS_MAX, int(seconds_of_the_selection(config) // WORKER_SECONDS))
    return wanted if wanted >= 2 else 0


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    # a worker that waits keeps the tests it was given; with worksteal the others take them
    if not hasattr(config, "workerinput") and getattr(config.option, "numprocesses", None) and config.option.dist == "no":
        config.option.dist = "worksteal"


def pytest_configure(config):
    worker = getattr(config, "workerinput", {})
    config._idle_cores = IdleCores() if worker.get("workerid", "gw0") != "gw0" else None


def wait_for_idle_cores(config):
    cores = config._idle_cores
    if cores is None:
        return
    others = max(1, config.workerinput["workercount"] - 1)
    waited, pause = 0.0, 0.5
    while waited < LONGEST_WAIT:
        idle = cores.now()
        if idle is None or random.random() < (idle - CORES_RESERVED) / others:
            return
        time.sleep(pause)
        waited += pause
        pause = min(pause * 1.5, 5)


@pytest.hookimpl(tryfirst=True)
def pytest_collection(session):
    wait_for_idle_cores(session.config)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    wait_for_idle_cores(item.config)


_SECONDS = {}


def pytest_runtest_logreport(report):
    file = _name_in_the_record(Path(report.fspath))
    spent, cases = _SECONDS.get(file, (0.0, 0))
    _SECONDS[file] = [spent + report.duration, cases + (report.when == "call")]


def pytest_sessionfinish(session):
    config = session.config
    if hasattr(config, "workerinput") or not hasattr(config, "cache") or not _SECONDS:
        return
    recorded = config.cache.get(SECONDS_BY_FILE, {})
    for file, (spent, cases) in _SECONDS.items():
        if cases >= recorded.get(file, (0, 0))[1]:
            recorded[file] = [round(spent, 2), cases]
    config.cache.set(SECONDS_BY_FILE, recorded)
