import pytest

from legacy_html_testutil import generated_models
from test_invalid_installation import (BAR_URL, core, custom_nodes, git_clone_stand_in, listing,  # noqa: F401 -- fixtures
                                      registry_api, reload, run_glob_worker)

pytestmark = pytest.mark.parametrize('core', ['glob'], indirect=True)

REGISTRY_VERSION = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1'}
LATEST = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'latest'}
NIGHTLY = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'nightly'}
UNKNOWN = {'id': 'ComfyUI-Bar', 'version': 'unknown', 'selected_version': 'unknown'}
INSTALLED = {'a registry version': 'comfyui-foo', 'the latest version': 'comfyui-foo', 'a nightly': 'comfyui-foo',
             'a nodepack of a channel': 'ComfyUI-Bar'}
TASKS = {'a registry version': REGISTRY_VERSION, 'the latest version': LATEST, 'a nightly': NIGHTLY, 'a nodepack of a channel': UNKNOWN}


def install(monkeypatch, core, custom_nodes, params, allowed_levels=('middle', 'middle+'), kind='install'):  # noqa: F811
    registry_api(monkeypatch, core)
    git_clone_stand_in(monkeypatch, core)
    reload(core)
    task = generated_models(monkeypatch).QueueTaskItem.model_validate({
        'ui_id': 'ui', 'client_id': 'client', 'kind': kind, 'params': {'mode': 'cache', 'channel': 'default', **params}})
    [(_, message, status)] = run_glob_worker(monkeypatch, core, task, allowed_levels=allowed_levels)
    return (message, status), listing(custom_nodes)


@pytest.mark.parametrize('task', TASKS)
def test_an_install_task_installs_the_nodepack_it_names(core, custom_nodes, monkeypatch, task):  # noqa: F811
    assert install(monkeypatch, core, custom_nodes, TASKS[task]) == (('success', 'success'), [INSTALLED[task]])


def test_the_latest_version_is_the_one_the_registry_list_has(core, custom_nodes, monkeypatch):  # noqa: F811
    install(monkeypatch, core, custom_nodes, LATEST)

    assert core.cnr_utils.requests.get.call_args.args[0].rsplit('/', 1)[1] == 'install?version=1.0.1'


@pytest.mark.parametrize('kind', ['install', 'reinstall'])
def test_the_latest_version_of_a_nodepack_that_the_registry_does_not_have_cannot_be_resolved(core, custom_nodes, monkeypatch, caplog, kind):  # noqa: F811
    reason = "Cannot resolve install target: 'zz-nowhere@latest'"

    assert install(monkeypatch, core, custom_nodes, {**LATEST, 'id': 'zz-nowhere'}, kind=kind) == ((reason, 'error'), [])
    assert reason in caplog.messages


@pytest.mark.parametrize('task, level', [('a registry version', 'middle'), ('the latest version', 'middle'),
                                         ('a nightly', 'middle+'), ('a nodepack of a channel', 'middle+')])
@pytest.mark.parametrize('kind', ['install', 'reinstall'])
def test_an_install_task_is_held_to_the_level_of_its_version(core, custom_nodes, monkeypatch, task, level, kind):  # noqa: F811
    other = {'middle': 'middle+', 'middle+': 'middle'}[level]

    assert install(monkeypatch, core, custom_nodes, TASKS[task], allowed_levels=(other,), kind=kind) == (('failed', 'error'), [])
    assert install(monkeypatch, core, custom_nodes, TASKS[task], allowed_levels=(level,), kind=kind) == (
        ('success', 'success'), [INSTALLED[task]])


def test_a_task_that_cannot_be_resolved_is_answered_so_at_a_level_that_allows_no_install(core, custom_nodes, monkeypatch):  # noqa: F811
    assert install(monkeypatch, core, custom_nodes, {**LATEST, 'id': 'zz-nowhere'}, allowed_levels=()) == (
        ("Cannot resolve install target: 'zz-nowhere@latest'", 'error'), [])
