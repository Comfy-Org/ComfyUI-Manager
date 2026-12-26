"""A model download's save_path must stay inside the models directory.

`get_model_dir` joined the requested save_path onto the models base, but its
traversal check only looked for '..' and a leading '/'. On Windows
`os.path.join` discards the base for a drive-absolute ('C:\\temp'),
drive-rooted ('\\temp') or UNC ('\\\\share') component, so those escaped the
models directory outright. The custom_nodes resolver had the same shape:
it consulted only the host's separator, so a '/x' component joined onto the
repository root on Windows.

The helpers are compiled from the real manager_server source with stubbed
folder_paths / core, the way the security-level tests compile their handlers.
"""

import ast
import ntpath
import os
import posixpath
from pathlib import Path
from types import SimpleNamespace

import pytest

from manager_test_utils import GLOB_DIR

# Native components: the fixtures run on every platform CI has, and a
# Windows-shaped literal breaks os.path.dirname on POSIX (backslashes are
# ordinary characters there, not separators).
MODELS = os.path.join(os.path.sep, "ComfyUI", "models")
PACK_DIR = os.path.join(os.path.sep, "ComfyUI", "custom_nodes", "mypack")


def load():
    source = (GLOB_DIR / "manager_server.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = {"get_model_dir", "get_model_path", "_is_absolute_save_path"}
    nodes = [node for node in tree.body
             if (isinstance(node, ast.FunctionDef) and node.name in names)
             or (isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "model_dir_name_map")]
    assert names <= {getattr(node, "name", None) for node in nodes}

    folder_paths = SimpleNamespace(
        models_dir=MODELS,
        folder_names_and_paths={
            "checkpoints": ([os.path.join(MODELS, "checkpoints")], {}),
        },
    )
    core = SimpleNamespace(
        lookup_installed_custom_nodes_legacy=lambda repo: ("mypack", PACK_DIR) if repo == "mypack" else None,
    )
    ns = {
        "os": os,
        "ntpath": ntpath,
        "posixpath": posixpath,
        "folder_paths": folder_paths,
        "core": core,
        "logging": SimpleNamespace(info=lambda *a, **k: None),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(GLOB_DIR / "manager_server.py"), "exec"), ns)
    return ns


def data(save_path, filename="model.safetensors", type_="checkpoint"):
    return {"save_path": save_path, "filename": filename, "type": type_, "url": "https://example.invalid/x"}


@pytest.fixture
def helpers():
    return load()


@pytest.mark.parametrize("save_path", [
    r"C:\temp\sub",            # drive-absolute
    r"\\192.0.2.10\share\sub",  # UNC
    r"\rooted\sub",            # drive-rooted (current drive); not isabs() on 3.13+
    "/rooted/sub",             # posix-absolute
    "//server/share",          # posix UNC-shaped
    "../escape",               # dot-dot
    "checkpoints/../escape",   # dot-dot inside
])
def test_absolute_save_paths_do_not_escape_the_models_dir(helpers, save_path):
    """Every escaping shape lands in models/etc, never outside MODELS."""
    base = helpers["get_model_dir"](data(save_path))
    assert base == os.path.join(MODELS, "etc")


@pytest.mark.parametrize("save_path", [
    "checkpoints",
    "checkpoints/sub",
    r"checkpoints\sub",
])
def test_relative_save_paths_join_inside_the_models_dir(helpers, save_path):
    base = helpers["get_model_dir"](data(save_path))
    assert base == os.path.join(MODELS, save_path)


def test_custom_nodes_absolute_component_is_refused(helpers):
    assert helpers["get_model_dir"](data("custom_nodes/\\evil")) is None
    assert helpers["get_model_dir"](data("custom_nodes/C:\\evil")) is None


def test_custom_nodes_relative_path_retargets_inside_the_pack(helpers):
    base = helpers["get_model_dir"](data("custom_nodes/mypack/models"))
    # the request's separators survive the join; compare as paths
    assert Path(base) == Path(PACK_DIR) / "models"


def test_default_save_path_uses_the_mapped_folder(helpers):
    base = helpers["get_model_dir"](data("default", type_="checkpoint"))
    assert base == os.path.join(MODELS, "checkpoints")


def test_traversal_filename_is_refused(helpers):
    assert helpers["get_model_dir"](data("default", filename=r"..\evil.safetensors")) is None


def test_model_path_of_an_escaping_save_path_stays_inside(helpers):
    path = helpers["get_model_path"](data(r"C:\temp\evil"))
    assert path is not None
    assert os.path.dirname(path).startswith(MODELS)
