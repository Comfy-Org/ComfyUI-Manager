"""A URL of GitHub is read in one place, `git_utils.normalize_to_github_id`.

The key of a repository, its `owner/repo`, the address it is cloned from, the folder of the clone, the aux_id and the
registry nodepack of the repository all come from that reading, in the glob core and in the legacy core alike. A URL names
a repository only when nothing but `.git`, a `/`, a query or a fragment follows its name: one of a branch, a folder, a file
or a page of a repository names none and is used as it is written. A URL that reaches GitHub through the mirror of
GITHUB_ENDPOINT or behind a proxy is the repository behind it, and is cloned as it is written.
"""

import asyncio
import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_invalid_installation
from _install_flags_testutil import import_reader
from legacy_html_testutil import PACKAGE, load_functions
from test_invalid_installation import (cm_cli_reinstall_node, core, custom_nodes, git_clone_stand_in, listing, pack,  # noqa: F401 -- fixtures
                                      reload)
from test_nightly_install_address import origin_of, press_install, queue, registry, run_the_queue  # noqa: F401 -- fixtures

LEGACY = pytest.mark.parametrize('core', ['legacy'], indirect=True)
GLOB = pytest.mark.parametrize('core', ['glob'], indirect=True)


def registry_entry(pack_id, repository):
    return {"id": pack_id, "name": pack_id, "repository": repository, "publisher": {"name": "zz-owner"}, "description": "",
            "latest_version": {"version": "1.0.0"}}


def listed(title, url, install_type='git-clone'):
    return {'author': 'zz-owner', 'title': title, 'id': title, 'reference': url, 'files': [url], 'install_type': install_type, 'description': ''}


ZZ_MONO = "https://github.com/zz-owner/zz-mono"
ROOT = registry_entry("zz-root", ZZ_MONO)
FOLDER = registry_entry("zz-folder", f"{ZZ_MONO}/tree/main/nodes/zz-folder")
OTHER_FOLDER = registry_entry("zz-other-folder", f"{ZZ_MONO}/tree/main/nodes/zz-other-folder")
SLASH = registry_entry("zz-slash", f"{ZZ_MONO}/")


@pytest.fixture
def lists(core, custom_nodes, monkeypatch):  # noqa: F811
    """The registry and the node list the manager reads, empty for the test to fill, with no GITHUB_ENDPOINT."""
    registered, node_list = [], []
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', registered)
    monkeypatch.setattr(test_invalid_installation, 'NODE_LIST', node_list)
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', None)
    return registered, node_list


MIRROR = "https://mirror.example.invalid/https://github.com"
PROXY = f"https://proxy.example.invalid/{ZZ_MONO}"
ENDPOINTS = [MIRROR, "https://mirror.example.invalid", "https://github.com", "", None]

# the forms of the URL of github.com/zz-owner/zz-mono that a clone, the registry or a user can write
FORMS = [ZZ_MONO, f"{ZZ_MONO}.git", f"{ZZ_MONO}/", f"{ZZ_MONO}.git/", f"{ZZ_MONO}?tab=readme-ov-file", f"{ZZ_MONO}#readme",
         "https://github.com//zz-owner/zz-mono", "https://github.com/zz-owner//zz-mono/", "https://user@github.com/zz-owner/zz-mono",
         "https://user:token@github.com/zz-owner/zz-mono.git", "https://github.com:443/zz-owner/zz-mono.git", "git@github.com:zz-owner/zz-mono.git",
         "git@github.com:/zz-owner/zz-mono.git", "ssh://git@github.com/zz-owner/zz-mono", "ssh://git@github.com:22/zz-owner/zz-mono.git",
         "github.com/zz-owner/zz-mono", "https://[github.com/zz-owner/zz-mono", "https://github.com]/zz-owner/zz-mono", "zz-owner/zz-mono"]
