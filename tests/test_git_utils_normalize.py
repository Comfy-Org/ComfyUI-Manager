import pytest

import test_invalid_installation
from test_cm_cli_output import CLI
from test_custom_nodes_queue_status import EXTENSION, page  # noqa: F401 -- fixture
from test_custom_nodes_queue_status import pack as page_row
from test_install_flags_config import _run_child
from test_nightly_install_address import THROUGH_THE_QUEUE
from test_show_installed import PACKS
from test_snapshot_restore_pins import run

MIRROR = "https://mirror.example.invalid/https://github.com"
HOST_MIRROR = "https://mirror.example.invalid"
ENDPOINTS = [MIRROR, HOST_MIRROR, "https://github.com", "", None]

LISTED_AS = '''
import shutil
core.git_utils.GITHUB_ENDPOINT = %(endpoint)r
REGISTRY[:] = [{'id': 'zz-root', 'name': 'zz-root', 'repository': 'https://github.com/zz-owner/zz-mono', 'publisher': {'name': 'zz-owner'},
                'description': '', 'latest_version': {'version': '1.0.0'}}]
NODE_LIST[:] = []
found = {}
for origin in %(origins)r:
    pack('zz-clone', git_url=origin)
    reload()
    found[origin] = 'zz-root' if 'zz-root' in manager.active_nodes else 'unknown' if manager.unknown_active_nodes else None
    shutil.rmtree(nodes / 'zz-clone')
emit(found)
'''


def listed_as(origins, endpoint=None):
    return _run_child(test_invalid_installation.PRELUDE + LISTED_AS % {"endpoint": endpoint, "origins": origins})


THE_REPOSITORY = ["https://github.com/zz-owner/zz-mono", "https://github.com/zz-owner/zz-mono.git", "https://github.com/zz-owner/zz-mono/",
                  "https://github.com/zz-owner/zz-mono.git/", "https://github.com//zz-owner//zz-mono", "https://github.com/zz-owner/zz-mono?tab=readme-ov-file",
                  "https://github.com/zz-owner/zz-mono#readme", "https://user@github.com/zz-owner/zz-mono", "https://user:token@github.com/zz-owner/zz-mono.git",
                  "https://github.com:443/zz-owner/zz-mono.git", "http://github.com/zz-owner/zz-mono", "https://GitHub.com/zz-owner/zz-mono",
                  "git@github.com:zz-owner/zz-mono.git", "git@github.com:/zz-owner/zz-mono.git", "ssh://git@github.com/zz-owner/zz-mono",
                  "ssh://git@github.com:22/zz-owner/zz-mono.git", "git://github.com/zz-owner/zz-mono.git", "github.com/zz-owner/zz-mono",
                  "ssh://git@github.com:zz-owner/zz-mono.git", "https://github.com:zz-owner/zz-mono",
                  "https://[github.com/zz-owner/zz-mono", "https://github.com]/zz-owner/zz-mono", f"{MIRROR}/zz-owner/zz-mono",
                  "http://proxy.example.invalid/http://github.com/zz-owner/zz-mono.git"]
NO_REPOSITORY = ["https://github.com/zz-owner/zz-mono/tree/main", "https://github.com/zz-owner/zz-mono/tree/main/nodes/zz-folder",
                 "https://github.com/zz-owner/zz-mono/blob/main/zz_file.py", "https://github.com/zz-owner/zz-mono/raw/main/zz_file.py",
                 "https://github.com/zz-owner/zz-mono/wiki/Home", "https://github.com/zz-owner/zz-mono/releases/download/v1/zz.zip",
                 "https://github.com/zz-owner/zz-mono/archive/refs/heads/main.zip", "https://github.com/zz-owner/zz-mono/issues/12",
                 "https://raw.githubusercontent.com/zz-owner/zz-mono/main/zz_file.py", "https://gist.github.com/zz-owner/zz-mono",
                 "https://gist.githubusercontent.com/zz-owner/zz-mono/raw/0123/zz_file.py", "https://gitlab.example.invalid/zz-owner/zz-mono.git",
                 "https://github.com/zz-owner", "https://mirror.example.invalid.zz/zz-owner/zz-mono",
                 "https://proxy.example.invalid/https://gitlab.example.invalid/zz-owner/zz-mono.git",
                 "https://proxy.example.invalid/https://proxy.example.invalid/https://github.com/zz-owner/zz-mono",
                 "https://proxy.example.invalid/https://raw.githubusercontent.com/zz-owner/zz-mono/main/zz_file.py",
                 "::", "@", "github", "//github.com", "git@github.com:"]


def test_a_clone_of_every_form_of_a_url_of_the_repository_is_its_nodepack_and_of_no_other_url():
    assert listed_as(THE_REPOSITORY + NO_REPOSITORY) == dict.fromkeys(THE_REPOSITORY, "zz-root") | dict.fromkeys(NO_REPOSITORY, "unknown")


@pytest.mark.parametrize("endpoint", ENDPOINTS, ids=["the mirror", "a mirror of a host", "github.com", "empty", "unset"])
def test_a_clone_through_a_mirror_or_a_proxy_is_its_nodepack_whatever_GITHUB_ENDPOINT_is(endpoint):
    origins = [f"{MIRROR}/zz-owner/zz-mono", f"{MIRROR}/zz-owner/zz-mono.git", f"{MIRROR}/zz-owner/zz-mono/"]
    expected = dict.fromkeys(origins, "zz-root")
    if endpoint == HOST_MIRROR:
        mirrored = [f"{HOST_MIRROR}/zz-owner/zz-mono", "https://mirror.example.invalid.zz/zz-owner/zz-mono",
                    "https://gitlab.example.invalid/zz-owner/zz-mono?from=https://mirror.example.invalid/zz-owner/zz-mono"]
        origins += mirrored
        expected |= dict(zip(mirrored, ["zz-root", "unknown", "unknown"]))
    assert listed_as(origins, endpoint) == expected


CLONED_AS = '''
import shutil
core.git_utils.GITHUB_ENDPOINT = %(endpoint)r
REGISTRY[:] = []
NODE_LIST[:] = []
found = {}
for url in %(urls)r:
    del clones[:]
    result = asyncio.run(core.gitclone_install(url, no_deps=True))
    found[url] = [result.result, clones[:]]
    shutil.rmtree(nodes)
    nodes.mkdir()
emit(found)
'''


def cloned_as(urls, endpoint=None):
    return _run_child(test_invalid_installation.PRELUDE + CLONES + CLONED_AS % {"endpoint": endpoint, "urls": urls})


