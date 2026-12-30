import base64
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from manager_test_utils import load_manager_util

MANAGER_UTIL = load_manager_util()

PIP = ("python", "-m", "pip")
UV_MODULE = ("python", "-m", "uv", "pip")
UV = ("uv", "pip")
TOOLS = pytest.mark.parametrize("tool", [PIP, UV_MODULE, UV], ids=["pip", "python -m uv", "uv"])
UV_FORMS = pytest.mark.parametrize("tool", [UV_MODULE, UV], ids=["python -m uv", "uv"])
FRONTEND_INSTALLED = {"comfyui_frontend_package": "1.30.6"}
FAILED = "[ComfyUI-Manager] Failed to restore PyTorch"
FROM_THE_CACHE = ("[ComfyUI-Manager] restore PyTorch: the command does not resolve with its indexes, "
                  "installing from uv's cache alone")
CHECK = "check"
WHEELS = "<fetched wheels>"

NO_LABEL = {"torch": "2.14.0", "torchvision": "0.29.0"}
NO_LABEL_TA = {**NO_LABEL, "torchaudio": "2.11.0"}
CU130 = {"torch": "2.14.0+cu130", "torchvision": "0.29.0+cu130"}
CU130_TA = {**CU130, "torchaudio": "2.11.0+cu130"}
CU126 = {"torch": "2.10.0+cu126", "torchvision": "0.25.0+cu126"}
CU130_URL = "https://download.pytorch.org/whl/cu130"
CU130_INDEX = f"--extra-index-url {CU130_URL}"
TORCH_CU130 = f"install torch===2.14.0+cu130 {CU130_INDEX}"
TORCHVISION_CU130 = f"install --no-deps torchvision===0.29.0+cu130 {CU130_INDEX}"
TORCHAUDIO_CU130 = f"install --no-deps torchaudio===2.11.0+cu130 {CU130_INDEX}"
WHOLE_SET_CU130 = f"install torch===2.14.0+cu130 torchvision --index-url {CU130_URL}"
WHOLE_SET_CU130_TA = f"install torch===2.14.0+cu130 torchvision torchaudio<2.15 --index-url {CU130_URL}"
WHOLE_SET_WITHOUT_A_LABEL = "install torch===2.14.0 torchvision"

REQUIRED_BY_THE_TORCH_OF_BEFORE = ["nvidia-nccl-cu13==2.28.9; python_version >= '3'",
                                   "nvidia-cudnn-cu13==9.13.0.50", "filelock"]
NCCL_BEFORE = {"nvidia_nccl_cu13": "2.28.9", "nvidia_cudnn_cu13": "9.13.0.50"}
NCCL_AFTER = {**NCCL_BEFORE, "nvidia_nccl_cu12": "2.27.5"}
NCCL_FILES = {
    "nvidia_nccl_cu13": {"nvidia/nccl/lib/libnccl.so.2": "libnccl of CUDA 13"},
    "nvidia_cudnn_cu13": {"nvidia/cudnn/lib/libcudnn.so.9": "libcudnn of CUDA 13"},
    "nvidia_nccl_cu12": {"nvidia/nccl/lib/libnccl.so.2": "the libnccl of CUDA 12"},
}
NOT_ITS_OWN = pytest.mark.parametrize("before_too, after_too", [
    ({}, {"nvidia_nccl_cu12": "2.27.5"}),
    ({"nvidia_nccl_cu12": "2.27.5"}, {"nvidia_nccl_cu12": "2.27.5"}),
], ids=["written by the nodepack", "written before the nodepack"])
FETCH_NCCL_CU130 = f"download --no-deps -d {WHEELS} nvidia_nccl_cu13==2.28.9 {CU130_INDEX}"
PUT_BACK_NCCL = f"install --no-deps --force-reinstall --no-index --find-links {WHEELS} nvidia_nccl_cu13==2.28.9"
TORCH_CU130_WITH_NCCL = f"install --reinstall-package nvidia_nccl_cu13 torch===2.14.0+cu130 {CU130_INDEX}"

FAKE_PYTORCH = {
    "sitecustomize.py": (
        "import json, os, time\n"
        "BROKEN = json.load(open(os.environ['FAKE_PYTORCH_BROKEN']))\n"
        "if 'Python prints as it starts' in BROKEN:\n"
        "    print('site hook: checks torch torchvision torchaudio', flush=True)\n"
        "    print('and a line that it does not end: ', end='', flush=True)\n"
        "if 'Python ends as it starts' in BROKEN:\n"
        "    os._exit(1)\n"
        "if 'Python does not end' in BROKEN:\n"
        "    time.sleep(30)\n"),
    "torch/__init__.py": (
        "import json, os\n"
        "BROKEN = json.load(open(os.environ['FAKE_PYTORCH_BROKEN']))\n"
        "if 'torch' in BROKEN:\n"
        "    raise ImportError('libtorch_cuda.so: undefined symbol: ncclCommResume')\n"
        "def rand(*shape):\n"
        "    return 1\n"
        "from . import backends\n"),
    "torch/backends/__init__.py": "from . import cudnn\n",
    "torch/backends/cudnn.py": (
        "import torch\n"
        "def version():\n"
        "    if 'cuDNN does not fit torch' in torch.BROKEN:\n"
        "        raise RuntimeError('cuDNN version incompatibility: PyTorch was compiled against (9, 24, 0) but found '\n"
        "                           'runtime version (9, 10, 2)')\n"
        "    return 92400\n"),
    "torchvision/__init__.py": "from . import ops\n",
    "torchvision/ops.py": (
        "import os, torch\n"
        "def nms(boxes, scores, threshold):\n"
        "    if 'torchvision ends the process' in torch.BROKEN:\n"
        "        os._exit(134)\n"
        "    if 'torchvision' in torch.BROKEN:\n"
        "        raise RuntimeError('operator torchvision::nms does not exist')\n"),
    "torchaudio/__init__.py": "",
    "torchaudio/functional.py": (
        "import torch\n"
        "def lowpass_biquad(waveform, sample_rate, cutoff_freq):\n"
        "    if 'torchaudio' in torch.BROKEN:\n"
        "        raise OSError('Could not load this library')\n"),
}


@pytest.fixture
def commands_sent_before_each_list():
    return []


@pytest.fixture
def sent_and_logged():
    events = []

    class Recorder(logging.Handler):
        def emit(self, record):
            events.append((record.levelname, record.getMessage()))

    recorder = Recorder(logging.INFO)
    logging.getLogger().addHandler(recorder)
    yield events
    logging.getLogger().removeHandler(recorder)


@pytest.fixture
def fetched_into():
    return []


@pytest.fixture
def no_cache_of_pip_at_each_command():
    return []


@pytest.fixture
def fix_broken(monkeypatch, tmp_path, caplog, commands_sent_before_each_list, sent_and_logged, fetched_into,
               no_cache_of_pip_at_each_command):
    def run(installed_before, left_by_the_nodepack, recorded_files=None, torch_requires=(), failing_commands=(),
            unresolved=(), tool=PIP, not_working=(), installed_by_the_restore=None, in_real_subprocesses=False,
            torch_at_construction=None, uv_version="0.13.9", check_time_limit=None, removed_files=(),
            free_space=10 ** 12, explicit_install=None, explicit_install_before=None):
        before = {**FRONTEND_INSTALLED, **installed_before}
        after = {**FRONTEND_INSTALLED, **left_by_the_nodepack}

        def install(site, name, version):
            info = site / f"{name}-{version}.dist-info"
            info.mkdir(parents=True)
            requires = "".join(f"Requires-Dist: {line}\n" for line in torch_requires) if name == "torch" else ""
            (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{requires}")
            recorded = (recorded_files or {}).get(name, {})
            (info / "RECORD").write_text("".join(
                f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(content.encode()).digest()).decode().rstrip('=')},"
                f"{len(content.encode())}\n" for path, content in recorded.items()))
            for path, content in recorded.items():
                (site / path).parent.mkdir(parents=True, exist_ok=True)
                (site / path).write_text(content)

        site = tmp_path / "site-packages"
        restored = {name: before[name] for name in ("torch", "torchvision", "torchaudio") if name in before}
        for name, version in {**after, **restored, **(installed_by_the_restore or {})}.items():
            if version is not None:
                install(site, name, version)
        for path in removed_files:
            (site / path).unlink()
        monkeypatch.syspath_prepend(str(site))
        site_at_construction = tmp_path / "site-packages-at-construction"

        def installed_by_the_test(name):
            folders = [path for path in sys.path if path in (str(site_at_construction), str(site))]
            for distribution in importlib.metadata.distributions(name=name, path=folders):
                return distribution
            raise importlib.metadata.PackageNotFoundError(name)

        monkeypatch.setattr(importlib.metadata, "distribution", installed_by_the_test)
        if torch_at_construction is not None:
            install(site_at_construction, "torch", torch_at_construction)
            monkeypatch.syspath_prepend(str(site_at_construction))

        fake_pytorch = tmp_path / "fake-pytorch"
        for path, code in FAKE_PYTORCH.items():
            (fake_pytorch / path).parent.mkdir(parents=True, exist_ok=True)
            (fake_pytorch / path).write_text(code)
        verdicts = list(not_working)
        commands = []

        def check_output(cmd, **options):
            if cmd == [*tool[:-1], "--version"]:
                if uv_version is None:
                    raise subprocess.CalledProcessError(2, cmd)
                return uv_version if "\n" in uv_version else f"uv {uv_version} (x86_64-unknown-linux-gnu)\n"
            pip_args = cmd[len(tool):]
            if pip_args == ["list"]:
                commands_sent_before_each_list.append(len(commands))
                return "Package Version\n------- -------\n" + "".join(f"{n} {v}\n" for n, v in after.items())
            if pip_args[0] == "download":
                fetched_into.append(pip_args[pip_args.index("-d") + 1])
                assert os.path.isdir(fetched_into[-1])
            command = " ".join(pip_args)
            for folder in fetched_into:
                command = command.replace(folder, WHEELS)
            commands.append(command)
            sent_and_logged.append(command)
            no_cache_of_pip_at_each_command.append(os.environ.get("PIP_NO_CACHE_DIR"))
            if pip_args[-1] == "--dry-run":
                exit_code = 2 if " ".join(pip_args[:-1]) in unresolved else 0
            else:
                exit_code = 1 if command in failing_commands else 0
            if in_real_subprocesses:
                return subprocess.check_output(
                    [sys.executable, "-c", f"import sys; print('output of {command}', file=sys.stderr); "
                                           f"sys.exit({exit_code})"], **options)
            if exit_code:
                printed = (f"Using Python 3.12.3 environment at: /venv\n{uv_reason(command)}\n"
                           if options.get("stderr") == subprocess.PIPE else None)
                raise subprocess.CalledProcessError(exit_code, cmd, stderr=printed)
            return ""

        def run_the_check(cmd, **options):
            assert cmd[:2] == [sys.executable, "-c"]
            sent_and_logged.append(CHECK)
            broken = tmp_path / "broken.json"
            broken.write_text(json.dumps(verdicts.pop(0) if verdicts else []))
            return subprocess.run(cmd, env={**os.environ, "PYTHONPATH": str(fake_pytorch),
                                            "FAKE_PYTORCH_BROKEN": str(broken)}, **options)

        monkeypatch.setattr(MANAGER_UTIL, "make_pip_cmd", lambda cmd: [*tool, *cmd])
        monkeypatch.setattr(MANAGER_UTIL, "subprocess", SimpleNamespace(
            check_output=check_output, run=run_the_check, CalledProcessError=subprocess.CalledProcessError,
            TimeoutExpired=subprocess.TimeoutExpired, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE))
        if check_time_limit is not None:
            monkeypatch.setattr(MANAGER_UTIL, "_CHECK_TIME_LIMIT", check_time_limit)
        monkeypatch.setattr(MANAGER_UTIL, "pip_map", None)
        monkeypatch.setattr(MANAGER_UTIL.shutil, "disk_usage", lambda path: SimpleNamespace(free=free_space))
        caplog.set_level(logging.INFO)
        fixer = MANAGER_UTIL.PIPFixer(before, str(tmp_path), None)
        if torch_at_construction is not None:
            sys.path.remove(str(site_at_construction))
        if explicit_install is not None:
            fixer.accept_explicit_pip_install(explicit_install, explicit_install_before)
        fixer.fix_broken()

        installs = [command for command in commands if not command.endswith(" --dry-run")]
        assert len(set(installs)) == len(installs), "an install command was sent twice"
        return commands

    return run


