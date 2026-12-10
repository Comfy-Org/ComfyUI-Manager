"""The installed packages are read when `pip list` ends with a line of a color reset (issue #2598)."""
from manager_test_utils import load_manager_util

MANAGER_UTIL = load_manager_util()

PIP = '''\
import sys

if sys.argv[1:] == ['list']:
    print('Package Version\\n------- -------\\nzipp    3.23.0\\n\\x1b[0m')
else:
    print('pip 25.0')
'''


def test_a_color_reset_after_the_table_is_not_a_package(monkeypatch, tmp_path):
    (tmp_path / "pip").mkdir()
    (tmp_path / "pip" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pip" / "__main__.py").write_text(PIP, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(MANAGER_UTIL, "use_uv", False)
    monkeypatch.setattr(MANAGER_UTIL, "pip_map", None)
    MANAGER_UTIL.get_pip_cmd.cache_clear()

    assert MANAGER_UTIL.get_installed_packages() == {"zipp": "3.23.0"}
