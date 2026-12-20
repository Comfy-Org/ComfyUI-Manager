"""A line of pip_auto_fix.list is written as a line of requirements.txt is."""
import logging

import pytest

from test_pip_fixer_opencv import fix_broken  # noqa: F401 -- fixture


@pytest.mark.parametrize("installed, lines", [
    ({"numpy": "1.26.4"}, "numpy\n"),
    ({"numpy": "1.26.4"}, "numpy < 2\n"),
    ({"numpy": "1.26.4"}, "# keep numpy 1\n\nnumpy<2\n"),
])
def test_a_line_that_asks_for_nothing_new_runs_no_pip(fix_broken, caplog, installed, lines):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken(installed, pip_auto_fix=lines)

    assert commands == []
    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("installed, line, command", [
    ({}, "onnxruntime", "install onnxruntime"),
    ({}, "onnxruntime --index-url https://example.invalid/simple",
     "install onnxruntime --index-url https://example.invalid/simple"),
    ({"numpy": "2.1.0"}, "numpy < 2", "install numpy<2"),
])
def test_a_line_that_the_installed_packages_miss_is_installed(fix_broken, installed, line, command):  # noqa: F811
    assert fix_broken(installed, pip_auto_fix=line + "\n") == [command]


FALSE_HERE = 'python_version < "3.0"'
TRUE_HERE = 'python_version >= "3.0"'
INDEX = "https://example.invalid/whl/cu124"
WHEEL = "https://example.invalid/mypkg-1.0-py3-none-any.whl"


@pytest.mark.parametrize("installed, line", [
    ({}, f"onnxruntime ; {FALSE_HERE}"),
    ({"numpy": "2.1.0"}, f"numpy < 2 ; {FALSE_HERE}"),
    ({"numpy": "2.1.0"}, f"numpy<2 ; {FALSE_HERE}"),
    ({"numpy": "2.1.0"}, f"numpy<2; {FALSE_HERE}"),
    ({"numpy": "2.1.0"}, f"numpy<2 ; {FALSE_HERE}  # numpy 2 is fine on Python 3"),
    ({"torch": "2.5.0"}, f"torch==2.5.1 ; {FALSE_HERE} --index-url {INDEX}"),
    ({}, f"mypkg @ {WHEEL} ; {FALSE_HERE}"),
])
def test_a_line_whose_marker_is_false_here_runs_no_pip(fix_broken, caplog, installed, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken(installed, pip_auto_fix=line + "\n")

    assert commands == []
    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("installed, line, commands", [
    ({}, f"onnxruntime ; {TRUE_HERE}", ["install onnxruntime"]),
    ({"numpy": "1.26.4"}, f"numpy < 2 ; {TRUE_HERE}", []),
    ({"numpy": "2.1.0"}, f"numpy < 2 ; {TRUE_HERE}", ["install numpy<2"]),
    ({"numpy": "2.1.0"}, f"numpy<2 ; {TRUE_HERE}", ["install numpy<2"]),
    ({"numpy": "2.1.0"}, f"numpy<2; {TRUE_HERE}", ["install numpy<2"]),
    ({"torch": "2.5.0"}, f"torch==2.5.1 ; {TRUE_HERE} --index-url {INDEX}", [f"install torch==2.5.1 --index-url {INDEX}"]),
    ({}, f"mypkg @ {WHEEL} ; {TRUE_HERE}", [f"install mypkg@{WHEEL}"]),
])
def test_a_line_whose_marker_is_true_here_does_what_it_does_without_the_marker(fix_broken, caplog, installed, line, commands):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=line + "\n") == commands

    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("line", ["numpy<2 ; python_version <", 'numpy<2 ; no_such_variable == "1"', "numpy<2 ;"])
def test_a_line_whose_marker_cannot_be_read_runs_no_pip_and_is_logged(fix_broken, caplog, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken({"numpy": "2.1.0"}, pip_auto_fix=line + "\n")

    assert commands == []
    assert f"Failed to restore '{line}" in caplog.text


@pytest.mark.parametrize("line, address", [
    (f"mypkg @ {WHEEL}", WHEEL),
    (f"mypkg@{WHEEL}", WHEEL),
    (f"mypkg @ {WHEEL}#sha256=0123", f"{WHEEL}#sha256=0123"),  # the '#' of a fragment starts no comment
])
def test_a_direct_reference_that_is_not_installed_is_installed_from_its_address(fix_broken, line, address):  # noqa: F811
    assert fix_broken({}, pip_auto_fix=line + "\n") == [f"install mypkg@{address}"]


@pytest.mark.parametrize("line", [f"mypkg @ {WHEEL}", f"mypkg@{WHEEL}"])
def test_a_direct_reference_that_is_installed_runs_no_pip(fix_broken, caplog, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken({"mypkg": "1.0"}, pip_auto_fix=line + "\n")

    assert commands == []
    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("line", [
    "numpy<2  # pin",
    "numpy < 2 # don't move to numpy 2",
    "numpy<2  # not from --index-url https://example.invalid/simple",
    f"numpy<2 ; {TRUE_HERE}  # pin",
])
def test_a_comment_after_a_requirement_does_not_change_what_the_line_does(fix_broken, line):  # noqa: F811
    assert fix_broken({"numpy": "2.1.0"}, pip_auto_fix=line + "\n") == ["install numpy<2"]