def installed_packages():
    return MANAGER_UTIL.get_installed_packages()


def problems(caplog):
    return [(record.levelname, record.getMessage()) for record in caplog.records if record.levelno >= logging.WARNING]


def told(caplog):
    return [record.getMessage() for record in caplog.records if record.levelno == logging.INFO]


def failed(command, tool=PIP):
    return [("ERROR", FAILED), ("ERROR", str(subprocess.CalledProcessError(1, [*tool, *command.split()])))]


def by_the_version_table(torch):
    return ("WARNING", f"[ComfyUI-Manager] restore PyTorch: torch {torch} cannot be had, "
                       f"restoring by the version table instead")


def uv_reason(dry_run_command):
    return f"no solution for {dry_run_command}"


def uv_does_not_resolve(command):
    return ("WARNING", f"[ComfyUI-Manager] restore PyTorch: uv does not resolve the command: "
                       f"{uv_reason(dry_run(command))}")


def one_that_fits(name, build, torch):
    return ("WARNING", f"[ComfyUI-Manager] restore PyTorch: {name} {build} cannot be had, "
                       f"installing a {name} that fits torch {torch} instead")


def does_not_work(*builds):
    return ("ERROR", f"[ComfyUI-Manager] restore PyTorch: does not work after the restore: {', '.join(builds)}")


CHECK_DID_NOT_RUN = ("WARNING", "[ComfyUI-Manager] restore PyTorch: the check of what works did not run")


def whole_set_failed(command, tool):
    return ("WARNING", f"[ComfyUI-Manager] restore PyTorch: the whole set failed to install, checking what works: "
                       f"{subprocess.CalledProcessError(1, [*tool, *command.split()])}")


def sent_once_more(name, build):
    return ("WARNING", f"[ComfyUI-Manager] restore PyTorch: installing {name} {build} failed, sending it once more")


def with_uv_index(command, tool):
    return command if tool == PIP else re.sub(r"--index-url (\S+)", r"--index-url \1 --index \1", command)


def test_an_install_without_torchaudio_is_not_reported_as_without_pytorch(fix_broken, caplog):
    assert fix_broken(NO_LABEL, NO_LABEL) == []
    assert problems(caplog) == []


@pytest.mark.parametrize("before, after", [
    (NO_LABEL_TA, {**NO_LABEL_TA, "torchaudio": "2.11.1"}),
    (NO_LABEL_TA, NO_LABEL),
    (NO_LABEL, NO_LABEL_TA),
], ids=["torchaudio of another version", "torchaudio removed", "torchaudio added"])
def test_a_nodepack_that_changed_only_torchaudio_starts_no_restore(fix_broken, caplog, before, after):
    assert fix_broken(before, after) == []
    assert problems(caplog) == []


def test_pip_install_packages_reads_the_pip_dialog_command():
    typed = [sys.executable, '-m', 'pip', 'install', '-U', '--pre', 'torch', 'torchvision', 'torchaudio',
             '--index-url', 'https://download.pytorch.org/whl/nightly/cpu']
    assert MANAGER_UTIL.pip_install_packages(typed) == {'torch', 'torchvision', 'torchaudio'}
    assert MANAGER_UTIL.pip_install_packages(['python', 'install.py']) == set()
    assert MANAGER_UTIL.pip_install_packages(
        [*PIP, 'install', 'torch==2.14.0', '--extra-index-url', 'https://example.invalid/simple']) == {'torch'}
    assert MANAGER_UTIL.pip_install_packages([*PIP, 'install', '-U', '--only-binary', 'torch', 'numpy']) == {'numpy'}
    assert MANAGER_UTIL.pip_install_packages([*PIP, 'install', '-U', '--only-binary=torch', 'numpy']) == {'numpy'}
    assert MANAGER_UTIL.pip_install_packages([*PIP, 'install', '-U', '--no-binary', 'torch', 'numpy']) == {'numpy'}
    assert MANAGER_UTIL.pip_install_packages([*PIP, 'install', '-U', '--no-binary=torch', 'numpy']) == {'numpy'}
    assert MANAGER_UTIL.pip_install_packages([*PIP, 'install', "torch;python_version<'0'"]) == set()
    assert MANAGER_UTIL.pip_install_packages([*PIP, 'install', "torch;python_version>='0'"]) == {'torch'}


def test_a_torch_install_the_user_asked_for_is_not_rolled_back(fix_broken, caplog):
    nightly = {"torch": "2.15.0.dev20251230", "torchvision": "0.30.0.dev20251230",
               "torchaudio": "2.12.0.dev20251230"}
    typed = [sys.executable, '-m', 'pip', 'install', '-U', '--pre', 'torch', 'torchvision', 'torchaudio',
             '--index-url', 'https://download.pytorch.org/whl/nightly/cpu']
    assert fix_broken(NO_LABEL, nightly, explicit_install=typed) == []
    assert ("[ComfyUI-Manager] keep the PyTorch packages from the pip installer: "
            "torch 2.15.0.dev20251230, torchvision 0.30.0.dev20251230, torchaudio 2.12.0.dev20251230") in caplog.messages
    assert problems(caplog) == []


def test_a_torchvision_install_that_moves_torch_keeps_torch_with_it(fix_broken, caplog):
    # pip upgrades torch to the build the named torchvision needs while the dialog command runs.
    after = {"torch": "2.15.0", "torchvision": "0.30.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '-U', 'torchvision']
    assert fix_broken(NO_LABEL, after, explicit_install=typed,
                      explicit_install_before=dict(NO_LABEL)) == []
    assert ("[ComfyUI-Manager] keep the PyTorch packages from the pip installer: "
            "torch 2.15.0, torchvision 0.30.0") in caplog.messages
    assert problems(caplog) == []


def test_a_torch_change_already_there_before_the_dialog_is_still_restored(fix_broken, caplog):
    # A nodepack moved torch before the dialog ran. Naming torchvision afterwards does not accept that torch.
    after = {"torch": "2.15.0", "torchvision": "0.30.0"}
    before_command = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '-U', 'torchvision']
    commands = fix_broken(NO_LABEL, after, explicit_install=typed,
                          explicit_install_before=before_command)
    assert any(command.startswith("install torch===") for command in commands)
    assert ("[ComfyUI-Manager] keep the PyTorch packages from the pip installer: "
            "torchvision 0.30.0") in caplog.messages


def test_a_dry_run_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog):
    # --dry-run installs nothing, so a torch a nodepack already moved is not accepted as asked for.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '--dry-run', 'torch==2.16.0']
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


def test_a_false_marker_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog):
    # pip skips a requirement whose environment marker is false, so it does not accept the installed torch.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '--no-index', "torch;python_version<'0'"]
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


def test_a_targeted_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog):
    # A --target install lands outside this environment, so it does not accept the installed torch.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '--target', '/tmp/torch-test', 'torch']
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


def test_an_abbreviated_dry_run_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog):
    # pip reads --dry-r as --dry-run, which installs nothing.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '--dry-r', 'torch==2.16.0']
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


@pytest.mark.parametrize("typed", [
    [sys.executable, '-m', 'pip', 'install', '--targ', '/tmp/torch-test', 'torch'],
    [sys.executable, '-m', 'pip', 'install', '--targ=/tmp/torch-test', 'torch'],
], ids=["spaced", "equals"])
def test_an_abbreviated_targeted_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog, typed):
    # pip reads --targ as --target, which lands outside this environment.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


@pytest.mark.parametrize("typed", [
    [sys.executable, '-m', 'pip', 'install', '--prefix', '/tmp/torch-test', 'torch'],
    [sys.executable, '-m', 'pip', 'install', '--prefi', '/tmp/torch-test', 'torch'],
], ids=["prefix", "abbreviated prefix"])
def test_a_prefixed_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog, typed):
    # A --prefix outside this environment installs there, not here.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


