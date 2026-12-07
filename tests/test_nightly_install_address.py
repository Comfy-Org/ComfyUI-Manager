from test_flagged_nodepack_policy import run

LISTED = 'https://github.com/owner/zz-listed'
OF_THE_REGISTRY = 'https://git.example.invalid/grp/zz-reg'


def nightly_addresses(list_first):
    return run('''
manager.reload = AsyncMock()
core.flag_invalid_installation = lambda *a, **k: None

async def channel(mode, filename, channel_url=None):
    return {'custom_nodes': [{'id': 'zz-listed', 'title': 'zz-listed', 'author': 'a', 'install_type': 'git-clone', 'description': '',
                              'reference': %(listed)r, 'files': [%(listed)r]}]}

core.get_data_by_mode = channel
for pack, repository in (('zz-norepo', ''), ('zz-reg', %(of_the_registry)r)):
    manager.cnr_map[pack] = {'id': pack, 'name': pack, 'repository': repository, 'publisher': {'name': 'p'}, 'latest_version': {'version': '1.0.0'}}

async def addresses():
    if %(list_first)r:
        await core.get_unified_total_nodes('default', 'cache')
    found = {}
    for pack in ('zz-listed', 'zz-reg', 'zz-norepo', 'zz-nowhere'):
        try:
            found[pack] = await manager.get_git_install_url(pack, 'nightly', 'default', 'cache')
        except LookupError as e:
            found[pack] = 'LookupError: ' + str(e)
    return found

print(json.dumps(asyncio.run(addresses())))
''' % {'listed': LISTED, 'of_the_registry': OF_THE_REGISTRY, 'list_first': list_first})


FOUND = {'zz-listed': LISTED, 'zz-reg': OF_THE_REGISTRY,
         'zz-norepo': "LookupError: Node 'zz-norepo@nightly' not found in [default, cache]",
         'zz-nowhere': "LookupError: Node 'zz-nowhere@nightly' not found in [default, cache]"}


def test_nightly_of_a_nodepack_without_a_repository_has_no_address():
    assert nightly_addresses(list_first=False) == FOUND


def test_nightly_addresses_are_the_same_after_the_list_of_the_page_is_made():
    assert nightly_addresses(list_first=True) == FOUND
