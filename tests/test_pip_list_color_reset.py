"""The installed packages are read when `pip list` ends with a line of a color reset (issue #2598)."""

import pytest

from _install_flags_testutil import import_context

PIP = '''\
import sys

if sys.argv[1:] == ['list']:
    print('Package Version\\n------- -------\\nzipp    3.23.0\\n\\x1b[0m')
else:
    print('pip 25.0')
'''


@pytest.fixture
def manager_util():
    import_context()
    from comfyui_manager.common import manager_util

    manager_util.get_pip_cmd.cache_clear()
    yield manager_util
    manager_util.get_pip_cmd.cache_clear()


def test_a_color_reset_after_the_table_is_not_a_package(monkeypatch, tmp_path, manager_util):
    (tmp_path / 'pip').mkdir()
    (tmp_path / 'pip' / '__init__.py').write_text('', encoding='utf-8')
    (tmp_path / 'pip' / '__main__.py').write_text(PIP, encoding='utf-8')
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))
    monkeypatch.setattr(manager_util, 'use_uv', False)
    monkeypatch.setattr(manager_util, 'pip_map', None)

    assert manager_util.get_installed_packages() == {'zipp': '3.23.0'}
