import os

import pytest

from test_install_flags_config import _run_child

posix_folder = pytest.mark.skipif(os.name == 'nt', reason='the folder that aria2 gets is a POSIX path')


PRELUDE = '''
import time
md = manager_core.manager_downloader
manager_core.comfy_path = tmp
time.sleep = lambda seconds: None
LOCAL = os.path.join(tmp, 'models', 'checkpoints', 'y.safetensors')
TARGET = '/models/checkpoints/y.safetensors'

class FakeDownload:
    def __init__(self, statuses, local_file=None, error_message=None, target=None):
        self._statuses = list(statuses)
        self.status = self._statuses.pop(0)
        self._local_file = local_file
        self.error_message = error_message
        self.total_length = 10
        self.completed_length = 0
        self.files = [type('F', (), {'is_metadata': False, 'path': target})()] if target else []
        self._write_if_complete()

    def _write_if_complete(self):
        if self.status == 'complete' and self._local_file:
            os.makedirs(os.path.dirname(self._local_file), exist_ok=True)
            open(self._local_file, 'wb').close()

    is_active = property(lambda self: self.status == 'active')
    is_waiting = property(lambda self: self.status == 'waiting')
    has_failed = property(lambda self: self.status == 'error')
    is_complete = property(lambda self: self.status == 'complete')

    def update(self):
        if self._statuses:
            self.status = self._statuses.pop(0)
            self._write_if_complete()

class FakeAria2:
    def __init__(self, new, existing=()):
        self.new, self.existing, self.added = new, list(existing), []

    def get_downloads(self):
        return self.existing

    def add(self, url, options):
        self.added.append(dict(options))
        return [self.new]

def install(fake):
    md.aria2 = fake
    error = None
    try:
        md.download_url('https://huggingface.co/x/y.safetensors', os.path.dirname(LOCAL), 'y.safetensors')
    except Exception as e:
        error = str(e)
    print(json.dumps({'error': error, 'added': fake.added, 'status': fake.new.status, 'file': os.path.exists(LOCAL)}))
'''


def run(body):
    return _run_child(PRELUDE + body)


def test_a_download_that_aria2_fails_raises_with_its_message():
    data = run('''
install(FakeAria2(FakeDownload(['error'], error_message='Failed to make the directory /models/checkpoints, cause: Permission denied')))
''')
    assert 'Permission denied' in data['error'], data


@pytest.mark.parametrize('status', ['paused', 'removed'])
def test_a_download_that_was_stopped_with_a_part_of_the_file_there_raises(status):
    data = run(f'''
os.makedirs(os.path.dirname(LOCAL))
open(LOCAL, 'wb').close()
open(LOCAL + '.aria2', 'wb').close()
install(FakeAria2(FakeDownload(['active', {status!r}])))
''')
    assert status in data['error'], data


def test_a_file_that_aria2_saved_elsewhere_raises():
    data = run('''
install(FakeAria2(FakeDownload(['complete'])))
''')
    assert 'y.safetensors' in data['error'] and 'docs/en/use_aria2.md' in data['error'], data


@posix_folder
def test_a_queued_download_is_waited_for():
    data = run('''
install(FakeAria2(FakeDownload(['waiting', 'active', 'complete'], local_file=LOCAL)))
''')
    assert data == {'error': None, 'added': [{'dir': '/models/checkpoints', 'out': 'y.safetensors'}], 'status': 'complete', 'file': True}


@posix_folder
def test_a_failed_earlier_download_is_not_reused():
    data = run('''
install(FakeAria2(FakeDownload(['active', 'complete'], local_file=LOCAL), existing=[FakeDownload(['error'], target=TARGET)]))
''')
    assert data['error'] is None and len(data['added']) == 1, data


@posix_folder
def test_a_finished_earlier_download_whose_file_is_there_is_reused():
    data = run('''
os.makedirs(os.path.dirname(LOCAL))
open(LOCAL, 'wb').close()
install(FakeAria2(FakeDownload(['complete']), existing=[FakeDownload(['complete'], target=TARGET)]))
''')
    assert data['error'] is None and data['added'] == [], data


@posix_folder
def test_an_earlier_download_that_is_still_queued_is_waited_for():
    data = run('''
install(FakeAria2(FakeDownload(['complete']), existing=[FakeDownload(['waiting', 'active', 'complete'], local_file=LOCAL, target=TARGET)]))
''')
    assert data['error'] is None and data['added'] == [] and data['file'], data


def test_a_file_that_is_already_there_is_not_downloaded_again():
    data = run('''
os.makedirs(os.path.dirname(LOCAL))
open(LOCAL, 'wb').close()
install(FakeAria2(FakeDownload(['complete'])))
''')
    assert data['error'] is None and data['added'] == [], data


def test_a_part_that_aria2_has_a_control_file_for_is_downloaded():
    data = run('''
os.makedirs(os.path.dirname(LOCAL))
open(LOCAL, 'wb').close()
open(LOCAL + '.aria2', 'wb').close()
install(FakeAria2(FakeDownload(['complete'])))
''')
    assert data['error'] is None and len(data['added']) == 1, data


def test_a_nodepack_archive_whose_download_fails_leaves_no_file():
    data = run('''
nodes = os.path.join(tmp, 'custom_nodes')
os.makedirs(nodes)
manager_core.get_default_custom_nodes_path = lambda: nodes

class Aria2ThatFailsHalfway(FakeAria2):
    def add(self, url, options):
        for name in (options['out'], options['out'] + '.aria2'):
            open(os.path.join(nodes, name), 'wb').close()
        return super().add(url, options)

md.aria2 = Aria2ThatFailsHalfway(FakeDownload(['error'], error_message='the speed was too low'))
error = None
try:
    manager_core.UnifiedManager()._cnr_install('fixture', types.SimpleNamespace(version='1.0.0', download_url='https://example.invalid/fixture.zip'))
except Exception as e:
    error = str(e)
print(json.dumps({'error': error, 'left': os.listdir(nodes)}))
''')
    assert 'the speed was too low' in data['error'] and data['left'] == [], data