# what Install via Git URL takes of them
PASTABLE = [url for url in FORMS if url.startswith(('https://github', 'https://user', 'git@', 'ssh://')) and ']' not in url]
THROUGH = [f"{MIRROR}/zz-owner/zz-mono", f"{MIRROR}/zz-owner/zz-mono.git", PROXY, "http://proxy.example.invalid/http://github.com/zz-owner/zz-mono"]
# URLs of a branch, a folder, a page or a file of the repository, of another host, and other text
NO_REPOSITORY = [f"{ZZ_MONO}/tree/main", f"{ZZ_MONO}/tree/main/nodes/zz-folder", f"{ZZ_MONO}/wiki/Home", f"{ZZ_MONO}/issues/12",
                 f"{ZZ_MONO}/releases/download/v1/zz.zip", f"{ZZ_MONO}/archive/refs/heads/main.zip", f"{ZZ_MONO}/raw/main/zz_file.py",
                 f"{ZZ_MONO}/blob/main/zz_file.py", "https://raw.githubusercontent.com/zz-owner/zz-mono/main/zz_file.py",
                 "https://gist.github.com/zz-owner/0123abcd", "https://gist.githubusercontent.com/zz-owner/0123abcd/raw/4567/zz_file.py",
                 "https://gitlab.example.invalid/zz-owner/zz-mono.git", "https://proxy.example.invalid/https://gitlab.example.invalid/zz-owner/zz-mono.git",
                 "https://proxy.example.invalid/https://proxy.example.invalid/https://github.com/zz-owner/zz-mono", "https://github.com/zz-owner",
                 "https://github.com/", "zz-owner", "zz-owner/zz-mono/", "zz-owner/zz-mono/tree", "http/zz-mono", "zz-owner:x/zz-mono", "::", "github",
                 "@", "//github.com"]


@pytest.mark.parametrize("origin", FORMS + THROUGH)
def test_a_clone_from_any_url_of_a_repository_is_the_nightly_of_its_nodepack_and_carries_its_aux_id(core, custom_nodes, lists, origin):  # noqa: F811
    lists[0][:] = [ROOT]

    assert what_the_clone_is(core, custom_nodes, origin) == {"nightly of": ["zz-root"], "unknown": []}
    assert core.get_installed_node_packs()['zz-clone']['aux_id'] == "zz-owner/zz-mono"


@pytest.mark.parametrize("origin", NO_REPOSITORY)
def test_a_clone_from_a_url_of_no_repository_is_no_nodepack_of_the_repository(core, custom_nodes, lists, origin):  # noqa: F811
    lists[0][:] = [ROOT]

    found = what_the_clone_is(core, custom_nodes, origin)

    assert (found['nightly of'], len(found['unknown'])) == ([], 1)
    # its nodes carry the last part of the URL, as those of a clone of another host do
    assert core.get_installed_node_packs()['zz-clone']['aux_id'] == origin.rsplit('/', 1)[-1]


@pytest.mark.parametrize("mirror, address", [(None, ZZ_MONO), ("https://mirror.example.invalid/", "https://mirror.example.invalid/zz-owner/zz-mono")],
                         ids=["no mirror", "a mirror written with a slash at the end"])
@pytest.mark.parametrize("pasted", PASTABLE)
def test_install_via_git_url_of_a_repository_clones_it_from_github_or_the_mirror_into_its_folder(core, custom_nodes, lists, monkeypatch,  # noqa: F811
                                                                                                 pasted, mirror, address):
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', mirror)
    git_clone_stand_in(monkeypatch, core)

    result = asyncio.run(core.gitclone_install(pasted, instant_execution=True, no_deps=True))

    assert result.result is True, result.msg
    assert (listing(custom_nodes), origin_of(custom_nodes, 'zz-mono')) == (['zz-mono'], address)


@pytest.mark.parametrize("mirror", [None, MIRROR, "https://elsewhere.example.invalid"], ids=["no mirror", "the mirror of the URL", "another mirror"])
@pytest.mark.parametrize("pasted", THROUGH)
@pytest.mark.parametrize("entries, folder", [([], "zz-mono"), ([ROOT], "zz-root")], ids=["another repository", "the repository of a registry nodepack"])
def test_install_via_git_url_through_the_mirror_or_a_proxy_clones_the_url_as_written(core, custom_nodes, lists, monkeypatch, pasted, mirror,  # noqa: F811
                                                                                      entries, folder):
    lists[0][:] = entries
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', mirror)
    git_clone_stand_in(monkeypatch, core)

    result = asyncio.run(core.gitclone_install(pasted, instant_execution=True, no_deps=True))

    manager = reload(core)
    assert result.result is True, result.msg
    assert (listing(custom_nodes), origin_of(custom_nodes, folder)) == ([folder], pasted)
    assert sorted(manager.active_nodes) + sorted(manager.unknown_active_nodes) == [folder]


@pytest.mark.parametrize("pasted", [url for url in NO_REPOSITORY if url.startswith('https://')] + ["https://git.example.invalid.cn/zz-owner/zz-mono"])
def test_install_via_git_url_of_no_repository_clones_the_url_as_written(core, custom_nodes, lists, monkeypatch, pasted):  # noqa: F811
    lists[0][:] = [ROOT]
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', "https://git.example.invalid")
    git_clone_stand_in(monkeypatch, core)

    asyncio.run(core.gitclone_install(pasted, instant_execution=True, no_deps=True))

    assert [origin_of(custom_nodes, folder) for folder in listing(custom_nodes)] == [pasted.rstrip('/')]
    assert sorted(reload(core).active_nodes) == []