def test_a_rooted_dialog_command_does_not_accept_the_installed_torch(fix_broken, caplog):
    # A --root outside this environment installs under that root, not here.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '--root', '/tmp/torch-test', 'torch']
    commands = fix_broken(NO_LABEL, after, explicit_install=typed)
    assert any(command.startswith("install torch===") for command in commands)
    assert not any(message.startswith("[ComfyUI-Manager] keep the PyTorch packages")
                   for message in caplog.messages)


@pytest.mark.parametrize("option", [
    ['--pre'],
    ['--prefer-binary'],
    ['--root-user-action', 'ignore'],
    ['--prefix=' + sys.prefix],
    ['--root', os.path.splitdrive(sys.prefix)[0] + os.sep],
], ids=["pre", "prefer-binary", "root-user-action", "prefix here", "root here"])
def test_a_dialog_command_for_this_environment_still_accepts_the_installed_torch(fix_broken, caplog, option):
    # Options that install here, or do not redirect the install, still accept the asked-for torch.
    after = {"torch": "2.15.0", "torchvision": "0.29.0"}
    typed = [sys.executable, '-m', 'pip', 'install', '-U', *option, 'torch']
    assert fix_broken(NO_LABEL, after, explicit_install=typed) == []
    assert ("[ComfyUI-Manager] keep the PyTorch packages from the pip installer: "
            "torch 2.15.0") in caplog.messages


@pytest.mark.parametrize("before, index", [
    (NO_LABEL, ""),
    (CU130, f" {CU130_INDEX}"),
    ({"torch": "2.6.0+cu124", "torchvision": "0.21.0+cu124"},
     " --extra-index-url https://download.pytorch.org/whl/cu124"),
    ({"torch": "2.16.0.dev20261120+cu130", "torchvision": "0.31.0.dev20261120+cu130"},
     " --pre --extra-index-url https://download.pytorch.org/whl/nightly/cu130"),
    ({"torch": "2.16.0.dev20261120", "torchvision": "0.31.0.dev20261120"},
     " --pre --extra-index-url https://download.pytorch.org/whl/nightly/cpu"),
], ids=["without a label", "with a label", "with a label, of 2.6.0", "development build with a label",
        "development build without a label"])
def test_a_restore_installs_torch_alone_then_torchvision_without_its_dependencies_then_both_from_the_index_of_torch(
        fix_broken, caplog, before, index):
    assert fix_broken(before, CU126) == [
        f"install torch==={before['torch']}{index}",
        f"install --no-deps torchvision==={before['torchvision']}{index}",
        f"install torch==={before['torch']} torchvision{index.replace('--extra-index-url', '--index-url')}",
    ]
    assert (f"[ComfyUI-Manager] restore PyTorch: torch {before['torch']}, torchvision {before['torchvision']}"
            in caplog.messages)
    assert problems(caplog) == []


@pytest.mark.parametrize("before, after, commands", [
    ({**CU130, "torchaudio": "2.11.1"}, {"torch": "2.10.0", "torchvision": "0.25.0", "torchaudio": "2.10.0"},
     [TORCH_CU130, TORCHVISION_CU130, "install --no-deps torchaudio===2.11.1", WHOLE_SET_CU130_TA]),
    ({"torch": "2.14.0+cu130", "torchvision": "0.29.0"}, {"torch": "2.13.0", "torchvision": "0.28.0"},
     [TORCH_CU130, "install --no-deps torchvision===0.29.0", WHOLE_SET_CU130]),
    ({**CU130, "torchaudio": "2.11.0+cu126"}, {**CU126, "torchaudio": "2.10.0+cu126"},
     [TORCH_CU130, TORCHVISION_CU130,
      "install --no-deps torchaudio===2.11.0+cu126 --extra-index-url https://download.pytorch.org/whl/cu126",
      WHOLE_SET_CU130_TA]),
    ({"torch": "2.14.0", "torchvision": "0.29.0+cpu"}, CU126,
     ["install torch===2.14.0",
      "install --no-deps torchvision===0.29.0+cpu --extra-index-url https://download.pytorch.org/whl/cpu",
      WHOLE_SET_WITHOUT_A_LABEL]),
    ({"torch": "2.14.0+cu130", "torchvision": "0.31.0.dev20261120"}, CU126,
     [TORCH_CU130,
      "install --no-deps torchvision===0.31.0.dev20261120 --pre "
      "--extra-index-url https://download.pytorch.org/whl/nightly/cpu",
      WHOLE_SET_CU130]),
], ids=["torchaudio without a label beside a torch with one", "torchvision without a label beside a torch with one",
        "torchaudio with another label", "torchvision with a label beside a torch without one",
        "torchvision as a development build without a label beside a torch with a label"])
def test_each_build_is_installed_from_the_index_it_comes_from_and_the_whole_set_from_the_index_of_torch(
        fix_broken, caplog, before, after, commands):
    assert fix_broken(before, after) == commands
    assert problems(caplog) == []


@pytest.mark.parametrize("after, commands, restored", [
    ({**CU130_TA, "torch": "2.13.0+cu130"}, [TORCH_CU130, WHOLE_SET_CU130_TA], "torch 2.14.0+cu130"),
    ({**CU130_TA, "torchvision": "0.28.0+cu130"}, [TORCHVISION_CU130, WHOLE_SET_CU130_TA], "torchvision 0.29.0+cu130"),
    ({**CU130, "torch": "2.13.0+cu130", "torchaudio": "2.10.0+cu130"},
     [TORCH_CU130, TORCHAUDIO_CU130, WHOLE_SET_CU130_TA], "torch 2.14.0+cu130, torchaudio 2.11.0+cu130"),
], ids=["torch", "torchvision", "torch and torchaudio"])
def test_only_the_packages_that_the_nodepack_changed_are_installed_by_their_build(fix_broken, caplog, after,
                                                                                  commands, restored):
    assert fix_broken(CU130_TA, after) == commands
    assert f"[ComfyUI-Manager] restore PyTorch: {restored}" in caplog.messages
    assert problems(caplog) == []


@pytest.mark.parametrize("after, commands", [
    ({"torch": "2.14.0+cpu", "torchvision": "0.29.0+cu130"}, [TORCH_CU130, WHOLE_SET_CU130]),
    ({"torch": "2.14.0+cu130", "torchvision": "0.29.0+cpu"}, [TORCHVISION_CU130, WHOLE_SET_CU130]),
], ids=["torch", "torchvision"])
def test_a_build_of_the_same_version_with_another_label_is_replaced_by_the_build_from_before(fix_broken, after,
                                                                                          commands):
    assert fix_broken(CU130, after) == commands


@pytest.mark.parametrize("removed, commands", [
    ("torch", [TORCH_CU130, WHOLE_SET_CU130]),
    ("torchvision", [TORCHVISION_CU130, WHOLE_SET_CU130]),
])
def test_torch_or_torchvision_that_a_nodepack_removed_is_installed_again(fix_broken, caplog, removed, commands):
    after = {name: version for name, version in CU130.items() if name != removed}
    assert fix_broken(CU130, after) == commands
    assert problems(caplog) == []


@pytest.mark.parametrize("torchaudio_before, torchaudio_after, its_build, whole_set", [
    (None, None, [], WHOLE_SET_CU130),
    ("2.11.0+cu130", "2.11.0+cu130", [], WHOLE_SET_CU130_TA),
    ("2.11.0+cu130", "2.10.0+cu126", [TORCHAUDIO_CU130], WHOLE_SET_CU130_TA),
    ("2.11.0+cu130", None, [TORCHAUDIO_CU130], WHOLE_SET_CU130_TA),
    (None, "2.10.0+cu126", [], WHOLE_SET_CU130_TA),
], ids=["absent before and after", "present before and after", "changed by the nodepack", "removed by the nodepack",
        "added by the nodepack"])
def test_a_restore_ends_with_the_whole_set_naming_torchaudio_when_the_install_has_it_before_or_after_the_nodepack(
        fix_broken, caplog, torchaudio_before, torchaudio_after, its_build, whole_set):
    before = {**CU130, **({"torchaudio": torchaudio_before} if torchaudio_before else {})}
    after = {**CU126, **({"torchaudio": torchaudio_after} if torchaudio_after else {})}
    assert fix_broken(before, after) == [TORCH_CU130, TORCHVISION_CU130, *its_build, whole_set]
    assert problems(caplog) == []


@pytest.mark.parametrize("after, whole_set", [
    ({**CU130, "torchvision": "0.28.0+cu130"}, WHOLE_SET_CU130),
    ({**CU130, "torchvision": "0.28.0+cu130", "torchaudio": "2.11.0+cu130"}, WHOLE_SET_CU130_TA),
], ids=["torchvision changed", "torchaudio added beside the same torch"])
def test_a_restore_that_leaves_torch_as_it_was_ends_with_the_whole_set_as_well(fix_broken, after, whole_set):
    assert fix_broken(CU130, after) == [TORCHVISION_CU130, whole_set]


@pytest.mark.parametrize("before, whole_set", [
    ({"torch": "2.0.1+cu118", "torchvision": "0.15.2+cu118"},
     "install torch===2.0.1+cu118 torchvision torchaudio<2.1 --index-url https://download.pytorch.org/whl/cu118"),
    ({"torch": "2.11.0", "torchvision": "0.26.0"}, "install torch===2.11.0 torchvision torchaudio<2.12"),
    (CU130, WHOLE_SET_CU130_TA),
    ({"torch": "2.16.0.dev20261120+cu130", "torchvision": "0.31.0.dev20261120+cu130"},
     "install torch===2.16.0.dev20261120+cu130 torchvision torchaudio<2.17 --pre "
     "--index-url https://download.pytorch.org/whl/nightly/cu130"),
    ({"torch": "2.16.0.dev20261120", "torchvision": "0.31.0.dev20261120"},
     "install torch===2.16.0.dev20261120 torchvision torchaudio<2.17 --pre "
     "--index-url https://download.pytorch.org/whl/nightly/cpu"),
], ids=["2.0.1, which torchaudio 2.0.2 goes with", "2.11.0, which torchaudio 2.11.1 goes with", "2.14.0",
        "development build with a label", "development build without a label"])
