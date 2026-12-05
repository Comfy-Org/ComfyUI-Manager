import pytest

from test_install_flags_config import _run_child

GITHUB = 'https://github.com/owner/repo'
# (url, the url that is cloned, the repository that the url stands for)
URLS = [
    ('https://gitlab.example.invalid/owner/github-tools.git', 'https://gitlab.example.invalid/owner/github-tools.git', 'https://gitlab.example.invalid/owner/github-tools.git'),
    ('https://github-bot:token@gitlab.example.invalid/owner/repo.git', 'https://github-bot:token@gitlab.example.invalid/owner/repo.git', 'https://github-bot:token@gitlab.example.invalid/owner/repo.git'),
    ('git@gitlab.example.invalid:github/repo.git', 'git@gitlab.example.invalid:github/repo.git', 'git@gitlab.example.invalid:github/repo.git'),
    ('https://user:token@github.com/owner/repo.git', GITHUB, GITHUB),
    ('https://github.com/owner/repo.git', GITHUB, GITHUB),
    ('https://GitHub.com/owner/repo.git', GITHUB, GITHUB),
    ('git@github.com:owner/repo.git', GITHUB, GITHUB),
    ('git@GitHub.com:owner/repo.git', GITHUB, GITHUB),
    ('ssh://git@github.com/owner/repo.git', GITHUB, GITHUB),
]

SCRIPT = '''
import git_utils
git_utils.GITHUB_ENDPOINT = None
print(json.dumps([git_utils.get_url_for_clone(URL), git_utils.normalize_url(URL)]))
'''


@pytest.mark.parametrize('url, clone_url, repository', URLS, ids=[url for url, _, _ in URLS])
def test_only_a_url_of_a_github_host_is_a_github_repository(url, clone_url, repository):
    assert _run_child(SCRIPT.replace('URL', repr(url))) == [clone_url, repository]
