import os
import configparser
import logging
import re
from urllib.parse import unquote


GITHUB_ENDPOINT = os.getenv('GITHUB_ENDPOINT')


def is_git_repo(path: str) -> bool:
    """ Check if the path is a git repository. """
    # NOTE: Checking it through `git.Repo` must be avoided.
    #       It locks the file, causing issues on Windows.
    return os.path.exists(os.path.join(path, '.git'))


def file_name_of_git_for_windows(name):
    """The name that Git for Windows gives the file of a ref, whose name is `name` in bytes.

    A name that is not UTF-8 is no name of a file there: a byte that is not of a character becomes
    the character of its number, or below 0xa0 its two hex digits, as in `xutftowcsn` of compat/mingw.c of git."""
    file_name = ''
    at = 0
    while at < len(name):
        size = 1 if name[at] < 0xc2 else 2 if name[at] < 0xe0 else 3 if name[at] < 0xf0 else 4
        try:
            file_name += name[at:at + size].decode('utf-8', 'surrogatepass')
            at += size
        except UnicodeDecodeError:
            file_name += chr(name[at]) if name[at] >= 0xa0 else '%02x' % name[at]
            at += 1

    return file_name


def get_commit_hash(fullpath):
    git_dir = os.path.join(fullpath, '.git')
    try:
        with open(os.path.join(git_dir, 'HEAD'), 'rb') as f:
            line = f.readline().strip()

        if not line.startswith(b"ref:"):
            # detached HEAD: the file holds the sha followed by a newline;
            # without the strip the pinned hash carries that newline into
            # snapshots, and the next restore's checkout of that hash fails
            return line.decode('ascii', errors='replace')

        ref_name = line[4:].strip()
        # put together as git does it, and not with `os.path.join`, for which a name can lead elsewhere
        if os.name == 'nt':
            ref = git_dir + '/' + file_name_of_git_for_windows(ref_name)
        else:
            ref = os.fsencode(git_dir) + b'/' + ref_name
        # a folder there is no ref, as for git: a branch `feature/x` beside the unborn branch `feature`
        if os.path.isfile(ref):
            with open(ref, 'rb') as f:
                return f.readline().strip().decode('ascii', errors='replace')

        # after `git pack-refs` or `git gc` the ref is a line of packed-refs
        with open(os.path.join(git_dir, 'packed-refs'), 'rb') as f:
            for packed in f:
                fields = packed.split()
                if len(fields) == 2 and fields[1] == ref_name:
                    return fields[0].decode('ascii', errors='replace')
    except OSError:
        pass

    return "unknown"


warned_git_configs = set()


def lines_of_git_config(lines):
    """
    the lines as git takes them: a `\\` at the end of a line makes the next line more of the same value,
    and a line may be indented by any amount
    """
    whole, quoted = '', False
    for line in lines:
        line = line.rstrip('\n')
        goes_on = False
        i = 0
        while i < len(line):
            if line[i] == '\\':
                goes_on = i == len(line) - 1
                i += 1
            elif line[i] == '"':
                quoted = not quoted
            elif line[i] in '#;' and not quoted:
                break
            i += 1

        if goes_on:
            whole += line[:-1]
        else:
            yield (whole + line).lstrip() + '\n'
            whole, quoted = '', False

    if whole:
        yield whole.lstrip() + '\n'


def read_git_config(git_config_path) -> 'configparser.ConfigParser | None':
    # Set `strict=False` to allow duplicate `vscode-merge-base` sections, addressing <https://github.com/ltdrdata/ComfyUI-Manager/issues/1529>
    # a url may hold a `%`, git accepts a key without a value, the file may start with a BOM,
    # and a value that is not UTF-8 does not make the others unreadable
    config = configparser.ConfigParser(strict=False, interpolation=None, allow_no_value=True)
    try:
        with open(git_config_path, encoding='utf-8-sig', errors='replace') as f:
            # the parser would take a line that is indented more as more of the value before it
            config.read_file(lines_of_git_config(f))
    except (configparser.Error, OSError) as e:
        if git_config_path not in warned_git_configs:
            warned_git_configs.add(git_config_path)
            # the message of a parsing error holds lines of the file, and a url in them can hold a token
            reason = e.strerror if isinstance(e, OSError) else type(e).__name__
            logging.warning(f"[ComfyUI-Manager] Cannot read '{git_config_path}': {reason}")
        return None

    return config


def git_url(fullpath):
    """
    resolve version of unclassified custom node based on remote url in .git/config
    """
    git_config_path = os.path.join(fullpath, '.git', 'config')

    if not os.path.exists(git_config_path):
        return None

    config = read_git_config(git_config_path)
    if config is None:
        return None

    for k, v in config.items():
        if k.startswith('remote ') and v.get('url'):
            if 'Comfy-Org/ComfyUI-Manager' in v['url']:
                return "https://github.com/ltdrdata/ComfyUI-Manager"
            return v['url']

    return None


