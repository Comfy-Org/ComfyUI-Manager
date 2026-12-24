import asyncio

import pytest

from test_invalid_installation import BAR_URL, core, custom_nodes, git_clone_stand_in, listing, registry_api, reload  # noqa: F401 -- fixtures
from test_nightly_install_address import LEGACY, a_request, queue, registry, run_the_queue  # noqa: F401 -- fixtures

pytestmark = LEGACY

REGISTRY_VERSION = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1'}
NIGHTLY = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'nightly'}
UNKNOWN = {'id': None, 'version': 'unknown', 'selected_version': 'unknown', 'files': [BAR_URL]}
NOT_LISTED = {'id': None, 'version': 'unknown', 'selected_version': 'unknown', 'files': ['https://github.com/example/not-listed']}
SECURITY_ERROR = 'A security error has occurred. Please check the terminal logs'


def levels(*allowed):
    return lambda level: level in (*allowed, 'low')


def press_install(queue, body, operation='install', allowed_levels=('middle', 'middle+', 'high+')):  # noqa: F811
    queue['is_allowed_security_level'] = levels(*allowed_levels)
    response = asyncio.run(queue['_queue_node_install'](a_request(**body), operation))
    return (response.status, response.text, getattr(response, 'setting', None)), [[kind, list(item)] for kind, item in queue['temp_queue_batch']]


def test_an_install_without_a_selected_version_is_queued_as_the_latest(queue):  # noqa: F811
    assert press_install(queue, {'id': 'comfyui-foo', 'version': '1.0.1'}) == (
        (200, None, None), [['install', ['the row', 'comfyui-foo@latest', 'default', 'cache', None, None]]])


@pytest.mark.parametrize('selected_version', ['1.0.1', None])
def test_an_enable_of_a_nodepack_that_is_not_disabled_is_queued_with_the_version_it_names(queue, selected_version):  # noqa: F811
    body = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': selected_version, 'skip_post_install': True}

    assert press_install(queue, body) == (
        (200, None, None), [['install', ['the row', f'comfyui-foo@{selected_version}', 'default', 'cache', True, None]]])


def test_a_reinstall_runs_the_post_install_whatever_the_request_says(queue):  # noqa: F811
    body = {'id': 'comfyui-foo', 'version': '1.0.1', 'skip_post_install': True}

    assert press_install(queue, body, 'reinstall') == (
        (200, None, None), [['reinstall', ['the row', 'comfyui-foo@latest', 'default', 'cache', False, None]]])


def git_url_install_turned_off(core):  # noqa: F811
    core.get_config()['allow_git_url_install'] = False


REFUSALS = {
    'a registry version at a level that allows no install': (REGISTRY_VERSION, (), None, (403, SECURITY_ERROR, 'security_level')),
    'a nightly at a level that allows a registry version alone': (NIGHTLY, ('middle',), None, (403, SECURITY_ERROR, 'security_level')),
    'a nodepack of a channel at such a level': (UNKNOWN, ('middle',), None, (403, SECURITY_ERROR, 'security_level')),
    'a repository that no list has, with its installs turned off': (
        NOT_LISTED, ('middle', 'middle+', 'high+'), git_url_install_turned_off, (404, SECURITY_ERROR, 'allow_git_url_install')),
    'a pip package that no list has': ({**UNKNOWN, 'pip': ['not-listed']}, ('middle', 'middle+', 'high+'), None,
                                       (404, SECURITY_ERROR, 'security_level')),
    'a registry version that is selected as unknown': ({**REGISTRY_VERSION, 'selected_version': 'unknown'}, ('middle', 'middle+'), None,
                                                       (400, 'Invalid installation request', None)),
    'a nightly that the nodepack does not provide': ({**NIGHTLY, 'id': 'zz-nowhere'}, ('middle', 'middle+'), None,
                                                     (404, "Following nodepack doesn't provide `nightly` version: zz-nowhere", None)),
}


@pytest.mark.parametrize('refusal', REFUSALS)
def test_an_install_that_is_refused_is_answered_with_the_reason_and_queues_nothing(core, queue, refusal):  # noqa: F811
    body, allowed_levels, prepare, answer = REFUSALS[refusal]
    if prepare is not None:
        prepare(core)

    assert press_install(queue, body, allowed_levels=allowed_levels) == (answer, [])


def install(monkeypatch, core, custom_nodes, queue, body, worker_levels=('middle', 'middle+')):  # noqa: F811
    registry_api(monkeypatch, core)
    git_clone_stand_in(monkeypatch, core)
    reload(core)
    assert press_install(queue, body)[0] == (200, None, None)
    queue['is_allowed_security_level'] = levels(*worker_levels)
    return run_the_queue(queue)['the row'], listing(custom_nodes)


NOT_A_VERSION_OF_BAR = {'id': 'ComfyUI-Bar', 'version': '1.0.1', 'selected_version': 'not@a-version'}


@pytest.mark.parametrize('body, level, installed', [
    (REGISTRY_VERSION, 'middle', 'comfyui-foo'), (NIGHTLY, 'middle+', 'comfyui-foo'), (UNKNOWN, 'middle+', 'ComfyUI-Bar'),
    (NOT_A_VERSION_OF_BAR, 'middle+', 'ComfyUI-Bar'),
], ids=['a registry version', 'a nightly', 'a nodepack of a channel', 'a nodepack of a channel that is named as a registry version'])
def test_the_worker_holds_an_install_to_the_level_of_the_version_it_resolves(core, custom_nodes, queue, monkeypatch, body, level, installed):  # noqa: F811
    other = {'middle': 'middle+', 'middle+': 'middle'}[level]

    assert install(monkeypatch, core, custom_nodes, queue, body, worker_levels=(other,)) == ('Installation blocked by security policy', [])
    queue['temp_queue_batch'].clear()
    assert install(monkeypatch, core, custom_nodes, queue, body, worker_levels=(level,)) == ('success', [installed])


def test_the_latest_version_of_a_nodepack_that_the_registry_does_not_have_cannot_be_resolved(core, custom_nodes, queue, monkeypatch, caplog):  # noqa: F811
    reason = "Cannot resolve install target: 'zz-nowhere@latest'"

    assert install(monkeypatch, core, custom_nodes, queue, {'id': 'zz-nowhere', 'version': '1.0.1'}) == (reason, [])
    assert reason in caplog.messages
