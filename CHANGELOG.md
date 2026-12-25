# Changelog

## Unreleased

### The Snapshot Manager tells the outcome of an action when its list cannot be read again

The Snapshot Manager reads the list of snapshots again after **Save snapshot**,
**Remove** and **Restore**. When that read failed, the page said nothing: a
snapshot that was saved showed neither `Current snapshot saved.` nor a
message, a snapshot that was removed stayed in the list, and a restore that
was scheduled did not ask for the restart. After a save or a removal the
message is now **Snapshot saved** or **Snapshot removed**, as a warning: it
says that the list could not be read again and why, and the Snapshot Manager
closes, as it does when the list cannot be read at its opening. An action that
failed shows its own reason, as before, and the list stays as it was. When the
server answers the read of the list with an error, the message gives that
answer as the reason.

The Snapshot Manager does one thing at a time: its buttons are off from a
click until the action and the read of the list after it are done, and while
it reads the list at its opening. An action goes on when the Snapshot Manager
is closed: when it is opened again before the action is done, its buttons stay
off until then, and the action shows the list and tells its outcome there as
it does otherwise. The read of the list at an opening that ends after the
Snapshot Manager was closed is not shown: it does not close the Snapshot
Manager that was opened again, and it does not put an older list there.

A restore that is scheduled says so in the message **Snapshot restore
scheduled**, with the name of the snapshot and **Restart** beside **Close**,
as an install by Git URL or of pip packages does. The Snapshot Manager wrote a
sentence under its list with a RESTART button in the middle of it. On Comfy
Desktop that button restarted the app and then raised an error in the page.

### The rows of a message have no mark in the color of its kind

A message of the Manager is drawn after a node of Nodes 2.0, and the row of a
widget of such a node has no mark. A row of a list of a message had a dot
before it, and the first line of a reason of several lines had a bar at its
left, both in the color of the kind. Both are gone. The kind shows in the icon
of the title, and in the ring of a failure or a warning. A list no longer has
a kind of its own, which only the dot showed: the result of **Update All**
tells **Not updated** and **Update scheduled** apart by their headings.

### `cm-cli save-snapshot --output` says the path it saved to

For a `.json` path, `cm-cli save-snapshot --output <path>` said the snapshot was saved
as the part of the file name between its last two dots, without the folder:
`--output backups/snapshot.json` said `snapshot.json`, and
`--output backup.2026.12.25.json` said `25.json`. It now says the path it was given,
as it already did for a `.yaml` path.

### An install can ask before it changes installed pip packages

The settings of the Manager menu have a new one, **Dependency**. With **Ask
before changes**, **Install** and **Switch Ver** of the Custom Nodes Manager
first check the nodepacks with the route below, one at a time, and the status
line says which one is checked. When the install would move installed Python
packages to another version, the page asks **Change installed packages?** and
lists them with the installed version and the version the install brings, the
downgrades apart from the upgrades. The question is a warning for either: an
upgrade can stop another nodepack from working as a downgrade can. **Cancel**
schedules nothing and leaves the list as it was, and **Install** goes on. An
install that changes no installed package goes on without a question.

A line of the requirements that could not be checked is asked about as well:
the question lists it under **Lines not checked**, or for several nodepacks
under the name of its nodepack, with the reason, after the
changes of the other lines. When no package is known to change, the page says
**Dependencies not checked** with those lines, and **Install anyway** goes on.

When a check could not be made, the page says **Dependencies not checked**
with the reason, and **Install anyway** goes on without the check. A request
that the check refuses, with status 400, 403 or 404, is not asked about and is
left to the install: the install route refuses it as well, or the queue fails
it at once, and the page reports that. Every other answer that is not a list
of changes or has no list of the lines that were not checked is a check that
was not made, an error of the server among them.

A check takes time, and another install can start in it. After the check and
its question the page looks at the queue again. When tasks are in progress by
then, it says so as it does for a click at that moment, and queues nothing.

The default is **Do not check**, with which nothing is checked or asked. The
setting is `dependency_policy` in `config.ini`, `none` or `ask`, read and
stored through the new routes `GET` and `POST /manager/policy/dependency`. An
update, a reinstall, a fix, an enable, **Install via Git URL**, **Install PIP
packages**, the restore of a snapshot and `cm-cli` are not checked.

### A route lists the installed pip packages that an install would change

The new route `/customnode/dependency_changes` takes the body of
`/manager/queue/install`, and installs nothing. It answers with the pip
packages that are installed and would get another version, each with its name,
the installed version, the version the install would bring and whether that
version is lower. A package that the install would only add is not listed.
The answer also has the lines that were not checked, each with its text and
the reason.

The Manager reads the `requirements.txt` of the version that would be
installed from a copy in a temporary folder: the archive of a registry
version, or a clone of the repository of a `nightly` or `unknown` nodepack.
The clone has the last commit and the submodules, so that the check reads the
files that the install would have. It asks pip or uv what each line that the
install would run would install, with one dry run for a line, as the install
runs one line at a time. A line that `pip_overrides` replaces is replaced, and
a line that the install skips for `pip_blacklist` or the downgrade blacklist
is left out.

The check asks what the request would schedule, as the queue does. A request
for a version that is in `custom_nodes`, enabled or disabled, schedules no
install, and the answer has no change. A request with `skip_post_install` runs
no pip command either. An install is carried out by the next start of ComfyUI,
which runs every line of the requirements, and every line is asked. The check
schedules nothing and cancels nothing.

The check asks pip and uv to build no package. They read what a package states of itself:
a wheel, and with uv also a source that a line names by its address and that
states what it needs. A line whose packages they do not tell that way is not
checked. It is in `not_checked` of the answer, and the other lines are checked
all the same. Such a line is one that cannot be installed from wheels alone,
one that the installer cannot resolve, with the error that it printed, and an
editable. uv has an option that keeps it from every build but that of an
editable, and is asked for every other line. pip has one for the packages of
its indexes alone, so with pip a line is checked when it names a package with
its versions, and not when it names a path, an address or an index. With pip
one build is left, which pip has no option against: a dependency that a wheel
of an index names by its address and not through an index.

The installer gets nothing of the nodepack but the line. It runs in an empty
folder of its own, where the install runs in the folder of the nodepack. So a
line that names a file or a folder of the nodepack is not checked. With uv no
line of a nodepack that has settings for uv is checked, which are a `uv.toml`
or `[tool.uv]` in its `pyproject.toml`: only the install would read them. uv
reads the settings of the folders above the nodepack as it does for the
install. uv that no Python of the environment runs looks for the environment
from the folder that it runs in, unless an environment is activated. Without
one no line is checked, because the check does not run in the folder of the
install.

The installer is asked for wheels alone and answers with the newest versions
that it can install that way. Where a release, or a package that it needs, has
no wheel and an older release can be installed from wheels alone, the check
answers for the older release, while the install builds the newer one. The
answer can so miss a change of the install or name one that the install does
not make, and the line is not in `not_checked`: the check does not see a
release that has no wheel.

The check has no time limit. A line that names an address that does not
answer keeps the check waiting, as it keeps the install.

A request that `/manager/queue/install` refuses is refused with the same
status and text. A request that the queue would fail at once is refused with
status 400 and the reason of that failure: a nodepack or a version that is
not found, a flagged version, a folder that is in the place of the install. A
request whose check cannot be made is answered with status 422 and the
reason: a download or a clone that fails, a `requirements.txt` that is a link
to a file outside the repository. Any other error of the check,
such as a temporary folder that cannot be removed, is an error of the server,
status 500.

Each line is checked against the packages that are installed now, and for a
package that two lines would install the answer has the version of the later
line. The start runs a line after the actions that are scheduled before this
one and after the lines before it have changed the packages, leaves out a line
that an earlier action of that start has run, and repairs some packages
afterwards, so its result can differ. What the `install.py` of a nodepack
installs is not in the answer. For a file or a URL, uv gives no version, and
the version in the answer is `null`.

### A snapshot is removed and restored by the name of its file in the snapshot folder

A request that removes or restores a snapshot gives its name. The name is taken
when the file it names is in the snapshot folder, and refused otherwise.

### The page asks to be loaded again after a restart of ComfyUI, and only then

A change that a restart of ComfyUI applies, such as an install or an update,
is shown by the page only after the page is loaded again, so the Manager asks
for that when ComfyUI is back. It took every connection that came back for a
restart. After the computer slept, or a proxy dropped the connection, it asked
although ComfyUI had not restarted, and then did not ask after the restart
that followed. The page now asks only after a restart. It tells one by the new
route `/manager/boot_id`, which answers with another value at every start of
ComfyUI.

**Install via Git URL**, **Install PIP packages**, the restore of a snapshot
and an uninstall in the Node Usage Analyzer ask for a restart as well, and the
page did not ask to be loaded again after it. It asks now. The message
**Nodepack enabled**, which follows **Enable and restart** of a nodepack that
another one asked for, waits for the restart in the same way. It also comes
when the restart was refused and ComfyUI is restarted another way.

### Two models that share a name and a reference keep their own download results

The Model Manager gave a row the key of its name and reference. Until their
names were set apart, five pairs of models in the list shared both and differed
in the file they download. The queue keeps one result per key, so when two such
rows were installed together the later result replaced the earlier one: a failed download followed by one that
succeeded was not reported, **Refresh Required** showed on the row whose
download failed, and the other row still showed **Install**.

The key of a row is now made of what its download uses: the address, and the
type, save path and filename that say where the model is saved. One file that
is listed for two folders keeps a row and a result for each folder.

### The Model Manager acts on the reports of its own installs only

A report of the queue goes to every open page. The Model Manager took each
report as its own. A page that had started no install marked a row **Refresh
Required** when the install of that row by another page ended, and a report for
a row the page does not list stopped its handler with an error. A page that had
started an install counted and named a result of another install with its own,
and a page whose request the queue had refused took the install of that row by
another page as its own.

A page now marks rows and reports results only for the rows it asked the queue
to install and the queue did not refuse. An install that gets no answer from
ComfyUI no longer ends the install that was started before it.

### `pip_auto_fix.list` is read as pip reads a requirements file

A line of `pip_auto_fix.list` is read as pip reads a line of a requirements
file: the requirement is read with `packaging`, which pip uses for it. Before,
only a line of the shape `numpy<2`, with or without `--index-url URL`, was read
as written.

A line that held only a name, such as `onnxruntime`, a clause with spaces
around its operator, such as `numpy < 2`, or a direct reference, such as `mypkg
@ https://example.com/mypkg-1.0-py3-none-any.whl`, ran `pip install` with no
package. A name alone now installs the package when it is not installed, and
any installed version meets it. A direct reference is installed from its
address when the package is not installed. Several clauses (`numpy>=1.26,<2`),
a wildcard (`numpy==1.26.*`), an extra (`uvicorn[standard]>=0.30`) and `===`
were skipped with `Failed to restore`; they are read now.

An environment marker was not read: `numpy<2 ; python_version < "3.10"` was
applied on every Python, and with the `;` right after the clause the line was
skipped with `Failed to restore`. A line is now applied only where its marker
is true. The marker is read where pip reads it: after the requirement and
before any pip option. An empty marker, as in `numpy<2 ;`, is no marker. A line
whose marker cannot be read is skipped with `Failed to restore`.

A blank line and a comment line were logged as `Failed to restore`; they are
now passed over. A comment after a requirement is left out as pip leaves it
out: one with an apostrophe made the line `Failed to restore`, and an
`--index-url` in it was passed to pip. A line that ends in a backslash goes on
in the next line, so a marker or an `--index-url` there belongs to the
requirement. A file that starts with a byte order mark is read; its first line
was logged as `Failed to restore`.

These lines are skipped with `Failed to restore`. A line pip refuses, such as
`numpy 1.26.4`, `numpy>=1.26 <2` or `mypkg @`: of `numpy>=1.26 <2` the first
clause alone was applied before. A requirement with a `--hash` that the
installed version does not meet: the list passes no hash to pip, and on one
line such a requirement was installed without its hash before. An `--index-url`
without its address, after a requirement that has to be installed: the option
was dropped before. A line that names no package: a pip option on a line of its
own, such as `--index-url URL` or `-r other.txt`, which ran `pip install`
without a package, and a path or an address without a name, such as
`./mypkg-1.0-py3-none-any.whl` or `git+https://example.com/mypkg.git`.

A requirement in quotes, as it is written for a shell (`"numpy<2"`), is read
without them, as before. A blank that is no space, such as a tab or a no-break
space, is read as a space. The file name of an archive alone, such as
`mypkg-1.0-py3-none-any.whl`, is passed to pip as it is written. Of the options
after a requirement only `--index-url URL` is passed to pip, and a `${NAME}` is
not replaced by the environment variable, as before.

### A nodepack can ask for another nodepack from its nodes and its routes

A nodepack asks for another nodepack it needs through the API
`cm.try-install-custom-node`, and the page then asks the user to enable it.
A call from a node, `async` or not, or from a route handler failed with
`RuntimeError: asyncio.run() cannot be called from a running event loop`, and
the page asked nothing: ComfyUI runs nodes inside the event loop of its prompt
worker, and route handlers inside the event loop of the server. Only a call
from a thread of the nodepack's own reached the page. The page is now asked
from each of these places. The call returns at once, and the page is asked as
soon as the list of nodepacks is read. When the list cannot be read, the
server log says why in a line `[ComfyUI Manager API] Failed to try install`.