@pytest.mark.parametrize("endpoint, through", [(None, "https://github.com"), ("", "https://github.com"), ("https://github.com", "https://github.com"),
                                               ("https://github.com/", "https://github.com"), (MIRROR, MIRROR), (MIRROR + "/", MIRROR), (HOST_MIRROR, HOST_MIRROR)],
                         ids=["unset", "empty", "github.com", "github.com/", "the mirror", "the mirror/", "a mirror of a host"])
def test_a_url_of_github_is_cloned_from_github_or_the_mirror_and_one_through_a_mirror_or_a_proxy_as_written(endpoint, through):
    direct = ["https://github.com/zz-owner/zz-mono", "https://github.com/zz-owner/zz-mono.git/", "git@github.com:zz-owner/zz-mono.git",
              "https://github.com/zz-owner/zz-mono?tab=readme-ov-file"]
    as_written = [f"{MIRROR}/zz-owner/zz-mono", "https://proxy.example.invalid/https://github.com/zz-owner/zz-mono.git",
                  "https://gitlab.example.invalid/zz-owner/zz-mono.git", "https://github.com/zz-owner/zz-mono/tree/zz-branch"]
    folders = {as_written[3]: "zz-branch"}
    assert cloned_as(direct + as_written, endpoint) == {
        **{url: [True, [[f"{through}/zz-owner/zz-mono", "zz-mono"]]] for url in direct},
        **{url: [True, [[url, folders.get(url, "zz-mono")]]] for url in as_written}}


def registry_entry(pack, repository):
    return {"id": pack, "name": pack, "repository": repository, "publisher": {"name": "zz-owner"}, "description": "",
            "latest_version": {"version": "1.0.0"}}


def what_the_clones_are(registry, clones, mirror=None):
    return _run_child(test_invalid_installation.PRELUDE + f'''
core.git_utils.GITHUB_ENDPOINT = {mirror!r}
REGISTRY[:] = {registry!r}
for folder, origin, recorded in {clones!r}:
    path = pack(folder, git_url=origin)
    if recorded is not None:
        (path / '.git/.cnr-id').write_text(recorded)
reload()
print(json.dumps({{'nightly': {{pathlib.Path(v[1]).name: k for k, v in manager.active_nodes.items() if v[0] == 'nightly'}}, 'unknown': len(manager.unknown_active_nodes)}}))
''')


def what_the_clone_is(registry, origin, mirror=None):
    found = what_the_clones_are(registry, [('zz-clone', origin, None)], mirror)
    return {"nightly of": sorted(found['nightly'].values()), "unknown": found['unknown']}


ZZ_MONO = "https://github.com/zz-owner/zz-mono"
ROOT = registry_entry("zz-root", ZZ_MONO)
FOLDER = registry_entry("zz-folder", f"{ZZ_MONO}/tree/main/nodes/zz-folder")
OTHER_FOLDER = registry_entry("zz-other-folder", f"{ZZ_MONO}/tree/main/nodes/zz-other-folder")
SLASH = registry_entry("zz-slash", f"{ZZ_MONO}/")


@pytest.mark.parametrize("repository", [f"{ZZ_MONO}/", f"{ZZ_MONO}.git/", ZZ_MONO])
@pytest.mark.parametrize("origin", [ZZ_MONO, f"{ZZ_MONO}.git", "git@github.com:zz-owner/zz-mono.git", "ssh://git@github.com/zz-owner/zz-mono.git"])
def test_a_clone_is_the_nightly_of_the_nodepack_whose_repository_ends_with_a_slash(repository, origin):
    assert what_the_clone_is([registry_entry("zz-root", repository)], origin) == {"nightly of": ["zz-root"], "unknown": 0}


def test_a_clone_from_an_owner_whose_name_is_digits_is_its_nodepack():
    registry = [registry_entry("zz-root", "https://github.com/1234/zz-mono")]
    assert what_the_clone_is(registry, "git@github.com:1234/zz-mono.git") == {"nightly of": ["zz-root"], "unknown": 0}


@pytest.mark.parametrize("registry", [[ROOT, FOLDER, OTHER_FOLDER], [FOLDER, ROOT, OTHER_FOLDER], [FOLDER, OTHER_FOLDER, ROOT]],
                         ids=["the repository first", "the repository between", "the repository last"])
def test_a_clone_stays_the_nodepack_that_names_the_repository_when_others_name_a_folder_of_it(registry):
    assert what_the_clone_is(registry, ZZ_MONO) == {"nightly of": ["zz-root"], "unknown": 0}


def test_a_clone_of_a_repository_is_no_nodepack_that_names_only_a_folder_of_it():
    assert what_the_clone_is([FOLDER, OTHER_FOLDER], ZZ_MONO) == {"nightly of": [], "unknown": 1}


def test_the_nodepack_that_names_the_repository_is_the_last_one_as_before():
    assert what_the_clone_is([ROOT, registry_entry("zz-root-again", ZZ_MONO)], ZZ_MONO) == {"nightly of": ["zz-root-again"], "unknown": 0}


@pytest.mark.parametrize("registry", [[ROOT, SLASH], [SLASH, ROOT], [SLASH, FOLDER], [FOLDER, SLASH]],
                         ids=["zz-root then zz-slash", "zz-slash then zz-root", "zz-slash then zz-folder", "zz-folder then zz-slash"])
@pytest.mark.parametrize("recorded", [None, "zz-root", "zz-slash", "zz-folder"])
def test_a_clone_is_the_nodepack_written_with_a_slash_only_when_no_other_nodepack_names_the_repository(registry, recorded):
    winner = "zz-root" if ROOT in registry else "zz-slash"
    assert what_the_clones_are(registry, [("zz-clone", ZZ_MONO, recorded)]) == {"nightly": {"zz-clone": winner}, "unknown": 0}


def test_the_registry_of_the_last_reload_decides():
    assert _run_child(test_invalid_installation.PRELUDE + f'''
pack('zz-clone', git_url={ZZ_MONO!r})
REGISTRY[:] = {[ROOT, SLASH]!r}
reload()
first = manager.active_nodes.get('zz-root', [None])[0]
REGISTRY[:] = {[SLASH, registry_entry('zz-root', 'https://github.com/zz-owner/zz-moved')]!r}
reload()
print(json.dumps([first, manager.active_nodes.get('zz-slash', [None])[0]]))
''') == ["nightly", "nightly"]


RAW_FILE = "https://raw.githubusercontent.com/zz-owner/zz-mono/main/zz_file.py"
FILE_VIEW = "https://github.com/zz-owner/zz-mono/raw/main/zz_other_file.py"
BLOB = "https://github.com/zz-owner/zz-mono/blob/main/zz_blob.py"
GIST = "https://gist.githubusercontent.com/zz-owner/0123abcd/raw/4567/zz_gist.py"