@GLOB
def test_cm_cli_install_of_a_url_behind_a_proxy_clones_it_as_written(core, custom_nodes, lists, monkeypatch):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)

    load_functions(PACKAGE.parent / 'cm_cli/__main__.py', {'install_node'}, {
        'asyncio': asyncio, 'glob_core': core, 'git_utils': core.git_utils, 'print': lambda *objects, **kwargs: None,
        'cmd_ctx': SimpleNamespace(no_deps=True)})['install_node'](PROXY)

    assert (listing(custom_nodes), origin_of(custom_nodes, 'zz-mono')) == (['zz-mono'], PROXY)


READINGS = ['unknown_node_id', 'aux_id_of']


@pytest.mark.parametrize("endpoint", ENDPOINTS + ["https://git.example.invalid"])
def test_the_glob_core_and_the_legacy_core_read_every_url_alike(monkeypatch, endpoint):
    glob, legacy = import_reader('glob'), import_reader('legacy')
    monkeypatch.setattr(glob.git_utils, 'GITHUB_ENDPOINT', endpoint)
    monkeypatch.setattr(legacy.git_utils, 'GITHUB_ENDPOINT', endpoint)
    shapes = FORMS + THROUGH + NO_REPOSITORY + ["https://github.com/zz-owner/zz.pack", "https://github.com/zz-owner/zz.pack.git/", "\x00", ""]
    for name in READINGS:
        assert [getattr(glob, name)(url) for url in shapes] == [getattr(legacy, name)(url) for url in shapes], name


def what_the_clones_are(core, custom_nodes, clones):  # noqa: F811
    """What a scan of custom_nodes takes each clone for. A clone is (folder, origin, recorded id or None)."""
    for folder, origin, recorded in clones:
        path = pack(custom_nodes / folder, git_url=origin)
        if recorded is not None:
            (path / '.git/.cnr-id').write_text(recorded)
    manager = reload(core)
    return {'nightly': {Path(v[1]).name: k for k, v in manager.active_nodes.items() if v[0] == 'nightly'}, 'unknown': sorted(manager.unknown_active_nodes)}


def what_the_clone_is(core, custom_nodes, origin):  # noqa: F811
    found = what_the_clones_are(core, custom_nodes, [('zz-clone', origin, None)])
    return {"nightly of": sorted(found['nightly'].values()), "unknown": found['unknown']}


@pytest.mark.parametrize("repository", [f"{ZZ_MONO}/", f"{ZZ_MONO}.git/", ZZ_MONO])
@pytest.mark.parametrize("origin", [ZZ_MONO, f"{ZZ_MONO}.git", "git@github.com:zz-owner/zz-mono.git", "ssh://git@github.com/zz-owner/zz-mono.git"])
def test_a_clone_is_the_nightly_of_the_nodepack_whose_repository_ends_with_a_slash(core, custom_nodes, lists, repository, origin):  # noqa: F811
    lists[0][:] = [registry_entry("zz-root", repository)]
    assert what_the_clone_is(core, custom_nodes, origin) == {"nightly of": ["zz-root"], "unknown": []}


@pytest.mark.parametrize("mirror", ENDPOINTS, ids=["the mirror of the clone", "its host as the mirror", "github.com", "empty", "unset"])
@pytest.mark.parametrize("origin", THROUGH)
def test_a_clone_through_the_mirror_or_a_proxy_is_the_nightly_of_its_nodepack(core, custom_nodes, lists, monkeypatch, origin, mirror):  # noqa: F811
    lists[0][:] = [ROOT]
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', mirror)
    assert what_the_clone_is(core, custom_nodes, origin) == {"nightly of": ["zz-root"], "unknown": []}


def test_a_clone_through_a_mirror_of_its_host_is_the_nightly_of_its_nodepack(core, custom_nodes, lists, monkeypatch):  # noqa: F811
    lists[0][:] = [ROOT]
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', "https://mirror.example.invalid")
    assert what_the_clone_is(core, custom_nodes, "https://mirror.example.invalid/zz-owner/zz-mono") == {"nightly of": ["zz-root"], "unknown": []}


