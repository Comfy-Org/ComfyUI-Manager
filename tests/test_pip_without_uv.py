"""The start lists the installed packages with pip when uv is not installed (issue #2201)."""

import subprocess
import sys

import pytest

from _install_flags_testutil import import_context


@pytest.fixture
def manager_util():
    import_context()
    from comfyui_manager.common import manager_util

    manager_util.get_pip_cmd.cache_clear()
    yield manager_util
    manager_util.get_pip_cmd.cache_clear()


@pytest.mark.parametrize('use_uv', [True, False], ids=['use_uv on', 'use_uv off'])
def test_a_python_with_pip_and_no_uv_lists_its_packages(monkeypatch, tmp_path, manager_util, use_uv):
    subprocess.run([sys.executable, '-m', 'venv', str(tmp_path / 'env')], check=True, capture_output=True)
    bin_dir = tmp_path / 'env' / ('Scripts' if sys.platform == 'win32' else 'bin')
    monkeypatch.setattr(sys, 'executable', str(bin_dir / ('python.exe' if sys.platform == 'win32' else 'python')))
    monkeypatch.setenv('PATH', str(bin_dir))
    monkeypatch.setattr(manager_util, 'use_uv', use_uv)
    monkeypatch.setattr(manager_util, 'pip_map', None)

    assert 'pip' in manager_util.get_installed_packages()


def test_uv_is_used_when_use_uv_is_on_and_uv_is_installed(monkeypatch, tmp_path, manager_util):
    (tmp_path / 'uv').mkdir()
    (tmp_path / 'uv' / '__init__.py').write_text('', encoding='utf-8')
    (tmp_path / 'uv' / '__main__.py').write_text("print('uv 0.0.0')\n", encoding='utf-8')
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))

    assert manager_util.get_pip_cmd(force_uv=True)[-3:] == ['-m', 'uv', 'pip']