The question is a message of the Manager now, **Enable nodepack?**. It names
the nodepack that asks and the nodepack it needs, shows what the asking
nodepack says, and has the buttons **Cancel** and **Enable and restart**. It
was the confirm dialog of ComfyUI, with a title line of its own in the text.
A nodepack that is enabled but does not work is reported as **Nodepack not
working**, with where to look, instead of an alert. The question takes the
focus, on **Cancel**, keeps it while it is open, and gives it back; Escape
answers no. When ComfyUI is back after **Enable and restart**, the message
**Nodepack enabled** takes the place of **Restarting ComfyUI**, which used to
stay, and offers to load the page again.

### A click whose request gets no answer says that ComfyUI does not answer

When a request of a click got no answer, for example because ComfyUI was
stopped, the page showed nothing. **IMPORT FAILED** of a row, **Install**,
**Disable** and the other actions of a row and of a selection, **Install** of
a model, **Uninstall** of the Node Usage Analyzer, **Install via Git URL**,
**Install PIP packages**, **Update ComfyUI**, **Update All**, **Switch
ComfyUI**, **Share** and **Save** of the component builder said nothing.
**Install** of a registry nodepack left the Custom Nodes Manager loading, an
action whose request failed after its first one left its button loading,
**Update ComfyUI** and **Update All** left the buttons of the menu disabled,
and **Switch ComfyUI** stayed grey. Each now shows one and the same message,
**No connection to ComfyUI**: ComfyUI does not answer, so this cannot be done
now. The message asks to check that ComfyUI is running and has the error of
the browser as its reason. An action on rows that goes to the queue, such as
**Disable**, and **Install** of a model also say `No connection to ComfyUI` in
the red line under their list. The list and the buttons are usable again.

### A failed update gives back the local changes of a nodepack

An update of a git nodepack, and an update of ComfyUI that pulls its branch,
stashes the changes of the tracked files before it pulls. An update of ComfyUI
to a stable version checks out a tag without a stash and is not part of this.
When the update then failed, the changes stayed in the stash: the files were
the committed ones again, the update said only that it failed, and nothing
named the stash. A failed update now gives the changes back: the files are as
they were before the update, at the commit the nodepack was at, a change that
was staged is staged again, and no stash of the Manager is left. This holds
when the update fails before the pull, in the pull, and after it, when the
pull is undone because the submodules cannot be updated. A clone on a detached
commit is moved to its default branch before the pull; when its update then
fails it stays on that branch, and the changes are given back there. On
Windows the pull runs in a helper process: when the branch of the nodepack is
not on its remote, the helper ends without an error and the changes stay in
the stash, as before. A stash that the user made stays where it is. An update
that succeeds leaves the changes in the stash, as before, and the failure that
is shown is the same as before.

A pull that stopped halfway left the nodepack between two commits: files of
the new commit on disk while the commit was the old one, also in a nodepack
without local changes. The tracked files are now the committed ones again, and
the files that the new commit adds are removed, with the folders that this
empties, except files that the `.gitignore` of the nodepack names. A file of
the user that git does not track stays, unless the new commit has a file of
the same name: the pull replaces such a file, as before.

When the changes cannot be given back, because the nodepack is no longer at
the commit that they were made on, they stay in the stash, the files are the
committed ones without conflict markers, and the terminal log says `The local
changes are in the git stash of '<path>'`.

### `cm-cli update` prints a failure on lines of its own

The line `Updating: <name>` had no line end, so the next line ran into it, as
in `Updating: <name>ERROR: An error occurred while updating '<name>'.`. It now
ends its line. `[1/1] Post update: <name>` was printed for every nodepack, also
one whose update failed or that was already up to date; it is now printed only
for a nodepack that was updated, before its install script runs. An update of
a nodepack folder that has no `.git`, such as a link to a folder or a
ComfyUI-Manager that was not installed with git, said `Path not found: <path>`
of a folder that is there. **Update All** and `cm-cli update` now say
`Not a git repository: <path>`.

### The result of Update ComfyUI is titled Update ComfyUI

The result of **Update ComfyUI** in the Manager menu was shown in a dialog
titled **Update All**. It is now titled **Update ComfyUI**. The result of
**Update All** keeps its title.

### An update of a row that changed nothing asks for no restart

An **Update** or **Try update** of a row in the Custom Nodes Manager that
changed nothing, because it failed, for example because the fetch of the
nodepack failed, or because the nodepack was already up to date, still marked
the row `Restart Required`, and the end of the queue showed the Restart button
and `To apply the installed/updated/disabled/enabled nodepack, please restart
ComfyUI.`. Such an update now asks for a restart only when the installed
nodepacks changed, as a failed install or disable already does: the row goes
back to its button. An update that moved the nodepack to another commit still
asks for a restart, as before, including one whose install script failed after
the pull and one of a clone on a detached commit, which is moved to the tip
and reported as having nothing to update.

### A URL of GitHub is read one way for its key, its clone, its folder and its nodepack