def test_a_file_of_a_repository_in_the_node_list_is_not_the_nodepack_of_the_repository():
    rows = _run_child(test_invalid_installation.PRELUDE + f'''
REGISTRY[:] = {[ROOT]!r}
NODE_LIST[:] = [{{'author': 'zz-owner', 'title': title, 'id': title, 'reference': {ZZ_MONO!r}, 'files': [url], 'install_type': 'copy', 'description': ''}}
                for title, url in (('zz-file', {RAW_FILE!r}), ('zz-other-file', {FILE_VIEW!r}), ('zz-blob', {BLOB!r}), ('zz-gist', {GIST!r}))]
rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
print(json.dumps([{{k: [v.get('install_type'), v.get('version')] for k, v in rows.items()}},
                  core.map_to_unified_keys({{url: [[title], {{'title_aux': title}}] for title, url in
                                            (('ZZFile', {RAW_FILE!r}), ('ZZView', {FILE_VIEW!r}), ('ZZBlob', {BLOB!r}), ('ZZGist', {GIST!r}), ('ZZMono', {ZZ_MONO!r}))}})]))
''')
    assert rows == [{"zz_file.py": ["copy", "unknown"], "zz_other_file.py": ["copy", "unknown"], "zz_blob.py": ["copy", "unknown"],
                     "zz_gist.py": ["copy", "unknown"], "zz-root": ["cnr", "1.0.0"]},
                    {RAW_FILE: [["ZZFile"], {"title_aux": "ZZFile", "id": "zz_file.py"}],
                     FILE_VIEW: [["ZZView"], {"title_aux": "ZZView", "id": "zz_other_file.py"}],
                     BLOB: [["ZZBlob"], {"title_aux": "ZZBlob", "id": "zz_blob.py"}],
                     GIST: [["ZZGist"], {"title_aux": "ZZGist", "id": "zz_gist.py"}], "zz-root": [["ZZMono"], {"title_aux": "ZZMono"}]}]


AUX_IDS = '''
REGISTRY[:] = %(registry)r
NODE_LIST[:] = [{'author': 'zz-owner', 'title': title, 'id': title, 'reference': url, 'files': [url], 'install_type': install_type, 'description': ''}
                for title, url, install_type in (('zz-listed', 'https://github.com/zz-owner/zz-listed', 'git-clone'), ('zz-file', %(raw)r, 'copy'),
                                                 ('zz-mono', %(mono)r, 'git-clone'))]
rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
emit({k: v.get('aux_id') for k, v in rows.items()})
'''


@pytest.mark.parametrize("registry, holder", [([registry_entry("zz-git", f"{ZZ_MONO}.git"), SLASH], "zz-git"), ([SLASH, registry_entry("zz-git", f"{ZZ_MONO}.git")], "zz-git"),
                                              ([ROOT, registry_entry("zz-root-again", ZZ_MONO)], "zz-root-again"), ([SLASH, FOLDER], "zz-slash")],
                         ids=[".git and / ", "/ and .git", "the same repository twice", "/ and a folder"])
def test_only_the_row_of_the_nodepack_that_a_clone_is_carries_the_aux_id_of_its_repository(registry, holder):
    registry = registry + [registry_entry("zz-lab", "https://gitlab.example.invalid/zz-owner/zz-lab.git")]
    expected = {x["id"]: None for x in registry}
    expected.update({holder: "zz-owner/zz-mono", "zz-lab": "zz-lab.git", "zz-listed": "zz-owner/zz-listed", "zz_file.py": "zz_file.py"},
                    **({"zz-folder": "zz-folder"} if FOLDER in registry else {}))
    assert _run_child(test_invalid_installation.PRELUDE + AUX_IDS % {'registry': registry, 'raw': RAW_FILE, 'mono': ZZ_MONO}) == expected


CLONES = '''
clones = []
clone_stand_in(cloned=clones)

def carry_out():
    path = pathlib.Path(core.manager_startup_script_path) / core.RESERVED_ACTIONS_FILE
    reserved = core.read_reserved_actions(str(path))
    path.unlink()
    reload()
    for key, kind, params in reserved:
        asyncio.run(core.apply_reserved_action(kind, params))
    return [[key, kind] for key, kind, params in reserved]
'''

PASTE = CLONES + '''
config['allow_git_url_install'] = True
from aiohttp import web
install_via_git_url = server_function(
    'install_custom_node_git_url', core=core, logging=logging, web=web, args=SimpleNamespace(listen='127.0.0.1'),
    _reject_non_json_content_type=lambda request: None, is_dedicated_install_allowed=lambda flag, listen: flag,
    SECURITY_MESSAGE_FLAG_GIT_URL='', security_403_response=None)

def paste(url):
    async def body():
        return {'url': url}
    return asyncio.run(install_via_git_url(SimpleNamespace(json=body))).status

def listed():
    reload()
    return {'nightly': {k: os.path.basename(v[1]) for k, v in manager.active_nodes.items() if v[0] == 'nightly'},
            'unknown': {k: os.path.basename(v[1]) for k, v in manager.unknown_active_nodes.items()}}
'''


@pytest.mark.parametrize("pasted, cloned, folder", [(f"{ZZ_MONO}?tab=readme-ov-file", ZZ_MONO, "zz-mono"), (f"{ZZ_MONO}/tree/main", f"{ZZ_MONO}/tree/main", "main"),
                                                    (f"{ZZ_MONO}/tree/main/nodes/zz-folder", f"{ZZ_MONO}/tree/main/nodes/zz-folder", "zz-folder")],
                         ids=["a query", "a branch", "a folder"])
@pytest.mark.parametrize("registry", [[], [ROOT]], ids=["another repository", "the repository of a registry nodepack"])
def test_install_via_git_url_of_a_page_installs_the_repository_only_when_the_url_names_it(pasted, cloned, folder, registry):
    listed = ({"nightly": {"zz-root": "zz-root"}, "unknown": {}} if registry and cloned == ZZ_MONO
              else {"nightly": {}, "unknown": {cloned.rsplit("/", 1)[-1]: folder}})
    key = "zz-root" if listed["nightly"] else folder
    assert _run_child(test_invalid_installation.PRELUDE + PASTE + f'''
REGISTRY[:] = {registry!r}
reload()
status = paste({pasted!r})
asked = [clones[:], listing()]
emit({{'status': status, 'asked': asked, 'scheduled': carry_out(), 'clones': clones, 'listed': listed()}})
''') == {"status": 200, "asked": [[], []], "scheduled": [[key, "install"]], "clones": [[cloned, key]], "listed": listed}


