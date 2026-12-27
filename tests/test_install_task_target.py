import pytest

from _install_flags_testutil import _import_real
from legacy_html_testutil import generated_models
from test_invalid_installation import (BAR_URL, core, custom_nodes, listing,  # noqa: F401 -- fixtures
                                      registry_api, reload, run_glob_worker)

pytestmark = pytest.mark.parametrize('core', ['glob'], indirect=True)

REGISTRY_VERSION = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1'}
LATEST = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'latest'}
NIGHTLY = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'nightly'}
UNKNOWN = {'id': 'ComfyUI-Bar', 'version': 'unknown', 'selected_version': 'unknown'}
NOT_A_VERSION_OF_BAR = {'id': 'ComfyUI-Bar', 'version': '1.0.1', 'selected_version': 'not@a-version'}
SCHEDULED = {'a registry version': ('comfyui-foo', '1.0.1'), 'the latest version': ('comfyui-foo', '1.0.1'), 'a nightly': ('comfyui-foo', 'nightly'),
             'a nodepack of a channel': ('ComfyUI-Bar', 'unknown'), 'a nodepack of a channel that is named as a registry version': ('ComfyUI-Bar', 'unknown')}
TASKS = {'a registry version': REGISTRY_VERSION, 'the latest version': LATEST, 'a nightly': NIGHTLY, 'a nodepack of a channel': UNKNOWN,
         'a nodepack of a channel that is named as a registry version': NOT_A_VERSION_OF_BAR}


def install(monkeypatch, core, custom_nodes, params, allowed_levels=('middle', 'middle+'), kind='install'):  # noqa: F811
    registry_api(monkeypatch, core)
    reload(core)
    task = generated_models(monkeypatch).QueueTaskItem.model_validate({
        'ui_id': 'ui', 'client_id': 'client', 'kind': kind, 'params': {'mode': 'cache', 'channel': 'default', **params}})
    [(_, message, status)] = run_glob_worker(monkeypatch, core, task, allowed_levels=allowed_levels)
    return (message, status), _import_real('comfyui_manager.common.reserved_actions').view(), listing(custom_nodes)


@pytest.mark.parametrize('task', TASKS)
def test_an_install_task_schedules_the_install_of_the_nodepack_it_names(core, custom_nodes, monkeypatch, task):  # noqa: F811
    key, version = SCHEDULED[task]

    assert install(monkeypatch, core, custom_nodes, TASKS[task]) == (('success', 'success'), {key: {'kind': 'install', 'version': version}}, [])


def test_the_latest_version_is_the_one_the_registry_list_has(core, custom_nodes, monkeypatch):  # noqa: F811
    install(monkeypatch, core, custom_nodes, LATEST)

    assert core.cnr_utils.requests.get.call_args.args[0].rsplit('/', 1)[1] == 'install?version=1.0.1'


@pytest.mark.parametrize('kind', ['install', 'reinstall'])
def test_the_latest_version_of_a_nodepack_that_the_registry_does_not_have_cannot_be_resolved(core, custom_nodes, monkeypatch, caplog, kind):  # noqa: F811
    reason = "Cannot resolve install target: 'zz-nowhere@latest'"

    assert install(monkeypatch, core, custom_nodes, {**LATEST, 'id': 'zz-nowhere'}, kind=kind) == ((reason, 'error'), {}, [])
    assert reason in caplog.messages


@pytest.mark.parametrize('task, level', [('a registry version', 'middle'), ('the latest version', 'middle'),
                                         ('a nightly', 'middle+'), ('a nodepack of a channel', 'middle+'),
                                         ('a nodepack of a channel that is named as a registry version', 'middle+')])
@pytest.mark.parametrize('kind', ['install', 'reinstall'])
def test_an_install_task_is_held_to_the_level_of_its_version(core, custom_nodes, monkeypatch, task, level, kind):  # noqa: F811
    other = {'middle': 'middle+', 'middle+': 'middle'}[level]
    key, version = SCHEDULED[task]

    assert install(monkeypatch, core, custom_nodes, TASKS[task], allowed_levels=(other,), kind=kind) == (('failed', 'error'), {}, [])
    assert install(monkeypatch, core, custom_nodes, TASKS[task], allowed_levels=(level,), kind=kind) == (
        ('success', 'success'), {key: {'kind': kind, 'version': version}}, [])


def test_a_task_that_cannot_be_resolved_is_answered_so_at_a_level_that_allows_no_install(core, custom_nodes, monkeypatch):  # noqa: F811
    assert install(monkeypatch, core, custom_nodes, {**LATEST, 'id': 'zz-nowhere'}, allowed_levels=()) == (
        ("Cannot resolve install target: 'zz-nowhere@latest'", 'error'), {}, [])
