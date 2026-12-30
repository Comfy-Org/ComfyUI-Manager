"""Nunchaku's known former repository addresses still identify the same pack."""

from test_install_flags_config import _run_child
from test_invalid_installation import PRELUDE


OLD = 'https://github.com/nunchaku-tech/ComfyUI-nunchaku'
INTERMEDIATE = 'https://github.com/nunchaku-ai/ComfyUI-nunchaku'
CURRENT = 'https://github.com/nunchux-ai/ComfyUI-nunchaku'
UNRELATED = 'https://github.com/example/Other-Pack'
ALIASES = [OLD, INTERMEDIATE, CURRENT]


def test_old_and_new_addresses_identify_the_registry_pack_and_keep_one_install_url():
    result = _run_child(PRELUDE + f'''
ALIASES = {ALIASES!r}
CURRENT = {CURRENT!r}
UNRELATED = {UNRELATED!r}
CNR_ID = 'ComfyUI-nunchaku'

def registered(id, repository):
    return {{'id': id, 'name': id, 'repository': repository, 'publisher': {{'name': 'example'}},
             'description': '', 'latest_version': {{'version': '1.0.1'}}}}

def listed(title, repository):
    return {{'title': title, 'author': 'example', 'reference': repository, 'files': [repository],
             'install_type': 'git-clone', 'description': ''}}

# A user may already have the old remote in a folder with a different name.
installed = pack('.disabled/renamed-local-folder', git_url=ALIASES[0])
for installed_url in ALIASES:
    (installed / '.git/config').write_text(f'[remote "origin"]\\n\\turl = {{installed_url}}\\n')
    for registry_url in ALIASES:
        for list_url in ALIASES:
            REGISTRY[:] = [registered(CNR_ID, registry_url), registered('other-pack', UNRELATED)]
            NODE_LIST[:] = [listed(CNR_ID, list_url), listed('other-pack', UNRELATED)]
            rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
            assert manager.get_cnr_by_repo(UNRELATED)['id'] == 'other-pack'
            assert manager.get_cnr_by_repo('https://github.com/unrelated/ComfyUI-nunchaku') is None
            for address in ALIASES:
                assert manager.get_cnr_by_repo(address)['id'] == CNR_ID
            row = rows[CNR_ID]
            assert row['files'] == [CURRENT]
            assert row['reference'] == CURRENT
            assert row['repository'] == CURRENT
            assert row['state'] == 'disabled'
            assert row['version'] == 'nightly'
            assert manager.cnr_map[CNR_ID]['latest_version']['version'] == '1.0.1'
            assert asyncio.run(manager.get_git_install_url(CNR_ID, 'nightly', core.DEFAULT_CHANNEL, 'cache')) == CURRENT
            mapped = core.map_to_unified_keys({{list_url: [['NunchakuFluxDiTLoader'], {{}}],
                                              UNRELATED: [['OtherNode'], {{}}]}})
            assert set(mapped) == {{CNR_ID, 'other-pack'}}
            for caller in ALIASES:
                target = core.lookup_customnode_by_url({{'custom_nodes': NODE_LIST}}, caller)
                assert target['installed'] == 'Disabled'
                assert target['files'] == [CURRENT]
            assert core.lookup_customnode_by_url({{'custom_nodes': NODE_LIST}}, UNRELATED) is None
emit(True)
''')
    assert result is True


def test_stats_are_available_across_mixed_cache_versions():
    result = _run_child(PRELUDE + f'''
ALIASES = {ALIASES!r}
UNRELATED = {UNRELATED!r}
summary = {{'stars': 2936, 'last_update': '2026-09-06 23:20:46', 'author_account_age_days': 700}}
for list_url in ALIASES:
    for stats_url in ALIASES:
        rows = {{'nunchaku': {{'reference': list_url}}, 'other': {{'reference': UNRELATED}}}}
        core.populate_github_stats(rows, {{stats_url: summary}})
        assert rows['nunchaku']['stars'] == 2936
        assert rows['nunchaku']['last_update'] == summary['last_update']
        assert rows['nunchaku']['trust'] is True
        assert rows['other']['stars'] == -1
        assert rows['other']['last_update'] == -1
        assert rows['other']['trust'] is False
rows = {{'old': {{'reference': ALIASES[0]}}, 'current': {{'reference': ALIASES[-1]}}}}
core.populate_github_stats(rows, {{ALIASES[0]: dict(summary, stars=10), ALIASES[-1]: dict(summary, stars=20)}})
assert rows['old']['stars'] == 10
assert rows['current']['stars'] == 20
emit(True)
''')
    assert result is True


def test_without_registry_data_the_mapping_uses_the_canonical_repository():
    result = _run_child(PRELUDE + f'''
ALIASES = {ALIASES!r}
CURRENT = {CURRENT!r}
UNRELATED = {UNRELATED!r}

manager.cnr_map = {{}}
manager.repo_cnr_map = {{}}
for list_url in ALIASES:
    mapped = core.map_to_unified_keys({{list_url: [['NunchakuFluxDiTLoader'], {{}}],
                                        UNRELATED: [['OtherNode'], {{}}]}})
    assert set(mapped) == {{CURRENT, UNRELATED}}, mapped
    assert mapped[CURRENT][1]['id'] == 'ComfyUI-nunchaku'
    assert mapped[UNRELATED][1]['id'] == 'Other-Pack'
emit(True)
''')
    assert result is True


def test_a_registry_entry_with_a_former_address_in_another_form_uses_the_current_repository():
    result = _run_child(PRELUDE + f'''
ALIASES = {ALIASES!r}
CURRENT = {CURRENT!r}
CNR_ID = 'ComfyUI-nunchaku'

def registered(repository):
    return {{'id': CNR_ID, 'name': CNR_ID, 'repository': repository, 'publisher': {{'name': 'example'}},
             'description': '', 'latest_version': {{'version': '1.0.1'}}}}

def listed(repository):
    return {{'title': CNR_ID, 'author': 'example', 'reference': repository, 'files': [repository],
             'install_type': 'git-clone', 'description': ''}}

former_forms = [ALIASES[0] + '.git', ALIASES[0] + '/', 'git@github.com:nunchaku-ai/ComfyUI-nunchaku.git',
                'git@github.com:nunchaku-tech/ComfyUI-nunchaku']
for registry_url in former_forms:
    REGISTRY[:] = [registered(registry_url)]
    NODE_LIST[:] = [listed(CURRENT)]
    rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
    assert manager.cnr_map[CNR_ID]['repository'] == CURRENT, registry_url
    assert asyncio.run(manager.get_git_install_url(CNR_ID, 'nightly', core.DEFAULT_CHANNEL, 'cache')) == CURRENT
emit(True)
''')
    assert result is True
