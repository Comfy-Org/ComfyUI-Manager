"""A line of pip_auto_fix.list is written as a line of requirements.txt is."""
import logging

import pytest

from test_pip_fixer_opencv import fix_broken  # noqa: F401 -- fixture


@pytest.mark.parametrize("installed, lines", [
    ({"numpy": "1.26.4"}, "numpy\n"),
    ({"numpy": "1.26.4"}, "numpy < 2\n"),
    ({"numpy": "1.26.4"}, "# keep numpy 1\n\nnumpy<2\n"),
    ({"torch": "2.5.1"}, "torch==2.5.1 --index-url\n"),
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


@pytest.mark.parametrize("line, command", [
    ("torch==2.5.1 --index-url https://example.invalid/simple;v=1/",
     "install torch==2.5.1 --index-url https://example.invalid/simple;v=1/"),
    ("torch==2.5.1 --index-url https://example.invalid/simple?k=v== --extra-index-url https://example.invalid/x",
     "install torch==2.5.1 --index-url https://example.invalid/simple?k=v=="),
    ("mypkg @ https://example.invalid/dl?sig=abc== --index-url https://example.invalid/simple",
     "install mypkg@https://example.invalid/dl?sig=abc== --index-url https://example.invalid/simple"),
    ('torch==2.5.1 --index-url https://example.invalid/simple ; python_version < "3.0"',
     "install torch==2.5.1 --index-url https://example.invalid/simple"),
])
def test_what_follows_an_option_is_no_part_of_the_requirement(fix_broken, caplog, line, command):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken({"torch": "2.5.0"}, pip_auto_fix=line + "\n") == [command]

    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("line", [
    "--index-url https://example.invalid/simple",
    "--extra-index-url https://example.invalid/simple",
    "--pre",
    "-r other.txt",
    "-e git+https://example.invalid/repo.git#egg=mypkg",
    ".",
])
def test_a_line_whose_first_word_is_no_package_name_runs_no_pip_and_is_logged(fix_broken, caplog, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken({}, pip_auto_fix=line + "\n")

    assert commands == []
    assert f"Failed to restore '{line}" in caplog.text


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
    ({"numpy": "2.1.0"}, 'numpy<2 ; platform_machine != "x86-64-none"', ["install numpy<2"]),
    ({"torch": "2.5.0"}, f"torch==2.5.1 ; {TRUE_HERE} --index-url {INDEX}", [f"install torch==2.5.1 --index-url {INDEX}"]),
    ({}, f"mypkg @ {WHEEL} ; {TRUE_HERE}", [f"install mypkg@{WHEEL}"]),
])
def test_a_line_whose_marker_is_true_here_does_what_it_does_without_the_marker(fix_broken, caplog, installed, line, commands):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=line + "\n") == commands

    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("installed, lines, commands", [
    ({"numpy": "2.1.0"}, f"numpy<2 ; {TRUE_HERE} \\\n", ["install numpy<2"]),
    ({"numpy": "2.1.0"}, f"numpy<2 ; {TRUE_HERE}\\\n", ["install numpy<2"]),
    ({"numpy": "1.26.4"}, f"numpy<2 ; {TRUE_HERE} \\\n", []),
    ({"numpy": "2.1.0"}, f"numpy<2 ; {FALSE_HERE} \\\n", []),
    ({"torch": "2.5.0"}, f"torch==2.5.1 --index-url {INDEX} \\\n", [f"install torch==2.5.1 --index-url {INDEX}"]),
    ({"numpy": "2.1.0"}, "numpy<2 \\", ["install numpy<2"]),
])
def test_a_continuation_backslash_at_the_end_of_a_line_does_not_change_what_the_line_does(fix_broken, caplog, installed, lines, commands):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=lines) == commands

    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("installed, lines, commands", [
    ({}, f"mypkg@{WHEEL} \\\n    ; {FALSE_HERE}\n", []),
    ({"numpy": "2.1.0"}, f"numpy<2 \\\n    ; {FALSE_HERE}\n", []),
    ({"numpy": "2.1.0"}, f"numpy<2 \\\n    ; {TRUE_HERE}\n", ["install numpy<2"]),
    ({"torch": "2.5.0"}, f"torch==2.5.1 \\\n    --index-url {INDEX}\n", [f"install torch==2.5.1 --index-url {INDEX}"]),
    ({"numpy": "2.1.0"}, "numpy<2 \\\n# pin\n", ["install numpy<2"]),
    ({"numpy": "2.1.0"}, "# pin \\\nnumpy<2\n", ["install numpy<2"]),
])
def test_a_line_that_ends_in_a_backslash_goes_on_in_the_next_line(fix_broken, caplog, installed, lines, commands):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=lines) == commands

    assert "Failed to restore" not in caplog.text