def normalize_url(url) -> str:
    github_id = normalize_to_github_id(url)
    if github_id is not None:
        url = f"https://github.com/{github_id}"

    return url


_HOST_OF_GIT_URL = re.compile(r'^(?:[A-Za-z][A-Za-z0-9+.-]*://)?(?:[^/@]*@)?([^/:]*)')
# what comes before the URL that a proxy has in its path, as `https://mirror.example/` of `https://mirror.example/https://github.com/owner/repo`
_PROXY_OF_URL = re.compile(r'^[A-Za-z][A-Za-z0-9+.-]*://[^/]*/+(?=https?://)', re.IGNORECASE)


def _behind_mirror(url):
    """The URL of GitHub that a URL of the mirror of GITHUB_ENDPOINT or of a proxy stands for, and any other URL as it is.

    A clone through the mirror has the mirror and `/owner/repo` as its origin, and one through a proxy the URL of GitHub
    after the proxy, whatever GITHUB_ENDPOINT is now."""
    mirror = (GITHUB_ENDPOINT or '').rstrip('/')
    if mirror and url.startswith(mirror + '/'):
        url = 'https://github.com' + url[len(mirror):]
    return _PROXY_OF_URL.sub('', url, count=1)


def normalize_to_github_id(url) -> str:
    """The `owner/name` of the repository of GitHub that a git URL names, or None for a URL of another host or of a file."""
    url = _behind_mirror(url)
    host = _HOST_OF_GIT_URL.match(url)
    host_name = host.group(1).lower()
    if 'github' not in host_name or host_name == 'gist.github.com' or host_name.endswith('githubusercontent.com'):
        return None
    path = url[host.end():]
    # after the host comes the port of a URL with a scheme, and the path of `git@github.com:owner/repo`
    path = path.partition('/')[2] if '://' in url[:host.end()] else path.lstrip(':')

    parts = [x for x in re.split('[?#]', path)[0].split('/') if x]
    # what follows the name, as `/tree/main` or `/raw/main/file.py`, makes it a branch, a folder, a file or a page of the repository
    return f"{parts[0]}/{parts[1].removesuffix('.git')}" if len(parts) == 2 else None


_HTTP_URL_WITH_CREDENTIALS = re.compile(r'^(https?://)([^/]*)@([^/]*)', re.IGNORECASE)


def url_without_credentials(url):
    return _HTTP_URL_WITH_CREDENTIALS.sub(r'\1\3', url)


def credentials_of(url):
    """The user and the password of an http or https *url*, as `(origin, user, password)`.

    The password is None when the URL has a user only. The result is None when the URL has neither, and for a URL
    of a GitHub host, which is cloned from `https://github.com/<owner>/<repo>` or its mirror without them.
    """
    given = _HTTP_URL_WITH_CREDENTIALS.match(url)
    if given is None or 'github' in given.group(3).lower():
        return None
    user, has_password, password = given.group(2).partition(':')
    return given.group(1) + given.group(3), unquote(user), unquote(password) if has_password else None


def environment_with_credentials(credentials):
    """The environment in which git gives the user and the password of *credentials* to their host, and to no other.

    *credentials* are what `credentials_of` returns. git reads the settings from the environment since 2.31.
    """
    if credentials is None:
        return {}
    origin, user, password = credentials
    environment = {'CM_GIT_ORIGIN': origin, 'CM_GIT_USER': user}
    if password is None:
        settings = [(f'credential.{origin}.username', user)]
    else:
        environment['CM_GIT_PASSWORD'] = password
        # an empty helper takes those of the user off the list: one that stores would keep the password, one with a dialog would ask first
        settings = [(f'credential.{origin}.helper', ''),
                    (f'credential.{origin}.helper', '!f() { test "$1" = get && printf "username=%s\\npassword=%s\\n" "$CM_GIT_USER" "$CM_GIT_PASSWORD"; }; f')]
    first = int(os.environ.get('GIT_CONFIG_COUNT') or 0)
    environment['GIT_CONFIG_COUNT'] = str(first + len(settings))
    for index, (key, value) in enumerate(settings, first):
        environment[f'GIT_CONFIG_KEY_{index}'] = key
        environment[f'GIT_CONFIG_VALUE_{index}'] = value
    return environment


def get_url_for_clone(url):
    github_id = normalize_to_github_id(url)
    # a URL of the mirror or of a proxy is cloned through it, as written
    if github_id is None or _behind_mirror(url) != url:
        return url

    return f"{(GITHUB_ENDPOINT or '').rstrip('/') or 'https://github.com'}/{github_id}"
    