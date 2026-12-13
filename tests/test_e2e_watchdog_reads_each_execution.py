import ast
from pathlib import Path

E2E = Path(__file__).resolve().parent / "e2e" / "test_e2e_install_flags.py"
BANNER = "## ComfyUI-Manager: EXECUTE =>"


def watchdog_executions():
    test = next(node for node in ast.walk(ast.parse(E2E.read_text(encoding="utf-8")))
                if isinstance(node, ast.FunctionDef) and node.name == "test_06_requirements_watchdog")
    found = next(node for node in test.body if isinstance(node, ast.FunctionDef) and node.name == "executions")
    scope = {"banner": BANNER}
    exec(compile(ast.Module(body=[found], type_ignores=[]), str(E2E), "exec"), scope)
    return scope["executions"]


def test_the_requirements_watchdog_gives_each_execution_only_its_own_command():
    # a start whose first requirement is already installed: pip says so in two lines, then the start reaches install-scripts.txt
    log = (f"\n{BANNER} ['/venv/bin/python', '-m', 'pip', 'install', 'python-slugify==8.0.4']\n"
           " Requirement already satisfied: python-slugify==8.0.4 in /venv/lib/python3.12/site-packages (8.0.4)\n"
           " Requirement already satisfied: text-unidecode>=1.3 in /venv/lib/python3.12/site-packages (from python-slugify==8.0.4) (1.3)\n"
           " 1/1 [ INSTALLED ] nodepack-test1\n"
           "[ComfyUI-Manager] Reserved nodepack actions done.\n"
           f"\n{BANNER} ['/venv/bin/python', '-m', 'pip', 'install', 'pip-test1']\n")

    execs = watchdog_executions()(log)

    assert [window.count(BANNER) for window in execs] == [1, 1]
    assert ["pip-test1" in window for window in execs] == [False, True]