def test_the_whole_set_bounds_torchaudio_below_the_next_minor_version_of_torch(fix_broken, before, whole_set):
    assert fix_broken(before, {"torch": "2.10.0", "torchaudio": "2.10.0"})[-1] == whole_set


@UV_FORMS
@pytest.mark.parametrize("before, whole_set", [
    (CU130_TA, f"{WHOLE_SET_CU130_TA} --index {CU130_URL}"),
    ({"torch": "2.16.0.dev20261120", "torchvision": "0.31.0.dev20261120"},
     "install torch===2.16.0.dev20261120 torchvision --pre --index-url https://download.pytorch.org/whl/nightly/cpu "
     "--index https://download.pytorch.org/whl/nightly/cpu"),
    (NO_LABEL, WHOLE_SET_WITHOUT_A_LABEL),
], ids=["with a label", "development build without a label", "without a label"])
def test_with_uv_the_whole_set_reads_the_index_of_torch_before_the_indexes_the_user_set(fix_broken, tool, before,
                                                                                       whole_set):
    assert fix_broken(before, {**before, "torchvision": "0.28.0"}, tool=tool)[-1] == whole_set


TORCHAUDIO_AGAIN = {
    "with a label": (CU130_TA, {
        PIP: f"install --force-reinstall --no-deps torchaudio<2.15 --no-index --find-links {CU130_URL}/torchaudio/",
        UV: f"{WHOLE_SET_CU130_TA} --index {CU130_URL} --reinstall-package torchaudio"}),
    "without a label": (NO_LABEL_TA, {
        PIP: "install --force-reinstall --no-deps torchaudio<2.15",
        UV: "install torch===2.14.0 torchvision torchaudio<2.15 --reinstall-package torchaudio"}),
    "development build": ({"torch": "2.16.0.dev20261120", "torchvision": "0.31.0.dev20261120",
                           "torchaudio": "2.12.0.dev20261120"}, {
        PIP: "install --force-reinstall --no-deps torchaudio<2.17 --pre --no-index "
             "--find-links https://download.pytorch.org/whl/nightly/cpu/torchaudio/",
        UV: "install torch===2.16.0.dev20261120 torchvision torchaudio<2.17 --pre "
            "--index-url https://download.pytorch.org/whl/nightly/cpu "
            "--index https://download.pytorch.org/whl/nightly/cpu --reinstall-package torchaudio"}),
}


@TOOLS
@pytest.mark.parametrize("restore", TORCHAUDIO_AGAIN)
def test_a_torchaudio_that_does_not_work_after_the_whole_set_is_installed_again_from_the_index_of_torch_alone(
        fix_broken, caplog, sent_and_logged, tool, restore):
    before, again = TORCHAUDIO_AGAIN[restore]

    fix_broken(before, {**before, "torchvision": "0.28.0"}, tool=tool, not_working=[["torchaudio"], []])

    assert [event for event in sent_and_logged if isinstance(event, str)][-3:] == [
        CHECK, again[PIP if tool == PIP else UV], CHECK]
    assert problems(caplog) == []


@TOOLS
@pytest.mark.parametrize("before, after, torchvision_again", [
    ({"torch": "2.11.0+cpu", "torchvision": "0.26.0"}, {"torch": "2.14.0+cpu", "torchvision": "0.29.0+cpu"}, {
        PIP: "install --force-reinstall --no-deps torchvision==0.26.0 --no-index "
             "--find-links https://download.pytorch.org/whl/cpu/torchvision/",
        UV: "install torch===2.11.0+cpu torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu "
            "--index https://download.pytorch.org/whl/cpu --reinstall-package torchvision"}),
    ({"torch": "2.11.0+cpu", "torchvision": "0.26.0+cu126"}, {"torch": "2.14.0+cpu", "torchvision": "0.29.0+cpu"}, {
        PIP: "install --force-reinstall --no-deps torchvision==0.26.0 --no-index "
             "--find-links https://download.pytorch.org/whl/cpu/torchvision/",
        UV: "install torch===2.11.0+cpu torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu "
            "--index https://download.pytorch.org/whl/cpu --reinstall-package torchvision"}),
], ids=["the PyPI build beside a CPU torch", "a build of another label"])
def test_a_torchvision_that_does_not_work_is_installed_again_at_its_version_from_the_index_of_torch(
        fix_broken, caplog, tool, before, after, torchvision_again):
    commands = fix_broken(before, after, tool=tool, not_working=[["torchvision"], []])

    assert commands[-1] == torchvision_again[PIP if tool == PIP else UV]
    assert problems(caplog) == []


@TOOLS
def test_after_the_whole_set_one_child_process_checks_the_restore_and_nothing_is_sent_when_all_works(
        fix_broken, sent_and_logged, tool):
    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool)

    assert sent_and_logged[-2:] == [with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK]


TORCHVISION_AND_TORCHAUDIO_AGAIN = {
    PIP: (f"install --force-reinstall --no-deps torchvision==0.29.0 torchaudio<2.15 --no-index "
          f"--find-links {CU130_URL}/torchvision/ --find-links {CU130_URL}/torchaudio/"),
    UV: (f"install torch===2.14.0+cu130 torchvision==0.29.0 torchaudio<2.15 --index-url {CU130_URL} --index {CU130_URL} "
         f"--reinstall-package torchvision --reinstall-package torchaudio"),
}


@TOOLS
def test_a_torchvision_and_a_torchaudio_that_do_not_work_are_installed_again_by_one_command(fix_broken, caplog, tool):
    commands = fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool,
                          not_working=[["torchvision", "torchaudio"], []])

    assert commands[-1] == TORCHVISION_AND_TORCHAUDIO_AGAIN[PIP if tool == PIP else UV]
    assert problems(caplog) == []


@TOOLS
def test_what_still_does_not_work_after_it_is_installed_again_is_named_in_one_error(fix_broken, caplog, tool):
    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool,
               not_working=[["torchvision", "torchaudio"], ["torchaudio"]])

    assert problems(caplog) == [does_not_work("torchaudio 2.11.0+cu130")]


@TOOLS
def test_a_torch_that_does_not_work_is_named_with_what_needs_it_and_nothing_is_installed_again(
        fix_broken, caplog, sent_and_logged, tool):
    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool, not_working=[["torch"]])

    assert sent_and_logged[-3:] == [with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK,
                                    does_not_work("torch 2.14.0+cu130", "torchvision 0.29.0+cu130",
                                                  "torchaudio 2.11.0+cu130")]


@TOOLS
def test_a_torch_beside_a_cudnn_that_does_not_fit_it_is_named_and_nothing_is_installed_again(
        fix_broken, sent_and_logged, tool):
    fix_broken(CU130, CU126, tool=tool, not_working=[["cuDNN does not fit torch"]])

    assert sent_and_logged[-3:] == [with_uv_index(WHOLE_SET_CU130, tool), CHECK, does_not_work("torch 2.14.0+cu130")]


def files_again(name, version, tool):
    pin = f"{name}=={version} {CU130_INDEX}"
    return (f"install --force-reinstall --no-deps {pin}" if tool == PIP
            else f"install --no-deps {pin} --reinstall-package {name}")


STILL_NOT_WORKING = [does_not_work("torch 2.14.0+cu130", "torchvision 0.29.0+cu130")]


@TOOLS
@pytest.mark.parametrize("fails, not_working, problem", [
    (False, [["torch"], []], []),
    (False, [["torch"], ["torch"]], STILL_NOT_WORKING),
    (True, [["torch"], ["torch"]], STILL_NOT_WORKING),
], ids=["works after", "does not work after", "cannot be had"])
def test_a_torch_that_does_not_work_gets_its_requirements_with_a_file_that_is_gone_installed_again(
        fix_broken, sent_and_logged, tool, fails, not_working, problem):
    again = files_again("nvidia_nccl_cu13", "2.28.9", tool)

    fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_BEFORE}, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE,
               tool=tool, removed_files=["nvidia/nccl/lib/libnccl.so.2"], not_working=not_working,
               failing_commands=[again] if fails else ())

    assert sent_and_logged[-4 - len(problem):] == [with_uv_index(WHOLE_SET_CU130, tool), CHECK, again, CHECK, *problem]


@TOOLS
def test_each_requirement_with_a_file_that_is_gone_is_installed_again_by_a_command_of_its_own(
        fix_broken, caplog, tool):
    cudnn = files_again("nvidia_cudnn_cu13", "9.13.0.50", tool)
    nccl = files_again("nvidia_nccl_cu13", "2.28.9", tool)

    commands = fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_BEFORE}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool, failing_commands=[cudnn],
                          removed_files=["nvidia/cudnn/lib/libcudnn.so.9", "nvidia/nccl/lib/libnccl.so.2"],
                          not_working=[["torch"], []])

    assert commands[-2:] == [cudnn, nccl]
    assert problems(caplog) == []


@TOOLS
def test_beside_a_torch_that_works_no_requirement_is_installed_again_for_a_file_that_is_gone(fix_broken, tool):
    commands = fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_BEFORE}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool,
                          removed_files=["nvidia/nccl/lib/libnccl.so.2"], not_working=[["torchvision"], []])

    assert [command for command in commands if "nvidia_nccl_cu13" in command] == []


@TOOLS
def test_a_check_that_ends_its_process_counts_what_it_did_not_finish_as_not_working(fix_broken, caplog, tool):
    commands = fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool,
                          not_working=[["torchvision ends the process"], []])

    assert commands[-1] == TORCHVISION_AND_TORCHAUDIO_AGAIN[PIP if tool == PIP else UV]
    assert problems(caplog) == []


@TOOLS
def test_an_install_again_that_fails_is_followed_by_the_check_that_names_what_does_not_work(
        fix_broken, caplog, sent_and_logged, tool):
    again = TORCHAUDIO_AGAIN["with a label"][1][PIP if tool == PIP else UV]

    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool, failing_commands=[again],
               not_working=[["torchaudio"], ["torchaudio"]])

    assert sent_and_logged[-3:] == [again, CHECK, does_not_work("torchaudio 2.11.0+cu130")]