CM_CLI = CLONES + '''
import io
out = io.StringIO()
cli = {'asyncio': asyncio, 'os': os, 'sys': sys, 'core': core, 'git_utils': core.git_utils, 'unified_manager': manager,
       'print': lambda *objects, **kwargs: core.print(*objects, file=out, **kwargs),
       'cmd_ctx': SimpleNamespace(channel='default', mode='cache', no_deps=False)}
install_node = cm_cli_function('install_node', cli)
reinstall_node = cm_cli_function('reinstall_node', cli)
reload()
'''


@pytest.mark.parametrize("command", ["install_node", "reinstall_node"])
@pytest.mark.parametrize("pasted, cloned, folder", [(f"{ZZ_MONO}?tab=readme-ov-file", ZZ_MONO, "zz-mono"), (f"{ZZ_MONO}/tree/main", f"{ZZ_MONO}/tree/main", "main")],
                         ids=["a query", "a branch"])
def test_cm_cli_with_a_url_of_a_page_acts_on_the_repository_only_when_the_url_names_it(command, pasted, cloned, folder):
    assert _run_child(test_invalid_installation.PRELUDE + CM_CLI + f'''
{command}({pasted!r})
reload()
emit({{'clones': clones, 'folders': listing(), 'unknown': sorted(manager.unknown_active_nodes)}})
''') == {"clones": [[cloned, folder]], "folders": [folder], "unknown": [folder]}


NIGHTLY = '''
clone_stand_in()
reload()
status, queued = press_install({'id': %(pack)r, 'version': '1.0.0', 'selected_version': 'nightly', 'channel': 'default',
                                'mode': 'cache', 'ui_id': 'the row', 'pip': []})
results = run_the_queue()
scheduled, before = start()
reload()
emit({'results': results, 'scheduled': [x[:2] for x in scheduled], 'before': before, 'origin': origin_of(%(pack)r),
      'nightly': {k: os.path.basename(v[1]) for k, v in manager.active_nodes.items()}, 'unknown': sorted(manager.unknown_active_nodes), **seen})
'''


@pytest.mark.parametrize("mirror, origin", [(None, ZZ_MONO), (MIRROR, f"{MIRROR}/zz-owner/zz-mono")], ids=["no mirror", "mirror"])
def test_the_nightly_of_a_nodepack_of_a_repository_is_cloned_from_github_or_the_mirror(mirror, origin):
    assert _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + f'''
core.git_utils.GITHUB_ENDPOINT = {mirror!r}
REGISTRY[:] = {[SLASH]!r}
seen = {{}}
''' + NIGHTLY % {'pack': 'zz-slash'}) == {"results": {"the row": "success"}, "scheduled": [["zz-slash", "install"]], "before": [], "origin": origin,
                                           "nightly": {"zz-slash": "zz-slash"}, "unknown": []}


BRANCH = registry_entry("zz-branchy", "https://github.com/zz-owner/zz-branchy/tree/zz-branch")


@pytest.mark.parametrize("entry", [FOLDER, BRANCH], ids=["a folder", "a branch"])
@pytest.mark.parametrize("mirror", [None, MIRROR], ids=["no mirror", "mirror"])
def test_the_nightly_of_a_nodepack_of_a_folder_or_a_branch_is_tried_at_its_url_as_written(entry, mirror):
    assert _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + f'''
core.git_utils.GITHUB_ENDPOINT = {mirror!r}
REGISTRY[:] = {[entry]!r}
seen = {{}}
''' + NIGHTLY % {'pack': entry["id"]})["origin"] == entry["repository"]


def test_a_nodepack_of_a_repository_and_one_of_a_folder_of_it_are_each_installed_as_itself():
    assert _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + f'''
REGISTRY[:] = {[ROOT, FOLDER]!r}
clone_stand_in()
reload()
for pack in ('zz-root', 'zz-folder'):
    press_install({{'id': pack, 'version': '1.0.0', 'selected_version': 'nightly', 'channel': 'default', 'mode': 'cache', 'ui_id': pack, 'pip': []}})
results = run_the_queue()
scheduled, before = start()
reload()
emit({{'results': results, 'scheduled': [x[:2] for x in scheduled], 'before': before, 'origins': {{pack: origin_of(pack) for pack in ('zz-root', 'zz-folder')}},
       'nightly': {{k: os.path.basename(v[1]) for k, v in manager.active_nodes.items()}}}})
''') == {"results": {"zz-root": "success", "zz-folder": "success"}, "scheduled": [["zz-root", "install"], ["zz-folder", "install"]], "before": [],
           "origins": {"zz-root": ZZ_MONO, "zz-folder": FOLDER["repository"]}, "nightly": {"zz-root": "zz-root", "zz-folder": "zz-folder"}}


def test_the_manager_runs_with_an_empty_GITHUB_ENDPOINT(monkeypatch):
    monkeypatch.setenv("GITHUB_ENDPOINT", "")
    assert _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + f'''
NODE_LIST[:] = []
REGISTRY[:] = {[ROOT, registry_entry('zz-elsewhere', 'https://gitlab.example.invalid/zz-owner/zz-elsewhere.git')]!r}
seen = {{'endpoint': core.git_utils.GITHUB_ENDPOINT, 'rows': sorted(asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))),
        'keys': sorted(manager.repo_cnr_map)}}
''' + NIGHTLY % {'pack': 'zz-root'}) == {
        "endpoint": "", "rows": ["zz-elsewhere", "zz-root"], "keys": ["https://github.com/zz-owner/zz-mono", "https://gitlab.example.invalid/zz-owner/zz-elsewhere.git"],
        "results": {"the row": "success"}, "scheduled": [["zz-root", "install"]], "before": [], "origin": ZZ_MONO, "nightly": {"zz-root": "zz-root"}, "unknown": []}


ONE_CLONE = CLONES + '''
NODE_LIST[:] = []
REGISTRY[:] = %(registry)r
path = pack('zz-clone', git_url=%(origin)r)
if %(recorded)r:
    (path / '.git/.cnr-id').write_text(%(recorded)r)
core.repo_switch_commit = lambda path, commit_hash: False
core.manager_util.restore_pip_snapshot = lambda *args: []
reload()
listed = {k: [v[0], os.path.basename(v[1])] for k, v in manager.active_nodes.items()}
checked = core.simple_check_custom_node(%(origin)r)
snapshot = asyncio.run(core.get_current_snapshot(custom_nodes_only=True))
snapshot_path = pathlib.Path(tmp) / 'snapshot.json'
snapshot_path.write_text(json.dumps(snapshot))
asyncio.run(core.restore_snapshot(str(snapshot_path)))
pasted = [asyncio.run(core.gitclone_install(url, no_deps=True)).action for url in (%(origin)r, %(origin)r + '.git')]
emit({'listed': listed, 'checked': checked, 'pasted': pasted, 'clones': clones, 'folders': listing()})
'''


