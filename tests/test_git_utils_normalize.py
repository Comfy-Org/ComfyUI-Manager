import asyncio
import ast
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_invalid_installation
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
    registered, node_list = [], []
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', registered)
    monkeypatch.setattr(test_invalid_installation, 'NODE_LIST', node_list)
    monkeypatch.setattr(core.git_utils, 'GITHUB_ENDPOINT', None)
    return registered, node_list


MIRROR = "https://mirror.example.invalid/https://github.com"
PROXY = f"https://proxy.example.invalid/{ZZ_MONO}"
ENDPOINTS = [MIRROR, "https://mirror.example.invalid", "https://github.com", "", None]

FORMS = [ZZ_MONO, f"{ZZ_MONO}.git", f"{ZZ_MONO}/", f"{ZZ_MONO}.git/", f"{ZZ_MONO}?tab=readme-ov-file", f"{ZZ_MONO}#readme",
         "https://github.com//zz-owner/zz-mono", "https://github.com/zz-owner//zz-mono/", "https://user@github.com/zz-owner/zz-mono",
         "https://user:token@github.com/zz-owner/zz-mono.git", "https://github.com:443/zz-owner/zz-mono.git", "git@github.com:zz-owner/zz-mono.git",
         "git@github.com:/zz-owner/zz-mono.git", "ssh://git@github.com/zz-owner/zz-mono", "ssh://git@github.com:22/zz-owner/zz-mono.git",
         "ssh://git@github.com:zz-owner/zz-mono.git", "https://github.com:zz-owner/zz-mono",
         "github.com/zz-owner/zz-mono", "https://[github.com/zz-owner/zz-mono", "https://github.com]/zz-owner/zz-mono", "zz-owner/zz-mono"]
PASTABLE = [url for url in FORMS if url.startswith(('https://github', 'https://user', 'git@', 'ssh://')) and ']' not in url]
THROUGH = [f"{MIRROR}/zz-owner/zz-mono", f"{MIRROR}/zz-owner/zz-mono.git", PROXY, "http://proxy.example.invalid/http://github.com/zz-owner/zz-mono"]
NO_REPOSITORY = [f"{ZZ_MONO}/tree/main", f"{ZZ_MONO}/tree/main/nodes/zz-folder", f"{ZZ_MONO}/wiki/Home", f"{ZZ_MONO}/issues/12",
                 f"{ZZ_MONO}/releases/download/v1/zz.zip", f"{ZZ_MONO}/archive/refs/heads/main.zip", f"{ZZ_MONO}/raw/main/zz_file.py",
                 f"{ZZ_MONO}/blob/main/zz_file.py", "https://raw.githubusercontent.com/zz-owner/zz-mono/main/zz_file.py",
                 "https://gist.github.com/zz-owner/0123abcd", "https://gist.githubusercontent.com/zz-owner/0123abcd/raw/4567/zz_file.py",
                 "https://gitlab.example.invalid/zz-owner/zz-mono.git", "https://proxy.example.invalid/https://gitlab.example.invalid/zz-owner/zz-mono.git",
                 "https://proxy.example.invalid/https://proxy.example.invalid/https://github.com/zz-owner/zz-mono", "https://github.com/zz-owner",
                 "https://github.com/", "zz-owner", "zz-owner/zz-mono/", "zz-owner/zz-mono/tree", "http/zz-mono", "zz-owner:x/zz-mono"]
NO_URL = ["::", "github", "@", "//github.com"]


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
    assert core.get_installed_node_packs()['zz-clone']['aux_id'] == origin.rsplit('/', 1)[-1]


@pytest.mark.parametrize("origin", NO_URL)
def test_a_clone_whose_origin_is_no_url_is_no_nodepack_of_the_repository(core, custom_nodes, lists, origin):  # noqa: F811
    lists[0][:] = [ROOT]

    found = what_the_clone_is(core, custom_nodes, origin)

    assert (found['nightly of'], len(found['unknown'])) == ([], 1)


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


def what_the_clones_are(core, custom_nodes, clones):  # noqa: F811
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