@NOT_ITS_OWN
@pytest.mark.parametrize("before, fetch, torch_command, index", [
    ({**NO_LABEL, **NCCL_BEFORE}, "download --no-deps -d <fetched wheels> nvidia_nccl_cu13==2.28.9",
     "install torch===2.14.0", ""),
    ({**CU130, **NCCL_BEFORE}, FETCH_NCCL_CU130, TORCH_CU130, f" {CU130_INDEX}"),
], ids=["without a label", "with a label"])
def test_with_pip_a_requirement_of_torch_whose_file_on_disk_is_not_its_own_is_fetched_first_and_installed_after_torch(
        fix_broken, caplog, before, fetch, torch_command, index, before_too, after_too):
    commands = fix_broken({**before, **before_too}, {**CU126, **NCCL_BEFORE, **after_too}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE)

    assert commands[:4] == [fetch, torch_command, PUT_BACK_NCCL,
                            f"install --no-deps torchvision==={before['torchvision']}{index}"]
    assert problems(caplog) == []


@UV_FORMS
@NOT_ITS_OWN
@pytest.mark.parametrize("before, torch_command", [
    ({**NO_LABEL, **NCCL_BEFORE}, "install --reinstall-package nvidia_nccl_cu13 torch===2.14.0"),
    ({**CU130, **NCCL_BEFORE}, TORCH_CU130_WITH_NCCL),
], ids=["without a label", "with a label"])
def test_with_uv_a_requirement_of_torch_whose_file_on_disk_is_not_its_own_is_installed_again_by_the_command_of_torch(
        fix_broken, caplog, tool, before, torch_command, before_too, after_too):
    commands = fix_broken({**before, **before_too}, {**CU126, **NCCL_BEFORE, **after_too}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool)

    assert commands[:2] == [dry_run(torch_command), torch_command]
    assert not any("nvidia" in command for command in commands[2:])
    assert problems(caplog) == []


@TOOLS
@pytest.mark.parametrize("before, after, files, removed", [
    (NCCL_BEFORE, {**NCCL_BEFORE, "nvidia_nccl_cu12": "2.27.5"},
     {**NCCL_FILES, "nvidia_nccl_cu12": NCCL_FILES["nvidia_nccl_cu13"]}, ()),
    (NCCL_BEFORE, {**NCCL_AFTER, "nvidia_nccl_cu13": "2.28.3"}, NCCL_FILES, ()),
    (NCCL_BEFORE, NCCL_AFTER,
     {**NCCL_FILES, "nvidia_nccl_cu12": {"nvidia/nccl/lib/libnccl.so.2.27": "the libnccl of CUDA 12"}}, ()),
    ({"opencv_python": "5.1.0.95"}, {"opencv_python": "5.1.0.95", "opencv_python_headless": "5.1.0.95"},
     {"opencv_python": {"cv2/cv2.abi3.so": "opencv"}, "opencv_python_headless": {"cv2/cv2.abi3.so": "the headless one"}},
     ()),
    ({"filelock": "3.20.0"}, {"filelock": "3.20.0"},
     {"filelock": {"filelock/__init__.py": "filelock", "filelock/tests/test_filelock.py": "a test"}},
     ["filelock/tests/test_filelock.py"]),
], ids=["the same file", "the distribution has another version", "another file",
        "a distribution that torch does not require", "a test folder that a script removed"])
def test_a_distribution_is_not_installed_again_when_its_files_on_disk_are_its_own_or_torch_does_not_require_it(
        fix_broken, tool, before, after, files, removed):
    commands = fix_broken({**NO_LABEL, **before}, {**CU126, **after}, files, REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool,
                          removed_files=removed)

    assert [command for command in commands if not command.endswith("--dry-run")] == [
        "install torch===2.14.0", "install --no-deps torchvision===0.29.0", with_uv_index(WHOLE_SET_WITHOUT_A_LABEL, tool)]


TORCH_FILE = {"torch": {"torch/version.py": "x" * 1000}}
NOT_STARTED = "for safety the restore does not start: "


OVERWRITTEN_TOO = ({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_BEFORE, "nvidia_nccl_cu12": "2.27.5"},
                   {**NCCL_FILES, **TORCH_FILE}, None)
TORCH_AND_NCCL = 1000 + len(NCCL_FILES["nvidia_nccl_cu13"]["nvidia/nccl/lib/libnccl.so.2"])


@pytest.mark.parametrize("tool, times_the_size", [(PIP, 2), (UV_MODULE, 1.5), (UV, 1.5)],
                         ids=["pip", "python -m uv", "uv"])
@pytest.mark.parametrize("before, after, files, torch_at_construction, size, missing, starts", [
    (CU130, CU126, TORCH_FILE, None, 1000, 0, True),
    (CU130, CU126, TORCH_FILE, None, 1000, 1, False),
    (*OVERWRITTEN_TOO, TORCH_AND_NCCL, 0, True),
    (*OVERWRITTEN_TOO, TORCH_AND_NCCL, 1, False),
    (CU130, {**CU130, "torchvision": "0.28.0"}, TORCH_FILE, None, 0, 0, True),
    (CU130, CU126, TORCH_FILE, "2.9.0", 0, 0, True),
], ids=["torch", "torch, one byte less", "torch and an overwritten requirement", "the two, one byte less",
        "a torchvision without a file", "sizes that are not known"])
def test_the_restore_does_not_start_without_the_space_that_its_tool_takes_for_what_it_installs_again(
        fix_broken, caplog, tool, times_the_size, before, after, files, torch_at_construction, size, missing, starts):
    commands = fix_broken(before, after, files, REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool,
                          free_space=int(times_the_size * size) - missing,
                          torch_at_construction=torch_at_construction)

    assert bool(commands) == starts
    assert [(level, message.startswith(NOT_STARTED)) for level, message in problems(caplog)] == (
        [] if starts else [("ERROR", False), ("ERROR", True)])


@pytest.mark.parametrize("tool, failing_commands, during_the_restore", [
    (PIP, (), "1"),
    (PIP, (TORCH_CU130, f"install torch==2.14.0 torchvision==0.29.0 --index-url {CU130_URL}"), "1"),
    (UV_MODULE, (), None),
    (UV, (), None),
], ids=["pip", "pip, a restore that fails", "python -m uv", "uv"])
@pytest.mark.parametrize("set_by_the_user", [None, "off"], ids=["not set", "set by the user"])
def test_pip_alone_keeps_no_wheel_in_its_cache_and_during_the_restore_alone(
        fix_broken, monkeypatch, no_cache_of_pip_at_each_command, tool, failing_commands, during_the_restore,
        set_by_the_user):
    if set_by_the_user is None:
        monkeypatch.delenv("PIP_NO_CACHE_DIR", raising=False)
    else:
        monkeypatch.setenv("PIP_NO_CACHE_DIR", set_by_the_user)

    commands = fix_broken(CU130, CU126, tool=tool, failing_commands=failing_commands)

    assert commands and set(no_cache_of_pip_at_each_command) == {during_the_restore or set_by_the_user}
    assert os.environ.get("PIP_NO_CACHE_DIR") == set_by_the_user


@pytest.mark.parametrize("size_of_torch, free_space", [(1_500_000, 2_999_999), (1_400_000, 2_000_001)],
                         ids=["one byte short of whole MB", "parts of a MB"])
def test_a_restore_that_does_not_start_names_the_space_it_can_take_and_the_smaller_free_space(
        fix_broken, caplog, size_of_torch, free_space):
    fix_broken(CU130, CU126, {"torch": {"torch/version.py": "x" * size_of_torch}}, free_space=free_space)

    assert problems(caplog)[-1] == ("ERROR", NOT_STARTED + "it can take 3 MB on the disk of the Python environment, "
                                                           "where 2 MB are free")


@TOOLS
@pytest.mark.parametrize("marker", ["extra == 'optree'", "platform_system == 'a system that is not this one'"],
                         ids=["an extra", "another platform"])
def test_a_distribution_that_torch_requires_behind_a_marker_that_does_not_hold_is_not_put_back(
        fix_broken, tool, marker):
    commands = fix_broken({**CU130, "optree": "0.17.0"}, {**CU126, "optree": "0.17.0", "another": "1.0"},
                          {"optree": {"optree/version.py": "its own"}, "another": {"optree/version.py": "of another"}},
                          [f"optree>=0.13.0; {marker}"], tool=tool)

    assert [command for command in commands if "optree" in command] == []


def test_a_distribution_that_torch_requires_for_an_extra_alone_takes_no_space(fix_broken):
    commands = fix_broken({**CU130, "optree": "0.17.0"}, {**CU126, "optree": "0.18.0"},
                          {**TORCH_FILE, "optree": {"optree/version.py": "y" * 500}},
                          ["optree>=0.13.0; extra == 'optree'"], free_space=2 * 1000)

    assert commands


@TOOLS
def test_an_overwritten_requirement_is_put_back_by_the_command_of_torch_when_the_nodepack_left_torch_alone(
        fix_broken, caplog, tool):
    commands = fix_broken({**NO_LABEL, **NCCL_BEFORE}, {**NO_LABEL, "torchvision": "0.28.0", **NCCL_AFTER}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool)

    assert [command for command in commands if not command.endswith("--dry-run")] == {
        PIP: ["download --no-deps -d <fetched wheels> nvidia_nccl_cu13==2.28.9", "install torch===2.14.0",
              PUT_BACK_NCCL, "install --no-deps torchvision===0.29.0", WHOLE_SET_WITHOUT_A_LABEL],
        UV: ["install --reinstall-package nvidia_nccl_cu13 torch===2.14.0", "install --no-deps torchvision===0.29.0",
             WHOLE_SET_WITHOUT_A_LABEL]}[PIP if tool == PIP else UV]
    assert problems(caplog) == []


@TOOLS
def test_the_restore_sends_no_command_of_torch_when_the_nodepack_left_torch_and_the_files_of_its_requirements_alone(
        fix_broken, tool):
    commands = fix_broken({**NO_LABEL, **NCCL_BEFORE}, {**NO_LABEL, "torchvision": "0.28.0", **NCCL_BEFORE}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool)

    assert [command for command in commands if not command.endswith("--dry-run")] == [
        "install --no-deps torchvision===0.29.0", WHOLE_SET_WITHOUT_A_LABEL]


