"""
Tests for comfyui_manager.common.git_compat

Each test spawns a subprocess with/without CM_USE_PYGIT2=1 to fully isolate
backend selection.  Both backends are tested against the same local git
repository and the results are compared for behavioral parity.

Requirements:
    - Both `pygit2` and `GitPython` installed in the test venv.
    - A working `git` CLI (so GitPython backend can function).
"""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

# Path to the Python interpreter that has both pygit2 and GitPython
PYTHON = sys.executable

# The git_compat module lives here
COMPAT_DIR = os.path.join(os.path.dirname(__file__), '..', 'comfyui_manager', 'common')
COMPAT_DIR = os.path.abspath(COMPAT_DIR)


def _run_snippet(snippet: str, repo_path: str, *, use_pygit2: bool) -> dict:
    """Run a Python snippet in a subprocess and return JSON output.

    The snippet must print a single JSON line to stdout.
    """
    env = os.environ.copy()
    if use_pygit2:
        env['CM_USE_PYGIT2'] = '1'
    else:
        env.pop('CM_USE_PYGIT2', None)

    full_code = textwrap.dedent(f"""\
        import sys, os, json
        sys.path.insert(0, {COMPAT_DIR!r})
        os.environ.setdefault('CM_USE_PYGIT2', os.environ.get('CM_USE_PYGIT2', ''))
        REPO_PATH = {repo_path!r}
        from git_compat import open_repo, clone_repo, GitCommandError, setup_git_environment, USE_PYGIT2
    """) + textwrap.dedent(snippet)

    result = subprocess.run(
        [PYTHON, '-c', full_code],
        capture_output=True, text=True, env=env, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Subprocess failed (pygit2={use_pygit2}):\n"
            f"STDOUT: {result.stdout}\n"
            f"STDERR: {result.stderr}"
        )
    # Find the last JSON line in stdout (skip banner lines)
    for line in reversed(result.stdout.strip().split('\n')):
        line = line.strip()
        if line.startswith('{'):
            return json.loads(line)
    raise RuntimeError(
        f"No JSON output found (pygit2={use_pygit2}):\n"
        f"STDOUT: {result.stdout}\n"
        f"STDERR: {result.stderr}"
    )


def _run_both(snippet: str, repo_path: str) -> tuple:
    """Run snippet with both backends and return (gitpython_result, pygit2_result)."""
    gp = _run_snippet(snippet, repo_path, use_pygit2=False)
    p2 = _run_snippet(snippet, repo_path, use_pygit2=True)
    return gp, p2


