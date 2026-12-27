import os

from test_install_flags_config import _run_child


PRELUDE = '''
md = manager_core.manager_downloader
manager_core.comfy_path = tmp

class FakeDownload:
    is_active = is_waiting = has_failed = False
    is_complete = True

class FakeAria2:
    def __init__(self, model_dir):
        self.model_dir, self.added = model_dir, []

    def get_downloads(self):
        return []

    def add(self, url, options):
        self.added.append(dict(options))
        open(os.path.join(self.model_dir, options['out']), 'wb').close()
        return [FakeDownload()]

def dir_given_to_aria2(model_dir):
    md.aria2 = FakeAria2(model_dir)
    os.makedirs(model_dir, exist_ok=True)
    md.download_url('https://huggingface.co/x/y.safetensors', model_dir, 'y.safetensors')
    return md.aria2.added[0]['dir']

checkpoints = os.path.join(tmp, 'models', 'checkpoints')
custom_nodes = os.path.join(tmp, 'custom_nodes')
outside = os.path.join(tempfile.mkdtemp(), 'checkpoints')
print(json.dumps({
    'checkpoints': [checkpoints, dir_given_to_aria2(checkpoints)],
    'custom_nodes': [custom_nodes, dir_given_to_aria2(custom_nodes)],
    'outside': [outside, dir_given_to_aria2(outside)],
}))
'''


def run(setting):
    return _run_child(f"os.environ['COMFYUI_MANAGER_ARIA2_SAME_PATHS'] = {setting!r}\n" + PRELUDE)


def test_by_default_aria2_gets_the_comfyui_folder_as_its_root():
    for setting in ('', 'false'):
        data = run(setting)
        assert data['checkpoints'][1] == os.sep + os.path.join('models', 'checkpoints')
        assert data['custom_nodes'][1] == os.sep + 'custom_nodes'
        assert data['outside'][1] == data['outside'][0]


def test_with_same_paths_aria2_gets_each_folder_as_it_is():
    data = run('true')
    for local, given in data.values():
        assert given == local
