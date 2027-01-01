import pytest

from test_invalid_installation import run

UNINSTALL = '''
import io

def uninstall(name):
    out = io.StringIO()
    cm_cli_function('uninstall_node', {
        'unified_manager': manager,
        'print': lambda *objects, **kwargs: core.print(*objects, file=out, **kwargs)})(name)
    emit({'said': out.getvalue().split(), 'left': listing()})
'''


@pytest.mark.parametrize('typed', ['ComfyUI-Foo', 'COMFYUI-FOO', 'ComfyUI-Foo@1.0.1', 'comfyui-foo'])
def test_uninstall_removes_a_registry_nodepack_named_in_another_letter_case(typed):
    data = run(UNINSTALL + f'''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
pack('comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
reload()
uninstall({typed!r})
''')

    assert data['left'] == ['comfyui-baz']
    assert data['said'] == ['[UNINSTALLED]', 'comfyui-foo']


def test_uninstall_by_the_name_of_its_folder_removes_a_git_nodepack_whose_name_the_registry_has_in_another_letter_case():
    data = run(UNINSTALL + '''
pack('ComfyUI-Baz', git_url='https://github.com/someone/ComfyUI-Baz')
reload()
uninstall('ComfyUI-Baz')
''')

    assert data['left'] == []
    assert data['said'] == ['[UNINSTALLED]', 'ComfyUI-Baz']


def test_uninstall_of_a_name_that_nothing_is_installed_under_says_so_in_any_letter_case():
    data = run(UNINSTALL + '''
pack('comfyui-baz', 'comfyui-baz', version='2.0.0', tracking=True)
reload()
uninstall('ComfyUI-Foo')
''')

    assert data['left'] == ['comfyui-baz']
    assert data['said'][:3] == ['[', 'SKIPPED', ']:']
    assert data['said'][-2:] == ['Not', 'installed']


def test_uninstall_at_unknown_leaves_the_registry_nodepack_whose_id_is_that_name_in_another_letter_case():
    data = run(UNINSTALL + '''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
uninstall('ComfyUI-Foo@unknown')
''')

    assert data['left'] == ['comfyui-foo']
    assert data['said'][-2:] == ['Not', 'installed']
