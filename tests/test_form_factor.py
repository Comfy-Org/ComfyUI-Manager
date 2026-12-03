"""Form factor the CNR client reports to the registry."""

import asyncio

import pytest

from _install_flags_testutil import import_context


@pytest.fixture
def cnr_utils():
    import_context()
    from comfyui_manager.common import cnr_utils

    return cnr_utils


@pytest.mark.parametrize(
    ('system', 'desktop', 'expected'),
    [
        ('Windows', True, 'desktop-win'),
        ('Darwin', True, 'desktop-mac'),
        ('Linux', True, 'desktop-linux'),
        ('FreeBSD', True, 'other'),
        ('Windows', False, 'git-windows'),
        ('Darwin', False, 'git-mac'),
        ('Linux', False, 'git-linux'),
        ('FreeBSD', False, 'other'),
    ],
)
def test_form_factor(cnr_utils, monkeypatch, system, desktop, expected):
    monkeypatch.setattr(cnr_utils.platform, 'system', lambda: system)
    if desktop:
        monkeypatch.setenv('__COMFYUI_DESKTOP_VERSION__', '1.0.0')
    else:
        monkeypatch.delenv('__COMFYUI_DESKTOP_VERSION__', raising=False)

    assert cnr_utils.get_form_factor() == expected


def test_the_registry_request_carries_the_form_factor(cnr_utils, monkeypatch):
    from comfyui_manager.glob import manager_core
    asked = []

    async def get_data_with_cache(uri, **kwargs):
        asked.append(uri)
        return {'nodes': [], 'totalPages': 1}

    monkeypatch.setattr(cnr_utils.manager_util, 'get_data_with_cache', get_data_with_cache)
    monkeypatch.setattr(cnr_utils.manager_util, 'save_to_cache', lambda uri, data: None)
    monkeypatch.setattr(manager_core, 'get_config', lambda: {})
    monkeypatch.setattr(cnr_utils.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr(cnr_utils.platform, 'system', lambda: 'Linux')
    monkeypatch.setenv('__COMFYUI_DESKTOP_VERSION__', '1.0.0')

    asyncio.run(cnr_utils._get_cnr_data(cache_mode=False))

    assert [uri.partition('&form_factor=')[2] for uri in asked] == ['desktop-linux']