@pytest.mark.parametrize("entries", [[ROOT, FOLDER, OTHER_FOLDER], [FOLDER, ROOT, OTHER_FOLDER], [FOLDER, OTHER_FOLDER, ROOT]],
                         ids=["the repository first", "the repository between", "the repository last"])
def test_a_clone_stays_the_nodepack_that_names_the_repository_when_others_name_a_folder_of_it(core, custom_nodes, lists, entries):  # noqa: F811
    lists[0][:] = entries
    assert what_the_clone_is(core, custom_nodes, ZZ_MONO) == {"nightly of": ["zz-root"], "unknown": []}


def test_a_clone_of_a_repository_is_no_nodepack_that_names_a_folder_of_it(core, custom_nodes, lists):  # noqa: F811
    lists[0][:] = [FOLDER, OTHER_FOLDER]
    assert what_the_clone_is(core, custom_nodes, ZZ_MONO) == {"nightly of": [], "unknown": ["zz-mono"]}


def test_the_nodepack_that_names_the_repository_is_the_last_one_as_before(core, custom_nodes, lists):  # noqa: F811
    lists[0][:] = [ROOT, registry_entry("zz-root-again", ZZ_MONO)]
    assert what_the_clone_is(core, custom_nodes, ZZ_MONO) == {"nightly of": ["zz-root-again"], "unknown": []}


@pytest.mark.parametrize("entries", [[ROOT, SLASH], [SLASH, ROOT], [SLASH, FOLDER], [FOLDER, SLASH]],
                         ids=["zz-root then zz-slash", "zz-slash then zz-root", "zz-slash then zz-folder", "zz-folder then zz-slash"])
@pytest.mark.parametrize("recorded", [None, "zz-root", "zz-slash", "zz-folder"])
def test_a_clone_of_a_repository_of_several_nodepacks_is_the_one_that_writes_it_without_a_slash(core, custom_nodes, lists, entries, recorded):  # noqa: F811
    lists[0][:] = entries
    winner = "zz-root" if ROOT in entries else "zz-slash"
    assert what_the_clones_are(core, custom_nodes, [("zz-clone", ZZ_MONO, recorded)]) == {"nightly": {"zz-clone": winner}, "unknown": []}


def test_the_registry_of_the_last_reload_decides(core, custom_nodes, lists):  # noqa: F811
    pack(custom_nodes / 'zz-clone', git_url=ZZ_MONO)
    lists[0][:] = [ROOT, SLASH]
    first = reload(core).active_nodes.get('zz-root', [None])[0]
    lists[0][:] = [SLASH, registry_entry('zz-root', 'https://github.com/zz-owner/zz-moved')]

    assert [first, reload(core).active_nodes.get('zz-slash', [None])[0]] == ["nightly", "nightly"]


def test_the_nodes_of_a_clone_of_another_host_carry_the_last_part_of_its_url(core, custom_nodes, lists):  # noqa: F811
    pack(custom_nodes / 'zz-clone', git_url="https://gitlab.example.invalid/zz-owner/zz-lab.git")
    reload(core)

    assert core.get_installed_node_packs()['zz-clone']['aux_id'] == "zz-lab.git"


@GLOB
def test_the_import_failure_of_a_clone_is_found_by_the_aux_id_of_its_repository(core, custom_nodes, lists):  # noqa: F811
    lists[0][:] = [SLASH]
    pack(custom_nodes / 'zz-clone', git_url=f"{ZZ_MONO}.git")

    assert reload(core).get_module_name('zz-owner/zz-mono') == 'zz-clone'


RAW_FILE = "https://raw.githubusercontent.com/zz-owner/zz-mono/main/zz_file.py"
FILE_VIEW = "https://github.com/zz-owner/zz-mono/raw/main/zz_other_file.py"
BLOB = "https://github.com/zz-owner/zz-mono/blob/main/zz_blob.py"
GIST = "https://gist.githubusercontent.com/zz-owner/0123abcd/raw/4567/zz_gist.py"


def test_a_file_of_a_repository_in_the_node_list_is_not_the_nodepack_of_the_repository(core, lists):  # noqa: F811
    registered, node_list = lists
    registered[:] = [ROOT]
    node_list[:] = [listed(title, url, 'copy') for title, url in (('zz-file', RAW_FILE), ('zz-other-file', FILE_VIEW), ('zz-blob', BLOB), ('zz-gist', GIST))]

    rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))

    assert {k: [v.get('install_type'), v.get('version')] for k, v in rows.items()} == {
        "zz_file.py": ["copy", "unknown"], "zz_other_file.py": ["copy", "unknown"], "zz_blob.py": ["copy", "unknown"],
        "zz_gist.py": ["copy", "unknown"], "zz-root": ["cnr", "1.0.0"]}
    assert list(core.map_to_unified_keys({url: [[], {}] for url in (RAW_FILE, FILE_VIEW, BLOB, GIST, ZZ_MONO)})) == [RAW_FILE, FILE_VIEW, BLOB, GIST, "zz-root"]