HASH = "--hash=sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize("installed, lines", [
    ({"numpy": "2.1.0"}, f"numpy==1.26.4 {HASH}\n"),
    ({"numpy": "2.1.0"}, f"numpy==1.26.4 \\\n    {HASH} \\\n    {HASH}\n    # via torch\n"),
    ({}, f"mypkg@{WHEEL} {HASH}\n"),
    ({}, f"mypkg @ {WHEEL} \\\n    {HASH}\n"),
])
def test_a_requirement_with_a_hash_runs_no_pip_and_is_logged_once(fix_broken, caplog, installed, lines):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken(installed, pip_auto_fix=lines)

    assert commands == []
    assert len([r for r in caplog.records if "Failed to restore" in r.getMessage()]) == 1


@pytest.mark.parametrize("installed, line", [
    ({"numpy": "1.26.4"}, f"numpy==1.26.4 {HASH}"),
    ({"numpy": "2.1.0"}, f"numpy==1.26.4 ; {FALSE_HERE} {HASH}"),
])
def test_a_requirement_with_a_hash_that_needs_no_install_is_passed_over(fix_broken, caplog, installed, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken(installed, pip_auto_fix=line + "\n")

    assert commands == []
    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("blank", ["\t", "\xa0", "\u3000", "\x0b"], ids=["tab", "no-break-space", "ideographic-space", "vertical-tab"])
@pytest.mark.parametrize("installed, line, commands, logged", [
    ({"numpy": "2.1.0"}, "numpy{blank}<{blank}2", ["install numpy<2"], False),
    ({"torch": "2.5.0"}, "torch==2.5.1{blank}--index-url " + INDEX, [f"install torch==2.5.1 --index-url {INDEX}"], False),
    ({"torch": "2.5.0"}, "torch==2.5.1 --index-url{blank}" + INDEX, [f"install torch==2.5.1 --index-url {INDEX}"], False),
    ({"numpy": "2.1.0"}, "numpy==1.26.4{blank}" + HASH, [], True),
    ({"numpy": "2.1.0"}, "numpy==1.26.4 --pre{blank}" + HASH, [], True),
])
def test_any_blank_of_a_line_is_read_as_a_space(fix_broken, caplog, blank, installed, line, commands, logged):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=line.format(blank=blank) + "\n") == commands

    assert ("Failed to restore" in caplog.text) == logged


def test_an_index_option_without_its_address_runs_no_pip_and_is_logged(fix_broken, caplog):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken({"torch": "2.5.0"}, pip_auto_fix="torch==2.5.1 --index-url\n")

    assert commands == []
    assert "Failed to restore 'torch==2.5.1 --index-url" in caplog.text