REQUIRED_BY_A_TORCH_FROM_PYPI = ["nvidia-cudnn-cu13==9.24.0.43", "filelock"]
LEFT_BEHIND_BEFORE = {"nvidia_cudnn_cu12": "9.10.2.21", "nvidia_cudnn_cu13": "9.24.0.43"}
LEFT_BEHIND_AFTER = {**LEFT_BEHIND_BEFORE, "nvidia_cudnn_cu13": "9.26.0.51"}
LEFT_BEHIND_FILES = {
    "nvidia_cudnn_cu12": {"nvidia/cudnn/lib/libcudnn.so.9": "cudnn-cu12"},
    "nvidia_cudnn_cu13": {"nvidia/cudnn/lib/libcudnn.so.9": "cudnn-cu13-9.26"},
}


@TOOLS
def test_a_distribution_that_an_older_torch_left_behind_is_not_installed_again_when_the_torch_of_before_does_not_require_it(
        fix_broken, caplog, tool):
    commands = fix_broken({**NO_LABEL, **LEFT_BEHIND_BEFORE}, {**NO_LABEL, "torch": "2.15.0", **LEFT_BEHIND_AFTER},
                          LEFT_BEHIND_FILES, REQUIRED_BY_A_TORCH_FROM_PYPI, tool=tool)

    assert [command for command in commands if not command.endswith("--dry-run")] == [
        "install torch===2.14.0", with_uv_index(WHOLE_SET_WITHOUT_A_LABEL, tool)]
    assert problems(caplog) == []


def test_a_fixer_is_constructed_beside_a_record_that_cannot_be_read(monkeypatch, tmp_path, caplog):
    info = tmp_path / "torch-2.14.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: torch\nVersion: 2.14.0\n")
    (info / "RECORD").write_text("torch/version.py,sha256=47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU,not a size\n")
    monkeypatch.syspath_prepend(str(tmp_path))

    MANAGER_UTIL.PIPFixer({"torch": "2.14.0", "torchvision": "0.29.0"}, str(tmp_path), None)

    assert [(level, message.partition(":")[0]) for level, message in problems(caplog)] == [
        ("WARNING", "[ComfyUI-Manager] restore PyTorch")]


@TOOLS
@pytest.mark.parametrize("torch_at_construction, put_back", [("2.14.0+cu130", True), ("2.13.0+cu130", False)],
                         ids=["the torch of the list", "another torch, as in a list read before an earlier install"])
def test_what_the_torch_of_before_requires_is_read_when_the_fixer_is_constructed_while_the_torch_of_its_list_is_installed(
        fix_broken, tool, torch_at_construction, put_back):
    commands = fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_AFTER}, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE,
                          tool=tool, torch_at_construction=torch_at_construction)

    assert any("nvidia_nccl_cu13" in command for command in commands) == put_back


def test_with_pip_an_overwritten_distribution_that_cannot_be_fetched_ends_the_restore_before_torch_is_replaced(
        fix_broken, sent_and_logged):
    fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_AFTER}, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE,
               failing_commands=[FETCH_NCCL_CU130])

    assert sent_and_logged == [
        ("INFO", RESTORED_CU130), FETCH_NCCL_CU130, ("ERROR", FAILED), ("ERROR", "nvidia_nccl_cu13==2.28.9 cannot be had")]


def test_with_pip_the_fetched_wheels_are_removed_after_the_restore(fix_broken, fetched_into):
    fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_AFTER}, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE)

    assert len(fetched_into) == 1 and not os.path.exists(fetched_into[0])


@pytest.mark.parametrize("before, exact, table, put_back", [
    ({**CU130, **NCCL_BEFORE}, TORCH_CU130,
     f"install torch==2.14.0 torchvision==0.29.0 --index-url {CU130_URL}", [PUT_BACK_NCCL]),
    ({**NO_LABEL, **NCCL_BEFORE}, "install torch===2.14.0", "install --force torch torchvision", []),
], ids=["the version of before", "another version"])
def test_with_pip_after_the_version_table_the_fetched_ones_are_installed_that_its_torch_left_at_their_version(
        fix_broken, before, exact, table, put_back):
    commands = fix_broken(before, {**CU126, **NCCL_AFTER}, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE,
                          failing_commands=[exact],
                          installed_by_the_restore=None if put_back else {"nvidia_nccl_cu13": "2.29.7"})

    assert commands[1:] == [exact, table, *put_back]


@UV_FORMS
def test_with_uv_the_command_of_the_version_table_installs_the_overwritten_distributions_again(fix_broken, tool):
    commands = fix_broken({**CU130, **NCCL_BEFORE}, {**CU126, **NCCL_AFTER}, NCCL_FILES,
                          REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool, **cannot_be_had(TORCH_CU130_WITH_NCCL, tool))

    assert commands[-1] == (f"install torch==2.14.0 torchvision==0.29.0 --index-url {CU130_URL} "
                            f"--reinstall-package nvidia_nccl_cu13")


RESTORED_CU130 = "[ComfyUI-Manager] restore PyTorch: torch 2.14.0+cu130, torchvision 0.29.0+cu130"
PUTTING_BACK_A_BUILD = pytest.mark.parametrize("torchaudio_before, putting_back", [
    (None, TORCH_CU130_WITH_NCCL),
    (None, TORCHVISION_CU130),
    ("2.11.0+cu130", TORCHAUDIO_CU130),
], ids=["torch", "torchvision", "torchaudio"])
TORCH_DEV_CU130 = ("install torch===2.16.0.dev20261120+cu130 --pre "
                   "--extra-index-url https://download.pytorch.org/whl/nightly/cu130")
TORCHVISION_DEV_CU130 = ("install --no-deps torchvision===0.31.0.dev20261120+cu130 --pre "
                         "--extra-index-url https://download.pytorch.org/whl/nightly/cu130")
TORCH_DEV = "install torch===2.16.0.dev20261120 --pre --extra-index-url https://download.pytorch.org/whl/nightly/cpu"
TORCHVISION_DEV = ("install --no-deps torchvision===0.31.0.dev20261120 --pre "
                   "--extra-index-url https://download.pytorch.org/whl/nightly/cpu")
RESTORES = {
    "a release without a label": (NO_LABEL, ["install torch===2.14.0", "install --no-deps torchvision===0.29.0"],
                                  WHOLE_SET_WITHOUT_A_LABEL),
    "a release with a label": (CU130, [TORCH_CU130, TORCHVISION_CU130], f"{WHOLE_SET_CU130} --index {CU130_URL}"),
    "a development build with a label": ({"torch": "2.16.0.dev20261120+cu130",
                                          "torchvision": "0.31.0.dev20261120+cu130"},
                                         [TORCH_DEV_CU130, TORCHVISION_DEV_CU130],
                                         "install torch===2.16.0.dev20261120+cu130 torchvision --pre "
                                         "--index-url https://download.pytorch.org/whl/nightly/cu130 "
                                         "--index https://download.pytorch.org/whl/nightly/cu130"),
    "a development build without a label": ({"torch": "2.16.0.dev20261120", "torchvision": "0.31.0.dev20261120"},
                                            [TORCH_DEV, TORCHVISION_DEV],
                                            "install torch===2.16.0.dev20261120 torchvision --pre "
                                            "--index-url https://download.pytorch.org/whl/nightly/cpu "
                                            "--index https://download.pytorch.org/whl/nightly/cpu"),
}


def dry_run(command):
    return f"{command} --dry-run"


def offline(command):
    return f"{command} --offline"


def offline_without_the_pytorch_index(command):
    return offline(re.sub(r" --extra-index-url https://download\.pytorch\.org/whl/\S+", "", command))


def resolving_as_they_are(commands):
    return [sent for command in commands for sent in (dry_run(command), command)]


def sent(commands, tool):
    return list(commands) if tool == PIP else resolving_as_they_are(commands)


def cannot_be_had(command, tool):
    if tool == PIP:
        return dict(failing_commands=[command])
    return dict(unresolved=[command, offline(command), offline_without_the_pytorch_index(command)])


def tried(command, tool):
    if tool == PIP:
        return [command]
    return [dry_run(command), dry_run(offline(command)), dry_run(offline_without_the_pytorch_index(command)),
            uv_does_not_resolve(command)]


def restored(before):
    return "INFO", f"[ComfyUI-Manager] restore PyTorch: torch {before['torch']}, torchvision {before['torchvision']}"


def restore_cu130(torchaudio_before, tool):
    before = {**CU130, **NCCL_BEFORE, **({"torchaudio": torchaudio_before} if torchaudio_before else {})}
    after = {**CU126, **NCCL_AFTER, "torchaudio": "2.10.0+cu126"}
    putting_back = ([FETCH_NCCL_CU130, TORCH_CU130, PUT_BACK_NCCL] if tool == PIP else [TORCH_CU130_WITH_NCCL])
    putting_back += [TORCHVISION_CU130, *([TORCHAUDIO_CU130] if torchaudio_before else [])]
    told_first = ("INFO", RESTORED_CU130 + (f", torchaudio {torchaudio_before}" if torchaudio_before else ""))
    return before, after, putting_back, told_first