def test_an_entry_of_the_node_list_is_the_row_of_its_clone_whatever_its_url_ends_with(core, custom_nodes, lists):  # noqa: F811
    lists[1][:] = [listed('ZZ Dotgit', 'https://github.com/zz-owner/zz-dotgit.git'), listed('ZZ Paged', 'https://github.com/zz-owner/zz-paged/')]
    pack(custom_nodes / 'zz-dotgit', git_url='https://github.com/zz-owner/zz-dotgit.git')
    pack(custom_nodes / 'zz-paged', git_url='https://github.com/zz-owner/zz-paged')

    rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))

    assert {k: v['state'] for k, v in rows.items()} == {'zz-dotgit': 'enabled', 'zz-paged': 'enabled'}


@LEGACY
@pytest.mark.parametrize("entries, holder", [([registry_entry("zz-git", f"{ZZ_MONO}.git"), SLASH], "zz-git"), ([SLASH, registry_entry("zz-git", f"{ZZ_MONO}.git")], "zz-git"),
                                             ([ROOT, registry_entry("zz-root-again", ZZ_MONO)], "zz-root-again"), ([SLASH, FOLDER], "zz-slash")],
                         ids=[".git and / ", "/ and .git", "the same repository twice", "/ and a folder"])
@pytest.mark.parametrize("node_list_has_it", [False, True], ids=["registry alone", "node list too"])
def test_only_the_row_of_the_nodepack_that_a_clone_is_carries_the_aux_id_of_its_repository(core, lists, entries, holder, node_list_has_it):  # noqa: F811
    registered, node_list = lists
    registered[:] = entries + [registry_entry("zz-lab", "https://gitlab.example.invalid/zz-owner/zz-lab.git")]
    node_list[:] = [listed('zz-listed', 'https://github.com/zz-owner/zz-listed'), listed('zz-file', RAW_FILE, 'copy')] + ([listed('zz-mono', ZZ_MONO)] if node_list_has_it else [])

    rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))

    expected = {x["id"]: None for x in registered}
    expected.update({holder: "zz-owner/zz-mono", "zz-lab": "zz-lab.git", "zz-listed": "zz-owner/zz-listed", "zz_file.py": "zz_file.py"})
    if FOLDER in entries:
        # the URL of a folder of a repository is the key of its own nodepack, whose clone would carry its last part
        expected["zz-folder"] = "zz-folder"
    assert {k: v.get('aux_id') for k, v in rows.items()} == expected


@LEGACY
@pytest.mark.parametrize("pasted", [f"{ZZ_MONO}?tab=readme-ov-file", f"{ZZ_MONO}#readme"])
def test_cm_cli_reinstall_of_a_url_of_a_repository_with_a_query_installs_the_repository_into_its_folder(core, custom_nodes, lists, monkeypatch, pasted):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)
    reload(core)

    cm_cli_reinstall_node(core)(pasted)

    assert (listing(custom_nodes), origin_of(custom_nodes, 'zz-mono')) == (['zz-mono'], ZZ_MONO)
    assert sorted(reload(core).unknown_active_nodes) == ['zz-mono']


@pytest.mark.parametrize("url", [f"{ZZ_MONO}.git", f"{ZZ_MONO}/", f"{ZZ_MONO}.git/"])
@pytest.mark.parametrize("folder, installed", [("zz-mono", "True"), (".disabled/zz-mono", "Disabled")])
def test_a_try_install_finds_the_clone_of_an_entry_of_the_node_list_whatever_its_url_ends_with(core, custom_nodes, url, folder, installed):  # noqa: F811
    pack(custom_nodes / folder, git_url=ZZ_MONO)
    entry = listed('zz-mono', url)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, url) == dict(entry, installed=installed)


ZZ_DOTTED = "https://github.com/zz-owner/zz.pack"


@pytest.mark.parametrize("url", [ZZ_DOTTED, f"{ZZ_DOTTED}.git", f"{ZZ_DOTTED}/"])
@pytest.mark.parametrize("folder, installed", [("zz.pack", "True"), ("zz", "True"), (".disabled/zz.pack", "Disabled"), (".disabled/zz", "Disabled")],
                         ids=["whole name", "short name of an earlier install by URL", "whole name, disabled", "short name, disabled"])