@pytest.mark.parametrize("recorded", [None, "zz-folder", "zz-root"])
@pytest.mark.parametrize("registry", [[ROOT, FOLDER], [FOLDER, ROOT]], ids=["root first", "root last"])
def test_a_clone_of_a_repository_of_several_nodepacks_is_cloned_once_on_every_path(registry, recorded):
    assert _run_child(test_invalid_installation.PRELUDE + ONE_CLONE % {'registry': registry, 'origin': ZZ_MONO, 'recorded': recorded}) == {
        "listed": {"zz-root": ["nightly", "zz-clone"]}, "checked": "installed", "pasted": ["skip", "skip"], "clones": [], "folders": ["zz-clone"]}


LISTED = {'zz-pack': {'title': 'ZZ Pack', 'author': 'zz-owner', 'files': ['https://github.com/zz-owner/zz-pack.git']},
          'zz-other': {'title': 'ZZ Other', 'author': 'zz-owner', 'files': ['https://github.com/zz-owner/zz-other/']}}


def test_cm_cli_show_knows_an_entry_of_the_node_list_by_the_name_of_its_repository():
    assert run(PACKS + f'''
manager.get_custom_nodes = AsyncMock(return_value={LISTED!r})
manager.active_nodes, manager.unknown_active_nodes, manager.unknown_inactive_nodes, manager.cnr_map = {{}}, {{}}, {{}}, {{}}
manager.unknown_active_nodes['zz-pack'] = ('https://github.com/zz-owner/zz-pack', str(nodes / 'zz-pack'))
print(json.dumps([show('show', 'installed'), show('show', 'not-installed')]))
''') == [["[ ENABLED ] ZZ Pack zz-pack (author: zz-owner ) [UNKNOWN]"], ["[ NOT INSTALLED ] ZZ Other zz-other (author: zz-owner ) [UNKNOWN]"]]


def test_cm_cli_exports_the_id_of_an_entry_of_the_node_list_by_the_name_of_its_repository():
    assert run(CLI + f'''
manager.get_custom_nodes = AsyncMock(return_value={LISTED!r})
scope, lines = cm_cli('export_custom_node_ids')
command(scope, 'export_custom_node_ids', path=os.path.join(tmp, 'ids.txt'))
print(json.dumps(pathlib.Path(tmp, 'ids.txt').read_text().split()))
''') == ["zz-pack@unknown", "zz-other@unknown"]


DOTGIT = "https://github.com/zz-owner/zz-dotgit.git"
ROW = {"id": None, "version": "unknown", "selected_version": "unknown", "files": [DOTGIT], "pip": [], "channel": "default", "mode": "cache"}


def test_the_queue_acts_on_an_entry_written_with_git_under_the_id_of_its_row():
    seen = _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + f'''
NODE_LIST[:] = [{{'author': 'zz-owner', 'title': 'ZZ Dotgit', 'reference': {DOTGIT!r}, 'files': [{DOTGIT!r}], 'install_type': 'git-clone', 'description': ''}}]
REGISTRY[:] = []
clone_stand_in()
reload()

def send(handler, ui_id):
    async def read():
        return dict({ROW!r}, ui_id=ui_id)
    act = server_function(handler, core=core, os=os, logging=logging, web=web, task_queue=task_queue, _reject_non_json_content_type=lambda request: None,
                          is_allowed_security_level=lambda level: True, SECURITY_MESSAGE_GENERAL='', SECURITY_MESSAGE_MIDDLE_OR_BELOW='')
    assert asyncio.run(act(SimpleNamespace(json=read))).status == 200
    return [[kind, list(item)] for kind, item in task_queue.queue]

seen = {{'rows': sorted(asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')))}}
status, seen['install'] = press_install(dict({ROW!r}, ui_id='install'))
seen['installed'] = [run_the_queue(), start()[0], sorted(manager.unknown_active_nodes), listing()]
for handler, ui_id in (('update_custom_node', 'update'), ('fix_custom_node', 'fix')):
    seen[ui_id] = send(handler, ui_id)
    task_queue.queue.clear()
seen['disable'] = send('disable_node', 'disable')
seen['disabled'] = [run_the_queue(), [x[:2] for x in start()[0]], listing()]
reload()
seen['uninstall'] = send('uninstall_custom_node', 'uninstall')
seen['uninstalled'] = [run_the_queue(), [x[:2] for x in start()[0]], listing()]
emit(seen)
''')
    assert seen == {"rows": ["zz-dotgit"], "install": [["install", ["install", "zz-dotgit@unknown", "default", "cache", None, None]]],
                    "installed": [{"install": "success"}, [["zz-dotgit", "install", {"id": "zz-dotgit", "version": "unknown", "channel": "default", "mode": "cache",
                                                                                     "repo_url": DOTGIT, "skip_post_install": False}]],
                                  ["zz-dotgit"], ["zz-dotgit"]],
                    "update": [["update", ["update", "zz-dotgit", "unknown"]]], "fix": [["fix", ["fix", "zz-dotgit", "unknown"]]],
                    "disable": [["disable", ["disable", "zz-dotgit", True]]], "disabled": [{"disable": "success"}, [["zz-dotgit", "disable"]], [".disabled/zz-dotgit"]],
                    "uninstall": [["uninstall", ["uninstall", "zz-dotgit", True]]], "uninstalled": [{"uninstall": "success"}, [["zz-dotgit", "uninstall"]], []]}


def test_a_restore_finds_the_registry_nodepack_of_a_clone_written_another_way():
    assert _run_child(test_invalid_installation.PRELUDE + CLONES + f'''
NODE_LIST[:] = []
REGISTRY[:] = {[ROOT]!r}
pack('zz-root', project_name='zz-root', version='1.0.0', tracking=True)
core.manager_util.restore_pip_snapshot = lambda *args: []
reload()
snapshot_path = pathlib.Path(tmp) / 'snapshot.json'
snapshot_path.write_text(json.dumps({{'cnr_custom_nodes': {{'zz-root': '1.0.0'}}, 'file_custom_nodes': [],
                                      'git_custom_nodes': {{'git@github.com:zz-owner/zz-mono.git': {{'hash': '0123456789abcdef0123456789abcdef01234567', 'disabled': False}}}}}}))
asyncio.run(core.restore_snapshot(str(snapshot_path)))
reload()
emit({{'clones': clones, 'folders': listing(), 'active': {{k: v[0] for k, v in manager.active_nodes.items()}}}})
''') == {"clones": [], "folders": ["zz-root"], "active": {"zz-root": "1.0.0"}}


ZZ_DOT = "https://github.com/zz-owner/zz.pack"