TABLE_CU130_TA = f"install torch==2.14.0 torchvision==0.29.0 torchaudio==2.11.* --index-url {CU130_URL}"
TABLE_RESTORES = {
    "no label": dict(
        without_torchaudio=NO_LABEL,
        with_torchaudio=NO_LABEL_TA,
        exact="install torch===2.14.0",
        command_without_torchaudio="install --force torch torchvision",
        command_with_torchaudio="install --force torch torchvision torchaudio"),
    "label in the table": dict(
        without_torchaudio={"torch": "2.6.0+cu124", "torchvision": "0.21.0+cu124"},
        with_torchaudio={"torch": "2.6.0+cu124", "torchvision": "0.21.0+cu124", "torchaudio": "2.6.0+cu124"},
        exact="install torch===2.6.0+cu124 --extra-index-url https://download.pytorch.org/whl/cu124",
        command_without_torchaudio=("install torch==2.6.0 torchvision==0.21.0 "
                                    "--index-url https://download.pytorch.org/whl/cu124"),
        command_with_torchaudio=("install torch==2.6.0 torchvision==0.21.0 torchaudio==2.6.0 "
                                 "--index-url https://download.pytorch.org/whl/cu124")),
    "label in the table, of a torch that torchaudio 2.11 goes with": dict(
        without_torchaudio=CU130,
        with_torchaudio=CU130_TA,
        exact=TORCH_CU130,
        command_without_torchaudio=f"install torch==2.14.0 torchvision==0.29.0 --index-url {CU130_URL}",
        command_with_torchaudio=TABLE_CU130_TA),
    "label newer than the table": dict(
        without_torchaudio={"torch": "2.16.0+cu130", "torchvision": "0.31.0+cu130"},
        with_torchaudio={"torch": "2.16.0+cu130", "torchvision": "0.31.0+cu130", "torchaudio": "2.11.0+cu130"},
        exact=f"install torch===2.16.0+cu130 {CU130_INDEX}",
        command_without_torchaudio=("install --pre torch torchvision "
                                    "--index-url https://download.pytorch.org/whl/nightly/cu130"),
        command_with_torchaudio=("install --pre torch torchvision torchaudio "
                                 "--index-url https://download.pytorch.org/whl/nightly/cu130")),
}


@pytest.mark.parametrize("torchaudio_before, torchaudio_after",
                         [(False, False), (False, True), (True, True), (True, False)],
                         ids=["absent before and after", "added by the nodepack", "present before and after",
                              "removed by the nodepack"])
@pytest.mark.parametrize("restore", TABLE_RESTORES)
def test_a_torch_that_cannot_be_had_is_restored_by_the_version_table_naming_torchaudio_when_the_install_has_it(
        fix_broken, caplog, restore, torchaudio_before, torchaudio_after):
    case = TABLE_RESTORES[restore]
    before = case["with_torchaudio" if torchaudio_before else "without_torchaudio"]
    after = {**case["with_torchaudio" if torchaudio_after else "without_torchaudio"], "torch": "2.13.0"}
    named = torchaudio_before or torchaudio_after

    assert fix_broken(before, after, failing_commands=[case["exact"]]) == [
        case["exact"], case["command_with_torchaudio" if named else "command_without_torchaudio"]]
    assert problems(caplog) == [by_the_version_table(before["torch"])]


@TOOLS
def test_after_a_torch_that_cannot_be_had_the_version_table_sends_one_install_command_and_the_restore_is_checked(
        fix_broken, sent_and_logged, tool):
    before, after = {**CU130_TA, **NCCL_BEFORE}, {**CU126, **NCCL_AFTER, "torchaudio": "2.10.0+cu126"}
    torch_command = TORCH_CU130 if tool == PIP else TORCH_CU130_WITH_NCCL
    table = TABLE_CU130_TA + ("" if tool == PIP else " --reinstall-package nvidia_nccl_cu13")

    fix_broken(before, after, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool,
               **cannot_be_had(torch_command, tool))

    assert sent_and_logged == [
        ("INFO", f"{RESTORED_CU130}, torchaudio 2.11.0+cu130"), *([FETCH_NCCL_CU130] if tool == PIP else []),
        *tried(torch_command, tool), by_the_version_table("2.14.0+cu130"),
        ("INFO", "[ComfyUI-Manager] restore PyTorch to 2.14.0+cu130"), table,
        *([PUT_BACK_NCCL] if tool == PIP else []), CHECK]


@TOOLS
def test_after_the_version_table_what_does_not_work_is_named_and_nothing_is_installed_again(
        fix_broken, sent_and_logged, tool):
    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool, not_working=[["torchaudio"]],
               **cannot_be_had(TORCH_CU130, tool))

    assert sent_and_logged[-3:] == [TABLE_CU130_TA, CHECK, does_not_work("torchaudio 2.11.0+cu130")]


@TOOLS
@pytest.mark.parametrize("name, its_build", [("torchvision", TORCHVISION_CU130), ("torchaudio", TORCHAUDIO_CU130)])
def test_a_torchvision_or_torchaudio_that_cannot_be_had_is_left_to_the_whole_set(fix_broken, sent_and_logged, tool,
                                                                                 name, its_build):
    builds = [TORCH_CU130, TORCHVISION_CU130, TORCHAUDIO_CU130]
    position = builds.index(its_build)

    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool, **cannot_be_had(its_build, tool))

    assert sent_and_logged == [
        ("INFO", f"{RESTORED_CU130}, torchaudio 2.11.0+cu130"), *sent(builds[:position], tool),
        *tried(its_build, tool), one_that_fits(name, CU130_TA[name], "2.14.0+cu130"),
        *sent(builds[position + 1:], tool), with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK]


@TOOLS
@pytest.mark.parametrize("torchaudio_before", [None, "2.11.0+cu130"], ids=["torchaudio added", "torchaudio changed"])
def test_a_restore_in_which_every_command_resolves_as_it_is_sends_the_same_install_commands_with_pip_and_uv(
        fix_broken, sent_and_logged, commands_sent_before_each_list, tool, torchaudio_before):
    before, after, putting_back, told_first = restore_cu130(torchaudio_before, tool)

    fix_broken(before, after, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE, tool=tool)

    assert sent_and_logged == [told_first, *sent(putting_back, tool), with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK]
    assert commands_sent_before_each_list == [0]


@UV_FORMS
@PUTTING_BACK_A_BUILD
def test_with_uv_a_command_that_does_not_resolve_with_its_indexes_is_sent_once_with_offline(
        fix_broken, sent_and_logged, tool, torchaudio_before, putting_back):
    before, after, commands, told_first = restore_cu130(torchaudio_before, tool)
    position = commands.index(putting_back)

    fix_broken(before, after, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE, unresolved=[putting_back], tool=tool)

    assert sent_and_logged == [
        told_first, *resolving_as_they_are(commands[:position]),
        dry_run(putting_back), dry_run(offline(putting_back)), ("INFO", FROM_THE_CACHE), offline(putting_back),
        *resolving_as_they_are(commands[position + 1:]), with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK]


@UV_FORMS
@pytest.mark.parametrize("restore, position", [
    ("a release without a label", 0),
    ("a release without a label", 1),
    ("a development build with a label", 0),
    ("a development build without a label", 1),
], ids=["torch, a release without a label", "torchvision, a release without a label",
        "torch, a development build with a label", "torchvision, a development build without a label"])
def test_with_uv_the_offline_form_keeps_the_index_options_and_pre(fix_broken, sent_and_logged, tool, restore,
                                                                 position):
    before, commands, whole_set = RESTORES[restore]
    command = commands[position]

    fix_broken(before, CU126, unresolved=[command], tool=tool)

    assert sent_and_logged == [
        restored(before), *resolving_as_they_are(commands[:position]),
        dry_run(command), dry_run(offline(command)), ("INFO", FROM_THE_CACHE), offline(command),
        *resolving_as_they_are(commands[position + 1:]), whole_set, CHECK]


@UV_FORMS
@PUTTING_BACK_A_BUILD
def test_with_uv_a_command_that_resolves_only_without_the_pytorch_index_is_sent_once_in_that_form(
        fix_broken, sent_and_logged, tool, torchaudio_before, putting_back):
    before, after, commands, told_first = restore_cu130(torchaudio_before, tool)
    position = commands.index(putting_back)

    fix_broken(before, after, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE,
               unresolved=[putting_back, offline(putting_back)], tool=tool)

    assert sent_and_logged == [
        told_first, *resolving_as_they_are(commands[:position]),
        dry_run(putting_back), dry_run(offline(putting_back)), dry_run(offline_without_the_pytorch_index(putting_back)),
        ("INFO", FROM_THE_CACHE), offline_without_the_pytorch_index(putting_back),
        *resolving_as_they_are(commands[position + 1:]), with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK]


@UV_FORMS
@pytest.mark.parametrize("restore, position, third_form", [
    ("a release with a label", 0, "install torch===2.14.0+cu130 --offline"),
    ("a release with a label", 1, "install --no-deps torchvision===0.29.0+cu130 --offline"),
    ("a development build with a label", 0, "install torch===2.16.0.dev20261120+cu130 --pre --offline"),
    ("a development build without a label", 1, "install --no-deps torchvision===0.31.0.dev20261120 --pre --offline"),
], ids=["torch, a release with a label", "torchvision, a release with a label",
        "torch, a development build with a label", "torchvision, a development build without a label"])
def test_with_uv_the_form_without_the_pytorch_index_keeps_pre(fix_broken, sent_and_logged, tool, restore, position,
                                                             third_form):
    before, commands, whole_set = RESTORES[restore]
    command = commands[position]

    fix_broken(before, CU126, unresolved=[command, offline(command)], tool=tool)

    assert sent_and_logged == [
        restored(before), *resolving_as_they_are(commands[:position]),
        dry_run(command), dry_run(offline(command)), dry_run(third_form), ("INFO", FROM_THE_CACHE), third_form,
        *resolving_as_they_are(commands[position + 1:]), whole_set, CHECK]


@UV_FORMS
@pytest.mark.parametrize("before, commands, position, then", [
    (NO_LABEL, ["install torch===2.14.0", "install --no-deps torchvision===0.29.0"], 0,
     [by_the_version_table("2.14.0"), ("INFO", "[ComfyUI-Manager] restore PyTorch to the newest release"),
      "install --force torch torchvision", CHECK]),
    (NO_LABEL, ["install torch===2.14.0", "install --no-deps torchvision===0.29.0"], 1,
     [one_that_fits("torchvision", "0.29.0", "2.14.0"), WHOLE_SET_WITHOUT_A_LABEL, CHECK]),
    ({"torch": "2.14.0+cu130", "torchvision": "0.29.0"}, [TORCH_CU130, "install --no-deps torchvision===0.29.0"], 1,
     [one_that_fits("torchvision", "0.29.0", "2.14.0+cu130"), f"{WHOLE_SET_CU130} --index {CU130_URL}", CHECK]),
], ids=["torch", "torchvision", "torchvision beside a torch with a label"])
def test_with_uv_a_command_for_a_release_without_a_label_has_no_third_form(fix_broken, sent_and_logged, tool,
                                                                          before, commands, position, then):
    command = commands[position]

    fix_broken(before, CU126, unresolved=[command, offline(command)], tool=tool)

    assert sent_and_logged == [
        restored(before), *resolving_as_they_are(commands[:position]),
        dry_run(command), dry_run(offline(command)), uv_does_not_resolve(command), *then]