def test_a_try_install_finds_a_repository_with_a_dot_in_its_name_in_either_folder(core, custom_nodes, lists, url, folder, installed):  # noqa: F811
    pack(custom_nodes / folder, git_url=ZZ_DOTTED)
    reload(core)
    entry = listed('zz.pack', url)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, url) == dict(entry, installed=installed)


@pytest.mark.parametrize("on_disk", ["zz_file.py", "zz_file.py.disabled", ".disabled/zz_file.py", None],
                         ids=["the file", "the file disabled", "the file in .disabled", "no file"])
def test_a_try_install_takes_no_file_of_a_copy_entry_for_a_clone(core, custom_nodes, lists, on_disk):  # noqa: F811
    if on_disk is not None:
        (custom_nodes / on_disk).parent.mkdir(exist_ok=True)
        (custom_nodes / on_disk).write_text('NODE_CLASS_MAPPINGS = {}\n')
    reload(core)

    assert core.lookup_customnode_by_url({'custom_nodes': [listed('zz-file', RAW_FILE, 'copy')]}, RAW_FILE) is None


@pytest.mark.parametrize("entries", [[ROOT, FOLDER], [FOLDER, ROOT]], ids=["root first", "root last"])
def test_the_nightly_of_a_nodepack_of_a_folder_of_a_repository_is_attempted_at_its_url_and_is_no_clone_of_the_repository(  # noqa: F811
        core, custom_nodes, lists, monkeypatch, entries):  # noqa: F811
    lists[0][:] = entries
    git_clone_stand_in(monkeypatch, core)
    manager = reload(core)

    results = [asyncio.run(manager.install_by_id(pack_id, 'nightly', 'default', 'cache')).result for pack_id in ('zz-root', 'zz-folder')]

    manager = reload(core)
    assert results == [True, True]
    assert {folder: origin_of(custom_nodes, folder) for folder in listing(custom_nodes)} == {'zz-root': ZZ_MONO, 'zz-folder': FOLDER['repository']}
    assert {k: [v[0], Path(v[1]).name] for k, v in manager.active_nodes.items()} == {'zz-root': ['nightly', 'zz-root'], 'zz-folder': ['nightly', 'zz-folder']}


def test_the_nightly_of_a_nodepack_of_a_branch_is_attempted_at_its_url_and_a_clone_of_the_default_branch_is_not_it(core, custom_nodes, lists,  # noqa: F811
                                                                                                                    monkeypatch):
    branch = registry_entry('zz-branch', f'{ZZ_MONO}/tree/zz-branch')
    lists[0][:] = [branch]
    pack(custom_nodes / 'zz-mono', git_url=ZZ_MONO)
    git_clone_stand_in(monkeypatch, core)
    manager = reload(core)
    before = (sorted(manager.active_nodes), sorted(manager.unknown_active_nodes))

    result = asyncio.run(manager.install_by_id('zz-branch', 'nightly', 'default', 'cache'))

    assert before == ([], ['zz-mono'])
    assert (result.result, origin_of(custom_nodes, 'zz-branch')) == (True, branch['repository'])