def test_a_clone_from_an_owner_whose_name_is_digits_is_its_nodepack(core, custom_nodes, lists):  # noqa: F811
    lists[0][:] = [registry_entry("zz-root", "https://github.com/1234/zz-mono")]
    assert what_the_clone_is(core, custom_nodes, "git@github.com:1234/zz-mono.git") == {"nightly of": ["zz-root"], "unknown": []}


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
def test_a_clone_is_the_nodepack_written_with_a_slash_only_when_no_other_nodepack_names_the_repository(core, custom_nodes, lists, entries, recorded):  # noqa: F811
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
@pytest.mark.parametrize("folder, installed", [("zz.pack", "True"), ("zz", "True"), (".disabled/zz.pack", "Disabled"), (".disabled/zz", "Disabled"),
                                               ("zz.pack.disabled", "Disabled"), ("zz.disabled", "Disabled")],
                         ids=["whole name", "short name of an earlier install by URL", "whole name, disabled", "short name, disabled",
                              "whole name with .disabled", "short name with .disabled"])
@pytest.mark.parametrize("registry", [[], [registry_entry("zz-dotted", ZZ_DOTTED)]], ids=["a repository alone", "the repository of a registry nodepack"])
@pytest.mark.parametrize("folders_read", [True, False], ids=["after the Manager read the folders", "before the Manager read the folders"])
def test_a_try_install_finds_a_repository_with_a_dot_in_its_name_in_either_folder(core, custom_nodes, lists, url, folder, installed, registry, folders_read):  # noqa: F811
    lists[0][:] = registry
    pack(custom_nodes / folder, git_url=ZZ_DOTTED)
    if folders_read:
        reload(core)
    entry = listed('zz.pack', url)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, url) == dict(entry, installed=installed)


@pytest.mark.parametrize("origin", [f"{ZZ_DOTTED}.git", "git@github.com:zz-owner/zz.pack.git", f"https://proxy.example.invalid/{ZZ_DOTTED}"],
                         ids=["with .git", "over ssh", "behind a proxy"])
def test_a_try_install_finds_a_clone_however_its_origin_is_written(core, custom_nodes, lists, origin):  # noqa: F811
    pack(custom_nodes / 'zz-renamed', git_url=origin)
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == dict(entry, installed='True')


def test_a_try_install_finds_the_enabled_clone_when_a_disabled_one_is_left_as_well(core, custom_nodes, lists):  # noqa: F811
    pack(custom_nodes / '.disabled' / 'zz', git_url=ZZ_DOTTED)
    pack(custom_nodes / 'zz.pack', git_url=ZZ_DOTTED)
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == dict(entry, installed='True')


ZZ_DOTTED_REGISTERED = [registry_entry("zz-dotted", ZZ_DOTTED)]


@pytest.mark.parametrize("registry, installed", [(ZZ_DOTTED_REGISTERED, "True"), ([], "Disabled")], ids=["the registry read", "the registry not read"])
def test_a_try_install_answers_as_the_manager_lists_an_enabled_version_whose_nightly_clone_is_disabled(core, custom_nodes, lists, registry, installed):  # noqa: F811
    lists[0][:] = registry
    pack(custom_nodes / '.disabled' / 'zz-dotted@nightly', git_url=ZZ_DOTTED)
    pack(custom_nodes / 'zz-dotted', 'zz-dotted', tracking=True)
    if registry:
        reload(core)
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == dict(entry, installed=installed)


@pytest.mark.parametrize("registry", [[], ZZ_DOTTED_REGISTERED], ids=["the registry not read", "the registry read"])
def test_a_try_install_does_not_take_a_version_of_another_registry_nodepack(core, custom_nodes, lists, registry):  # noqa: F811
    lists[0][:] = registry
    pack(custom_nodes / '.disabled' / 'zz-dotted@nightly', git_url=ZZ_DOTTED)
    pack(custom_nodes / 'zz-sub', 'zz-sub', tracking=True)
    if registry:
        reload(core)
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == dict(entry, installed='Disabled')