@pytest.mark.parametrize("line", ["numpy<2 ;", "numpy<2;", "numpy < 2 ;  # pin", "numpy<2 ; \\"])
def test_a_line_whose_marker_is_empty_does_what_it_does_without_the_marker(fix_broken, caplog, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken({"numpy": "2.1.0"}, pip_auto_fix=line + "\n")

    assert commands == ["install numpy<2"]
    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("line", [
    "numpy<2 ; python_version <", 'numpy<2 ; no_such_variable == "1"',
    'numpy<2 ; platform_machine != "no -such"',  # pip ends the requirement at ' -' too, and refuses the line
])
def test_a_line_whose_marker_cannot_be_read_runs_no_pip_and_is_logged(fix_broken, caplog, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken({"numpy": "2.1.0"}, pip_auto_fix=line + "\n")

    assert commands == []
    assert f"Failed to restore '{line}" in caplog.text


@pytest.mark.parametrize("installed", [{}, {"numpy": "2.1.0"}, {"numpy": "1.26.4"}], ids=["absent", "another-version", "that-version"])
@pytest.mark.parametrize("line", [
    "numpy 1.26.4", "numpy==", "numpy>=1.26 <2", "numpy<2 or so", "numpy<2 someone@example.invalid",
    'numpy"<2"', '"numpy<2\'', '"numpy<2', "numpy.", "_numpy==1.26.4", f"numpy==1.26.4 @ {WHEEL}",
])
def test_a_line_that_pip_refuses_runs_no_pip_and_is_logged(fix_broken, caplog, installed, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken(installed, pip_auto_fix=line + "\n")

    assert commands == []
    assert f"Failed to restore '{line}" in caplog.text


@pytest.mark.parametrize("installed, line, commands", [
    ({"numpy": "2.1.0"}, '"numpy<2"', ["install numpy<2"]),
    ({"numpy": "2.1.0"}, "'numpy < 2'", ["install numpy<2"]),
    ({"numpy": "1.26.4"}, '"numpy<2"', []),
    ({}, '"onnxruntime"', ["install onnxruntime"]),
    ({"torch": "2.5.0"}, f'"torch==2.5.1" --index-url {INDEX}', [f"install torch==2.5.1 --index-url {INDEX}"]),
    ({"torch": "2.5.0"}, f'"torch==2.5.1"  --index-url {INDEX}', [f"install torch==2.5.1 --index-url {INDEX}"]),
])
def test_a_requirement_in_quotes_is_read_without_them(fix_broken, caplog, installed, line, commands):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=line + "\n") == commands

    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("line, address", [
    (f"mypkg @ {WHEEL}", WHEEL),
    (f"mypkg@{WHEEL}", WHEEL),
    (f"mypkg @ {WHEEL}#sha256=0123", f"{WHEEL}#sha256=0123"),
    ("mypkg @ git+https://example.invalid/repo.git@v1.0#egg=mypkg", "git+https://example.invalid/repo.git@v1.0#egg=mypkg"),
])
def test_a_direct_reference_that_is_not_installed_is_installed_from_its_address(fix_broken, line, address):  # noqa: F811
    assert fix_broken({}, pip_auto_fix=line + "\n") == [f"install mypkg@{address}"]


@pytest.mark.parametrize("installed, line, commands", [
    ({"numpy": "2.1.0"}, "numpy>=1.26,<2", ["install numpy<2,>=1.26"]),
    ({"numpy": "2.1.0"}, "numpy >= 1.26 , < 2", ["install numpy<2,>=1.26"]),
    ({"numpy": "1.26.4"}, "numpy>=1.26,<2", []),
    ({"numpy": "2.1.0"}, "numpy==1.26.*", ["install numpy==1.26.*"]),
    ({"numpy": "1.26.4"}, "numpy==1.26.*", []),
    ({"numpy": "2.1.0"}, "numpy===1.26.4", ["install numpy===1.26.4"]),
    ({"numpy": "2.1.0"}, "numpy (<2)", ["install numpy<2"]),
    ({}, "uvicorn[standard]>=0.30", ["install uvicorn[standard]>=0.30"]),
    ({"uvicorn": "0.34.0"}, "uvicorn[standard]>=0.30", []),
    ({}, f"mypkg[full] @ {WHEEL}", [f"install mypkg[full]@{WHEEL}"]),
])
def test_a_requirement_with_several_clauses_a_wildcard_or_an_extra_is_read(fix_broken, caplog, installed, line, commands):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken(installed, pip_auto_fix=line + "\n") == commands

    assert "Failed to restore" not in caplog.text


def test_a_file_that_starts_with_a_byte_order_mark_is_read(fix_broken, caplog):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        assert fix_broken({"numpy": "2.1.0"}, pip_auto_fix="\ufeffnumpy<2\n") == ["install numpy<2"]

    assert "Failed to restore" not in caplog.text


@pytest.mark.parametrize("installed", [{}, {"mypkg": "1.0"}], ids=["absent", "installed"])
@pytest.mark.parametrize("line", ["mypkg @", "mypkg@", "mypkg @  # the address goes here"])
def test_a_direct_reference_without_an_address_runs_no_pip_and_is_logged(fix_broken, caplog, installed, line):  # noqa: F811
    with caplog.at_level(logging.ERROR):
        commands = fix_broken(installed, pip_auto_fix=line + "\n")

    assert commands == []
    assert f"Failed to restore '{line}" in caplog.text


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
