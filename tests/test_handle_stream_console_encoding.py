"""`handle_stream` has to read the child process to the end whatever the console can show.

It runs in a thread. When a line held a character that the console encoding lacks, `print`
raised UnicodeEncodeError, the thread ended, and the child then blocked on the full pipe,
so the installation never finished.
"""
import ast
import io
import locale
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("source", ["prestartup_script.py", "glob/manager_server.py"])
@pytest.mark.parametrize("prefix, name", [("", "stdout"), ("[!]", "stderr")])
def test_output_the_console_cannot_show_does_not_stop_reading(monkeypatch, source, prefix, name):
    # Importing either file would start the manager, so only the functions are lifted.
    tree = ast.parse((ROOT / source).read_text(encoding="utf-8"))
    wanted = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("console_text", "handle_stream")]
    scope = {"sys": sys, "locale": locale}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), source, "exec"), scope)

    monkeypatch.setattr(locale, "getpreferredencoding", lambda *_: "utf-8")
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp949")
    monkeypatch.setattr(sys, name, console)
    child = io.TextIOWrapper(io.BytesIO("✔ 설치\n 50%|█▌ ✔| 1/2 [00:01, 1.0it/s]\nlast line\n".encode("utf-8")))

    scope["handle_stream"](child, prefix)

    console.flush()
    shown = console.buffer.getvalue().decode("cp949")
    assert "? 설치" in shown
    assert "last line" in shown