def uv_forms(command):
    return [command, offline(command), offline_without_the_pytorch_index(command)]


@UV_FORMS
@PUTTING_BACK_A_BUILD
@pytest.mark.parametrize("chosen", [0, 1, 2], ids=["as it is", "with --offline", "without the PyTorch index"])
def test_with_uv_a_form_that_resolves_and_then_fails_to_install_is_sent_once_more_installing_that_build_again(
        fix_broken, sent_and_logged, tool, torchaudio_before, putting_back, chosen):
    before, after, commands, told_first = restore_cu130(torchaudio_before, tool)
    forms = uv_forms(putting_back)
    name, build = re.search(r"(torch\w*)===(\S+)", putting_back).groups()
    position = commands.index(putting_back)

    fix_broken(before, after, NCCL_FILES, REQUIRED_BY_THE_TORCH_OF_BEFORE, unresolved=forms[:chosen],
               failing_commands=[forms[chosen]], tool=tool)

    assert sent_and_logged == [
        told_first, *resolving_as_they_are(commands[:position]), *map(dry_run, forms[:chosen + 1]),
        *([("INFO", FROM_THE_CACHE)] if chosen else []), forms[chosen], sent_once_more(name, build),
        f"{forms[chosen]} --reinstall-package {name}", *resolving_as_they_are(commands[position + 1:]),
        with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK]


@UV_FORMS
def test_with_uv_a_form_that_fails_to_install_once_more_ends_the_restore(fix_broken, sent_and_logged, tool):
    once_more = f"{TORCH_CU130} --reinstall-package torch"

    fix_broken(CU130, CU126, failing_commands=[TORCH_CU130, once_more], tool=tool)

    assert sent_and_logged[-5:] == [TORCH_CU130, sent_once_more("torch", "2.14.0+cu130"), once_more,
                                    *failed(once_more, tool)]


def test_with_uv_what_a_dry_run_prints_does_not_reach_the_console_and_the_install_commands_print_as_before(
        fix_broken, capfd):
    commands = fix_broken(NO_LABEL, CU126, unresolved=["install torch===2.14.0"], tool=UV, in_real_subprocesses=True)

    assert commands == ["install torch===2.14.0 --dry-run", "install torch===2.14.0 --offline --dry-run",
                        "install torch===2.14.0 --offline", "install --no-deps torchvision===0.29.0 --dry-run",
                        "install --no-deps torchvision===0.29.0", WHOLE_SET_WITHOUT_A_LABEL]
    assert [line for line in capfd.readouterr().err.splitlines() if line.startswith("output of ")] == [
        "output of install torch===2.14.0 --offline", "output of install --no-deps torchvision===0.29.0",
        f"output of {WHOLE_SET_WITHOUT_A_LABEL}"]


def test_with_uv_what_the_dry_run_of_the_command_as_it_is_prints_is_logged_once_when_no_form_resolves(
        fix_broken, caplog, capfd):
    fix_broken(NO_LABEL, CU126, unresolved=["install torch===2.14.0", "install torch===2.14.0 --offline"], tool=UV,
               in_real_subprocesses=True)

    assert problems(caplog) == [
        ("WARNING", "[ComfyUI-Manager] restore PyTorch: uv does not resolve the command: "
                    "output of install torch===2.14.0 --dry-run"),
        by_the_version_table("2.14.0")]
    assert [line for line in capfd.readouterr().err.splitlines() if line.startswith("output of ")] == [
        "output of install --force torch torchvision"]


@UV_FORMS
def test_with_uv_the_warning_of_a_command_that_does_not_resolve_gives_the_reason_of_uv_without_its_environment(
        fix_broken, caplog, tool):
    fix_broken(CU130, CU126, tool=tool, **cannot_be_had(TORCHVISION_CU130, tool))

    assert uv_does_not_resolve(TORCHVISION_CU130) in problems(caplog)
    assert not any("Using Python" in message for _, message in problems(caplog))


@TOOLS
@pytest.mark.parametrize("before, sent_first, whole_set", [
    (CU130, [TORCH_CU130, TORCHVISION_CU130], WHOLE_SET_CU130_TA),
    ({"torch": "2.16.0.dev20261120+cu130", "torchvision": "0.31.0.dev20261120+cu130"},
     [TORCH_DEV_CU130, TORCHVISION_DEV_CU130],
     "install torch===2.16.0.dev20261120+cu130 torchvision torchaudio<2.17 --pre "
     "--index-url https://download.pytorch.org/whl/nightly/cu130"),
    ({"torch": "2.16.0.dev20261120", "torchvision": "0.31.0.dev20261120"}, [TORCH_DEV, TORCHVISION_DEV],
     "install torch===2.16.0.dev20261120 torchvision torchaudio<2.17 --pre "
     "--index-url https://download.pytorch.org/whl/nightly/cpu"),
    (NO_LABEL, ["install torch===2.14.0", "install --no-deps torchvision===0.29.0"],
     "install torch===2.14.0 torchvision torchaudio<2.15"),
], ids=["with a label", "development build with a label", "development build without a label", "without a label"])
def test_a_whole_set_that_fails_is_sent_once_with_no_dry_run_and_what_works_is_checked_after_it(
        fix_broken, caplog, sent_and_logged, tool, before, sent_first, whole_set):
    whole_set = with_uv_index(whole_set, tool)

    assert fix_broken(before, {"torch": "2.10.0", "torchaudio": "2.10.0"}, tool=tool,
                      failing_commands=[whole_set]) == [*sent(sent_first, tool), whole_set]
    assert FROM_THE_CACHE not in told(caplog)
    assert sent_and_logged[-3:] == [whole_set, whole_set_failed(whole_set, tool), CHECK]
    assert problems(caplog) == [whole_set_failed(whole_set, tool)]


@TOOLS
def test_after_a_whole_set_that_fails_a_torchaudio_that_does_not_work_is_installed_again(fix_broken, sent_and_logged,
                                                                                          tool):
    before, again = TORCHAUDIO_AGAIN["with a label"]
    whole_set = with_uv_index(WHOLE_SET_CU130_TA, tool)
    fix_broken(before, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool, failing_commands=[whole_set],
               not_working=[["torchaudio"], []])

    assert sent_and_logged[-5:] == [whole_set, whole_set_failed(whole_set, tool), CHECK,
                                    again[PIP if tool == PIP else UV], CHECK]


@TOOLS
def test_after_a_whole_set_that_fails_a_torchvision_that_is_not_installed_is_installed_again_by_its_name(
        fix_broken, caplog, tool):
    whole_set = with_uv_index(WHOLE_SET_WITHOUT_A_LABEL, tool)
    commands = fix_broken(NO_LABEL, {"torch": "2.14.0"}, tool=tool, failing_commands=[whole_set],
                          installed_by_the_restore={"torchvision": None}, not_working=[["torchvision"], []])

    assert commands[-1] == {PIP: "install --force-reinstall --no-deps torchvision",
                            UV: "install torch===2.14.0 torchvision --reinstall-package torchvision"}[
        PIP if tool == PIP else UV]
    assert problems(caplog) == [whole_set_failed(whole_set, tool)]


@UV_FORMS
@pytest.mark.parametrize("uv_version, option", [
    ("0.4.22", "--extra-index-url"), ("0.4.23", "--index"),
    ("site hook: hello\nuv 0.4.23 (x86_64-unknown-linux-gnu)\n", "--index"),
    ("site hook: hello\n", "--extra-index-url"), (None, "--extra-index-url"),
], ids=["0.4.22", "0.4.23", "after a line that Python prints as it starts", "no version", "a command that fails"])
def test_a_uv_without_the_index_option_or_without_a_version_reads_the_index_of_torch_first_by_an_extra_index_url(
        fix_broken, tool, uv_version, option):
    commands = fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool, uv_version=uv_version,
                          not_working=[["torchaudio"], []])

    assert commands[-2:] == [f"{WHOLE_SET_CU130_TA} {option} {CU130_URL}",
                             f"{WHOLE_SET_CU130_TA} {option} {CU130_URL} --reinstall-package torchaudio"]


@TOOLS
def test_a_check_that_does_not_get_to_its_checks_is_named_in_a_warning_and_nothing_is_installed_again(
        fix_broken, caplog, sent_and_logged, tool):
    fix_broken(CU130_TA, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool,
               not_working=[["Python ends as it starts"]])

    assert sent_and_logged[-3:] == [with_uv_index(WHOLE_SET_CU130_TA, tool), CHECK, CHECK_DID_NOT_RUN]
    assert problems(caplog) == [CHECK_DID_NOT_RUN]


@TOOLS
def test_a_check_reads_its_own_lines_beside_what_python_prints_as_it_starts(fix_broken, caplog, sent_and_logged, tool):
    before, again = TORCHAUDIO_AGAIN["with a label"]
    fix_broken(before, {**CU126, "torchaudio": "2.10.0+cu126"}, tool=tool,
               not_working=[["Python prints as it starts", "torchaudio"], ["Python prints as it starts"]])

    assert [event for event in sent_and_logged if isinstance(event, str)][-3:] == [
        CHECK, again[PIP if tool == PIP else UV], CHECK]
    assert problems(caplog) == []


@pytest.mark.parametrize("after, read_again", [(CU126, True), (CU130, False)], ids=["after a restore", "without one"])
def test_the_list_of_installed_packages_is_read_again_after_a_restore(fix_broken, commands_sent_before_each_list, after,
                                                                       read_again):
    fix_broken(CU130, after)
    installed_packages()

    assert len(commands_sent_before_each_list) == (2 if read_again else 1)


def test_a_check_that_does_not_end_in_time_counts_as_one_that_did_not_run(fix_broken, caplog, sent_and_logged):
    fix_broken(CU130, CU126, not_working=[["Python does not end"]], check_time_limit=1)

    assert sent_and_logged[-3:] == [WHOLE_SET_CU130, CHECK, CHECK_DID_NOT_RUN]
    assert problems(caplog) == [CHECK_DID_NOT_RUN]
