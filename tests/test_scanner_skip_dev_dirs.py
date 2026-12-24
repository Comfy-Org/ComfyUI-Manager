"""The scanner counts the nodes of the files that a nodepack ships and loads (#3256).

The node map of ComfyUI-H3-Continuum listed 63 nodes. Most of them were registered only in files under
tests/ and tools/ of its repository, which its __init__ never imports, and one of them, VAEDecodeAudio,
is a node of ComfyUI, so the map showed a conflict that does not exist. The scanner read every .py file
of a repository.

It now leaves out a file under a folder named tests or test, and a file that the .comfyignore of the
repository names, with the patterns of a .gitignore. A folder named tools is read, because nodepacks keep
nodes they load there.

The cases write a repository to a temp folder and run the shipped `extract_nodes_from_repo` and
`get_py_file_paths` on it.
"""
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("scanner_under_test", Path(__file__).resolve().parent.parent / "scanner.py")
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


def repository(root, nodes, comfyignore=None):
    """A repository whose file `path` registers the node `name`, for each item of `nodes`."""
    for path, name in nodes.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f'class {name}:\n    pass\n\nNODE_CLASS_MAPPINGS = {{\n    "{name}": {name},\n}}\n', encoding="utf-8")
    if comfyignore is not None:
        (root / ".comfyignore").write_bytes(comfyignore)
    return root


def counted(root):
    nodes, _ = scanner.extract_nodes_from_repo(root, force_rescan=True)
    return nodes


IN_FOLDERS = {
    "nodes.py": "Shipped",
    "tests/test_probe.py": "UnderTests",
    "test/fixture.py": "UnderTest",
    "pack/tests/deep.py": "UnderNestedTests",
    "tools/extra.py": "UnderTools",
    "testing/helper.py": "UnderTesting",
    "tests.py": "InAFileNamedTests",
}


def test_nodes_registered_under_a_tests_or_test_folder_are_not_counted(tmp_path):
    assert counted(repository(tmp_path, IN_FOLDERS)) == {"Shipped", "UnderTools", "UnderTesting", "InAFileNamedTests"}


IGNORABLE = {
    "nodes.py": "Shipped",
    "dev/probe.py": "Probe",
    "dev/keep.py": "Keep",
    "sub/dev/deep.py": "Deep",
    "scripts/gen.py": "Gen",
    "bench.gen.py": "Bench",
}
EVERY = set(IGNORABLE.values())


@pytest.mark.parametrize("comfyignore, left_out", [
    (b"dev/\n", {"Probe", "Keep", "Deep"}),
    (b"/dev/\n", {"Probe", "Keep"}),
    (b"dev/*\n!dev/keep.py\n", {"Probe"}),
    (b"*.gen.py\n", {"Bench"}),
    (b"# dev/\n\n   scripts/   \r\n", {"Gen"}),
    (b"docs/\n*.md\n", set()),
    (b"", set()),
    (b"\xff\xfe\ndev/\n", {"Probe", "Keep", "Deep"}),
    (b"!\n[z-a]\ndev/\nscripts\\\n*.gen.py\n", {"Probe", "Keep", "Deep", "Bench"}),
], ids=["a folder at any depth", "a folder of the root", "a file taken back in", "a file pattern", "a comment, a blank line and spaces",
        "patterns that name no .py file", "an empty file", "bytes that are not UTF-8", "lines that are not patterns among patterns"])
def test_nodes_of_a_file_that_the_comfyignore_names_are_not_counted(tmp_path, comfyignore, left_out):
    assert counted(repository(tmp_path, IGNORABLE, comfyignore)) == EVERY - left_out


def test_a_pattern_keeps_the_space_that_a_backslash_puts_at_its_end(tmp_path):
    root = repository(tmp_path, {"nodes.py": "Shipped", "dev /probe.py": "InAFolderNamedWithASpaceAtItsEnd", "dev/kept.py": "InDev"}, b"dev\\ \n")

    assert counted(root) == {"Shipped", "InDev"}


def test_without_a_comfyignore_every_file_outside_the_test_folders_is_read(tmp_path):
    assert counted(repository(tmp_path, IGNORABLE)) == EVERY



def test_the_file_by_file_fallback_reads_the_same_files(tmp_path):
    root = repository(tmp_path, {**IN_FOLDERS, **IGNORABLE}, b"[z-a]\n!\ndev/*\n!dev/keep.py\n*.gen.py\n")

    read = {Path(path).relative_to(root).as_posix() for path in scanner.get_py_file_paths(str(root))}

    assert read == {"nodes.py", "tools/extra.py", "testing/helper.py", "tests.py", "dev/keep.py", "sub/dev/deep.py", "scripts/gen.py"}


def test_a_repository_that_the_scanner_cached_before_the_change_is_scanned_again(tmp_path):
    root = repository(tmp_path, IN_FOLDERS)
    commit = "0123456789abcdef"
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text(commit, encoding="utf-8")
    (root / ".git" / "nodecache.json").write_text(json.dumps({
        "scanner_version": "2.0.13", "git_hash": commit, "nodes": sorted(IN_FOLDERS.values()), "metadata": {}}), encoding="utf-8")

    nodes, _ = scanner.extract_nodes_from_repo(root)

    assert nodes == {"Shipped", "UnderTools", "UnderTesting", "InAFileNamedTests"}