class TestGitCompat(unittest.TestCase):
    """Test suite comparing GitPython and pygit2 backends."""

    @classmethod
    def setUpClass(cls):
        """Create a temporary git repository for testing."""
        cls._tmpdir = tempfile.mkdtemp(prefix='test_git_compat_')
        cls.repo_path = os.path.join(cls._tmpdir, 'test_repo')
        os.makedirs(cls.repo_path)

        # Initialize a git repo with a commit
        _git = lambda *args: subprocess.run(
            ['git'] + list(args),
            cwd=cls.repo_path, capture_output=True, text=True, check=True,
        )
        _git('init', '-b', 'master')
        _git('config', 'user.email', 'test@test.com')
        _git('config', 'user.name', 'Test')

        # Create initial commit
        with open(os.path.join(cls.repo_path, 'file.txt'), 'w') as f:
            f.write('hello')
        _git('add', '.')
        _git('commit', '-m', 'initial commit')

        # Create a tag
        _git('tag', 'v1.0.0')

        # Create a second commit
        with open(os.path.join(cls.repo_path, 'file2.txt'), 'w') as f:
            f.write('world')
        _git('add', '.')
        _git('commit', '-m', 'second commit')

        # Create another tag
        _git('tag', 'v1.1.0')

        # Create a branch
        _git('branch', 'feature-branch')

        # Store the HEAD commit hash for assertions
        result = subprocess.run(
            ['git', 'rev-parse', 'HEAD'],
            cwd=cls.repo_path, capture_output=True, text=True, check=True,
        )
        cls.head_sha = result.stdout.strip()

        # Store first commit hash
        result = subprocess.run(
            ['git', 'rev-parse', 'HEAD~1'],
            cwd=cls.repo_path, capture_output=True, text=True, check=True,
        )
        cls.first_sha = result.stdout.strip()

        # Create a bare remote to test fetch/tracking
        cls.remote_path = os.path.join(cls._tmpdir, 'remote_repo.git')
        subprocess.run(
            ['git', 'clone', '--bare', cls.repo_path, cls.remote_path],
            capture_output=True, check=True,
        )
        _git('remote', 'add', 'origin', cls.remote_path)
        _git('push', '-u', 'origin', 'master')

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls._tmpdir, ignore_errors=True)

    # === Backend selection ===

    def test_backend_selection_gitpython(self):
        gp = _run_snippet('print(json.dumps({"backend": "pygit2" if USE_PYGIT2 else "gitpython"}))',
                          self.repo_path, use_pygit2=False)
        self.assertEqual(gp['backend'], 'gitpython')

    def test_backend_selection_pygit2(self):
        p2 = _run_snippet('print(json.dumps({"backend": "pygit2" if USE_PYGIT2 else "gitpython"}))',
                          self.repo_path, use_pygit2=True)
        self.assertEqual(p2['backend'], 'pygit2')

    # === head_commit_hexsha ===

    def test_head_commit_hexsha(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"sha": repo.head_commit_hexsha}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.head_sha)
        self.assertEqual(p2['sha'], self.head_sha)

    # === head_is_detached ===

    def test_head_is_detached_false(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"detached": repo.head_is_detached}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertFalse(gp['detached'])
        self.assertFalse(p2['detached'])

    # === head_commit_datetime ===

    def test_head_commit_datetime(self):
        snippet = """
repo = open_repo(REPO_PATH)
dt = repo.head_commit_datetime
print(json.dumps({"ts": dt.timestamp()}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertAlmostEqual(gp['ts'], p2['ts'], places=0)

    # === active_branch_name ===

    def test_active_branch_name(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"branch": repo.active_branch_name}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['branch'], 'master')
        self.assertEqual(p2['branch'], 'master')

    # === is_dirty ===

    def test_is_dirty_clean(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"dirty": repo.is_dirty()}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertFalse(gp['dirty'])
        self.assertFalse(p2['dirty'])

    def test_is_dirty_modified(self):
        # Modify a file temporarily
        filepath = os.path.join(self.repo_path, 'file.txt')
        with open(filepath, 'r') as f:
            original = f.read()
        with open(filepath, 'w') as f:
            f.write('modified')
        try:
            snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"dirty": repo.is_dirty()}))
repo.close()
"""
            gp, p2 = _run_both(snippet, self.repo_path)
            self.assertTrue(gp['dirty'])
            self.assertTrue(p2['dirty'])
        finally:
            with open(filepath, 'w') as f:
                f.write(original)

    def test_is_dirty_untracked_not_dirty(self):
        # Untracked files should NOT make is_dirty() return True
        untracked = os.path.join(self.repo_path, 'untracked_file.txt')
        with open(untracked, 'w') as f:
            f.write('untracked')
        try:
            snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"dirty": repo.is_dirty()}))
repo.close()
"""
            gp, p2 = _run_both(snippet, self.repo_path)
            self.assertFalse(gp['dirty'])
            self.assertFalse(p2['dirty'])
        finally:
            os.remove(untracked)

    # === working_dir ===

    def test_working_dir(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"wd": repo.working_dir}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(os.path.normcase(gp['wd']), os.path.normcase(self.repo_path))
        self.assertEqual(os.path.normcase(p2['wd']), os.path.normcase(self.repo_path))

    # === list_remotes ===

    def test_list_remotes(self):
        snippet = """