@pytest.mark.parametrize("folder, installed", [("zz-dotted", "True"), (".disabled/zz-dotted@1_0_1", "Disabled")])
@pytest.mark.parametrize("registry", [ZZ_DOTTED_REGISTERED, []], ids=["the registry read", "the registry not read"])
def test_a_try_install_finds_a_version_of_the_registry_alone_once_the_registry_names_its_nodepack(core, custom_nodes, lists, folder, installed, registry):  # noqa: F811
    lists[0][:] = registry
    pack(custom_nodes / folder, 'zz-dotted', tracking=True)
    if registry:
        reload(core)
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == (dict(entry, installed=installed) if registry else None)


def test_a_try_install_finds_the_enabled_copy_of_the_name_when_a_clone_is_disabled(core, custom_nodes, lists):  # noqa: F811
    pack(custom_nodes / '.disabled' / 'zz', git_url=ZZ_DOTTED)
    pack(custom_nodes / 'zz.pack')
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == dict(entry, installed='True')


@pytest.mark.parametrize("folder, installed", [("zz.pack", "True"), (".disabled/zz.pack", "Disabled"), ("zz.pack.disabled", "Disabled")])
@pytest.mark.parametrize("registry", [[], ZZ_DOTTED_REGISTERED], ids=["a repository alone", "the repository of a registry nodepack"])
def test_a_try_install_finds_a_copy_without_git_in_the_folder_of_the_name(core, custom_nodes, lists, folder, installed, registry):  # noqa: F811
    lists[0][:] = registry
    pack(custom_nodes / folder)
    if registry:
        reload(core)
    entry = listed('zz.pack', ZZ_DOTTED)

    assert core.lookup_customnode_by_url({'custom_nodes': [entry]}, ZZ_DOTTED) == dict(entry, installed=installed)


def test_a_try_install_of_a_url_of_another_host_that_ends_with_a_slash_names_no_folder(core, custom_nodes, lists):  # noqa: F811
    pack(custom_nodes / '.disabled' / 'zz-other', git_url="https://github.com/zz-owner/zz-other")
    lab = "https://gitlab.example.invalid/zz-owner/zz-lab/"

    assert core.lookup_customnode_by_url({'custom_nodes': [listed('zz-lab', lab)]}, lab) is None


@pytest.mark.parametrize("registry", [[], [registry_entry("zz-dotted", ZZ_DOTTED)]], ids=["a repository alone", "the repository of a registry nodepack"])
def test_a_try_install_does_not_find_a_clone_whose_folder_was_removed_by_hand(core, custom_nodes, lists, registry):  # noqa: F811
    lists[0][:] = registry
    pack(custom_nodes / 'zz.pack', git_url=ZZ_DOTTED)
    reload(core)
    shutil.rmtree(custom_nodes / 'zz.pack')

    assert core.lookup_customnode_by_url({'custom_nodes': [listed('zz.pack', ZZ_DOTTED)]}, ZZ_DOTTED) is None


@pytest.mark.parametrize("on_disk", ["zz_file.py", "zz_file.py.disabled", ".disabled/zz_file.py", None],
                         ids=["the file", "the file disabled", "the file in .disabled", "no file"])
def test_a_try_install_takes_no_file_of_a_copy_entry_for_a_clone(core, custom_nodes, lists, on_disk):  # noqa: F811
    if on_disk is not None:
        (custom_nodes / on_disk).parent.mkdir(exist_ok=True)
        (custom_nodes / on_disk).write_text('NODE_CLASS_MAPPINGS = {}\n')
    reload(core)

    assert core.lookup_customnode_by_url({'custom_nodes': [listed('zz-file', RAW_FILE, 'copy')]}, RAW_FILE) is None


@pytest.mark.parametrize("entries", [[ROOT, FOLDER], [FOLDER, ROOT]], ids=["root first", "root last"])
def test_the_nightly_of_a_nodepack_of_a_folder_of_a_repository_is_attempted_at_its_url_and_is_no_clone_of_the_repository(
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
    ([], f"{ZZ_MONO}.git", "zz-mono", ZZ_MONO), ([], "github.com:zz-owner/zz-mono.git", "zz-mono", ZZ_MONO),
    ([], "git@github.com:zz-owner/zz-mono.git", "zz-mono", ZZ_MONO), ([], PROXY, "zz-mono", PROXY), ([ROOT], PROXY, "zz-root", PROXY)],
    ids=["another host", ".git", "host:path", "user@host:path", "behind a proxy", "behind a proxy, of a registry nodepack"])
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


