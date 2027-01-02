"""What the startup logger writes to a console or a file whose encoding is not UTF-8.

The text was encoded as UTF-8 and decoded with the encoding of the console, so every
character outside ASCII came out as other characters, or was left out.
"""
import ast
import io
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parent.parent / "prestartup_script.py"


def written(name, encoding, text):
    """Lift `wrapper_stdout` or `wrapper_stderr`; importing prestartup_script would run the startup."""
    node = next(n for n in ast.walk(ast.parse(SOURCE.read_text(encoding="utf-8")))
                if isinstance(n, ast.FunctionDef) and n.name == f"wrapper_{name}")
    stream = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
    scope = {f"original_{name}": stream}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), "exec"), scope)
    scope[f"wrapper_{name}"](text)
    stream.flush()
    return stream.buffer.getvalue().decode(encoding)


@pytest.mark.parametrize("name", ["stdout", "stderr"])
@pytest.mark.parametrize("encoding, text", [
    ("cp949", "설치 완료"), ("cp936", "安装完成"), ("cp932", "インストール完了"), ("cp1252", "Télécharger – ü"), ("cp437", "[ComfyUI-Manager] done"),
])
def test_text_the_console_can_show_is_written_as_it_is(name, encoding, text):
    assert written(name, encoding, text) == text


@pytest.mark.parametrize("name", ["stdout", "stderr"])
def test_a_character_the_console_cannot_show_becomes_a_question_mark(name):
    assert written(name, "cp949", "✔ 설치 \ufffd") == "? 설치 ?"