@pytest.mark.parametrize("pasted, mirror", [(ZZ_DOT, None), (f"{ZZ_DOT}.git", None), (f"{ZZ_DOT}/", None),
                                            (f"{ZZ_DOT}?tab=readme-ov-file", None), ("git@github.com:zz-owner/zz.pack.git", None),
                                            (ZZ_DOT, MIRROR), (f"{MIRROR}/zz-owner/zz.pack", MIRROR), (f"{MIRROR}/zz-owner/zz.pack", None)],
                         ids=["plain", ".git", "/", "a query", "ssh", "through the mirror", "of the mirror", "a proxy and no mirror"])
def test_install_via_git_url_clones_into_the_whole_name_and_finds_an_earlier_install_in_the_short_folder(pasted, mirror):
    assert _run_child(test_invalid_installation.PRELUDE + PASTE + f'''
import shutil
core.git_utils.GITHUB_ENDPOINT = {mirror!r}
REGISTRY[:] = []
NODE_LIST[:] = []
reload()
seen = {{'whole name': [paste({pasted!r}), carry_out(), clones[:], listing()]}}
shutil.rmtree(nodes / 'zz.pack')
del clones[:]
pack('zz', git_url={ZZ_DOT!r})
reload()
seen['over the short folder'] = [paste({pasted!r}), clones, listing()]
emit(seen)
''') == {
        "whole name": [200, [["zz.pack", "install"]], [[pasted if pasted.startswith(MIRROR) else f"{mirror or 'https://github.com'}/zz-owner/zz.pack", "zz.pack"]],
                       ["zz.pack"]],
        "over the short folder": [200, [], ["zz"]]}


TRY_INSTALL = '''
NODE_LIST[:] = [{'author': 'zz-owner', 'title': 'ZZ Dot', 'reference': %(url)r, 'files': [%(url)r], 'install_type': 'git-clone', 'description': ''}]
REGISTRY[:] = %(registry)r
pack(%(folder)r, git_url=%(origin)r)
%(before)s
sent = []
confirm = server_function('_confirm_try_install', core=core, logging=logging, manager_util=core.manager_util,
                          PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda event, data: sent.append(data['target']['installed']))))
asyncio.run(confirm('zz-extension', %(url)r, 'zz needs it'))
emit(sent)
'''


@pytest.mark.parametrize("folder, installed", [("zz.pack", "True"), ("zz", "True"), (".disabled/zz.pack", "Disabled"), (".disabled/zz", "Disabled"),
                                               ("zz.pack.disabled", "Disabled"), ("zz.disabled", "Disabled")],
                         ids=["the whole name", "the short folder of an older install", "the whole name, disabled", "the short folder, disabled",
                              "the whole name with .disabled", "the short folder with .disabled"])