def test_the_manager_runs_with_an_empty_GITHUB_ENDPOINT(core, custom_nodes, lists, monkeypatch):  # noqa: F811
    lists[0][:] = [ROOT, registry_entry('zz-elsewhere', 'https://gitlab.example.invalid/zz-owner/zz-elsewhere.git')]
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', '')
    git_clone_stand_in(monkeypatch, core)

    rows = sorted(asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')))
    result = asyncio.run(core.unified_manager.install_by_id('zz-root', 'nightly', 'default', 'cache'))

    assert result.result is True, result.msg
    assert (rows, sorted(core.unified_manager.repo_cnr_map)) == (
        ["zz-elsewhere", "zz-root"], ["https://github.com/zz-owner/zz-mono", "https://gitlab.example.invalid/zz-owner/zz-elsewhere.git"])
    assert (listing(custom_nodes), origin_of(custom_nodes, 'zz-root')) == (['zz-root'], ZZ_MONO)


@pytest.mark.parametrize("recorded", [None, "zz-folder", "zz-root"])
@pytest.mark.parametrize("entries", [[ROOT, FOLDER], [FOLDER, ROOT]], ids=["root first", "root last"])
def test_a_clone_of_a_repository_of_several_nodepacks_is_cloned_once_on_every_path(core, custom_nodes, lists, monkeypatch, tmp_path, entries, recorded):  # noqa: F811
    lists[0][:] = entries
    path = pack(custom_nodes / 'zz-folder', git_url=ZZ_MONO)
    if recorded is not None:
        (path / '.git/.cnr-id').write_text(recorded)
    git_clone_stand_in(monkeypatch, core)
    monkeypatch.setattr(core, 'repo_switch_commit', lambda path, commit_hash: False)
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', lambda *args: [])
    manager = reload(core)
    found = {k: [v[0], Path(v[1]).name] for k, v in manager.active_nodes.items()}
    (tmp_path / 'snapshot.json').write_text(json.dumps(asyncio.run(core.get_current_snapshot(custom_nodes_only=True))))

    asyncio.run(core.restore_snapshot(str(tmp_path / 'snapshot.json')))
    pasted = [asyncio.run(core.gitclone_install(url, instant_execution=True, no_deps=True)).action for url in (ZZ_MONO, f'{ZZ_MONO}.git')]

    assert (found, pasted, listing(custom_nodes)) == ({"zz-root": ["nightly", "zz-folder"]}, ["skip", "skip"], ["zz-folder"])


@LEGACY
@pytest.mark.parametrize("url", [ZZ_MONO, f"{ZZ_MONO}.git", f"{ZZ_MONO}?tab=readme-ov-file"])
@pytest.mark.parametrize("entries", [[], [FOLDER]], ids=["no nodepack", "a nodepack of a folder"])
def test_a_clone_is_installed_for_every_url_of_its_repository(core, custom_nodes, lists, entries, url):  # noqa: F811
    lists[0][:] = entries
    pack(custom_nodes / 'zz-mono', git_url=ZZ_MONO)
    reload(core)

    assert core.simple_check_custom_node(url) == 'installed'


@pytest.mark.parametrize("entries, snapshot_url, folder, origin", [
    ([], "https://gitlab.example.invalid/zz-owner/zz-lab.git", "zz-lab", "https://gitlab.example.invalid/zz-owner/zz-lab.git"),
    ([], f"{ZZ_MONO}.git", "zz-mono", ZZ_MONO), ([], PROXY, "zz-mono", PROXY), ([ROOT], PROXY, "zz-root", PROXY)],
    ids=["another host", ".git", "behind a proxy", "behind a proxy, of a registry nodepack"])
def test_a_restore_clones_the_url_of_the_snapshot_into_the_folder_of_its_nodepack(core, custom_nodes, lists, monkeypatch, tmp_path,  # noqa: F811
                                                                                  entries, snapshot_url, folder, origin):
    lists[0][:] = entries
    git_clone_stand_in(monkeypatch, core)
    monkeypatch.setattr(core, 'repo_switch_commit', lambda path, commit_hash: False)
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', lambda *args: [])
    (tmp_path / 'snapshot.json').write_text(json.dumps({'cnr_custom_nodes': {}, 'file_custom_nodes': [],
                                                        'git_custom_nodes': {snapshot_url: {'hash': '0' * 40, 'disabled': False}}}))
    reload(core)

    asyncio.run(core.restore_snapshot(str(tmp_path / 'snapshot.json')))

    assert (listing(custom_nodes), origin_of(custom_nodes, folder)) == ([folder], origin)


def test_a_restore_finds_the_registry_nodepack_of_a_clone_written_another_way(core, custom_nodes, lists, monkeypatch, tmp_path):  # noqa: F811
    lists[0][:] = [ROOT]
    pack(custom_nodes / 'zz-root', 'zz-root', version='1.0.0', tracking=True)
    git_clone_stand_in(monkeypatch, core)
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', lambda *args: [])
    (tmp_path / 'snapshot.json').write_text(json.dumps({'cnr_custom_nodes': {'zz-root': '1.0.0'}, 'file_custom_nodes': [],
                                                        'git_custom_nodes': {'git@github.com:zz-owner/zz-mono.git': {'hash': '0' * 40, 'disabled': False}}}))
    reload(core)

    asyncio.run(core.restore_snapshot(str(tmp_path / 'snapshot.json')))

    assert (listing(custom_nodes), {k: v[0] for k, v in reload(core).active_nodes.items()}) == (['zz-root'], {'zz-root': '1.0.0'})


@pytest.mark.parametrize("repository", ["git@github.com:zz-owner/zz-mono.git", f"{ZZ_MONO}?tab=readme-ov-file", "https://www.github.com/zz-owner/zz-mono"])
def test_a_node_that_two_repositories_register_is_of_the_registry_nodepack_the_workflow_records_however_it_writes_its_repository(  # noqa: F811
        core, custom_nodes, lists, monkeypatch, tmp_path, repository):  # noqa: F811
    lists[0][:] = [registry_entry('zz-root', repository)]

    async def get_data_by_mode(mode, filename, channel_url=None):
        if filename == 'extension-node-map.json':
            return {'https://github.com/zz-owner/zz-other': [['ZzNode'], {}], ZZ_MONO: [['ZzNode'], {}]}
        return {'custom_nodes': []}

    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    reload(core)
    (tmp_path / 'workflow.json').write_text(json.dumps({'nodes': [{'type': 'ZzNode', 'properties': {'cnr_id': 'zz-root'}}]}))

    assert asyncio.run(core.extract_nodes_from_workflow(str(tmp_path / 'workflow.json'), mode='cache')) == ({ZZ_MONO}, set())


DOTGIT = "https://github.com/zz-owner/zz-dotgit.git"
HANDLERS = {'_fix_custom_node', '_uninstall_custom_node', '_update_custom_node', '_disable_node'}


@pytest.fixture
def handlers(queue):  # noqa: F811
    found = [node for node in ast.parse((PACKAGE / 'legacy/manager_server.py').read_text(encoding='utf-8')).body
             if getattr(node, 'name', None) in HANDLERS]
    queue['SECURITY_MESSAGE_HIGH_P'] = ''
    exec(compile(ast.Module(found, []), 'manager_server.py', 'exec'), queue)

    def send(handler, ui_id):
        row = {"id": None, "version": "unknown", "files": [DOTGIT], "ui_id": ui_id}
        asyncio.run(queue[handler](row))
        return [[kind, list(item)] for kind, item in queue['temp_queue_batch']]

    return send


def run_anew(queue):  # noqa: F811
    queue['events'].clear()
    return run_the_queue(queue)


@LEGACY
def test_the_queue_acts_on_an_entry_written_with_git_under_the_id_of_its_row(core, custom_nodes, registry, queue, handlers, monkeypatch):  # noqa: F811
    registry[:] = []
    monkeypatch.setattr(test_invalid_installation, 'NODE_LIST', [listed('ZZ Dotgit', DOTGIT)])
    git_clone_stand_in(monkeypatch, core)
    seen = {'rows': sorted(asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')))}
    status, seen['install'] = press_install(queue, {'id': None, 'version': 'unknown', 'selected_version': 'unknown', 'files': [DOTGIT],
                                                    'channel': 'default', 'mode': 'cache', 'ui_id': 'install', 'pip': []})
    seen['installed'] = [run_anew(queue), listing(custom_nodes)]
    for handler, ui_id in (('_update_custom_node', 'update'), ('_fix_custom_node', 'fix')):
        seen[ui_id] = handlers(handler, ui_id)
        queue['temp_queue_batch'].clear()
    seen['disable'] = handlers('_disable_node', 'disable')
    seen['disabled'] = [run_anew(queue), listing(custom_nodes)]
    reload(core)
    seen['uninstall'] = handlers('_uninstall_custom_node', 'uninstall')
    seen['uninstalled'] = [run_anew(queue), listing(custom_nodes)]

    assert seen == {"rows": ["zz-dotgit"], "install": [["install", ["install", "zz-dotgit@unknown", "default", "cache", None, None]]],
                    "installed": [{"install": "success"}, ["zz-dotgit"]],
                    "update": [["update", ["update", "zz-dotgit", "unknown"]]], "fix": [["fix", ["fix", "zz-dotgit", "unknown"]]],
                    "disable": [["disable", ["disable", "zz-dotgit", True]]], "disabled": [{"disable": "success"}, [".disabled/zz-dotgit"]],
                    "uninstall": [["uninstall", ["uninstall", "zz-dotgit", True]]], "uninstalled": [{"uninstall": "success"}, []]}


@LEGACY
def test_an_update_of_a_clone_of_another_host_is_titled_with_the_name_of_its_repository(core, custom_nodes, registry, queue, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'zz-lab', git_url='https://gitlab.example.invalid/zz-owner/zz-lab.git')
    manager = reload(core)
    monkeypatch.setattr(manager, 'unified_update', lambda node_name, node_ver: core.ManagedResult('update').with_ver('unknown'))
    queue['temp_queue_batch'].append(('update-main', ('the row', 'zz-lab', 'unknown')))

    assert run_the_queue(queue) == {'the row': {'url': 'https://gitlab.example.invalid/zz-owner/zz-lab.git', 'title': 'zz-lab', 'msg': 'success'}}
