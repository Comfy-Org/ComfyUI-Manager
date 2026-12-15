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
_PROXY_BEFORE_URL = re.compile(r'^[A-Za-z][A-Za-z0-9+.-]*://[^/]*/+(?=https?://)', re.IGNORECASE)
_PORT_BEFORE_PATH = re.compile(r':[0-9]*(?=/|$)')
_AUX_ID = re.compile(r'(?!http)[^/:]+/[^/:]+')


def _without_mirror_or_proxy(url):
    mirror = (GITHUB_ENDPOINT or '').rstrip('/')
    if mirror and url.startswith(mirror + '/'):
        url = 'https://github.com' + url[len(mirror):]
    return _PROXY_BEFORE_URL.sub('', url, count=1)


def normalize_to_github_id(url) -> 'str | None':
    url = _without_mirror_or_proxy(url)
    if _AUX_ID.fullmatch(url):
        url = 'https://github.com/' + url
    host = _HOST_OF_GIT_URL.match(url)
    host_name = host.group(1).lower()
    if 'github' not in host_name or host_name == 'gist.github.com' or host_name.endswith('githubusercontent.com'):
        return None
    has_scheme = '://' in url[:host.end()]
    after_host = url[host.end():]
    port = _PORT_BEFORE_PATH.match(after_host) if has_scheme else None
    path = after_host[port.end():] if port else after_host.lstrip(':')

    parts = [x for x in re.split('[?#]', path)[0].split('/') if x]
    is_owner_and_name_only = len(parts) == 2
    return f"{parts[0]}/{parts[1].removesuffix('.git')}" if is_owner_and_name_only else None


_GIT_URL_BEFORE_PATH = re.compile(r'^(?:[A-Za-z][A-Za-z0-9+.-]*://[^/]*(?:/|$)|[^/@:]+@[^/@:]+:)')


def extract_url_and_commit_id(s):
    before_path = _GIT_URL_BEFORE_PATH.match(s)
    path_start = before_path.end() if before_path else 0
    index = s.rfind('@', path_start)
    if index == -1:
        return (s, '')
    else:
        return (s[:index], s[index+1:])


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


def goes_through_mirror_or_proxy(url):
    return _without_mirror_or_proxy(url) != url


def get_url_for_clone(url):
    github_id = normalize_to_github_id(url)
    if github_id is None or goes_through_mirror_or_proxy(url):
        return url

    return f"{(GITHUB_ENDPOINT or '').rstrip('/') or 'https://github.com'}/{github_id}"


def unwrapped_stderr(error):
    return error.stderr.strip().removeprefix("stderr: '").removesuffix("'")


def common_suffix_length(text, other):
    count = 0
    while count < min(len(text), len(other)) and text[-1 - count].lower() == other[-1 - count].lower():
        count += 1
    return count


def strip_login_before_host(reason, url):
    authority = re.split('[/?#]', url.partition('://')[2], maxsplit=1)[0]
    login, _, host = authority.rpartition('@')
    if not login:
        return reason

    kept, start = [], 0
    for at in re.finditer('@(?=' + re.escape(re.sub(r':[0-9]*$', '', host)) + ')', reason, flags=re.IGNORECASE):
        before = reason[start:at.start()]
        login_tail = max(common_suffix_length(before, login), common_suffix_length(before, unquote(login)))
        if login_tail:
            kept.append(before[:-login_tail])
            start = at.end()
    return ''.join(kept) + reason[start:]


def failure_reason(error, clone_progress=None, urls=()):
    git_lines = list(clone_progress.error_lines) if clone_progress else []
    if isinstance(getattr(error, 'stderr', None), str):
        git_lines += [line.strip() for line in unwrapped_stderr(error).splitlines() if line.strip()]
    why_git_failed = next((line for line in git_lines if line.startswith(('fatal:', 'error:'))), None)
    last_git_line = git_lines[-1] if git_lines else None
    first_error_line = str(error).strip().split('\n')[0]
    reason = why_git_failed or last_git_line or first_error_line or "The terminal log has the reason."
    for url in filter(None, urls):
        reason = strip_login_before_host(reason, url)
    return re.sub(r"(https?://)[^\s/]*@", r"\1", reason, flags=re.IGNORECASE)