A URL of GitHub was read by its last two parts, and the address of a clone and
the name of its folder were each taken from the URL in a way of their own. A
`repository` of the registry that ends with `/`, such as
`https://github.com/owner/repo/`, was read as `repo/`, so a clone of the
repository was listed as `unknown` and not as the nightly of the nodepack. It
is now read as `owner/repo` (#3664). When several nodepacks of the registry
name one repository, a clone of it is the nightly of the one whose
`repository` is written without a `/` at the end before one written with it,
and otherwise of the last one in the registry, as before.

A URL names a repository only when owner and name are all that follow the
host, apart from `.git`, a `/` at the end, a query and a fragment. A URL of a
branch, a folder, a file or a page, such as
`https://github.com/owner/repo/tree/main/nodes/pack`, names none. It was read
by its last two parts, and the nightly install of a registry nodepack whose
`repository` is such a URL cloned `https://github.com/nodes/pack`, which can
be another repository. That nightly is now tried at the URL as it is written,
and so is **Install via Git URL** of such a URL. A URL on
`raw.githubusercontent.com` or `gist.github.com` names no repository either:
a registry nodepack whose `repository` is a gist is cloned from the gist, and
no longer from `https://github.com/<owner>/<gist id>`.

What a clone writes about its address, the line `Download: git clone
'<address>'` and the reason when it does not go through, is written without
the user and the password of the address.

**Install via Git URL**, `cm-cli install <url>` and `cm-cli reinstall <url>`
with a URL that has a query, such as
`https://github.com/owner/repo?tab=readme-ov-file`, named the folder
`repo?tab=readme-ov-file`. They now install the repository into the folder
`repo`, or as the nightly of the registry nodepack of the repository. When
another extension asks for a nodepack through `cm.try-install-custom-node`,
a clone of its repository is found in whichever folder it is in: the folder
of the whole repository name, where an install by git URL now clones it, the
shorter folder of an earlier install by git URL, or the folder of a registry
nightly. An installed version of the registry is found as well, and a
nodepack that is enabled is not taken for disabled when a clone of it is
left in `.disabled`.

An empty `GITHUB_ENDPOINT` is no mirror. It used to make the Manager read a
URL of any host as one of GitHub, and clone `/owner/repo`. A `GITHUB_ENDPOINT`
that ends with `/` no longer puts `//` before the owner in the address of a
clone. A clone whose origin is a URL of GitHub behind a proxy, such as
`https://mirror.ghproxy.com/https://github.com/owner/repo`, is the nightly of
the nodepack of that repository whatever `GITHUB_ENDPOINT` is; when it was not
set, such a clone was listed as `unknown`. A URL behind a proxy or of the
mirror that `GITHUB_ENDPOINT` names is cloned as it is written.

In **Custom Nodes Manager**, a node that a workflow records with the
`owner/repo` of a repository of GitHub (`aux_id`) now finds its nodepack also
when the registry writes that repository with `.git` or a `/` at the end; when
several nodepacks name one repository, the page shows the one that a clone of
the repository is listed as.

### An update of a nodepack whose fetch fails is reported as failed

When the fetch of an update of a nodepack failed, for example because its
origin could not be reached, the update went on with what an earlier fetch had
brought. When that was the commit of the nodepack, the update was reported as
up to date: **Update All** said `You are already up to date.` and
`cm-cli update` said `Up to date`. When an earlier fetch had brought a newer
commit, the update made a backup branch, reset the nodepack to that commit,
ran its install script and was reported as done. Such an update now fails and
leaves the nodepack and its branches as they are, and no install script runs.
A nodepack on a detached HEAD is still checked out to its default branch
before the fetch, as before, and stays on that branch when the fetch fails.
**Update All** and the **Update** of a row in the Custom Nodes Manager list it
with `Failed to fetch:`, the path of the nodepack and the message of git,
without the user and the password of an address. `cm-cli update` prints that
reason under `ERROR: An error occurred while updating '<name>'.`, and now
prints the reason of every update that fails. The same holds when the fetch
fails again after the Manager added the folder to `safe.directory`. An update
of ComfyUI that cannot fetch already fails with the message of git, as
**Three failures say why** below describes.

### A stable update of ComfyUI works on a clone without a local `master` branch

A ComfyUI clone whose HEAD is detached at a tag and that has no local
`master` branch, only `origin/master`, is how the portable build ships. Updating
ComfyUI there with the `stable` update policy failed with
`Failed to checkout the 'master' branch`. The stable update no longer checks out
`master` on its way: it checks out the latest stable tag from where the clone
is, and compares that tag with the version the clone was at. A clone at an
older tag whose local `master` was at the latest tag moved to that tag but was
reported as already up to date, and the requirements of the new version were
not installed; it is now reported as updated and they are installed. A clone
already at the latest tag whose local `master` had later commits was reported
as updated and its requirements were installed again; it is now reported as up
to date. The log line `Updating ComfyUI: … -> …` names the version the clone
was at, where it said `nightly`.

### The start reads the installed packages when `pip list` ends with a color reset

On some consoles the output of `pip list` ends with a line that holds only
the color reset `ESC[0m`. The startup script of the Manager failed on that
line with `IndexError: list index out of range` when it read the installed
packages. A line of that output that has no version is now skipped.

### The Manager uses pip when `use_uv` is on and uv is not installed

With `use_uv = True` in `config.ini`, pip in the Python of ComfyUI and no uv,
neither as a module of that Python nor as a command on the `PATH`, such as a
new venv that kept the old `config.ini`, the start of ComfyUI stopped the
startup script of the Manager with `Neither python -m pip nor uv are
available`, and every pip command of the Manager failed the same way. The
Manager now warns `` `uv` not available. Falling back to `python -m pip`. ``
and uses pip.

### A snapshot that cannot be restored, removed or saved says why

When **Restore** or **Remove** of a snapshot failed, the message gave
`HTTP 400 Bad Request` as the reason. **Save** that failed showed no message
and said `Current snapshot saved.` at the foot of the Snapshot Manager. The
message now gives the reason, such as `Permission denied` for a snapshot file
that cannot be read or a snapshot folder that cannot be written, or
`Snapshot file not found` for a snapshot that is gone. A save that fails shows
**Snapshot not saved** with its reason, and the Snapshot Manager says the
snapshot is saved only when it is. The terminal log has the full error.

### Three failures say why

An install by Git URL that failed, a model download that failed and an update
of ComfyUI that failed showed no reason: the dialog had the HTTP status of the
answer and pointed to the terminal log, or listed ComfyUI with no reason. They
now show why in the row of what failed: the message of git, without the user
and the password of an address whatever characters they have, such as
`fatal: repository '…' not found`; the error of the download or of its
unpacking, such as `Permission denied` for a model folder ComfyUI cannot write
or `File is not a zip file`, without the user and the password of its address;
and why ComfyUI was not updated, such as the message of git, without the user
and the password of an address, when ComfyUI cannot be fetched, which the
result of the queue for ComfyUI now holds where it held `fail`. An update of
ComfyUI that cannot fetch, nightly or stable, now fails with that message; it
said ComfyUI was already up to date, or that no version tag of ComfyUI was
found. The list of versions of ComfyUI still shows the local versions when the
fetch fails.
`cm-cli update comfyui` prints the same reason. An error that says nothing has
the reason `The terminal log has the reason.`, and the dialogs no longer add
that sentence themselves. A failed install by Git URL also has the hint
`If git asks for a login, check the address: the repository does not exist or is private.`

Install via Git URL of a nodepack that is already installed said it was
installed and asked for a restart. It now says it is already installed and
nothing was changed.

### Every message of the Manager shows in that dialog

The other messages of the Manager were still written into the error box of
ComfyUI: red text whether something failed or a nodepack was installed, log
lines such as `[Installation Errors]`, and the Restart button inside a
sentence. They now show in the dialog of the result of **Update All**, which
has the look of a node of Nodes 2.0. The title says what happened, such as
**Model not installed**, and the icon and its color say whether it failed,
needs attention, is done or still runs; a failure or a warning also has a ring
of its color, as a node with an error has. What it happened to is a list of
rows, each with its reason: the answer of the server, its HTTP status or the
exception. Text the Manager did not write, such as a traceback, a path or an
address, is in a block of its own with a **Copy** button; for a traceback its
last line, the error, shows first. The title and the buttons stay on the
screen however long the message is, and only the body scrolls. **Restart**
stands out when a restart is needed, **Close** otherwise.

A failed update of ComfyUI is listed with the nodepacks that were not updated.
A model whose download failed no longer shows Refresh Required, and the Model
Manager asks for a refresh only when a model was installed. An import failure
for which no error was recorded now says so; it showed nothing. When the error
message cannot be read, the message says so and why. When the Snapshot Manager
cannot read the list of snapshots, it closes and the message says why; it
stayed open and empty, and said nothing.

A request that the Manager refuses shows the same in every window. A refusal
by the security level reads `The security level of the Manager does not allow
this action.` and needs attention, also for an install, an update, a fix or
an uninstall of a nodepack, the install of a model and the enable of a
nodepack that another extension asks for; a ComfyUI too old for the Manager
is a failure that says `Update ComfyUI to use the Manager.`. Where the server
gives its own reason for a refusal, such as a channel that is not allowed,
that reason is shown, and the refusal is a failure; it said the security level
did not allow it. The queue answers a refusal by the security level with
`{"error": "security_level"}`, as the other routes do; it answered with a
text.

The texts of the Manager say nodepack for what is distributed and installed as
one, and custom node only for a node in it: its messages, the line at the foot
of its windows, the help of `cm-cli`, the answers of the server and the log
said node pack or custom node for a nodepack. A count of one says `1 nodepack`.
The button **Update All Custom Nodes** is **Update All Nodepacks**; the other
names of the menus and buttons, such as **Custom Nodes Manager**, are as they
were.

### Update All shows its result in a dialog of its own

The result of **Update All** was written into the error box of ComfyUI: red
text, with the Restart button in the middle of a sentence. The stylesheet of
ComfyUI takes the underline of a link and the bullets of a list, so the link
of an updated nodepack looked like the text around it. The result now has a
dialog of its own, with the frame of the Manager menu. It says what happened
to ComfyUI and lists the nodepacks that were updated and the ones that
failed, each a link to its repository where the result has one, underlined,
with **Close** and **Restart** below.

The result asks for a restart only when ComfyUI or a nodepack was updated. A
failed update of ComfyUI with nothing updated asked for one. When a nodepack
failed and ComfyUI was up to date, the result now says that of ComfyUI too.

### The Restart button restarts also when an extension translates its label

The Restart button of the Manager menu restarted ComfyUI only when its label
read `Restart`. When an extension translated the label, a click asked the
queue to stop instead and showed "Remaining tasks will stop after completing
the current task.", and ComfyUI kept running. The button now restarts or stops
by whether the queue is running, whatever its label says.

### A Manager dialog is drawn with a custom theme

A custom theme of ComfyUI has an id that its author writes, such as
`Dark (Better)`. **Custom Nodes Manager**, **Model Manager** and **Node Usage
Analyzer** put that id into a class name of the dialog, and a browser refuses
a class name that holds a space: with such a theme the dialog stayed at its
loading message and showed no rows. The dialogs also took their light look
only for the theme with the id `light`, so a custom light theme got the dark
grid and the link colors that are meant for a dark background.

A dialog now takes its look from the theme itself: light for the built-in
light theme and for a custom theme that declares `light_theme`, dark for every
other theme. The id of a theme is no longer used as a class name.

### An install by git URL is cloned into the folder of the whole repository name

**Install via Git URL** and `cm-cli install <git url>` named the folder of the
clone after the repository name up to its last dot: `ComfyUI-Qwen3.5-VL` was
cloned into `custom_nodes/ComfyUI-Qwen3`, while an install of the same
nodepack from **Custom Nodes Manager** clones it into `ComfyUI-Qwen3.5-VL`. A
URL that ends in `.git` was not affected. When the list had been loaded before
the install by URL, an install of the nodepack from it cloned the repository a
second time. The clone is now in the folder of the whole name, as from the
list. A repository that an earlier install by URL cloned into the shorter
folder stays there and is still recognised as installed: an install of its URL
again is answered as already installed and changes nothing.

### Uninstall deletes a registry or nightly nodepack on Windows

On Windows, uninstalling a registry or nightly nodepack that is a git clone
failed with `[WinError 5] Access is denied` on a file under
`.git\objects\pack`, which git makes read-only. The deletion scheduled for the
restart failed the same way, so the nodepack stayed installed. Both now clear
the read-only attribute of what Windows refuses to delete and delete it again.


### Nodepack actions are scheduled for the restart, and can be canceled

In **Custom Nodes Manager** and the other dialogs of the Manager, install,
reinstall, uninstall, update, version switch, fix, enable and disable of a
nodepack were carried out at once, except the version switch of a registry
nodepack and, on Windows or with `always_lazy_install`, the install scripts,
which waited for the restart. Now the server checks the action as far as it
can without doing it, and schedules it. The security level and the
`allow_git_url_install` setting that a request needs are checked when its
action is scheduled, not again when the start carries it out. The next start of ComfyUI carries the
scheduled actions out before the custom nodes are loaded, and then restarts
once more, as it does after install scripts. What the start printed, such as
the reason a scheduled action failed, reaches the console and the log file
before it restarts; with `PYTHONUNBUFFERED` set, its error lines were lost at
the restart. When the start cannot carry the scheduled actions out, for example
because `cm-cli` does not start or the report of an earlier start cannot be
removed, they stay scheduled and the start does not
restart; an action that the start did not reach because an earlier step failed
is shown as failed with the reason of that step. A file of scheduled actions
that cannot be read, such as one with an unknown version, is not tried again
at every start: the start sets it aside once as
`reserved-actions.unreadable.json`, carries nothing out, and its first page
says that the scheduled actions could not be read and why (`last_unreadable`
of `GET /manager/reserved`); while ComfyUI runs, the server neither schedules
nor cancels anything over such a file. A row shows what is scheduled,
such as `Install scheduled` or `Switch to 1.2.0 scheduled`, with a `Cancel`
button in place of its buttons, and **Restart** is offered, with the line `The
actions are scheduled. Restart ComfyUI to carry them out, then refresh the
browser.`, while anything is scheduled, also after the browser is reloaded. A
scheduled action of a nodepack that has no row in the list, such as the install
by Git URL of a repository that the list does not have, is shown under that
line with the name of the nodepack, its label and `Cancel`. A scheduled action can
be canceled wherever it could be scheduled. A later action on the same
nodepack replaces the scheduled one, and an action that asks for what the
nodepack already is, such as Enable of a nodepack whose disable is scheduled,
cancels the scheduled one. A request that changes nothing, such as Install of a
nodepack that is already installed, schedules nothing and asks for no restart;
the queue answers `skip` for it, and for a request that only cancels a scheduled
action, where it answered `success`. Such a request says what it canceled: the
`done` event of the queue has `nodepack_canceled`, and the Custom Nodes Manager
shows the nodepack under `Scheduled action canceled` with `Its scheduled
<action> was canceled.`
An Enable request that names no version, for a nodepack that is not
disabled, asked the registry for the version `None` and failed with `not
available node: <id>@None`. It now enables the installed nodepack: one that is
enabled is left as it is and answered `skip`, and one that is not installed is refused with
`Specified inactive node not exists: <id>`.
**Update All** schedules the update of each nodepack that has nothing scheduled,
and leaves an action that is scheduled while it runs as it is;
a registry nodepack that is up to date is skipped as before. The update of a
nightly or unknown nodepack is scheduled without fetching its repository, so
it is scheduled also when there is nothing new, and the start then reports it
as `Up to date`. The result dialog of Update All lists the nodepacks whose
update it scheduled, says when the update of ComfyUI is scheduled, and asks for
a restart while anything is scheduled. After the actions of a batch in the
Custom Nodes Manager or the Node Usage Analyzer, the status line says how
many were scheduled, such as `3 actions scheduled`, where it said that they
were done, until a cancel goes through, after which it shows the count of the
list again. The rows that were selected for a batch stay selected, so the
selection bar of the Custom Nodes Manager offers `Selected <n> scheduled` with
`Cancel` for the ones it scheduled. **Install via Git URL** schedules its
install too; an address that is not one is refused at once with the reason, and
a nodepack that is already installed is answered at once with `Nodepack
already installed`, which also says when a scheduled action of it, such as its
uninstall, was canceled by the request. That holds for a nodepack that the
registry does not list when the address is the one it was cloned from; another
repository in its folder is refused with `Already exists:`. An address with a user or a password
is not installed from the page: the request is refused with `An address with a
user or a password is not installed from the page: let a credential helper of
git give the login for its host, or install it with cm-cli.`, and `cm-cli
install` installs such an address at once as before. The messages of Install
via Git URL name the address without its user and password. A scheduled action that failed is shown once in the
browser after the restart, and by a later page when the first one went away
before it was shown, in the dialog `Scheduled action failed`: each row
is the title of the nodepack where the nodepack list has it, else its name,
with `The scheduled <action> failed:` and the reason, such as the message of
git for a clone or why ComfyUI was not updated. When an install by Git URL
failed, the dialog has the hint `If git asks for a login, check the address:
the repository does not exist or is private.` Model downloads, pip installs and
snapshot restores work as before.

**Update ComfyUI**, **Switch ComfyUI** and the update of ComfyUI that **Update
All** asks for are scheduled too, as one scheduled action of ComfyUI: while one is
scheduled, its button reads `Cancel ComfyUI update` or `Cancel switch to
<version>`, and Update All leaves it as it is. The start carries it out after
the scheduled nodepack actions and installs the requirements of ComfyUI at once,
as `cm-cli update comfyui` does, so a requirement that ComfyUI pins below the
installed version is installed at that version. A switch now installs the
requirements of the version it switches to, and sets the update policy when it
is carried out, so a canceled switch leaves the policy as it was. A switch to
the release that ComfyUI is at is scheduled while the update policy is not
`stable-comfyui`, and sets it; under that policy it changes nothing. An update of
ComfyUI is scheduled without fetching its repository, so it is scheduled also
when there is nothing new, and the start then reports `ComfyUI is already up to
date.` when the requirements of ComfyUI are installed as well. The queue answers `success` for a scheduled update of ComfyUI, where it
answered `success-stable-<version>`, `success-nightly` or `skip`. An update or
a switch that cannot fetch the repository of ComfyUI fails and leaves ComfyUI
as it is, and one that moves ComfyUI to another commit installs the
requirements of that commit. When a requirement of ComfyUI cannot be installed,
the other requirements are installed, and the update or switch reports which
did not, where it stopped at the first one and reported only `Updating ComfyUI
has failed.`. An update that finds ComfyUI already at its target installs the
requirements that are not installed, so asking for the update again tries a
requirement that could not be installed again; while it still cannot be, the
update reports `ComfyUI is already up to date, but some of its requirements
could not be installed: …`. An update or a switch starts pip only for a
requirement that the installed packages do not meet. A nightly update that fails after it moved ComfyUI from a
release to its default branch puts ComfyUI back at that release, where it left
it on the default branch without the requirements of that branch. A nightly
update of a `master` that is ahead of its remote says it is up to date and
installs nothing, where it installed the requirements again. Updates and
switches of ComfyUI fetch from the remote that its `master` branch tracks, and
from the first remote otherwise, where the update to the newest release fetched
the first remote only; a switch to nightly, and a nightly update of a ComfyUI
that is at a release, check out the default branch of that remote too. An update to the newest release whose fetch fails
was carried out with the releases already in the repository, and is now a
failure; an update of a ComfyUI whose repository has no remote is now refused
with `ComfyUI has no remote to update from` when it is asked, where an update to
the newest release used the releases in the repository, and a switch to nightly
with `ComfyUI has no remote to switch from`, as the release refused it. A switch to a
version that is not a tag of the ComfyUI repository is refused. A switch that was scheduled is not carried out when ComfyUI moved since it was
scheduled and the switch would now move it to an older version; it has to be
scheduled again. On a ComfyUI
older than v0.2.3 the Manager can no longer update ComfyUI itself; update such a
ComfyUI with git.

`cm-cli` carries out every command at once: `cm-cli update` switched a
registry nodepack only at the next start, and `cm-cli update`, `cm-cli fix`
and `cm-cli install <git url>` ran the install scripts at the next start on
Windows or with `always_lazy_install`. When `cm-cli update comfyui` cannot
fetch the repository of ComfyUI, it reports `Updating ComfyUI has failed:` with
the message of git and leaves ComfyUI as it is. It reported `ComfyUI is already up to date.` when
ComfyUI was at the commit that it had fetched last, and otherwise moved ComfyUI
to that commit and reported `ComfyUI is updated.`; on a branch it kept the
previous commit in a `backup_<time>` branch. When the folder of an enabled
registry nodepack is gone, `cm-cli update` prints `ERROR: An error occurred
while updating '<id>'.`, where it printed `[ UPDATED ]: <id> => (<version> ->
None)`, and a scheduled update of a nodepack that is not enabled in the kind it
names, or whose folder is gone, ends with `Update not available:
<id>@<version>`. An install of a nightly or unknown
nodepack into a folder that is already there is refused with `Install path
already exists: <path>` before it clones, where the clone failed. `cm-cli clear`
also removes the scheduled nodepack actions, also while ComfyUI runs. The server now always puts
install scripts off to the next start, as with `always_lazy_install`, so the
setting has no effect any more; a `config.ini` that has it still loads.

When the folder of a registry or nightly nodepack could not be deleted, its
deletion was scheduled for the restart, and the uninstall still reported
success: `cm-cli uninstall` printed `[UNINSTALLED]`, and the Manager forgot
the nodepack until its next scan, while its folder stayed where it was. The
uninstall now fails with `Removal has not completed. Scheduled for deletion
upon restart:` and the folders, and the Manager keeps each version whose
deletion was put off as installed until the restart deletes it. A version
that was deleted is removed as before. An unknown nodepack, which the
registry does not list, and a folder of a registry nodepack that the Manager
did not install, whose folder could not be deleted are now put off the same
way; their uninstall failed with the error of the deletion, left part of the
folder, and nothing deleted the rest. A scheduled uninstall that the start
carries out is reported the same way, and the same start deletes what it
could not and then reports the uninstall as done, and as failed with that
message only while a folder stays. The entry of such an uninstall in
`reserved-actions-result.json` lists the folders under `deletions_put_off`,
and a later start that carries out put-off deletions and finds none of them
left reports the uninstall as done as well. A deletion that fails again at a start stays put off to the next
start; the start dropped it, and every later start loaded what was left of the
folder. An uninstall of a nodepack whose folder is a symbolic link removes the link and
leaves what it points to, where it failed and every start failed to delete the
link again; the start deletes a put-off link the same way, also one whose
target is gone. When the start cannot rewrite `install-scripts.txt`, it logs why, leaves
the file as it was and goes on, without the restart that the file would ask for. The restart now deletes a disabled version whose deletion was put
off; it refused it as `not a nodepack path`. A deletion whose folder is
already gone is logged as `already deleted`, where the restart logged it as
`not a nodepack path` too. When `cm-cli` or the start installs, reinstalls,
switches, updates, fixes, enables, disables or deletes a nodepack at the place
of a deletion that was put off, or finds it there already installed, that
deletion is dropped, so the restart no longer deletes the nodepack that is
there afterwards. The same holds for such a request through the queue or
Install via Git URL: an install that finds the nodepack installed, an enable
that finds it enabled, a disable that finds it disabled and an update that
finds it up to date drop the put-off deletion when they are asked. Update All
drops none: it leaves out a nodepack whose deletion is put off, and its update
of a nodepack that is up to date leaves the put-off deletion as it is. When the deletion cannot be
dropped because `install-scripts.txt` cannot be written, such an action fails
before it changes anything; an uninstall goes on and logs a warning. A disable or enable moves the folder of a nodepack in one
rename, and creates `.disabled` first when it is missing; on Windows the first
disable of a git clone copied it into `.disabled`, could not delete the
read-only files of the original, and left both.

### The nightly of a registry nodepack is cloned from the repository of the registry

A channel entry of a repository that the registry does not list is known by
the name of its repository. When that name is the id of a registry nodepack
of another repository, a nightly install of the id on the default channel
took the channel entry: `cm-cli install <id>@nightly` cloned the other
repository as the nodepack, and **Custom Nodes Manager** cloned it or the
repository of the registry, depending on whether its list had been loaded. The
nightly of a registry nodepack is now cloned from the repository that the
registry gives for it, on both paths. A nightly install that **Custom Nodes
Manager** queued is cloned from the repository that its request found, also
when the registry gives another one by the time the queue runs. A registry
nodepack that has no repository has no nightly, also when a channel entry has
its name. On another channel, such as `forked`, the entry of that channel with
the name is used as before, and so is the lookup of an `unknown` install.

### A nightly install is checked by the repository that the Manager finds

Choosing `nightly` in **Custom Nodes Manager** for a nodepack of the registry
that has no repository said `A security error has occurred`, and the log
asked for `allow_git_url_install`. With that setting on, the install was
queued and failed with `Invalid git url:`. The check that was to refuse it
compared a list with `None`, and never held. The answer is now `Following
node pack doesn't provide `nightly` version: <id>`.

The security check of a nightly install read the repository from the
request, and the install clones the repository that the Manager finds for the
nodepack in the channel or in the registry. The check now takes the
repository that the Manager finds when the request arrives, whatever the
request says. A request for a channel that is not allowed is refused with the
reason of the channel.

### A failed install that installed nothing no longer leaves its row at Restart Required

In **Custom Nodes Manager** every task that ended marked its row `Restart
Required`, and the end of the queue showed the Restart button and `To apply
the installed/updated/disabled/enabled custom node, please restart ComfyUI.`
So an install whose clone failed asked for a restart with nothing installed.
The server now tells the page for each task, and again at the end of the
queue, whether a restart is needed. An install or a disable that failed and
left the installed nodepacks as they were needs none: the row goes back to
its button, and the Restart button is shown only when a task of the queue
needs it. Every other task asks for a restart as before, also a failed fix,
uninstall, update or reinstall, which can have changed what the list of
installed nodepacks does not show.

### The log file keeps the traceback of `logging.exception`

A record logged with its exception, by `logging.exception` or
`exc_info=True`, reached the log file, `comfyui.log` in the user directory,
as its message alone: `Failed to prepare ...: [Errno 13] Permission denied`,
with no traceback and no file or line that raised it, while the console
showed the traceback. The log file now has the traceback after the message,
and the stack of a record logged with `stack_info=True`, as a `Formatter`
writes them.

### `cm-cli deps-in-workflow` names the nodepack that the workflow records

For a node type that several nodepacks register, such as `SDXLPromptStyler`,
`cm-cli deps-in-workflow` named the first of them in
`extension-node-map.json`, whatever the workflow said, so the dependencies
file could install another nodepack than the one the workflow was made with
(#2666).

A node of a workflow has the registry id of its nodepack as `cnr_id`, or its
GitHub repository as `aux_id`. Of the nodepacks that register the type, the
one with that repository is named now, by `cnr_id` first. Two nodes of one
type that record two nodepacks give both. A node that records neither, or a
nodepack that does not register the type, is the first nodepack as before. A
`cnr_id` is looked up in the list of the registry that the command has, which
with `--mode cache` is the cache of the Manager.

### Install via Git URL takes an SSH or token URL

Installing a nodepack by a git URL read the part after the last `@` as a commit,
so the user of `git@github.com:owner/repo.git`, `ssh://git@host/owner/repo.git`
or `https://user:token@host/owner/repo.git` was read as one. The install cloned
`git`, `ssh://git` or `https://user:token`, into a folder of that name, and
failed. Only an `@` in the path, as in `https://github.com/owner/repo@<commit>`,
names a commit now, also after such a URL.

A URL is taken for a GitHub repository by its host. A URL of another host
with the word `github` in its user or its path, such as
`https://gitlab.example.com/owner/github-tools.git`, was cloned from
`https://github.com/owner/github-tools`.

The user and the password of an `http` or `https` URL are given to git apart
from the URL, for the host of that URL only, and the repository is cloned from
the URL without them. A clone from the URL with them keeps them in the URL of
`origin`, from where a snapshot takes them, and in the URL of a submodule with
a relative URL, and the install and git print them. A credential helper of the
user is not asked for them and is not given them. An update of such a nodepack
asks the credential helper of git. A GitHub URL with a user and a token is
cloned without them, as before: a token of GitHub is for the credential helper
of git. A user without a password is the user that git asks the credential
helper for. git reads this from its environment since 2.31, and an older git
clones without the user and the password. A clone that a snapshot restores is
made as before.

On Windows an install of `<url>@<commit>` ended at the tip of the default
branch, also for a commit that the repository does not have: the helper script
that clones there was not given the commit. It is given the commit, checks it
out and brings the submodules to it.

### An install by a git URL clones the repository, also one that the registry lists

`cm-cli install <url>` and **Install via Git URL** did not clone a repository
that the registry lists: they asked the registry for the latest version of
that nodepack and unpacked its archive, and said `[INSTALLED] <url>` as for a
clone. The folder had no `.git`, and what the repository got after that
version was not in it. The same URL with `@<commit>` was cloned.

The URL without a commit is now cloned as well, as the nightly of the
nodepack, and the clone is of the URL that was given. A registry version of
the nodepack that is enabled is disabled for that clone. A nightly of the
nodepack that is already installed is kept as it is, and nothing is cloned. A
URL with `@<commit>` is cloned as before. The install also takes `--no-deps`
for such a repository now.

A nightly install over an enabled version disabled that version first, and
left the nodepack with no enabled version when the repository could not be
cloned. The version is now enabled again in that case. A clone that arrives
and whose install script then fails stays in place with the version disabled,
as before. This is also so for `cm-cli install <id>@nightly` and for a switch
to `nightly` in **Custom Nodes Manager**.

A nightly install of a nodepack that the registry lists and the channel does
not failed with `Node '<id>@nightly' not found` (#1812). That is why the
install by a URL was moved to the registry version in 3.32. The repository of
such a nodepack is now taken from the registry: `cm-cli install <id>@nightly`
installs it, and `cm-cli reinstall` of its nightly clone clones it again,
where it said `not found` and left the clone.

### A folder can be a channel of a private network

With `network_mode = private`, a line of `channels.list` can name a folder,
such as `private::\\NAS\comfy\channel` or `private::/srv/comfy/channel`. Such a
line was refused with `An invalid channel was used`: the channel was in the
Channel menu, and its list did not load. The folder is now read as a channel,
so a closed network needs no web server for its own `custom-node-list.json`.
Only a folder that is written in `channels.list` is a channel, and only on a
private network. A folder that a request names, or that only `channel_url` of
`config.ini` names, is refused as before.

With another `network_mode` the folder is refused, and the refusal names the
channel as `channels.list` names it and the setting that it needs, not the
folder. The Custom Nodes Manager shows it in place of
`Failed to get custom node list.`, an install from that channel reports it,
`cm-cli show` prints it in place of a traceback, and the start logs it as a
warning. A refused channel no longer stops the tasks of the start with a
traceback. For a channel that `channels.list` does not have, the Custom Nodes
Manager, `cm-cli` and an install say that a channel has to be in
`channels.list`, without its URL or folder.

### A list request without `mode` is answered

`GET /customnode/getlist`, `/customnode/getmappings` and
`/externalmodel/getlist` answered 500 with `KeyError: 'mode'` when the
request had no `mode` (#2740). Such a request is now answered as one with
`mode=cache`. The pages of the Manager always send `mode`, so nothing changes
for them.

### The Version column no longer shows an older registry version as an update

The Version column of the Custom Nodes Manager showed `[↑<version>]` whenever
the installed version was not the latest version of the registry, so a
nodepack installed at 1.78.1 showed `[↑1.47.0]` when the registry had 1.47.0
as its latest (#3272). The arrow is now shown only when the version of the
registry is newer. For a version that is not only numbers, such as
`2.0.0rc1`, an enabled nodepack shows the arrow when an update is offered for
it, and a disabled one is as before. The **Update** button is not changed: it
was already offered only for a newer version.

### aria2 does not download a file that is already there

With aria2 as the downloader, an install of a model whose file was already in
its folder downloaded the model once more. aria2 saved the download next to
the file under another name (`<name>.1.<ext>`), and the install was reported
as done. Nothing is downloaded now and the file that is there is kept, as
with an install without aria2. A part of a file that aria2 keeps a control
file for (`<name>.aria2`) is still continued.

### An aria2 on the same machine can be the downloader

With aria2 as the downloader, the Manager asks aria2 to save a file into
`/models/...` or `/custom_nodes`, which is where the container of
`docs/en/use_aria2.md` sees the folders of ComfyUI. An aria2 that runs on the
same machine without a container cannot write there, and its downloads failed
(#2999). With `COMFYUI_MANAGER_ARIA2_SAME_PATHS=true` the Manager gives aria2
each folder as ComfyUI sees it. Without the variable nothing changes.

### A download through aria2 that fails is reported as failed

With `COMFYUI_MANAGER_ARIA2_SERVER` set, the Manager did not look at what
aria2 did with a download. A model was reported as installed when aria2 had
failed the download, or had saved the file in a folder that ComfyUI does not
read. A download that aria2 had queued behind others was not waited for: a
model was reported as installed before its file was there, and the install of
a registry nodepack failed with `Failed to extract archive`. An install now
waits for a download that aria2 has queued, and fails with the error of aria2
when aria2 fails the download, or when the download is paused or removed in
aria2 before it is complete. It also fails when the file is not where
ComfyUI reads it, as when aria2 does not see the ComfyUI folder as `/`
(`docs/en/use_aria2.md`): the terminal names the folder that aria2 wrote to.
When the download of the archive of a registry nodepack fails, the part that
was downloaded and the control file of aria2 no longer stay in `custom_nodes`.

### The list of the Custom Nodes Manager is drawn when two node mappings name one nodepack, and a nodepack lists its own nodes

A node mapping is put on a nodepack by its id or the URL of its repository,
and also when the last part of its git URL or its `title_aux` is the name of
the nodepack. So two node mappings can name one nodepack. In the Custom Nodes
Manager the second mapping replaced the nodes of the first. When another
nodepack had a node of the first mapping, the page failed with `TypeError:
Cannot read properties of undefined (reading 'conflicts')` and drew no list
(#2502). A node that both mappings name showed a conflict with no other
nodepack, or each other nodepack twice. The list is now drawn, and each
conflict names each other nodepack once.

A nodepack that has nodes in a mapping of its own, by its id or by the URL of
its repository, lists the nodes of those mappings. A mapping that only names
it, by the last part of a git URL of another repository or by `title_aux`,
is left out for it. A nodepack without nodes of its own lists the nodes of
the mappings that name it.

### The Model Manager finds a model in a subfolder of an extra model path

A model whose folder in the list has a subfolder, such as `checkpoints/SD1.5`,
was shown as not installed when its file was in that subfolder of a folder
that `extra_model_paths.yaml` adds (#1844). The Model Manager now also asks
ComfyUI where the file is. ComfyUI looks in every folder it has for the first
part of the path, the extra ones included, so the model is shown as installed.
A model that was shown as installed before still is.

### A conflict in the Custom Nodes Manager counts only enabled nodepacks

The Nodes column of the Custom Nodes Manager counted a conflict for every
node name that another nodepack in the list also has, whether that nodepack
is installed or not. An enabled nodepack showed `N conflicts` for nodepacks
that are disabled or not installed, which ComfyUI does not load (#3092,
#3273). A conflict now counts only another enabled nodepack. An enabled
nodepack shows `N conflicts`, and its node list says
`Conflict with enabled packs`. A disabled or not installed nodepack shows
`N potential conflicts` for the enabled nodepacks it would conflict with, and
its node list says `Potential conflict if installed/enabled with`. In the
Nodes column `N potential conflicts` takes two lines. Two nodepacks that are
both not enabled show nothing for each other.

### An install without a version enables a disabled registry nodepack, and an enable request fails for one the registry data does not list

An install without a version did not see a registry nodepack that was
disabled: with the nodepack disabled at 1.0.0 and the registry at 2.0.0,
`cm-cli install <id>` installed 2.0.0. It now enables 1.0.0, with no download
(#3469, #3528). Where the folder of the newest disabled version is gone, it
enables the newest version whose folder is there.

A request to enable a disabled nodepack that the registry data does not list
was answered with success, and nothing was enabled. It is now answered with
400 and `Specified inactive node not exists: <id>`. The Custom Nodes Manager
shows such a nodepack as not installed and has no **Enable** for it, so the
page does not send this request.

### An install from a Git URL installs the dependencies when Windows cannot read `requirements.txt`

An install of a nodepack from a Git URL (**Install via Git URL**,
`cm-cli install <URL>`, `cm-cli install-deps`) read its `requirements.txt` in
the encoding of the locale, which on Windows is the ANSI code page. A UTF-8
file with a Chinese or Korean comment failed with `UnicodeDecodeError`, and
the nodepack was cloned without its dependencies (#3520). When the locale
cannot read the file, the install now reads it in the encoding that `chardet`
names, if every line is printable ASCII outside its comment. Otherwise, as
for a file that is not text or a requirement with a non-ASCII path, it fails
with the same error as before. Such a failure no longer installs the lines in
front of the byte it fails on.

### A nodepack that only the registry lists shows Update when the registry has a newer version

A nodepack that is in the registry and not in the node list never showed
**Update** in the Custom Nodes Manager, and the Update filter did not list it,
even when the registry had a newer version (#3220, #3261). The row showed
**Try update**, which did update it, but nothing said that an update was
there. The row of an enabled nodepack of this kind now shows **Update**, and
the Update filter lists it. A nodepack installed as nightly gets no **Update**
this way, as for a nodepack of the node list. When such a nodepack failed to
import and has a newer version, its row shows **Update** in place of
`IMPORT FAILED ↗` and **Try fix**, as the row of a nodepack of the node list
already did. The Import Failed filter still lists it.

### The log file has no color codes of the console

The Manager writes what ComfyUI prints to the console and to the log file,
`comfyui.log` in the user directory. The color codes of the console, such as
`ESC[32m`, went into the file as well, where an editor or `grep` shows them as
text (#3315). They are now left out of the file, and the console keeps its
colors. To keep them in the file as before, set
`strip_ansi_file_logging = false` in `config.ini`.

### The Node Usage Analyzer counts the nodes inside subgraphs, and Uninstall Selected uninstalls

The Node Usage Analyzer counted only the nodes at the top of a workflow, not
those inside a subgraph, and left out a workflow that had a `null` node. A
nodepack that was used only there showed 0 workflows and was offered for
uninstall. The nodes of every subgraph are now counted, and a workflow with
a malformed node is counted without that node (#3285). A node whose `cnr_id`
is not text stopped the whole count with
`TypeError: cnrId.toLowerCase is not a function`. Such a `cnr_id` is now left
out.

**Uninstall Selected** uninstalled nothing. The page said to restart ComfyUI,
and the uninstalls ran at the next Update All, where a nodepack that only the
registry lists failed with `An error occurred while uninstalling 'None'.` The
uninstalls now run at once. When the queue cannot be started, the page says
`Couldn't start the uninstall queue (HTTP <status>). Nothing was
uninstalled.`, and the uninstalls still run at the next Update All, as
before.

### The PyTorch restore after a nodepack installs the builds that were installed before

When a nodepack changed torch or torchvision and the torch from before had
no local label, Manager installed the newest releases, and through uv
nothing. For a torch with a label it installed the versions of a table that
ends at 2.7.0, or the newest nightly build. A nodepack that removed torch,
or removed torchvision and left torch as it was, ended the restore with
`Failed to restore PyTorch`.

Now Manager installs each of torch, torchvision and torchaudio that is not
the build it was before as that build, such as `torch===2.14.0+cu130` from
`https://download.pytorch.org/whl/cu130`. A torchvision or torchaudio whose
build cannot be had is replaced by one that fits that torch. A package that
this torch requires is installed again with it when another package wrote
over one of its files, as a torch of another CUDA version does with the
CUDA libraries. A last command resolves torch with torchvision and
torchaudio: what fits that torch stays, what does not is replaced, and a
dependency that the nodepack removed comes back.

Then Manager checks in a separate process that torch, torchvision and
torchaudio work. For a torch that does not, the packages it requires that
lack a file are installed again. A torchvision or torchaudio that does not
is installed again from torch's index. What still does not work is named in
an ERROR line. When the torch from before cannot be had, Manager restores
by its version table as before; the table now goes up to 2.15.0. With uv,
the command that installs torch, or a changed torchvision or torchaudio, at
its build is sent only in a form that a dry run resolved, and once more
when it fails while it installs. For safety the restore does not start when
the disk has less free space than it can take: twice the size of what it
installs again with pip, one and a half times with uv. pip runs without its
cache during the restore, so that it holds each wheel once.

### cm-cli reinstall keeps the version that is installed

`cm-cli reinstall <nodepack>` without a version removed the nodepack and
installed the latest version of the registry, whatever was installed: 1.0.1
became 1.0.2, and a nightly clone became a registry version. It now installs
the version that is installed, enabled or disabled, and a nightly clone is
cloned again. A registry nodepack named by its URL is reinstalled as one named
by its id, also with `@<version>` or `@nightly`; the version that a URL named
was dropped before, and the latest one installed. A nodepack that is not
installed gets the latest version, and `<nodepack>@latest` or
`<nodepack>@<version>` installs what it names, as before. When the registry no
longer has the version that is installed, the reinstall fails with `not
available node: <nodepack>@<version>` and the nodepack stays as it is;
`<nodepack>@latest` installs the latest one. A nightly clone of a nodepack that
the node list of the channel lacks is not cloned again: the reinstall says
`Node '<nodepack>@nightly' not found` and leaves the clone as it is.

### cm-cli prints a value in square brackets, and a line for each nodepack it counts

cm-cli printed every line through rich, which reads a lowercase word in square
brackets as markup and drops it, and typer shows a help text the same way.
`cm-cli fix` named no version for a git nodepack (`[unknown]`, `[nightly]`),
and an install of an id that no list has ended with `not found in` and nothing
after it. The name of a nodepack, a reason, a title or an author of the node
list, a changelog line, a path or the name of a snapshot lost a part in square
brackets that starts with a lowercase letter, and a path lost a backslash
before a bracket. cm-cli now writes every line as it is, as the Manager writes
its own, a coloured line in its colour. A line longer than the console is wide
is no longer broken in two, which was at 80 columns where no terminal is
attached, as in a script, and a code such as `:bug:` in a value is no longer
turned into an emoji. `--help` showed no text for `--mode` and for the argument
of `show`, `simple-show`, `update`, `enable`, `disable`, `fix` and
`cli-only-mode`. These texts are now written without their brackets, as
`remote|local|cache`, and read the same with and without rich. `cm-cli
simple-show` refused a word that is no list with the tags of a colour around
the line: `[bold red]Invalid command: ...[/bold red]`. The reason of a failed
`cm-cli fix` had an `f` before it. `cm-cli disable all` printed no line for the
Manager and `cm-cli fix all` none for a disabled nodepack, so each skipped a
number; both print a line now, as `update all` does. `cm-cli
restore-dependencies` counted `__pycache__` as a nodepack. `cm-cli install`
printed a line of its own before each nodepack: `install_node exit on
fail:False...`.

### A git nodepack that a snapshot lists as disabled is restored as disabled

A snapshot lists each git nodepack with whether it was disabled when the
snapshot was saved, and a restore did not read that, with `cm-cli
restore-snapshot` and from the Snapshot Manager alike. A nodepack saved as
disabled was enabled when it was disabled, left enabled when it was enabled,
and cloned when it was not installed. It is now left disabled, disabled, and
not cloned. A nodepack saved at a version of the registry keeps its git clone
disabled: that clone is restored when the version could not be, as before,
where the node list of the machine that restores knows the URL of the clone.
Where a URL has an enabled and a disabled clone installed, a snapshot lists it
as enabled, with the commit of the enabled clone; it listed the clone it read
last.

### A disable or an enable does not move a nodepack into a folder that exists

Disabling a nodepack moves its folder into `custom_nodes/.disabled`, and
enabling moves it back. Where the folder it moves to was already there, as with
an enabled nodepack and a disabled copy of it, the nodepack was moved inside
that folder (`.disabled/<name>/<name>`) and reported as disabled. `cm-cli
disable`, the Disable button, a restore that disables a nodepack, and an enable
or an install that first disables the enabled version all did so. The disable or
enable now fails with `Destination already exists: <folder>` and the nodepack
stays in its folder. An enable or an install that first disables the enabled
version now looks at its own folder before it does so, and stops when that
version cannot be disabled, so one that is refused changes nothing. The Disable
and Enable buttons reported success for a disable or an enable that the Manager
refused; they now report the failure, and the terminal says why. The Custom
Nodes Manager shows the reason of a refused enable as well. `cm-cli install`
printed its `ENABLED` line for an enable that failed; it now prints the error.
An install that first enables a disabled version stops when that enable fails;
it went on to switch the version of whatever was in the folder.

### Both URLs of the default channel are the default channel

The default channel is served at
`https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main` and at
`https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main`, and
Manager took only the first as the default channel. Manager 4 writes the
second into the same `config.ini` and `channels.list`. With the second as
`channel_url` of `config.ini`, or as the `default` line of `channels.list`,
the start stopped with `An invalid channel was used`, the list of the Custom
Nodes Manager failed to load, and the channel menu showed no channel. Both
URLs now mean the default channel: the lists are read from one set of cache
files, the registry nodepacks are listed, and `default` is selected.
`config.ini` and `channels.list` are left as they are.

### Every place reads a line of requirements.txt the same way

Each place that installs the `requirements.txt` of a nodepack line by line
read a line its own way. A URL was cut at its `#`, so
`git+https://host/repo#subdirectory=sub` installed the root of the
repository, which pip and uv refuse as no Python project. A requirement
followed by `--index-url URL` went to the installer as one argument, which it
refuses, in an install from the registry, an update and a fix of a nodepack,
and in `cm-cli install`, `fix` and `restore-dependencies`. An entry of
`pip_overrides.json` did not apply to a line with a comment there either, nor
in a reserved install that runs at the next start. Now a comment starts at a
`#` at the start of the line or after whitespace, as pip reads it, and a
requirement followed by `--index-url URL` is installed from that index in
every place. A requirement followed by another option, such as
`flash-attn --no-build-isolation`, still goes to the installer as one
argument and fails as before.

### An option in requirements.txt applies to its own row only

A row of the `requirements.txt` of a nodepack that has only an option, such as
`--extra-index-url URL`, `--trusted-host host` or `-r other.txt`, went to pip
or uv as one argument, which both refuse. In an install from the registry, an
update and a fix of a nodepack, and in `cm-cli install`, `fix` and
`restore-dependencies`, that failure stopped every row after it: none of them
was installed, and the nodepack was reported as failed. The Manager installs
requirements one row at a time, and an option applies to the row it is
written on only. A row with only an option has nothing to install: it is now
left out with the line `skip '<row>': the Manager installs requirements one
row at a time and does not apply this row`, and the rows after it are
installed. `-r` and `-c` install nothing. A row `-e path` or
`--editable path` is an editable requirement and goes to the installer as
`-e` and its target, which pip and uv install as editable; before, uv
installed `-e path` and pip refused it. With a git URL, pip installs `-e` as
it is written. uv installs an editable from a local folder only, so with uv
a row `-e git+URL`, with or without index options after it, is installed
without `-e`, and a line says so; before, uv refused the row.
`--extra-index-url URL` after a requirement now goes to the installer with
that requirement, as `--index-url URL` does.

### A row that names a path is installed for each nodepack

In one session the Manager installs a row of `requirements.txt` once: a row
that an earlier nodepack has installed is not installed again. A row that
names a path, such as `-e .`, `-e ./local` or
`./wheels/demo-1.0-py3-none-any.whl`, counted as the same row in every
nodepack, although the installer reads the path from the folder of each
nodepack. In an install, an update and a fix, the second nodepack with such a
row was reported as done without its row being installed. Such a row is now
installed for each nodepack: a row counts as one when an argument of it,
without extras and marker, exists as a path seen from that folder. Any other
row is installed once in a session, as before.

### cm-cli show snapshot prints the snapshot

`cm-cli show snapshot` and `cm-cli simple-show snapshot` printed only a
`RuntimeWarning` that a coroutine was never awaited, and ended with exit code
0. They now print the snapshot of the current state: as JSON with `show`, and
with `simple-show` a line with the commit hash of ComfyUI and of each git
nodepack. The hashes, the URLs and the JSON are written as they are, so a hash
that starts with a letter is no longer left out and a long line is not broken.

### cm-cli enable all enables the disabled nodepacks

`cm-cli enable all` enabled nothing and said `Already enabled` for every
nodepack, the disabled ones too. `all` names each nodepack with its version,
and a nodepack named with a version counted as enabled and as disabled at
once. `enable`, `disable`, `update` and `fix` now look at the state of the
version that is named, also in `<id>@<version>` on the command line. `enable
all` enables the disabled nodepacks, `disable all` says `Already disabled` for
a disabled registry nodepack instead of `Not installed`, and `fix all` leaves
the disabled nodepacks out instead of printing an error for each.
`<id>@latest` names no installed version, so with it these four commands act
on the installed nodepack, as with the id alone. A disabled version with a
pre-release part, such as `1.0.0-rc1`, is enabled as well: it was named
`1.0.0rc1`, which no installed version is called, so `cm-cli enable` did not
find it. The Custom Nodes Manager shows the version of a disabled nodepack
under that name too. For a registry nodepack that is not installed, `update`
and `fix` say `Not installed` and `enable` and `disable` say `Not found`,
instead of `Disabled` and `Already disabled`.

### cm-cli show installed lists a git nodepack that the lists do not know

`cm-cli show installed`, `show enabled` and `show disabled`, and the same lists
of `simple-show`, left out a git nodepack that neither the node list of the
channel nor the registry knows, enabled or disabled. The documentation says
that `installed` shows all nodes that have been installed. They now list such
a nodepack with its id and `author: N/A`, as cm-cli did before it supported
the registry.

### cm-cli deps-in-workflow tells whether a registry nodepack is installed

`cm-cli deps-in-workflow` wrote `"state": "not-installed"` for a nodepack
installed from the registry, enabled or disabled, and for a git nodepack
disabled into `custom_nodes/.disabled`. It looked for a folder named after
the repository, but a registry install has a folder named by its id, and a
disable moves the folder into `.disabled`. The state now comes from the
nodepacks the Manager knows to be installed, as in the Custom Nodes Manager.
`cm-cli install-deps`, which reads the same state, enables a disabled
nodepack as `cm-cli enable` does; a git nodepack in `.disabled` stayed
disabled. It no longer runs an `enable.py` of the nodepack, which `cm-cli
enable` and the Custom Nodes Manager do not run either.

### cm-cli restore-snapshot restores an editable install

`cm-cli restore-snapshot` with `--pip-non-url`, `--pip-non-local-url` or
`--pip-local-url` ended with exit code 1 when the snapshot had a package
installed in editable mode, as `pip install -e` makes it. `pip freeze` lists
it as `-e <path>` after a comment line, and the restore gave both lines to
pip as packages of PyPI, which pip refused; every package was then installed
again one at a time. An editable install is now restored as editable with
the option of where it is: `--pip-local-url` for a path,
`--pip-non-local-url` for a repository URL. With uv, a git URL is
installed without `-e`, as such a row of `requirements.txt` is, and a line
says so. A path that the machine does not have is listed under
`Installation failed for pip packages`, as a `file:` URL is. The comment
line is skipped.

### In Workflow of the Model Manager lists only the models of the workflow

The Filter "In Workflow" of the Model Manager took the name of each model file
of the workflow without its extension, and showed every row that had that text
anywhere in its name, type, base, description, file name or save path. The
default workflow loads `ae.safetensors`, and the filter showed 29 rows, every
TAESD model among them, where only FLUX.1 VAE model is that file. It also
cleared the marks of a search, and did not list a model whose file has none of
eight extensions, such as a `.gguf` file. A row is now listed when a widget of
the workflow names its file, also in a subfolder.

### The Filter of the Model Manager works together with Type and Base

With a Filter choice other than All, the Model Manager ignored Type and Base.
Type TAESD with the Filter at Not Installed showed all 569 models that are not
installed, instead of the 8 TAESD models. The list now shows the rows that
match the Filter, Type, Base and the search together.

### Share = None hides the Share button of the top bar

The Share setting of the Manager menu says it hides the share button of the
main menu, but it hid only the Share button of the old menu, which the
frontend shows only when "Use new menu" is Disabled. The Share button that
Manager puts in the top bar, beside its Manager button, stayed when Share was
None, both right after the choice and after a reload. Share = None now hides
the Share button in either menu, and another choice shows it again.

### An install without torchaudio gets the PyTorch restore, and the restore does not add torchaudio

ComfyUI no longer needs torchaudio (Comfy-Org/ComfyUI#16457). On an install
without it, Manager logged `[ComfyUI-Manager] PyTorch is not installed` at
every start and after an install, an update or a fix of a nodepack that has
requirements, and did not restore PyTorch when a nodepack changed torch or
torchvision. That line is no longer logged, and after such a nodepack Manager
runs the PyTorch restore that an install with torchaudio gets. The restore
installs torchaudio only when the install had it or the nodepack added it. A
nodepack that changes only torchaudio no longer starts that restore. The Linux
and Windows venv install scripts and the Colab notebook no longer install
torchaudio.

### An installed registry nodepack is listed with the registry's id

`GET /customnode/installed` gave the id of a nodepack installed from the
registry in lowercase, as `comfyui_sigmoidoffsetscheduler`, and a node added
to a workflow took that id. The Custom Nodes Manager names the nodepack as
the registry writes it, `ComfyUI_SigmoidOffsetScheduler`, and Check Missing
and Install Missing Custom Nodes said `Failed to find the following
ComfyRegistry list` for the id of such a workflow when the nodepack was not
installed, and then listed the same nodepack. The id is now given as the
`pyproject.toml` of the nodepack writes it.

### Check Missing finds the nodepack of a node whose id differs in case

A workflow saved with an earlier install keeps the lowercased id. When that
nodepack was not installed, Check Missing and Install Missing Custom Nodes
said `Failed to find the following ComfyRegistry list` for the id, and did
not list the nodepack at all when the node map did not know the node. The id
of a missing node is now matched without regard to case when the list has no
exact match, as Custom Nodes In Workflow already did.

### The Custom Nodes Manager no longer offers the "Alternatives of A1111" filter

The Filter of the Custom Nodes Manager no longer offers "Alternatives of
A1111", which showed the entries of `alter-list.json` in an extra Alternatives
column. The choice and its route `GET /customnode/alternatives` are removed,
and Manager no longer fetches `alter-list.json` at start. The file stays in the
channels, where older versions of Manager still fetch it.

### Update All Custom Nodes in the desktop app shows its result

In the desktop app the Manager menu has Update All Custom Nodes, which does
not update ComfyUI. When its updates were done the menu showed nothing. The
result had no entry for ComfyUI, and the menu stopped with an error on the
missing entry. The box now lists the nodepacks that were updated, with a
RESTART button, and those whose update failed. When nothing was updated and
nothing failed, it says `You are already up to date.`

### Check Update no longer stops the server, and shows how far it is

Check Update in the Custom Nodes Manager fetched every git nodepack inside the
request for the node list. Until the last fetch had ended the server answered
nothing else, and with many git nodepacks the page gave up after a minute with
`Failed to get custom node list.` (#3574). The check now runs in the
background. The page shows `Checking updates (n/total) ...` while the
repositories are fetched, the server goes on answering, and the nodepacks that
have an update are listed when the check has ended. A task on nodepacks that
is started during a check, such as Update All, runs when the check has ended,
as before. A model download and an update of ComfyUI do not wait for it. When
the connection to the server is lost and comes back during a check, as when
the server restarts, the page asks for the check again.

A git nodepack that the registry does not know was left out of the check,
unless the node list gave it an `id` that is its repository name. Every enabled
git nodepack of the list is fetched now, so a check can take longer than
before.

On Windows, a check that found an update for a git nodepack put the install
script of that nodepack down to run at the next start, though nothing had been
updated. A check no longer does that.

`GET /customnode/getlist` no longer fetches, with or without `skip_update`,
and `POST /customnode/fetch_updates` answers 410. A check is asked for with
`POST /customnode/check_update` and reports by the `cm-check-update` event.

### A search in the Custom Nodes Manager lists the best matches first

A search in the Custom Nodes Manager only filtered the list. The rows stayed in
the listed order, so for `face` a nodepack with `Interface` in its title could
stand above one with the word `Face` (#1191). The rows of a search are now
ordered by a score. A whole word counts more than a part of a word, in
whichever searched column matches best, and a match in more columns and more
stars raise the score. Rows with the same score stay in the listed order.

A search replaces a column sort that was made before it. Clicking a column
header during a search sorts by that column, and typing in the search box
again goes back to the best matches. Clearing the search box brings back the
listed order, or keeps the column sort that was made during the search. The
list is filtered 300 ms after the last key.

The first click on the Nodes, ★ and Last Update headers now sorts from the
highest value down.

### A nodepack folder with neither `.git` nor `.tracking` is an invalid installation, fixed by reinstalling

A folder in `custom_nodes` with neither `.git` nor `.tracking`, left by an
install that broke midway or by a download unpacked by hand, was taken for a
git nodepack: Update All logged `ERROR: An error occurred while updating ...`
for it, and its nodepack showed as not installed (#3330). It is now an invalid
installation. Update All and `cm-cli update all` leave it alone, the Custom
Nodes Manager marks its row `INVALID INSTALLATION ↗` and offers Reinstall,
`/customnode/installed` lists it with `invalid_installation: true`, and the
startup notice names it.
By its folder name it is enabled, disabled and uninstalled as before.

A reinstall, of any nodepack, keeps the folders it replaces until the new
installation is in place, and puts them back when the install fails. It
deleted them first, so a failed download lost the nodepack. `cm-cli reinstall`
makes the same reinstall and prints `[REINSTALLED]`.

What is in the way of a reinstall, such as a clone of a fork at the install
path or under the name of the nodepack, is moved to
`custom_nodes/.disabled/.archived/` and the log says where it is. It is not
deleted and no longer loaded, and it goes back when the install fails. The
reinstall failed there with `Install path already exists`.

The console line of a failed update says why the update failed.

### A reserved install does not install a URL requirement again

A requirement that is a URL, as `git+https://github.com/owner/repo` or the URL
of a wheel, was installed again by every reserved install of its nodepack, and
for a repository that is a clone and a build at the start of the server
(#3575). On Windows, or with `always_lazy_install`, every install, update and
fix that the server is asked for is reserved. The requirement is now skipped
when a package installed from that URL is there. It is then left as it is, as a
name without a version is: new commits of the repository are not followed.

### A fix installs a URL requirement again by force

A fix of a nodepack (**Try fix**, `cm-cli fix`) is the way to have a package
from a URL installed again. It installs what the package needs now, and then
the package itself from its URL, by force and without the cache of pip or uv.
When the repository cannot be reached, what is installed is kept, and uv
installs the installed commit once more from its cache when it has it. A fix
also installs the requirements that an install, an update or an earlier fix of
the same session has installed.

### A fix that failed is reported as failed

A fix of a nodepack from the page (**Try fix**) was reported as a success also
when a requirement could not be installed or `install.py` failed: only the log
said `install script failed`. Such a fix is now reported as failed, and the
page shows `An error occurred while fixing '<nodepack>@<version>'.` A fix that
is reserved for the next start, as on Windows or with `always_lazy_install`,
is reported as soon as it is reserved, as before.

### No deprecation warning of aiohttp with `bypass_ssl`

With `bypass_ssl = true`, the fetch of the notice and the fetch of a list
passed `verify_ssl=False` to aiohttp, which warns that the argument is
deprecated: `DeprecationWarning: verify_ssl is deprecated, use ssl=False
instead` (#2281). They now pass `ssl=False`. Without `bypass_ssl` nothing
changes: the certificate is checked as before.

### A console that is gone does not fail a prompt

A server that was started with pipes for its console goes on running when the
process that read them exits, and a write to such a pipe fails. The log hook
of the Manager passed that failure on to whatever had printed: the prompt of a
node that prints, or of a sampler at its progress bar, ended with
`BrokenPipeError: [Errno 32] Broken pipe`, on Windows with
`OSError: [Errno 22] Invalid argument` (#3223). The hook now drops what the
console does not take and does not write to that console again, and what is
written still goes to the log file. While stderr is gone, ComfyUI's own log
handler fails on each record, and Python's report of that failure is now in
the log file in full, where it broke off after its first line. This is the
hook of the log file (`file_logging`, on by default): with it off, the streams
are those of ComfyUI, and the progress bar still fails there.

### A log call that cannot be formatted does not fail its node

A log call that cannot be formatted failed its node in the log handler of the
Manager, with the exception of the format: `logging.info("value %d", "text")`
ended the node with `TypeError`. Python's logging only reports such a call
and goes on. The handler now puts a `<<logging error>>` line with the file
and the line of the call into the log file, and the node goes on.

### A snapshot restore installs a git node pack as the snapshot names it

A snapshot names a git node pack by its url. For a url that the registry
knows, the restore asked for a nightly install by the id of the registry, and
that install takes its url from the node list. When the node list had no entry
for the node pack, as after the list went over to a fork of it, nothing was
cloned and the summary said `[  FAILED   ]` with no word of why. When the node
list had another repository under the same name, that one was cloned. The
restore clones the url of the snapshot, as a nightly install of that node
pack: a version of the registry that is enabled is disabled first, and the
node pack is checked out at the commit of the snapshot. The restore no longer
reads the node list.

A node pack that was switched from its clone to a version of the registry
keeps the clone, disabled, and a snapshot saves both. The restore enabled or
cloned the clone and disabled the version that the snapshot names. Such a node
pack is restored at that version, and its git entry is left alone. When that
version cannot be installed, the clone is restored as before.

A clone of the restore that is refused says why in the log, as
`Invalid git url: ...`.

### A failed legacy backup is reported without the text of the error, and leaves no part of a backup

When the legacy directory could not be moved to its backup, the startup notice
carried the text of the error, which has paths of that directory in it. The
notice now says only that the backup failed, and the error is in the terminal.
When the move fails while it copies, the legacy directory is as it was and the
next start tries again; what was copied is removed, so that the starts do not
each leave another part of a backup.

### On an old ComfyUI, Manager only updates ComfyUI

On a ComfyUI without the System User API (before 0.3.76), Manager's data
directory is not protected, so installs are refused there and startup scripts
are not run. Other requests were still served, and other files of that
directory were still acted on. Now only the update of ComfyUI is served there:
every other request to Manager is answered with `comfyui_outdated`. A snapshot
restore scheduled in that directory is left alone at the start, and the start
says so; its `pip_auto_fix.list` and `pip_overrides.json` are not applied by
the start or by the update. Update ComfyUI to use Manager again.

After that update, the first start moves `config.ini` to the protected
directory. It moved every setting and raised only a security level below
`normal`. Now it moves the settings that are preferences and leaves behind
those that permit an install (`allow_git_url_install`, `allow_pip_install`,
`allow_flagged_nodepack_install`) or change where Manager fetches from
(`channel_url`, `http_channel_enabled`, `bypass_ssl`, `git_exe`), and any it
does not know. Those are back at their defaults, and the terminal lists the
ones that had another value; set them again if you need them. A security level
that is not a security level is set to `normal` like one below it.
### Every POST that changes something is taken only as `application/json`, and the share option is saved by POST

A page of another site can make the browser send a GET, and a POST without a
body and without a Content-Type, for which no preflight is made. The Manager
routes that take no body (`queue/start`, `queue/reset`, `queue/update_comfyui`,
`snapshot/save`, `reboot`) now answer 400 unless the request has
`Content-Type: application/json`, as the routes that read a JSON body do: a
browser does not send that header to another site without a preflight. The
share option is saved with `POST /manager/share_option` and a JSON body
`{"value": ...}`; `GET /manager/share_option` only answers with the saved
option, and a `value` given to it is ignored. The Manager's own pages send the
header. A script that calls one of these routes has to send it too, and one
that saved the share option with `?value=` has to POST.

### The file of the saved Matrix account is readable by its user only

The share dialog saves the Matrix account, with its password, in `matrix_auth`
in Manager's data directory. The file was written with the default mode of
new files, which other users of the machine can usually read. It is now written
with mode `0600`, and a file that is already there gets that mode the next
time an account is saved.

### The share option that is saved is one of the choices of the share menu

`/manager/share_option` saved any text as the share option. It now saves
`all`, `none`, `youml` or `matrix`, the choices of the menu, and answers 400
for another value.

### Restoring a snapshot needs the security level of a switch to an older version

A snapshot restore takes the node packs back to the versions that the
snapshot recorded, older ones too. `POST /snapshot/restore` needed `middle`, which the
default `security_level = normal` gives on any listener; a switch of ComfyUI to
an older version needs `high`. A restore now needs `high` as well: `normal-` or
lower on a loopback listener, `weak` otherwise. At `normal`, `Restore` in the
Snapshot Manager is refused; `cm-cli restore-snapshot` is not changed.

### Routes that read a JSON body take it only as `application/json`

A POST route that reads a JSON body parsed it whatever the Content-Type of the
request. These routes now answer 400 unless the Content-Type is
`application/json`. The Manager's own scripts send it; a script or tool that
posts JSON to the Manager without that header has to add it.

### Switching ComfyUI to an older version is held to the security level

Switching the ComfyUI version was not checked against `security_level`. A
switch to an older release, or to anything that is not a release tag, now needs
`normal-` or lower when ComfyUI listens on a loopback address, and `weak`
otherwise; at the default `normal`, `Switch ComfyUI` in the Manager menu
answers that the security level does not allow it. A switch to `nightly` or to
a newer release is an update and works at every level, as before. A ComfyUI
with commits after its release, as on `nightly`, would go back by a switch to
that release, so that counts as older; in a repository without release tags,
such as a clone without tags, every version but `nightly` does. The menu
changes the update policy to that of the chosen version only after the switch
has happened; it did so before asking for the switch.

### The server no longer returns saved sharing credentials

`GET /manager/get_matrix_auth` answered with the saved Matrix homeserver,
username and password, to any client that could reach the server. It now answers
without the password. The share dialog leaves the password field empty for the
saved account, and the server uses the saved password for the username it was
saved with; for another account a password has to be typed. An account is saved
once it has logged in; a share request no longer replaces the saved account
before that. If others could reach the server while a Matrix password was saved,
change that password.

Sharing to Matrix logs in to matrix.org, where the share room is, and to no
other homeserver. The homeserver of the share dialog can no longer be changed, a
share request that names another homeserver is refused, and an account that was
saved for another homeserver is not used: an account of matrix.org has to be
entered. Before, the server logged in to any homeserver that a request named,
with the password of the request.

The YouML API token is kept in the browser that shares, which is what sends it
to YouML; the server stored it, and `GET /manager/youml/settings` answered with
it in the same way. Both `/manager/youml/settings` routes are removed. The token
has to be entered once more in the YouML share dialog. Delete `.youml` in
Manager's data directory (`<USER_DIRECTORY>/__manager/`, or
`<USER_DIRECTORY>/default/ComfyUI-Manager/` on older ComfyUI), and if others
could reach the server while a token was saved, issue a new token.

### A setting chosen while the Manager menu is loading it is kept

The Manager menu asks the server for the database mode, the component policy,
the update policy and the share option when it is first opened. A value chosen
before the answer arrived was saved, but the menu went back to showing the old
one. The menu keeps the chosen value.

### Setting requests with an unknown value are refused

The routes that set `db_mode`, `update_policy` and `component_policy` stored
whatever value a request carried and wrote it to `config.ini`. They answer 400
for a value that is not one of those the Manager's menu offers, and for a JSON
body without a `value`, which ended with status 500.

### `git_exe` chooses the git executable

The path set as `git_exe` in `config.ini` was read but not used: git commands
kept running the `git` found on `PATH`. The Manager, cm-cli and the git helper
now run the configured executable. For the Manager it no longer has to be on
`PATH`: the Manager also starts when the only git is the one named by
`git_exe`. cm-cli still needs a git on `PATH` to start.

A value that is not a working git is reported in the log, and the default git
is used. The value is read as it is written: with a `%` in it, as in a path
of Windows, the Manager read every setting of `config.ini` as its default.
`git_exe` is used only when the configuration file is in a protected
directory, that is with a ComfyUI that has the System User API.

### The commit and the submodules of a git node pack

A snapshot recorded no commit for a git node pack whose refs were packed, as
after `git gc`. The commit is read from `packed-refs` too. A `HEAD` that is
not UTF-8, as one that names a branch in another encoding, raised an error
where the commit of a node pack is read. It is read as bytes now. On Windows
the commit of a branch whose name is not ASCII, as a Korean one, could be
unknown as well: the file of the branch is looked for under the name that Git
for Windows gives it. The commit is read while the Manager is loading, and an
error there kept the Manager from loading: also for a `.git` with a folder
where the file of the branch would be, as after
`git checkout --orphan feature` beside a branch `feature/x`, or with a file
that cannot be read. The commit of such a node pack is unknown now.

When a snapshot restore checks a git node pack out, its submodules are brought
to the commits that the commit names, also when the node pack is at the commit
of the snapshot already. A submodule that was never fetched is then fetched
too in a node pack that the Manager installed, as the Manager clones a node
pack with its submodules; in a node pack cloned without them, it is fetched
only when the node pack itself is checked out.

### A node pack whose `.git/config` cannot be read

The Manager reads the remote url of every installed node pack from its
`.git/config` while it is loading. A url with a `%`, such as one with `%20`,
a key without a value, such as `bare` alone, a key on a line that is indented
more than the one before it, a byte order mark at the start of the file, or
text that the encoding of the system cannot decode, such as the name of a
branch in another encoding, raised an error there, and the Manager did not
load. These files are read now, and for a file that cannot be read the url of
that node pack is unknown and a warning names the file once.

### An update whose git step fails is a failure, and can be done again

On Windows the pull of an update runs in a helper process, which ended with 0
when the pull failed, and its result was not read: the update went on to the
install script and ended as done. The helper ends with 1 now, and the update
fails.

When the update of its submodules failed, a node pack stayed at the new
commit: the next update found nothing to do, and the install script of the
update never ran. The pull is undone, and the submodules that were updated
before the one that failed go back with it. A node pack with a submodule
that cannot be fetched at all is not updated until it can.

### A snapshot restore reports what failed, and restores the pinned commit

The summary of a restore listed a node pack as `INSTALLED`, `DISABLED` or
`ENABLED` without looking at the result of the step: a clone that failed, for
example because the directory already existed or the url could not be reached,
was `INSTALLED`. A step that fails is now listed as `FAILED`, and the Manager
itself is no longer listed as `DISABLED`. A registry that cannot be reached
ended the restore at the first node pack to install from it, and so did a
node pack whose directory could not be moved to disable or enable it; such a
node pack is listed as `FAILED`, and the restore goes on. `cm-cli
restore-snapshot` ends with 1 when a step failed or a pip package that a
`--pip-*` option selects was not installed, and a scheduled restore then says
`Restore snapshot failed.`: it ended with 0. A url of the snapshot that cannot
be parsed ended the restore as well; the node pack is listed as `FAILED`.

A git node pack that the restore had to clone stayed at the newest commit. It
is checked out at the commit of the snapshot, and its install script runs after
that. When the commit cannot be checked out, the install script still runs, at
the commit the clone is at, and the node pack is listed as `FAILED`. An
installed git node pack that the registry does not know was checked out only
when cm-cli was run from `custom_nodes`, as a scheduled restore does; it is
checked out from any directory.

A git node pack of the registry that was already installed, or that the
restore enabled, was listed a second time as `SKIPPED`; it is listed once. An
installed one that is checked out is listed by its name, as the others are: it
was listed by its path.

A registry node pack that the restore had to install was unpacked, but its
requirements were not installed and its install script did not run. The
restore now runs them, and lists the node pack as `FAILED` when they fail.

A requirement or an install script that failed was taken as done until the
next start: the next node pack that names the requirement skipped it, and
installing or fixing the node pack again did not run the script. Both are
tried again. The install script of a git node pack was skipped in the same way
when it was cloned where another version of the node pack had been installed
since the start, as a restore does for a snapshot that has both; it runs.

### Install requests with an unusable body are answered with 400

`/customnode/install/git_url` and `/customnode/install/pip` answered 500 when
the JSON body was not an object, or when `url` or `packages` was not a string.
They answer 400, as they do for a missing field.

### What is reserved for the next start is written as UTF-8

The install script of an update, the removal of a node pack whose files are in
use and a switch of version are reserved in a file that the start-up script
reads as UTF-8, and that was written in the encoding of the system. On Windows
a path with a character outside ASCII was lost: one that the code page cannot
write, such as a Korean folder name with code page 1252, raised an error and
nothing was reserved; one that it can write was read back as another path, and
what was reserved was not carried out at the next start. The file is written
as UTF-8.

A switch of version that is carried out at the next start looked for the files
that the new version no longer has in `custom_nodes` in place of the directory
of the node pack: they stayed in the node pack, and a file of the same name in
`custom_nodes` was removed. They are removed from the node pack. A switch of
version, at the next start or at once, removes the files that the new version
no longer has before it extracts the archive of the new version: where two
names are one file, as `./a.py` and `a.py`, or names that differ in case alone
on Windows, a file of the new version was removed after it was extracted.
A name of the old list that leads out of the node pack, with `..` or as an
absolute path, removed a file outside it; nothing is removed for such a name.
A file that the old version has alone and that cannot be removed, as one that
another program has open on Windows, is left with a warning, and the switch
goes on with the files of the new version.
A folder that the files of the old version left empty, or with nothing but the
`__pycache__` of Python, stayed, and a file of the new version could not take
its place; such a folder is removed.
A node pack whose directory keeps its name is no longer moved onto itself at
the next start, which Windows refuses while a file in it is open.
When the switch moves the node pack to another directory, the install script
of the new version runs there; it was looked for in the directory that the
node pack was moved from, and did not run.

That list is written as UTF-8 and was read in the encoding of the system. On
Windows a switch of version of a node pack with a file name that the code page
of the system cannot decode ended in the middle: the files of the new version
were unpacked, its install script did not run and the files of the old version
stayed. The list is read as UTF-8. A name of the list is read as it is written:
a space at its start or its end was dropped, and the file of the other name was
the one removed.

### A scheduled snapshot restore works with `--base-directory`

With `--base-directory`, where `custom_nodes` is not inside the ComfyUI
directory, a snapshot restore scheduled for the next start failed with
`ModuleNotFoundError: No module named 'utils'`, and the request was dropped.
The restore now gets the path of ComfyUI, and the user directory and
`custom_nodes` directory the server uses.

### Console messages show paths, URLs and package names as they are

Manager printed many of its messages through rich, which reads square
brackets as markup. A package name such as `diffusers[torch]` was shown as
`diffusers`, a text such as `:100:` as an emoji, and a line longer than the
console was broken in the middle of a path or a URL. A text with a closing
tag such as `[/b]` raised `MarkupError` instead of being printed, in the
middle of the operation that reported it. These messages are now printed as
they are; numbers and quoted strings keep their colors.

### The list of ComfyUI versions answers a failure with 400 again

When the versions of ComfyUI could not be read, the request for the list ended
with status 500 and a `TypeError` in the log: the call that logs the cause was
given an argument it does not take. The cause is logged, and the answer is 400.

### A value of config.ini is plain text, and one that a setting cannot have gives its default

Manager read `%(name)s` in a value of `config.ini` as a reference to another
setting, and a `%` that is not of that form made the whole file unreadable:
every setting was then at its default, `security_level` too, and nothing said
so. A value is now read as it is written; `%%`, which was read as one `%`, is
now two. `security_level`, `network_mode`, `db_mode`, `update_policy` and
`component_policy` have their default when `config.ini` gives a value that
they cannot have, and Manager logs a warning that names it; the other settings
are read as before, and `config.ini` keeps the value. Before, a
`security_level` that is not a level refused every action that needs one; now
it is `normal`. A `config.ini` that cannot be read at all still gives the
default settings, and is still written anew from them when a setting is
saved; Manager now logs a warning when it reads one.

### After an update from an old ComfyUI, the requirements of ComfyUI are installed before the node packs are loaded

On Windows, or with `always_lazy_install`, the update of ComfyUI reserves the
install of its requirements for the next start. On a ComfyUI without the
System User API that was reserved in the legacy directory, which the updated
ComfyUI does not read. Manager installed them only at a start that found a
`config.ini` in both directories, after ComfyUI and the node packs had been
loaded. It now installs them at the start that still finds the legacy
`config.ini`, before the node packs are loaded. A ComfyUI that cannot start
without one of its new requirements does not get as far as Manager, as
before: install them with `pip install -r requirements.txt` then. The legacy
directory is moved to `.legacy-manager-backup` as before; a backup that is
already there is no longer deleted, the new one gets a numbered name, and the
start reminds of each of them.

### An old ComfyUI no longer leaves `security_level = strong` in config.ini

On a ComfyUI without the System User API, Manager refused installs by changing
the security level it had read to `strong`. A `config.ini` that Manager
created there was written with that `strong`, and installs stayed refused
after ComfyUI was updated. Now Manager does not change the security level:
the check of the security level refuses on such a ComfyUI, whatever the level
is. A `config.ini` that already has `security_level = strong` is not changed:
if you did not choose it, set it to `normal`.

### Restarting under comfy-cli no longer reports a closed log file

Restarting ComfyUI from the Manager under comfy-cli printed `ValueError: I/O
operation on closed file` on the console. The log file is closed before the
process exits, and what was logged after that was still written to it.

### Libraries are told whether the console is a terminal

With file logging on, the logger that captures the output answered every
library that asked that the console was not a terminal. After
`colorama.init()`, the colors of every `print()` were removed, and tqdm and
rich took a terminal for a pipe. The logger now answers with the state of the
real console (#3259, #3423).

### The Model Manager no longer reports an install that did not happen

After the server refused a model install request, the Model Manager kept
waiting, and the end of the next queue, such as a node pack install, was taken
for the end of that install: it asked to click Refresh and raised the notice
that all model downloads were completed, although no model had been installed.
The end of a queue that carries no model result now returns the dialog to idle
without a message when no task is left, and leaves a pending install and its
Stop button alone while tasks are left (#3437).

### A snapshot that cannot be restored or removed says why

When the server refused to restore or remove a snapshot, the Snapshot Manager
showed `Restore snapshot failed: undefined / ReferenceError: exception is not
defined`, also for a removal, and after a refused restore it still asked for a
restart of ComfyUI. An answer with another error status, such as a 502 from a
proxy, was taken as success. The message now names the snapshot and the reason:
the server's text when it gives one, and otherwise the status line, such as
`HTTP 400 Bad Request`. A restart is asked for only after a restore that was
accepted (#3436).

### The node preview shows a node's definition as text

Hovering over a node name in a pack's node list of the Custom Nodes Manager
shows a preview of the node: its name, inputs, default values, outputs and
description. They were inserted as HTML, so text between angle brackets, such
as a default of `<lora:detail:0.8>`, was missing from the preview, and markup
in a node definition was rendered. They are now shown as they are written
(#3434).

### A registry archive that cannot be extracted leaves nothing behind

When the archive of a registry node pack could not be extracted, for instance
because an entry in it cannot be written, the install ended with an error and
left the directory it had created for the pack, with the files extracted so
far, and the downloaded archive in `custom_nodes`. Installing the pack again
then stopped with `Install path already exists` until the directory was removed
by hand. The install now reports `Failed to extract archive`, and removes the
directory and the archive (#3433).

### Cache files are replaced whole, and their age is counted from the last write

The cached channel lists and the registry's node list were written in place. A
write that stopped part-way, as when the disk is full or the process is killed,
left a truncated file, which the Manager reads as an empty list. A cache is now
written beside the file and put in its place in one step, so the file holds the
previous list or the new one, and it keeps its permission bits. Where the file
cannot be replaced, as on Windows while another process has it open, the
replace is tried again for a moment; a file that stays open is left as it is,
with a warning in the log, and is updated by a later fetch.

The age of a cached list is counted from its last write. It was read from the
file's creation time, which Windows keeps when a file is rewritten, so a cache
first created more than a day ago counted as expired however recently it was
written (#3432).

### A disabled node pack that another extension asks for is enabled before the restart

When an extension asks through `cm.try-install-custom-node` for a node pack that
is disabled, the Manager asks whether to enable it and restart. On confirmation
it restarted ComfyUI without enabling the pack, which came back still disabled.
The pack is now enabled as the Enable button of the Custom Nodes Manager does,
and ComfyUI restarts only when the queue reports success; otherwise the reason
is shown.

### The clauses of a pip requirement are weighed together

A requirement for a `downgrade_blacklist` package is judged by all of its
clauses. One that allows the installed version is installed when another clause
sets a minimum above it, as in `transformers==4.*,>=4.58.0` beside an installed
`4.57.0`, or excludes it with `!=` while a newer version is allowed, as in
`transformers~=4.57.0,!=4.57.0`; without extras both were skipped, so the
upgrade did not happen. One that the installed version does not meet and that
allows no newer version, as in `transformers[torch]<=4.57.0,!=4.57.0` or
`transformers<4.58,!=4.57.*`, is skipped; it was installed, and pip replaced the
package with an older version. A pre-release counts as a newer version only when
`==`, `>=`, `<=`, `~=` or `===` names one: pip before 25.0 takes no other.

At startup, `>` is read as pip reads it: a post-release of the version, such as
`1.0.post1` for `>1.0`, does not meet it, and the requirement is installed. A
wildcard such as `==0.21.*` is met by an installed pre-release `0.21.0rc1`, and
the requirement is no longer passed to pip. A requirement that excludes the
installed version with `!=` and allows a newer one, as in `numpy>=2.2.0,!=2.2.0`
beside an installed `2.2.0`, is installed, as an immediate install does; it was
taken as installed already. pip chooses the version, and that is an older one
when no newer release exists.

An installed local build, such as the CUDA build `2.5.1+cu124`, is not replaced
on any of these grounds. For a `downgrade_blacklist` package it is also kept
when a requirement excludes it with `!=`, as in `xformers!=0.0.30` beside
`0.0.30+cu126`, unless the requirement sets a minimum above it; pip replaced the
build with whatever it found. For such a build, these changes only add
requirements that are skipped.

### pip blacklists apply however a requirement is written

`downgrade_blacklist` protects packages whose names contain a hyphen, such as
`opencv-python`; they were never protected. Names in `downgrade_blacklist`,
`pip_blacklist.list` and requirements are compared without regard to case or to
`-`, `_` and `.` (#3458).

Every version clause of a requirement is read, so `numpy>=1.24,<2` no longer
passes because its lower bound comes first. Requirements written with spaces,
parentheses, an environment marker, or as a direct reference (`name @ url`) are
read as well. A requirement with extras for a `downgrade_blacklist` package is
installed unless it would downgrade the package, so the extras' dependencies
are still installed. A `downgrade_blacklist` package is skipped when the
requirement cannot be compared with the installed version, such as a malformed
version or a direct reference, and the log says why and how to install it; the
check raised an error or let the install proceed.

Both lists also apply to requirements that carry pip options such as
`--index-url`, and to installs run through uv in embedded Python or as a
standalone tool. These installs were not checked.

At startup, an installed package is recognized however its requirement spells
the name: pending installs no longer reinstall packages whose names contain `-`
or `.`. A requirement is installed when the installed version is older than its
`~=` version or is the version that `>` excludes; an installed version that is
the `~=` version itself is no longer reinstalled.

`cm-cli` reads `downgrade_blacklist` from `config.ini`. It looked for the file
under a name that does not exist, so it protected only the built-in packages.

### Lists load after a channel response that is not JSON

When the channel answered with something other than JSON, such as a block page
or `404: Not Found`, the Manager stored an empty result in its cache. The custom
node list and the model list (`Failed to get external model list.`) then failed
to load from that cache, for up to a day, even after the channel answered
properly again. Such a response is now handled like a failed connection: nothing
is cached and the list bundled with the Manager is used. An empty result that an
earlier version already cached is replaced at the next start while the channel
answers; for a channel other than the default one that covers only the node
list, unless `default_cache_as_channel_url` is on. Otherwise it goes away when
it is a day old or when the files in `user/__manager/cache` are deleted (#3480).

### Versions with a suffix are read for node packs and pip packages

A node pack installed from the registry is recognized when its version has a
pre-release, such as `1.8.0-beta.1` or `0.7.2-b2`; such a pack was not taken as
a registry pack. A version with a fourth part, such as `0.1.3.post1`, stopped
the scan of installed node packs with `invalid literal for int()`, in the server
and in `cm-cli`.

Installed pip versions are ordered as pip orders them. A package installed with
a local label or as a pre-release, such as `2.5.1+cu124` or `4.41.0rc1`, raised
the same error where a requirement is compared with the installed version. At
the next start, the rest of that node pack's requirements and its `install.py`
were then skipped; an immediate install stopped at a package protected from
downgrade; an entry of `pip_auto_fix.list` was skipped with `Failed to restore`.
Such an entry is now applied: `torch==2.5.1` is met by an installed
`2.5.1+cu124`, and replaces an installed `2.6.0+cu124` with `pip install`. In
`pip_auto_fix.list`, `~=` is now a compatible-release clause: it was taken as
met by any other version, and as not met by the same version (#3431).

### Sharing to Matrix uploads only a file in the output or temp directory

Sharing to the Matrix server uploads only a file inside ComfyUI's output or temp
directory. The file name and subfolder of the output to share come from the
request and were not checked, so a request could have any file that ComfyUI can
read uploaded to the Matrix homeserver named in the same request (#3427).

### Fix node (recreate) works inside a subgraph

`Fix node (recreate)` on a node inside a subgraph stopped with an error and left
two copies of the node: the original, still wired, and an unwired replacement.
It read the node's links from the root graph; it now reads them from the graph
the node is in, and keeps the links to the inputs and outputs of the subgraph as
well.

### Notice retrieval verifies the TLS certificate

The notice in the Manager menu is fetched from GitHub with certificate
verification on; it was off for every user. A response whose certificate is not
trusted is discarded and the notice area shows `Unable to retrieve Notice`. It
shows the same when the connection fails, where it used to show a server error.
Behind a proxy that re-signs TLS traffic, point the `SSL_CERT_FILE` environment
variable at a CA bundle that includes the proxy's CA, or set `bypass_ssl = True`
in `config.ini`, which turns verification off for this fetch too (#3302).

### Security policy: dedicated install flags (`allow_git_url_install` / `allow_pip_install`)

Two new boolean keys in `config.ini` (`[default]` section), both defaulting to
`false`, now govern the arbitrary-install surfaces:

| Flag | Governs |
|------|---------|
| `allow_git_url_install` | `POST /customnode/install/git_url` and the unknown-git-URL arm of `POST /manager/queue/install` (incl. reinstall delegation) — the entire install transaction, transitive dependency pip installs included. On the batch queue path the flag applies **in addition to** the queue's `security_level` entry gate (see below) |
| `allow_pip_install` | `POST /customnode/install/pip` only |

These surfaces additionally require a **loopback listener** (`--listen` on a
loopback IP such as `127.0.0.1` or `::1` — not a general LAN/private address);
the flags never open a non-loopback deployment. On the two
**direct** endpoints (`POST /customnode/install/git_url` and
`POST /customnode/install/pip`), the flags fully **decouple** the surface
from `security_level`: it no longer has any effect in either direction — a
strict level cannot deny them when the flag is `true`, and a weak level
cannot allow them when the flag is `false`. On the **batch queue path**
(`POST /manager/queue/install`), the flag is **necessary but not
sufficient**: it gates the unknown-git-URL arm at the risky position, while
the queue's normal `security_level` entry gate (`middle`) remains in force —
at `security_level = strong`, batch unknown-URL installs stay denied even
with the flag set to `true`. `security_level` continues to govern every
other gated endpoint unchanged. Only the case-insensitive string `true`
enables a flag; a missing or malformed key reads as `false`.

#### Migration note (no auto-seed)

There is **no automatic migration** from `security_level`. Users who
previously relied on `security_level = weak` (or `normal-`) to use
install-via-git-URL / install-pip must now **opt in explicitly** by adding to
`config.ini`:

```ini
[default]
allow_git_url_install = true
allow_pip_install = true
```

Changes take effect after a **restart** (no hot reload).

#### Outdated ComfyUI

On outdated ComfyUI versions (no system-user API) the flags do not apply:
git-URL and pip installs are refused there like every other install, whatever
the flags and the listener are, and the answer is the `comfyui_outdated`
notice. Update ComfyUI to use them.

### Removed share destinations

Four share destinations no longer take workflows from Manager and are removed:
ComfyWorkflows (its domain registration has expired), Copus (its API answers
that publishing from ComfyUI is no longer supported), OpenArt (its workflow API
and pages are gone), and eSheep (its site no longer resolves). Sharing to YouML
and to the Matrix server is unchanged. A saved `Share` setting that names a
removed site now acts as `All`, and the Workflow Gallery button no longer opens
a removed site that was visited last. The files saved for the removed sites are
no longer read; `comfyworkflows_sharekey`, `.openart_key`, and
`esheep_share_message.json` in Manager's data directory
(`<USER_DIRECTORY>/__manager/`, or `<USER_DIRECTORY>/default/ComfyUI-Manager/`
on older ComfyUI) can be deleted.
