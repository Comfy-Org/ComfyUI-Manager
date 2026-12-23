"""Execute the legacy renderer without starting ComfyUI or its network threads."""
import ast
import functools
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / 'comfyui_manager'


@functools.cache
def _functions(path, names):
    nodes = [node for node in ast.parse(path.read_text(encoding='utf-8')).body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    assert len(nodes) == len(names)
    return compile(ast.Module(nodes, []), str(path), 'exec')


def load_functions(path, names, namespace=None):
    """The functions of the file with these names, defined anew in the namespace. The file is read once for a run."""
    namespace = {} if namespace is None else namespace
    exec(_functions(path, frozenset(names)), namespace)
    return namespace


@functools.cache
def _generated_models():
    spec = importlib.util.spec_from_file_location('_generated_models', PACKAGE / 'data_models/generated_models.py')
    models = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(models)
    finally:
        del sys.modules[spec.name]
    return models


def generated_models(monkeypatch):
    """The data models of the glob server, where what a test loads finds them. They are built once for a run."""
    models = _generated_models()
    monkeypatch.setitem(sys.modules, models.__name__, models)
    return models


def load_renderer():
    path = PACKAGE / 'legacy/html_utils.py'
    spec = importlib.util.spec_from_file_location('_legacy_html_utils', path)
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    util = load_functions(PACKAGE / 'common/manager_util.py', {'sanitize_tag'})
    return load_functions(PACKAGE / 'legacy/manager_server.py', {'convert_markdown_to_html', 'populate_markdown'},
                          {'re': re, 'html_utils': helpers, 'manager_util': types.SimpleNamespace(**util)})


if __name__ == '__main__':
    item = json.load(sys.stdin)
    load_renderer()['populate_markdown'](item)
    print(json.dumps(item))