@pytest.mark.parametrize("registry", [[], [registry_entry("zz-dot", ZZ_DOT)]], ids=["a repository alone", "the repository of a registry nodepack"])
@pytest.mark.parametrize("before", ["reload()", ""], ids=["after the Manager read the folders", "before the Manager read the folders"])
def test_a_nodepack_that_an_extension_asks_for_is_found_in_the_folder_it_was_installed_into(folder, installed, registry, before):
    assert _run_child(test_invalid_installation.PRELUDE + TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": folder, "registry": registry, "before": before}) == [installed]


@pytest.mark.parametrize("origin", [f"{ZZ_DOT}.git", "git@github.com:zz-owner/zz.pack.git", f"https://proxy.example.invalid/{ZZ_DOT}"],
                         ids=["with .git", "over ssh", "behind a proxy"])
def test_a_nodepack_that_an_extension_asks_for_is_found_however_the_origin_of_its_clone_is_written(origin):
    assert _run_child(test_invalid_installation.PRELUDE + TRY_INSTALL % {"url": ZZ_DOT, "origin": origin, "folder": "zz-renamed", "registry": [], "before": ""}) == ["True"]


def test_a_nodepack_that_an_extension_asks_for_is_enabled_when_a_disabled_clone_of_it_is_left_as_well():
    both = f"pack('.disabled/zz', git_url={ZZ_DOT!r})"
    assert _run_child(test_invalid_installation.PRELUDE + TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": "zz.pack", "registry": [], "before": both}) == ["True"]


VERSION_FOLDER = "pack(%(folder)r, project_name=%(id)r, tracking=True)\n"
ZZ_DOT_REGISTERED = [registry_entry("zz-dot", ZZ_DOT)]


def test_a_nodepack_that_an_extension_asks_for_is_enabled_when_a_version_of_the_registry_is_and_its_nightly_clone_is_disabled():
    version = VERSION_FOLDER % {"folder": "zz-dot", "id": "zz-dot"} + "reload()"
    asked = TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": ".disabled/zz-dot@nightly", "registry": ZZ_DOT_REGISTERED, "before": version}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == ["True"]


def test_a_nodepack_that_an_extension_asks_for_is_as_the_manager_lists_it_while_the_registry_is_not_read():
    version = VERSION_FOLDER % {"folder": "zz-dot", "id": "zz-dot"}
    asked = TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": ".disabled/zz-dot@nightly", "registry": [], "before": version}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == ["Disabled"]


@pytest.mark.parametrize("registry, then", [([], ""), (ZZ_DOT_REGISTERED, "reload()")], ids=["the registry not read", "the registry read"])
def test_a_version_of_another_registry_nodepack_is_not_the_one_that_an_extension_asks_for(registry, then):
    other = VERSION_FOLDER % {"folder": "zz-sub", "id": "zz-sub"} + then
    asked = TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": ".disabled/zz-dot@nightly", "registry": registry, "before": other}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == ["Disabled"]


@pytest.mark.parametrize("folder, installed", [("zz-dot", "True"), (".disabled/zz-dot@1_0_1", "Disabled")])
@pytest.mark.parametrize("registry, then, known", [(ZZ_DOT_REGISTERED, "reload()", True), ([], "", False)], ids=["the registry read", "the registry not read"])
def test_a_version_of_the_registry_alone_is_the_nodepack_that_an_extension_asks_for_once_the_registry_names_it(folder, installed, registry, then, known):
    version = VERSION_FOLDER % {"folder": folder, "id": "zz-dot"} + then
    asked = TRY_INSTALL % {"url": ZZ_DOT, "origin": "https://github.com/zz-owner/zz-other", "folder": "zz-other", "registry": registry, "before": version}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == ([installed] if known else [])


def test_a_nodepack_that_an_extension_asks_for_is_enabled_when_a_copy_of_its_name_is_and_a_clone_of_it_is_disabled():
    asked = TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": ".disabled/zz", "registry": [], "before": "pack('zz.pack')"}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == ["True"]


@pytest.mark.parametrize("folder, installed", [("zz.pack", "True"), (".disabled/zz.pack", "Disabled"), ("zz.pack.disabled", "Disabled")])
@pytest.mark.parametrize("registry, then", [([], ""), (ZZ_DOT_REGISTERED, "reload()")], ids=["a repository alone", "the repository of a registry nodepack"])
def test_a_copy_without_git_in_the_folder_of_the_name_is_the_nodepack_that_an_extension_asks_for(folder, installed, registry, then):
    copy = f"pack({folder!r})\n" + then
    asked = TRY_INSTALL % {"url": ZZ_DOT, "origin": "https://github.com/zz-owner/zz-other", "folder": "zz-other", "registry": registry, "before": copy}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == [installed]


def test_a_url_of_another_host_that_ends_with_a_slash_names_no_folder_that_an_extension_asks_for():
    lab = "https://gitlab.example.invalid/zz-owner/zz-lab/"
    asked = TRY_INSTALL % {"url": lab, "origin": "https://github.com/zz-owner/zz-other", "folder": ".disabled/zz-other", "registry": [], "before": ""}
    assert _run_child(test_invalid_installation.PRELUDE + asked) == []


@pytest.mark.parametrize("registry", [[], [registry_entry("zz-dot", ZZ_DOT)]], ids=["a repository alone", "the repository of a registry nodepack"])
def test_a_nodepack_that_an_extension_asks_for_is_not_found_after_its_folder_was_removed_by_hand(registry):
    removed = "reload()\nimport shutil\nshutil.rmtree(nodes / 'zz.pack')"
    assert _run_child(test_invalid_installation.PRELUDE + TRY_INSTALL % {"url": ZZ_DOT, "origin": ZZ_DOT, "folder": "zz.pack", "registry": registry, "before": removed}) == []


ZZ_LAB = "https://gitlab.example.invalid/zz-owner/zz-lab.git"


def test_a_restore_clones_a_repository_of_another_host_into_the_folder_of_its_name():
    assert _run_child(test_invalid_installation.PRELUDE + CLONES + f'''
NODE_LIST[:] = []
REGISTRY[:] = []
core.repo_switch_commit = lambda path, commit_hash: False
core.manager_util.restore_pip_snapshot = lambda *args: []
reload()
snapshot_path = pathlib.Path(tmp) / 'snapshot.json'
snapshot_path.write_text(json.dumps({{'cnr_custom_nodes': {{}}, 'file_custom_nodes': [],
                                      'git_custom_nodes': {{{ZZ_LAB!r}: {{'hash': '0123456789abcdef0123456789abcdef01234567', 'disabled': False}}}}}}))
asyncio.run(core.restore_snapshot(str(snapshot_path)))
emit({{'clones': clones, 'folders': listing()}})
''') == {"clones": [[ZZ_LAB, "zz-lab"]], "folders": ["zz-lab"]}


def test_the_result_of_an_update_of_a_clone_of_another_host_is_titled_by_its_name():
    assert _run_child(test_invalid_installation.PRELUDE + THROUGH_THE_QUEUE + f'''
NODE_LIST[:] = []
REGISTRY[:] = []
pack('zz-lab', git_url={ZZ_LAB!r})
reload()
manager.unified_update = lambda node_id, version_spec=None, **kwargs: core.ManagedResult('update').with_ver('unknown')
task_queue.put(('update-main', ('the row', 'zz-lab', 'unknown')))
emit(run_the_queue()['the row']['title'])
''') == "zz-lab"


@pytest.mark.parametrize("installed", ["zz_file.py", "zz_file.py.disabled", None], ids=["the file", "the file, disabled", "no file"])
def test_a_nodepack_of_a_file_that_an_extension_asks_for_is_not_taken_for_a_clone(installed):
    assert _run_child(test_invalid_installation.PRELUDE + f'''
NODE_LIST[:] = [{{'author': 'zz-owner', 'title': 'ZZ File', 'id': 'zz-file', 'reference': {RAW_FILE!r}, 'files': [{RAW_FILE!r}], 'install_type': 'copy', 'description': ''}}]
REGISTRY[:] = []
if {installed!r}:
    (nodes / {installed!r}).write_text('NODE_CLASS_MAPPINGS = {{}}\\n')
reload()
sent = []
confirm = server_function('_confirm_try_install', core=core, logging=logging, manager_util=core.manager_util,
                          PromptServer=SimpleNamespace(instance=SimpleNamespace(send_sync=lambda event, data: sent.append(data['target']['installed']))))
asyncio.run(confirm('zz-extension', {RAW_FILE!r}, 'zz needs it'))
emit(sent)
''') == []


SNAPSHOT = '''
NODE_LIST[:] = []
REGISTRY[:] = %(registry)r
core.repo_switch_commit = lambda path, commit_hash: False
core.manager_util.restore_pip_snapshot = lambda *args: []
reload()
snapshot_path = pathlib.Path(tmp) / 'snapshot.json'
snapshot_path.write_text(json.dumps({'cnr_custom_nodes': {}, 'file_custom_nodes': [],
                                     'git_custom_nodes': {%(origin)r: {'hash': '0123456789abcdef0123456789abcdef01234567', 'disabled': False}}}))
'''
RESTORE_ONLY = CLONES + SNAPSHOT + '''
asyncio.run(core.restore_snapshot(str(snapshot_path)))
emit({'clones': clones, 'folders': listing()})
'''
PROXIED = "https://proxy.example.invalid/https://github.com/zz-owner/zz-mono"


@pytest.mark.parametrize("origin", ["github.com:zz-owner/zz-mono.git", "git@github.com:zz-owner/zz-mono.git", f"{ZZ_MONO}.git"],
                         ids=["host:path", "user@host:path", "with .git"])
def test_a_restore_clones_a_url_of_github_at_its_address_however_the_snapshot_writes_it(origin):
    assert _run_child(test_invalid_installation.PRELUDE + RESTORE_ONLY % {"registry": [], "origin": origin}) == {
        "clones": [[ZZ_MONO, "zz-mono"]], "folders": ["zz-mono"]}


@pytest.mark.parametrize("registry, folder", [([], "zz-mono"), ([ROOT], "zz-root")], ids=["another repository", "the repository of a registry nodepack"])
def test_a_restore_clones_an_origin_behind_a_proxy_through_the_proxy(registry, folder):
    assert _run_child(test_invalid_installation.PRELUDE + RESTORE_ONLY % {"registry": registry, "origin": PROXIED}) == {
        "clones": [[PROXIED, folder]], "folders": [folder]}


WRITTEN = '''
import contextlib, io
written = io.StringIO()
logging.getLogger().addHandler(logging.StreamHandler(written))
clones = []
'''
RESTORE_AND_WHAT_IS_WRITTEN = SNAPSHOT + WRITTEN + '''
clone_stand_in(fails=%(fails)r, cloned=clones)
with contextlib.redirect_stdout(written):
    asyncio.run(core.restore_snapshot(str(snapshot_path)))
emit({'clones': clones, 'written': [line for line in written.getvalue().splitlines() if %(host)r in line]})
'''
LAB_WITH_A_LOGIN = "https://zz-user:zz-pass@gitlab.example.invalid/zz-owner/zz-lab.git"
GIST_WITH_A_LOGIN = "https://zz-user:zz-pass@gist.github.com/zz-owner/0123abcd.git"


@pytest.mark.parametrize("origin, host, folder", [(LAB_WITH_A_LOGIN, "gitlab.example.invalid", "zz-lab"), (GIST_WITH_A_LOGIN, "gist.github.com", "0123abcd")],
                         ids=["another host", "a gist"])
@pytest.mark.parametrize("fails", [False, True], ids=["cloned", "the clone fails"])
def test_a_restore_clones_a_url_with_a_user_and_a_password_as_written_and_writes_its_address_without_them(origin, host, folder, fails):
    address = origin.replace("zz-user:zz-pass@", "")
    assert _run_child(test_invalid_installation.PRELUDE + RESTORE_AND_WHAT_IS_WRITTEN % {"registry": [], "origin": origin, "fails": fails, "host": host}) == {
        "clones": [[origin, folder]],
        "written": [f"Download: git clone '{address}'"] + ([f"Install(git-clone) error[2]: {address} / the remote end hung up unexpectedly"] if fails else [])}


CLONE_AND_WHAT_IS_WRITTEN = WRITTEN + '''
reload()
core.manager_funcs.run_script = lambda cmd, *args, **kwargs: 1
clone_stand_in(fails=%(clone_fails)r, cloned=clones)
if %(script_fails)r:
    del manager.execute_install_script
    (nodes / 'zz-lab').mkdir()
    (nodes / 'zz-lab/install.py').write_text('')
with contextlib.redirect_stdout(written):
    result = manager.repo_install(%(url)r, str(nodes / 'zz-lab'))
emit({'clones': clones, 'said': result.msg, 'written': [line for line in written.getvalue().splitlines() if 'gitlab.example.invalid' in line]})
'''
LAB = "https://gitlab.example.invalid/zz-owner/zz-lab.git"
DOWNLOAD = f"Download: git clone '{LAB}'"


@pytest.mark.parametrize("url, clone_fails, script_fails, cloned, said, written", [
    ("https://zz-user:zz-pass@gitlab.example.invalid/zz-owner/zz-comfyui-manager", False, False, False,
     "ignored: installing 'https://gitlab.example.invalid/zz-owner/zz-comfyui-manager'", []),
    ("https://zz-user:zz-pass@[gitlab.example.invalid/zz-owner/zz-lab", False, False, False,
     "Invalid git url: https://[gitlab.example.invalid/zz-owner/zz-lab", []),
    (LAB_WITH_A_LOGIN, True, False, True, f"Install(git-clone) error[2]: {LAB} / the remote end hung up unexpectedly", [DOWNLOAD]),
    (LAB_WITH_A_LOGIN, False, True, True, f"Failed to execute install script: {LAB}", [DOWNLOAD, f"install script failed: {LAB}"]),
], ids=["the Manager itself", "no git url", "the clone fails", "the install script fails"])
def test_a_clone_that_does_not_go_through_says_why_with_the_address_without_its_user_and_password(url, clone_fails, script_fails, cloned, said, written):
    assert _run_child(test_invalid_installation.PRELUDE + CLONE_AND_WHAT_IS_WRITTEN % {
        "url": url, "clone_fails": clone_fails, "script_fails": script_fails}) == {
        "clones": [[url, "zz-lab"]] if cloned else [], "said": said, "written": written}


def test_install_via_git_url_of_a_url_behind_a_proxy_clones_through_the_proxy_also_as_a_registry_nodepack():
    assert _run_child(test_invalid_installation.PRELUDE + PASTE + f'''
REGISTRY[:] = {[ROOT]!r}
reload()
status = paste({PROXIED!r})
emit({{'status': status, 'scheduled': carry_out(), 'clones': clones, 'listed': listed()}})
''') == {"status": 200, "scheduled": [["zz-root", "install"]], "clones": [[PROXIED, "zz-root"]], "listed": {"nightly": {"zz-root": "zz-root"}, "unknown": {}}}


MAPPINGS = '''
from aiohttp import web
NODE_LIST[:] = [{'author': 'zz-owner', 'title': 'ZZ Dotgit', 'reference': DOTGIT, 'files': [DOTGIT], 'install_type': 'git-clone', 'description': ''}]
REGISTRY[:] = []
node_map = {DOTGIT: [['ZZDotgitNode'], {'title_aux': 'ZZ Dotgit'}], 'https://github.com/zz-owner/zz-other': [['ZZOtherNode'], {'title_aux': 'ZZ Other'}]}
async def get_data_by_mode(mode, filename, channel_url=None):
    return dict(node_map) if filename == 'extension-node-map.json' else {'custom_nodes': [dict(item) for item in NODE_LIST]}
core.get_data_by_mode = get_data_by_mode
rows = sorted(asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')))
mappings = server_function('fetch_customnode_mappings', core=core, web=web, re=__import__('re'), nodes=SimpleNamespace(NODE_CLASS_MAPPINGS={}))
response = asyncio.run(mappings(SimpleNamespace(rel_url=SimpleNamespace(query={'mode': 'cache'}))))
emit({'rows': rows, 'ids': {k: v[1].get('id') for k, v in json.loads(response.text).items()}})
'''


def test_the_mapping_of_an_entry_written_with_git_names_the_row_of_the_entry():
    assert _run_child(test_invalid_installation.PRELUDE + f"DOTGIT = {DOTGIT!r}\n" + MAPPINGS) == {
        "rows": ["zz-dotgit"], "ids": {DOTGIT: "zz-dotgit", "https://github.com/zz-owner/zz-other": "zz-other"}}


def test_the_page_shows_the_nodes_of_an_entry_written_with_git(page):  # noqa: F811
    row = dict(page_row("ZZ Dotgit"), id="zz-dotgit", repository=DOTGIT, files=[DOTGIT])
    found = page.evaluate("""async ({module, row, url}) => {
        server['/customnode/getlist'].node_packs = {'zz-dotgit': row};
        server['/customnode/getmappings'] = {[url]: [['ZZDotgitNode'], {title_aux: 'ZZ Dotgit', id: 'zz-dotgit'}]};
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
        await new Promise(resolve => setTimeout(resolve, 500));
        return CustomNodesManager.instance.custom_nodes['zz-dotgit'].nodes;
    }""", {"module": EXTENSION + "custom-nodes-manager.js", "row": row, "url": DOTGIT})
    assert found == 1
    assert page.errors == []