LAB = "https://gitlab.example.invalid/zz-owner/zz-lab.git"
LAB_WITH_A_LOGIN = "https://zz-user:zz-pass@gitlab.example.invalid/zz-owner/zz-lab.git"
GIST_WITH_A_LOGIN = "https://zz-user:zz-pass@gist.github.com/zz-owner/0123abcd.git"


@pytest.mark.parametrize("snapshot_url, host, folder", [(LAB_WITH_A_LOGIN, "gitlab.example.invalid", "zz-lab"), (GIST_WITH_A_LOGIN, "gist.github.com", "0123abcd")],
                         ids=["another host", "a gist"])
@pytest.mark.parametrize("fails", [False, True], ids=["cloned", "the clone fails"])
def test_a_restore_clones_a_url_with_a_user_and_a_password_as_written_and_writes_its_address_without_them(
        core, custom_nodes, lists, monkeypatch, tmp_path, capsys, caplog, snapshot_url, host, folder, fails):  # noqa: F811
    git_clone_stand_in(monkeypatch, core, fails=fails)
    monkeypatch.setattr(core, 'repo_switch_commit', lambda path, commit_hash: False)
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', lambda *args: [])
    (tmp_path / 'snapshot.json').write_text(json.dumps({'cnr_custom_nodes': {}, 'file_custom_nodes': [],
                                                        'git_custom_nodes': {snapshot_url: {'hash': '0' * 40, 'disabled': False}}}))
    reload(core)

    asyncio.run(core.restore_snapshot(str(tmp_path / 'snapshot.json')))

    address = snapshot_url.replace("zz-user:zz-pass@", "")
    written = capsys.readouterr().out.splitlines() + [record.getMessage() for record in caplog.records]
    assert ([line for line in written if host in line], origin_of(custom_nodes, folder)) == (
        [f"Download: git clone '{address}'"] + ([f"Install(git-clone) error[2]: {address} / the remote end hung up unexpectedly"] if fails else []),
        None if fails else snapshot_url)


DOWNLOAD = f"Download: git clone '{LAB}'"


@pytest.mark.parametrize("url, clone_fails, script_fails, system, said, written", [
    ("https://zz-user:zz-pass@gitlab.example.invalid/zz-owner/zz-comfyui-manager", False, False, "Linux",
     "ignored: installing 'https://gitlab.example.invalid/zz-owner/zz-comfyui-manager'", []),
    ("https://zz-user:zz-pass@[gitlab.example.invalid/zz-owner/zz-lab", False, False, "Linux",
     "Invalid git url: https://[gitlab.example.invalid/zz-owner/zz-lab", []),
    (LAB_WITH_A_LOGIN, True, False, "Windows", f"Failed to clone repo: {LAB}", [DOWNLOAD]),
    (LAB_WITH_A_LOGIN, False, True, "Linux", f"Failed to execute install script: {LAB}", [DOWNLOAD, f"install script failed: {LAB}"]),
], ids=["the Manager itself", "no git url", "the clone of the script fails", "the install script fails"])
def test_a_clone_that_does_not_go_through_says_why_with_the_address_without_its_user_and_password(
        core, custom_nodes, lists, monkeypatch, capsys, url, clone_fails, script_fails, system, said, written):  # noqa: F811
    monkeypatch.setattr(core.manager_funcs, 'run_script', lambda cmd, *args, **kwargs: 1)
    git_clone_stand_in(monkeypatch, core, fails=clone_fails)
    manager = reload(core)
    if script_fails:
        monkeypatch.delattr(manager, 'execute_install_script')
        monkeypatch.setattr(test_invalid_installation, 'pack', lambda path, **how: (pack(path, **how) / 'install.py').write_text(''))
    monkeypatch.setattr(core.platform, 'system', lambda: system)

    result = manager.repo_install(url, str(custom_nodes / 'zz-lab'), instant_execution=system != 'Windows')

    assert (result.msg, [line for line in capsys.readouterr().out.splitlines() if 'gitlab.example.invalid' in line]) == (said, written)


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
def test_a_node_that_two_repositories_register_is_of_the_registry_nodepack_the_workflow_records_however_it_writes_its_repository(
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