repo = open_repo(REPO_PATH)
remotes = repo.list_remotes()
print(json.dumps({"names": [r.name for r in remotes]}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertIn('origin', gp['names'])
        self.assertIn('origin', p2['names'])

    # === get_remote ===

    def test_get_remote(self):
        snippet = """
repo = open_repo(REPO_PATH)
r = repo.get_remote('origin')
print(json.dumps({"name": r.name, "has_url": bool(r.url)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['name'], 'origin')
        self.assertTrue(gp['has_url'])
        self.assertEqual(p2['name'], 'origin')
        self.assertTrue(p2['has_url'])

    # === get_tracking_remote_name ===

    def test_get_tracking_remote_name(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"remote": repo.get_tracking_remote_name()}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['remote'], 'origin')
        self.assertEqual(p2['remote'], 'origin')

    # === has_ref ===

    def test_has_ref_true(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"has": repo.has_ref('origin/master')}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['has'])
        self.assertTrue(p2['has'])

    def test_has_ref_false(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"has": repo.has_ref('origin/nonexistent')}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertFalse(gp['has'])
        self.assertFalse(p2['has'])

    # === get_ref_commit_hexsha ===

    def test_get_ref_commit_hexsha(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"sha": repo.get_ref_commit_hexsha('origin/master')}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.head_sha)
        self.assertEqual(p2['sha'], self.head_sha)

    # === get_ref_commit_datetime ===

    def test_get_ref_commit_datetime(self):
        snippet = """
repo = open_repo(REPO_PATH)
dt = repo.get_ref_commit_datetime('origin/master')
print(json.dumps({"ts": dt.timestamp()}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertAlmostEqual(gp['ts'], p2['ts'], places=0)

    # === iter_commits_count ===

    def test_iter_commits_count(self):
        snippet = """
repo = open_repo(REPO_PATH)
print(json.dumps({"count": repo.iter_commits_count()}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['count'], 2)
        self.assertEqual(p2['count'], 2)

    # === symbolic_ref ===

    def test_symbolic_ref(self):
        snippet = """
repo = open_repo(REPO_PATH)
try:
    ref = repo.symbolic_ref('refs/remotes/origin/HEAD')
    print(json.dumps({"ref": ref}))
except Exception as e:
    print(json.dumps({"error": str(e)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        # Both should return refs/remotes/origin/master or error consistently
        if 'ref' in gp:
            self.assertIn('master', gp['ref'])
        if 'ref' in p2:
            self.assertIn('master', p2['ref'])

    # === describe_tags ===

    def test_describe_tags(self):
        snippet = """
repo = open_repo(REPO_PATH)
desc = repo.describe_tags()
print(json.dumps({"desc": desc}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        # HEAD is at v1.1.0, so describe should return v1.1.0
        self.assertIsNotNone(gp['desc'])
        self.assertIsNotNone(p2['desc'])
        self.assertIn('v1.1.0', gp['desc'])
        self.assertIn('v1.1.0', p2['desc'])

    def test_describe_tags_exact_match(self):
        snippet = """
repo = open_repo(REPO_PATH)
desc = repo.describe_tags(exact_match=True)
print(json.dumps({"desc": desc}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['desc'], 'v1.1.0')
        self.assertEqual(p2['desc'], 'v1.1.0')

    # === list_tags ===

    def test_list_tags(self):
        snippet = """
repo = open_repo(REPO_PATH)
tags = [t.name for t in repo.list_tags()]
print(json.dumps({"tags": sorted(tags)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['tags'], ['v1.0.0', 'v1.1.0'])
        self.assertEqual(p2['tags'], ['v1.0.0', 'v1.1.0'])

    # === list_heads ===

    def test_list_heads(self):
        snippet = """
repo = open_repo(REPO_PATH)
heads = sorted([h.name for h in repo.list_heads()])
print(json.dumps({"heads": heads}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertIn('master', gp['heads'])
        self.assertIn('feature-branch', gp['heads'])
        self.assertIn('master', p2['heads'])
        self.assertIn('feature-branch', p2['heads'])

    # === list_branches ===

    def test_list_branches(self):
        snippet = """
repo = open_repo(REPO_PATH)
branches = sorted([b.name for b in repo.list_branches()])
print(json.dumps({"branches": branches}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['branches'], p2['branches'])

    # === get_head_by_name ===

    def test_get_head_by_name(self):
        snippet = """
repo = open_repo(REPO_PATH)
h = repo.get_head_by_name('master')
print(json.dumps({"name": h.name, "has_commit": h.commit is not None}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['name'], 'master')
        self.assertTrue(gp['has_commit'])
        self.assertEqual(p2['name'], 'master')
        self.assertTrue(p2['has_commit'])

    def test_get_head_by_name_not_found(self):
        snippet = """
repo = open_repo(REPO_PATH)
try:
    h = repo.get_head_by_name('nonexistent')
    print(json.dumps({"error": False}))
except (AttributeError, Exception):
    print(json.dumps({"error": True}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['error'])
        self.assertTrue(p2['error'])

    # === head_commit_equals ===

    def test_head_commit_equals_same(self):
        snippet = """
repo = open_repo(REPO_PATH)
h = repo.get_head_by_name('master')
print(json.dumps({"eq": repo.head_commit_equals(h.commit)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['eq'])
        self.assertTrue(p2['eq'])

    def test_head_commit_equals_different(self):
        snippet = """
repo = open_repo(REPO_PATH)
h = repo.get_head_by_name('feature-branch')
# feature-branch points to same commit as master in setup, so this should be True
print(json.dumps({"eq": repo.head_commit_equals(h.commit)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['eq'], p2['eq'])

    # === context manager ===

    def test_context_manager(self):
        snippet = """
with open_repo(REPO_PATH) as repo:
    sha = repo.head_commit_hexsha
print(json.dumps({"sha": sha}))
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.head_sha)
        self.assertEqual(p2['sha'], self.head_sha)

    # === get_remote_url ===

    def test_get_remote_url_by_name(self):
        snippet = """
repo = open_repo(REPO_PATH)
url = repo.get_remote_url('origin')
print(json.dumps({"has_url": bool(url)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['has_url'])
        self.assertTrue(p2['has_url'])

    def test_get_remote_url_by_index(self):
        snippet = """
repo = open_repo(REPO_PATH)
url = repo.get_remote_url(0)
print(json.dumps({"has_url": bool(url)}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['has_url'])
        self.assertTrue(p2['has_url'])

    # === clone_repo ===

    def test_clone_repo(self):
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    sha = repo.head_commit_hexsha
    repo.close()
    print(json.dumps({"sha": sha}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.head_sha)
        self.assertEqual(p2['sha'], self.head_sha)

    # === checkout ===

    def test_checkout_tag(self):
        # Test in a clone to avoid messing up the shared repo
        head = self.head_sha
        snippet = f"""
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout('v1.0.0')
    sha = repo.head_commit_hexsha
    detached = repo.head_is_detached
    repo.close()
    print(json.dumps({{"detached": detached, "not_head": sha != {head!r}}}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['detached'])
        self.assertTrue(gp['not_head'])
        self.assertTrue(p2['detached'])
        self.assertTrue(p2['not_head'])

    def test_checkout_head_by_name(self):
        # The head of a branch, as get_head_by_name gives it, checks that branch out
        head = self.head_sha
        snippet = f"""
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout('v1.0.0')
    repo.checkout(repo.get_head_by_name('master'))
    result = {{"branch": repo.active_branch_name, "detached": repo.head_is_detached,
              "at_head": repo.head_commit_hexsha == {head!r}}}
    repo.close()
    print(json.dumps(result))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        expected = {"branch": "master", "detached": False, "at_head": True}
        self.assertEqual(gp, expected)
        self.assertEqual(p2, expected)

    # === checkout_new_branch ===

    def test_checkout_new_branch(self):
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout_new_branch('test-branch', 'origin/master')
    name = repo.active_branch_name
    repo.close()
    print(json.dumps({"branch": name}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['branch'], 'test-branch')
        self.assertEqual(p2['branch'], 'test-branch')

    # === create_backup_branch ===

    def test_create_backup_branch(self):
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.create_backup_branch('backup_test')
    heads = [h.name for h in repo.list_heads()]
    repo.close()
    print(json.dumps({"has_backup": 'backup_test' in heads}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['has_backup'])
        self.assertTrue(p2['has_backup'])

    # === stash ===

    def test_stash(self):
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    # Make dirty
    with open(os.path.join(dest, 'cloned', 'file.txt'), 'w') as f:
        f.write('dirty')
    dirty_before = repo.is_dirty()
    repo.stash()
    dirty_after = repo.is_dirty()
    repo.close()
    print(json.dumps({"dirty_before": dirty_before, "dirty_after": dirty_after}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['dirty_before'])
        self.assertFalse(gp['dirty_after'])
        self.assertTrue(p2['dirty_before'])
        self.assertFalse(p2['dirty_after'])

    # === reset_hard ===

    def test_reset_hard(self):
        first = self.first_sha
        snippet = f"""
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.reset_hard({first!r})
    sha = repo.head_commit_hexsha
    repo.close()
    print(json.dumps({{"sha": sha}}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.first_sha)
        self.assertEqual(p2['sha'], self.first_sha)

    # === clear_cache ===

    def test_clear_cache(self):
        snippet = """
repo = open_repo(REPO_PATH)
repo.clear_cache()
print(json.dumps({"ok": True}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['ok'])
        self.assertTrue(p2['ok'])

    # === close ===

    def test_close(self):
        snippet = """
repo = open_repo(REPO_PATH)
repo.close()
print(json.dumps({"ok": True}))
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['ok'])
        self.assertTrue(p2['ok'])

    # === fetch_remote_by_index ===

    def test_fetch_remote_by_index(self):
        snippet = """
repo = open_repo(REPO_PATH)
repo.fetch_remote_by_index(0)
print(json.dumps({"ok": True}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['ok'])
        self.assertTrue(p2['ok'])

    # === get_ref_object ===

    def test_get_ref_object(self):
        snippet = """
repo = open_repo(REPO_PATH)
ref = repo.get_ref_object('origin/master')
print(json.dumps({"sha": ref.object.hexsha, "has_dt": ref.object.committed_datetime is not None}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.head_sha)
        self.assertTrue(gp['has_dt'])
        self.assertEqual(p2['sha'], self.head_sha)
        self.assertTrue(p2['has_dt'])

    # === tag.commit ===

    def test_tag_commit(self):
        snippet = """
repo = open_repo(REPO_PATH)
tags = {t.name: t.commit.hexsha for t in repo.list_tags() if t.commit is not None}
print(json.dumps({"tags": tags}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertIn('v1.0.0', gp['tags'])
        self.assertIn('v1.1.0', gp['tags'])
        self.assertEqual(gp['tags']['v1.1.0'], self.head_sha)
        self.assertEqual(p2['tags']['v1.1.0'], self.head_sha)
        self.assertEqual(gp['tags']['v1.0.0'], p2['tags']['v1.0.0'])

    # === setup_git_environment ===

    def test_setup_git_environment(self):
        snippet = """
# Just verify it doesn't crash
setup_git_environment('')
setup_git_environment(None)
print(json.dumps({"ok": True}))
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['ok'])
        self.assertTrue(p2['ok'])

    # === GitCommandError ===

    def test_git_command_error(self):
        snippet = """
try:
    raise GitCommandError("test error")
except GitCommandError as e:
    print(json.dumps({"has_msg": "test error" in str(e)}))
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['has_msg'])
        self.assertTrue(p2['has_msg'])

    # === pull_ff_only ===

    def test_pull_ff_only(self):
        snippet = """
import tempfile, shutil, subprocess
dest = tempfile.mkdtemp()
try:
    # Create a bare remote from REPO_PATH so we can push to it
    bare = os.path.join(dest, 'bare.git')
    subprocess.run(['git', 'clone', '--bare', REPO_PATH, bare], capture_output=True, check=True)
    # Clone from the bare remote
    repo = clone_repo(bare, os.path.join(dest, 'cloned'))
    # Push a new commit to the bare remote via a second clone
    work = os.path.join(dest, 'work')
    subprocess.run(['git', 'clone', bare, work], capture_output=True, check=True)
    with open(os.path.join(work, 'new.txt'), 'w') as f:
        f.write('new')
    subprocess.run(['git', '-C', work, 'add', '.'], capture_output=True, check=True)
    subprocess.run(['git', '-C', work, 'commit', '-m', 'new'], capture_output=True, check=True)
    subprocess.run(['git', '-C', work, 'push'], capture_output=True, check=True)
    old_sha = repo.head_commit_hexsha
    repo.pull_ff_only()
    new_sha = repo.head_commit_hexsha
    repo.close()
    print(json.dumps({"advanced": old_sha != new_sha}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['advanced'])
        self.assertTrue(p2['advanced'])

    # === submodule_update ===

    def test_submodule_update(self):
        snippet = """
repo = open_repo(REPO_PATH)
repo.submodule_update()
print(json.dumps({"ok": True}))
repo.close()
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertTrue(gp['ok'])
        self.assertTrue(p2['ok'])

    # === checkout by SHA ===

    def test_checkout_by_sha(self):
        first = self.first_sha
        snippet = f"""
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout({first!r})
    sha = repo.head_commit_hexsha
    detached = repo.head_is_detached
    repo.close()
    print(json.dumps({{"sha": sha, "detached": detached}}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        gp, p2 = _run_both(snippet, self.repo_path)
        self.assertEqual(gp['sha'], self.first_sha)
        self.assertTrue(gp['detached'])
        self.assertEqual(p2['sha'], self.first_sha)
        self.assertTrue(p2['detached'])

    def test_checkout_branch_of_the_remote_after_a_clone(self):
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout('feature-branch')
    print(json.dumps({"sha": repo.head_commit_hexsha, "detached": repo.head_is_detached, "branch": repo.active_branch_name}))
    repo.close()
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        branch_sha = subprocess.run(['git', 'rev-parse', 'feature-branch'], cwd=self.repo_path, capture_output=True, text=True, check=True).stdout.strip()
        for result in _run_both(snippet, self.repo_path):
            self.assertEqual(result, {'sha': branch_sha, 'detached': False, 'branch': 'feature-branch'})

    def test_checkout_of_a_name_that_is_a_tag_and_a_branch_of_the_remote_takes_the_tag(self):
        origin = os.path.join(self._tmpdir, 'tag_and_branch')
        os.makedirs(origin)

        def git(*args):
            return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@test.com', *args], cwd=origin, capture_output=True, text=True, check=True).stdout.strip()

        git('init', '-b', 'master')
        git('commit', '--allow-empty', '-m', 'tagged')
        git('tag', 'both')
        tagged = git('rev-parse', 'HEAD')
        git('checkout', '-b', 'both')
        git('commit', '--allow-empty', '-m', 'on the branch')
        git('checkout', 'master')
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout('both')
    print(json.dumps({"sha": repo.head_commit_hexsha, "detached": repo.head_is_detached}))
    repo.close()
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        for result in _run_both(snippet, origin):
            self.assertEqual(result, {'sha': tagged, 'detached': True})

    def test_checkout_by_short_sha(self):
        snippet = f"""
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo.checkout({self.first_sha[:8]!r})
    print(json.dumps({{"sha": repo.head_commit_hexsha, "detached": repo.head_is_detached}}))
    repo.close()
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        for result in _run_both(snippet, self.repo_path):
            self.assertEqual(result, {'sha': self.first_sha, 'detached': True})

    # === list_remotes fetch routing (pygit2) ===

    def test_list_remotes_fetch_routing_pygit2(self):
        """Each list_remotes() proxy must route fetch/pull through
        _fetch_remote/_pull_remote bound to its OWN remote (pins the
        ``lambda r=r:`` late-binding fix and the pull_fn parity)."""
        snippet = """
import tempfile, shutil
dest = tempfile.mkdtemp()
try:
    repo = clone_repo(REPO_PATH, os.path.join(dest, 'cloned'))
    repo._repo.remotes.create('alt', REPO_PATH)
    calls = []
    repo._fetch_remote = lambda remote, refspecs=None: calls.append(remote.name)
    proxies = repo.list_remotes()
    for p in proxies:
        p.fetch()
    pulled = []
    for p in proxies:
        p.pull()
        pulled.append(p.name)
    repo.close()
    print(json.dumps({"names": [p.name for p in proxies],
                      "fetch_calls": calls[:len(proxies)],
                      "pulled": pulled}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        p2 = _run_snippet(snippet, self.repo_path, use_pygit2=True)
        self.assertEqual(len(p2['names']), 2)
        self.assertEqual(p2['fetch_calls'], p2['names'])
        self.assertEqual(p2['pulled'], p2['names'])



# === Orphaned temp packs (issue #3732) ===

    def _plant_pack_dir(self):
        """A pack directory holding one orphaned temp pack of each backend
        plus a real pack pair; returns the paths of all of them."""
        pack_dir = os.path.join(self.repo_path, '.git', 'objects', 'pack')
        os.makedirs(pack_dir, exist_ok=True)
        temp_git2 = os.path.join(pack_dir, 'pack_git2_eb8b8ac535dc5069')
        temp_cli = os.path.join(pack_dir, 'tmp_pack_CsF3uy')
        real_pack = os.path.join(pack_dir, 'pack-abcdef0123456789abcdef0123456789abcdef.pack')
        real_idx = os.path.join(pack_dir, 'pack-abcdef0123456789abcdef0123456789abcdef.idx')
        for path, body in ((temp_git2, b'PACK\x00\x00\x00\x02'), (temp_cli, b'PACK\x00\x00\x00\x02'),
                           (real_pack, b'PACK\x00\x00\x00\x02'), (real_idx, b'\xfftOc')):
            with open(path, 'wb') as f:
                f.write(body)
        return pack_dir, temp_git2, temp_cli, real_pack, real_idx

    def test_prune_removes_temp_packs_and_keeps_real_ones(self):
        # the sweep mutates the repository, so each backend gets a freshly
        # planted pack directory instead of the shared one _run_both uses
        snippet = """
import os
from git_compat import prune_orphaned_temp_packs
git_dir = os.path.join(REPO_PATH, '.git')
removed = prune_orphaned_temp_packs(git_dir)
print(json.dumps({"removed": removed, "left": sorted(os.listdir(os.path.join(git_dir, 'objects', 'pack')))}))
"""
        for label, use_pygit2 in (('gitpython', False), ('pygit2', True)):
            with self.subTest(backend=label):
                _pack_dir, temp_git2, temp_cli, real_pack, real_idx = self._plant_pack_dir()
                result = _run_snippet(snippet, self.repo_path, use_pygit2=use_pygit2)
                self.assertEqual(result['removed'], 2)
                self.assertEqual(result['left'],
                                 sorted([os.path.basename(real_pack), os.path.basename(real_idx)]))
                self.assertFalse(os.path.exists(temp_git2))
                self.assertFalse(os.path.exists(temp_cli))

    def test_prune_without_a_pack_directory_is_a_noop(self):
        import shutil
        fresh = tempfile.mkdtemp(prefix='test_git_compat_prune_')  # mkdtemp creates it
        self.addCleanup(shutil.rmtree, fresh, ignore_errors=True)
        snippet = """
import os
from git_compat import prune_orphaned_temp_packs
print(json.dumps({"removed": prune_orphaned_temp_packs(os.path.join(REPO_PATH, '.git'))}))
"""
        gp, p2 = _run_both(snippet, fresh)
        self.assertEqual(gp['removed'], 0)
        self.assertEqual(p2['removed'], 0)

    def test_a_failed_fetch_sweeps_the_temp_pack_it_left(self):
        # a clone of its own: a bogus remote is added to it and the fetch of
        # that remote fails before any network, which is the failure the
        # sweep belongs to. Working on a throwaway clone keeps the shared
        # repository (and the tests that address its remotes) untouched.
        snippet = """
import os, tempfile, shutil
from git_compat import open_repo, clone_repo
dest = tempfile.mkdtemp()
try:
    work = os.path.join(dest, 'repo')
    clone_repo(REPO_PATH, work)
    pack_dir = os.path.join(work, '.git', 'objects', 'pack')
    os.makedirs(pack_dir, exist_ok=True)
    for name in ('pack_git2_eb8b8ac535dc5069', 'tmp_pack_CsF3uy'):
        open(os.path.join(pack_dir, name), 'wb').write(b'PACK\\x00\\x00\\x00\\x02')
    repo = open_repo(work)
    raw = repo._repo
    if USE_PYGIT2:
        raw.remotes.create('bogus', os.path.join(dest, 'nope.git'))
    else:
        raw.create_remote('bogus', os.path.join(dest, 'nope.git'))
    failed = False
    try:
        repo.get_remote('bogus').fetch()
    except Exception:
        failed = True
    print(json.dumps({"failed": failed, "left": sorted(os.listdir(pack_dir))}))
finally:
    shutil.rmtree(dest, ignore_errors=True)
"""
        for label, use_pygit2 in (('gitpython', False), ('pygit2', True)):
            with self.subTest(backend=label):
                result = _run_snippet(snippet, self.repo_path, use_pygit2=use_pygit2)
                self.assertTrue(result['failed'], 'the bogus remote fetch must fail')
                # both orphaned temp packs are swept on the way out of the
                # failed fetch, whichever backend wrote them
                self.assertEqual(result['left'], [])


class TestToHttpsUrl(unittest.TestCase):
    """Unit tests for the pure SSH→HTTPS URL rewrite helper."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, COMPAT_DIR)
        from git_compat import _to_https_url
        cls.convert = staticmethod(_to_https_url)

    @classmethod
    def tearDownClass(cls):
        try:
            sys.path.remove(COMPAT_DIR)
        except ValueError:
            pass

    def test_scp_form(self):
        self.assertEqual(
            self.convert('git@github.com:owner/repo.git'),
            'https://github.com/owner/repo.git')

    def test_scp_form_without_suffix(self):
        self.assertEqual(
            self.convert('git@github.com:owner/repo'),
            'https://github.com/owner/repo')

    def test_ssh_scheme(self):
        self.assertEqual(
            self.convert('ssh://git@github.com/owner/repo.git'),
            'https://github.com/owner/repo.git')

    def test_ssh_scheme_with_port(self):
        self.assertEqual(
            self.convert('ssh://git@git.example.com:2222/owner/repo.git'),
            'https://git.example.com/owner/repo.git')

    def test_https_unchanged(self):
        url = 'https://github.com/owner/repo.git'
        self.assertEqual(self.convert(url), url)

    def test_non_git_user_unchanged(self):
        url = 'ssh://alice@git.example.com/owner/repo.git'
        self.assertEqual(self.convert(url), url)

    def test_local_path_unchanged(self):
        url = '/home/user/repos/local-repo'
        self.assertEqual(self.convert(url), url)

    def test_empty_and_none(self):
        self.assertEqual(self.convert(''), '')
        self.assertIsNone(self.convert(None))

    def test_scp_absolute_path_no_double_slash(self):
        self.assertEqual(
            self.convert('git@git.example.com:/srv/git/repo.git'),
            'https://git.example.com/srv/git/repo.git')

    def test_slash_form_without_colon_unchanged(self):
        # Not a valid scp-form URL (git treats it as a local path).
        url = 'git@github.com/owner/repo'
        self.assertEqual(self.convert(url), url)

    def test_ipv6_unchanged(self):
        url = 'ssh://git@[2001:db8::1]/owner/repo.git'
        self.assertEqual(self.convert(url), url)

    def test_port_without_path_unchanged(self):
        url = 'ssh://git@git.example.com:2222'
        self.assertEqual(self.convert(url), url)


if __name__ == '__main__':
    unittest.main()
