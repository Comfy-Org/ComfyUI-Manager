# Changelog

All notable changes to **ComfyUI-Manager** are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [4.8] - 2026-12-28

### Added

- The Manager menu of the legacy UI has a `Dependency` setting. With `Ask
  before changes`, an install or a version switch in the Custom Nodes
  Manager first checks which Python packages that are already installed it
  would move to another version, and asks before anything is queued. The
  question is a warning. It lists those packages with the installed version
  and the version the install would bring, downgrades apart from upgrades,
  and for several nodepacks one list for each. Cancel schedules nothing. A line
  of the requirements that could not be checked is asked about as well: the
  question lists it under `Lines not checked`, or for several nodepacks
  under the name of its nodepack, with the reason, after the
  changes of the other lines, and when no package is known to change the
  page says `Dependencies not checked` with those lines. A
  nodepack whose check could not be made is listed with the reason, and can
  be installed without the check. That is every answer of the check other
  than the changes with the lines that were not checked, or a refusal
  (status 400, 403 or 404), an error of the server included. A refusal is
  not asked about and is left to the install: the server refuses the
  install as well, or the queue fails it without scheduling it, and the page
  reports that. With `Do not check`, which is the default, an install goes
  on as before. The setting is
  `dependency_policy` in `config.ini`, `none` or `ask`, and the legacy server
  reads and saves it through `/v2/manager/policy/dependency`.

- A route lists the installed pip packages that an install would change.
  `/v2/customnode/dependency_changes` takes the parameters of an install task,
  and installs nothing. It answers with the pip packages that are installed
  and would get another version, each with its name, the installed version,
  the version the install would bring and whether that version is below the
  installed one. A package that the install would only add is not listed.
  The answer also has the lines that were not checked, each with its text and
  the reason.

  The Manager reads the `requirements.txt` of the version that would be
  installed from a copy in a temporary folder: the archive of a registry
  version, or a clone of the repository of a `nightly` or `unknown` nodepack.
  The clone has the last commit and the submodules, so that the check reads
  the files that the install would have. It asks pip or uv what each line that
  the install would run would install, with one dry run for a line, as the
  install runs one line at a time. A line that `pip_overrides` replaces is
  replaced, and a line that the install skips for `pip_blacklist` or the
  downgrade blacklist is left out.

  The check asks what the task would schedule, as the queue does. A task for
  a version that is in `custom_nodes`, enabled or disabled, schedules no
  install, and the answer has no change. A task with `skip_post_install` runs
  no pip command either. An install is carried out by the next start of
  ComfyUI, which runs every line of the requirements, and every line is asked.
  The check schedules nothing and cancels nothing.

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

  Parameters whose install task fails for the security level are answered with
  status 403. Parameters whose task would fail without being scheduled are
  answered with status 400 and the reason of that failure: a nodepack or a
  version that is not found, a flagged version, a folder that is in the place
  of the install. A check that cannot be made is answered with status 422 and
  the reason: a download or a clone that fails, or a `requirements.txt` that
  is a link to a file outside the repository. With `use_unified_resolver =
  True` the start runs no pip command for one nodepack and resolves the
  requirements of all nodepacks together, so for a task that would be
  scheduled the route makes no check and answers with status 422. That is
  by `config.ini`, also on a server whose own start fell back from the
  resolver, and not where dependency management is off. Any other
  error of the check, such as a temporary folder that cannot be written or
  removed, is answered with status 500.

  The legacy server has the route too. It takes the row that its page sends
  to install a nodepack. A row whose install that server refuses is refused
  with the same status and text, and the other answers are those above.

  Each line is checked against the packages that are installed now, and for
  a package that two lines would install the answer has the version of the
  later line. The start runs a line after the actions that are scheduled
  before this one and after the lines before it have changed the packages,
  leaves out a line that an earlier action of that start has run, and repairs
  some packages afterwards, so its result can differ. What the `install.py`
  of a nodepack installs is not in the answer.
  For a file or a URL, uv gives no version, and the version in the answer is
  `null`.

### Changed

- The rows of a message of the legacy UI have no mark in the color of its
  kind. A message is drawn after a node of Nodes 2.0, and the row of a widget
  of such a node has no mark. A row of a list of a message had a dot before
  it, and the first line of a reason of several lines had a bar at its left,
  both in the color of the kind. Both are gone. The kind shows in the icon of
  the title, and in the ring of a failure or a warning. A list no longer has a
  kind of its own, which only the dot showed: the result of **Update All**
  tells **Not updated** and **Update scheduled** apart by their headings.
- Nodepack actions that a UI asks for are scheduled, and the next start of
  ComfyUI carries them out. An install, reinstall, uninstall, update, version
  switch, fix, enable or disable, including Update All and Install via Git URL
  of the legacy UI, no longer changes anything in `custom_nodes` while ComfyUI
  runs. The server checks the action as far as it can without doing it, the
  request and the carrying out run the same check of each kind, and a request
  that is refused is answered as before. The update of a git nodepack is
  scheduled without a fetch, so it is never answered as up to date, and the
  start reports `Up to date` when there is nothing new. The security level and
  the `allow_git_url_install` setting that a request needs are checked when its
  action is scheduled, not again when the start carries it out. The action is scheduled for its nodepack in
  `startup-scripts/reserved-actions.json`, which only its owner can read. A
  later action on the same nodepack replaces the scheduled one, and one that
  finds the nodepack already as it asks, such as an uninstall of a nodepack
  whose install is scheduled, cancels it. Such a request through the queue
  says so: the status of its task has `Its scheduled <kind> was canceled.`, the
  legacy `batch-done` event has `canceled`, and the legacy page shows the
  nodepacks under **Scheduled action canceled** after the batch. A request that schedules nothing,
  such as an install of a nodepack that is installed, or that only cancels a
  scheduled action, asks for no restart, and the queue of either server
  answers `skip` for it, where it answered `success`. An install of a version
  that is disabled is scheduled as its enable, and Update All leaves a
  nodepack that has a scheduled action as it is, also one scheduled while
  Update All runs. The next start carries the
  actions out in order with `cm-cli apply-reserved`, in every custom nodes
  folder of ComfyUI, before the dependency resolver, checks each action again,
  goes on after an action that failed, writes what each did to
  `reserved-actions-result.json`, and restarts once more. An action that the
  start did not reach because an earlier step failed is reported as failed
  with the reason of that step. When the start cannot carry the scheduled
  actions out, for example because `cm-cli` does not start or the report of
  an earlier start cannot be removed, they stay scheduled and the start does
  not restart. A file of scheduled actions that cannot be read, such as one
  with an unknown version, is not tried again at every start: the start sets
  it aside once as `reserved-actions.unreadable.json`, carries nothing out,
  and its first page says that the scheduled actions could not be read and
  why (`last_unreadable` of `GET /v2/manager/reserved`); while ComfyUI runs,
  the server neither schedules nor cancels anything over such a file. When the resolver is on, the start runs the install scripts of what it
  installed, reinstalled, updated or fixed after the resolver, and installs
  their requirements by pip when the resolver fails or `uv` is missing. When
  such a script or requirement fails, the start reports the action as failed
  (`install.py failed at the start; the terminal log has the reason.`), where
  it reported a success; a reinstall cannot put the previous installation back
  for it, and a fix does not force the reinstall of the requirements.
  `GET /v2/manager/reserved` lists the scheduled actions, by the registry id in
  lower case or by the folder name of an unknown nodepack, and what the last
  start reported for each action: its kind, its status and, for one that
  failed, its reason, with `git_url: true` for an install by Git URL.
  `POST /v2/manager/reserved/cancel` cancels one, and answers 404 with
  `No action is scheduled for '<key>'` when there is none. A scheduled action
  can be canceled wherever it could be scheduled, and the cancel answers 409
  with `The action scheduled for '<key>' changed while it was canceled. Look at
  it again.` when another request replaced it meanwhile. The websocket state
  has `reserved_packs`, and the feature flag
  `extension.manager.supports_reserved_actions` tells the frontend.

  The legacy Custom Nodes Manager shows the scheduled action on its row, such
  as `Install scheduled` or `Switch to 1.2.0 scheduled`, with a Cancel button
  in place of `Restart Required`, and offers Restart, with the line `The
  actions are scheduled. Restart ComfyUI to carry them out, then refresh the
  browser.`, while any action is scheduled, also after the page is reloaded.
  A scheduled action of a nodepack that has no row in the list, such as the
  install by Git URL of a repository that the list does not have, is shown
  under that line with the name of the nodepack, its label and `Cancel`.
  After the actions of a batch its status line says how many were scheduled,
  such as `3 actions scheduled`, where it said `Install 3 nodepack(s)
  successfully`, also when the list draws a row again afterwards, until a
  Cancel goes through; then it counts the rows again, and a Cancel that fails
  leaves it as it was. The rows that were selected for a batch stay selected,
  so the selection bar offers `Selected 2 scheduled` with a **Cancel** that
  cancels the ones the batch scheduled; it follows an action that is scheduled
  while its row is selected. A cancel that the server refuses
  shows **Scheduled action not canceled** with the title of the nodepack and
  the reason. A scheduled action that failed is shown once in the browser
  after the restart, and by a later page when the first one went away before
  it was shown, in the dialog **Scheduled action failed**: each row is
  the title of the nodepack where the nodepack list has it, else its key, or
  ComfyUI, with `The scheduled <action> failed:` and the reason: for a clone
  the message of git, without the user and the password of an address, for
  the update of ComfyUI why it was not updated, and for an action that ended
  in an error the line that says why. When an install by Git URL failed, the
  dialog has the hint `If git asks for a login, check the address: the
  repository does not exist or is private.` Its Enable button, which names no
  version, enables the installed nodepack: for a nodepack that was no longer
  disabled it failed with `not available node: <id>@None`. Model downloads,
  pip installs and snapshots are done as before.

  **Install via Git URL** of the legacy UI checks the address and schedules
  the install. The server answers at once what the request can know: an
  address that is not one, or a nodepack that is in the way, with 400 and the
  reason; a nodepack that is already installed with 200 `{"changed": false}`,
  or with `{"changed": true, "canceled": <kind>}` when the request canceled the
  scheduled action of it, which holds for a nodepack that the registry does
  not list when the address is the one it was cloned from, while another
  repository in its folder is refused with `Already exists:`; and an install
  it scheduled with
  `{"changed": true, "scheduled": <kind>}`. The dialog says **Install
  scheduled** (`The nodepack is installed from its Git URL when ComfyUI starts
  again.`), or **Nodepack already installed**, which also says when the
  request canceled a scheduled action, such as `Its scheduled uninstall was
  canceled.` A clone that fails is reported after the restart, with the hint
  about a login. An address with a user or a password is refused with `An
  address with a user or a password is not installed from the page: let a
  credential helper of git give the login for its host, or install it with
  cm-cli.`, and nothing is scheduled; the messages name the address without
  the user and the password. `cm-cli install` installs such an address at
  once as before.

  The update and the version switch of ComfyUI are scheduled too, under the key
  `/comfyui` with the kinds `update-comfyui` and `switch-comfyui`. They are
  scheduled without a fetch, so an update is never answered as up to date, and
  the start reports `ComfyUI is already up to date.` when there is nothing
  new and the requirements of ComfyUI are installed. A release update no
  longer needs a local `master` branch, where it failed with
  `Failed to checkout 'master' branch`. The update task answers `success`
  instead of `success-stable-<tag>`, `success-nightly` or `skip`, and the
  switch route answers 200 when it schedules the switch. A later update or
  switch replaces the scheduled one. A switch to the release ComfyUI is at is
  scheduled while the update policy is not `stable-comfyui`, and sets it;
  under that policy it cancels the scheduled one. The next start carries it out after the nodepack actions and
  installs the requirements of ComfyUI at once, as `cm-cli update comfyui`
  does, also when the resolver is on, so a version that ComfyUI pins replaces a
  newer one that is installed. A switch installed none of them before, and
  neither did an update asked through the new UI's server with the resolver
  on. After an update the start installs the Manager's requirements, and it
  reports the version reached. A requirement that fails does not stop the
  others; the update or switch, and `cm-cli update comfyui`, then say which
  failed (`... but these of its requirements could not be installed:
  <lines>`), where the start stopped at that line or the server reported an
  update. An update that finds ComfyUI already at its target installs the
  requirements that are not installed, so asking for the update again tries a
  requirement that could not be installed again; while it still cannot be, the
  update reports `ComfyUI is already up to date, but these of its requirements
  could not be installed: <lines>`. An update or a switch starts pip only for a
  requirement that the installed packages do not meet. Updates and switches of ComfyUI fetch from the remote that its
  `master` branch tracks, and from the first remote otherwise, where the
  update to the newest release fetched the first remote only; a nightly update
  of a ComfyUI that is at a release checks out the default branch of that
  remote too, where it took the default branch of the first remote. An update or a
  switch whose fetch fails fails with the message of git and leaves ComfyUI as
  it is; an update to the newest release whose fetch failed was carried out
  with the releases already in the repository. An update of a ComfyUI whose
  repository has no remote is refused with `ComfyUI has no remote to update
  from` when it is asked, and a switch to nightly with `ComfyUI has no remote
  to switch from`, as the release refused it. A switch to nightly installs the
  requirements of the default branch that are not installed also when ComfyUI
  is already at its remote head. A nightly update that fails after it moved ComfyUI from a
  release to its default branch puts ComfyUI back at that release, and a
  ComfyUI on a branch stays on it. A switch sets `update_policy` when the start
  carries it out. A switch that was scheduled is not carried out when ComfyUI
  moved since it was scheduled and the switch would now move it to an older
  version; it has to be scheduled again. In the legacy menu, Update ComfyUI and Switch ComfyUI read
  `Cancel ComfyUI update` and `Cancel switch to <version>` while their action
  is scheduled, also after a reload, and Update All leaves a scheduled action
  of ComfyUI as it is. The result of Update All lists ComfyUI and the
  nodepacks whose update it scheduled under **Update scheduled**, lists
  ComfyUI under **Not updated** with the reason when its update was refused,
  or when the scheduled actions could not be read, and offers **Restart**
  while anything is scheduled.

  `cm-cli` carries its commands out at once. `cm-cli update` scheduled the
  version switch of a registry nodepack for the next start and now switches it
  at once, and on Windows `cm-cli update` of a nightly or unknown nodepack,
  `cm-cli fix` and `cm-cli install <git url>` run their scripts at once as
  well. An update of a version or a kind (registry or nightly) that is not
  enabled, or of a nodepack whose folder is gone, answers
  `Update not available` instead of failing with a `KeyError` or a missing
  file, a version switch of a nodepack whose folder is gone answers
  `Specified active node not exists`, a git install into a folder that exists
  answers `Install path already exists`, an uninstall of disabled versions
  whose folders are gone answers `Not installed` instead of putting their
  deletion off, and a registry nodepack is found, also by the registry,
  whatever the letter case of its id. `cm-cli update comfyui` of a ComfyUI
  whose remote cannot be fetched reports `Updating ComfyUI has failed:` with
  the message of git and changes nothing; it said `ComfyUI is updated.` and
  moved ComfyUI to the remote branch it had fetched before when that was ahead
  or when ComfyUI was on no branch, and `ComfyUI is already up to date.`
  otherwise. An update of a ComfyUI on no branch moves it to its default
  branch only after the fetch, installs the requirements whenever the
  checked-out commit changes, also when that branch was level with its remote,
  where none were installed, and says it is up to date when the commit stays.
  A nightly update of a `master` that is ahead of its remote says it is up to
  date and installs only the requirements that are not installed, where it
  installed every requirement again.
  `cm-cli clear` also clears the scheduled actions, and a running ComfyUI
  takes the cleared state. The server leaves no install script or requirement
  to the next start apart from a pip install that the user asks for, so
  `always_lazy_install` is no longer read; a `config.ini` that still has it
  loads as before.

  An uninstall that cannot delete a folder, as `cm-cli` and the start carry it
  out, no longer reports the nodepack as removed (#3301), also for a nodepack
  that no list knows, where it raised and left part of the folder. It fails
  with `Removal has not completed. Scheduled for deletion upon restart:` and
  the folders, the Manager keeps each version whose deletion was put off as
  installed, and the start deletes it; a start that carries out a scheduled
  uninstall deletes it right after and then reports the uninstall as done, and
  as failed with that message only while the folder stays. The entry of such
  an uninstall in `reserved-actions-result.json` lists the folders under
  `deletions_put_off`, and a later start that carries out put-off deletions and
  finds none of them left reports the uninstall as done as well. The start now deletes a disabled version
  whose deletion was put off and a folder that an uninstall moved to the trash,
  which it refused as `not a nodepack path`, and the trash of a disabled
  version is `custom_nodes/.disabled/.trash`, not
  `custom_nodes/.disabled/.disabled/.trash`. An install, reinstall, version
  switch, enable or disable that `cm-cli` or the start carries out into a
  folder whose deletion was put off, and a deletion of that folder, cancel the
  put-off deletion, so the start no longer deletes what has been put there
  since. An install that finds the nodepack installed, an enable that finds it
  enabled, a disable that finds it disabled, a version switch that finds the
  version in place, an update and a fix cancel the put-off deletion of the
  folders they keep, and only of those: an action on an unknown nodepack does
  not cancel that of a registry nodepack with the same id, nor the reverse.
  The same holds for such a request through the queue of either server or
  Install via Git URL: an install that finds the nodepack installed, an enable
  that finds it enabled, a disable that finds it disabled and an update that
  finds it up to date cancel the put-off deletion when they are asked. Update
  All cancels none: it leaves out a nodepack whose deletion is put off, and
  its update of a nodepack that is up to date leaves the put-off deletion as
  it is. A
  switch between the registry version and the nightly of a nodepack cancels
  the put-off deletion of the folder its new version goes to before it
  disables the version that is there. When the put-off deletion cannot be
  canceled because `install-scripts.txt` cannot be written, such an action
  fails before it changes anything; an uninstall goes on and logs a warning. A
  deletion that fails again keeps its put-off line, also at the start, which
  dropped the line and left the half-deleted folder to be loaded by every later
  start; the start keeps one line for the folder and does not restart for it.
  An uninstall of a nodepack whose folder is a symbolic link removes the link
  and leaves what it points to, where it moved the link to the trash and every
  start failed to delete it; the start deletes a put-off link the same way.
  When the start cannot rewrite `install-scripts.txt`, it logs why, leaves the
  file as it was and goes on, and does not restart for it, since a restart
  would carry out the same list again.

### Fixed

- The Snapshot Manager of the legacy UI tells the outcome of an action in a
  message of the Manager when the list of snapshots cannot be read again
  after it. The page reads the list again after **Save snapshot**, **Remove**
  and **Restore**. When that read failed, the page said nothing: a snapshot
  that was saved showed neither `Current snapshot saved.` nor a message, a
  snapshot that was removed stayed in the list, and a restore that was
  scheduled did not ask for the restart. After a save or a removal the
  message is now **Snapshot saved** or **Snapshot removed**, as a warning: it
  says that the list could not be read again and why, and the Snapshot Manager
  closes, as it does when the list cannot be read at its opening. An action
  that failed shows its own reason, as before, and the list stays as it was.
  When the server answers the read of the list with an error, the message
  gives that answer as the reason.

- The Snapshot Manager of the legacy UI does one thing at a time: its buttons
  are off from a click until the action and the read of the list after it are
  done, and while it reads the list at its opening. An action goes on when the
  Snapshot Manager is closed: when it is opened again before the action is
  done, its buttons stay off until then, and the action shows the list and
  tells its outcome there as it does otherwise. The read of the list at an
  opening that ends after the Snapshot Manager was closed is not shown: it
  does not close the Snapshot Manager that was opened again, and it does not
  put an older list there.

- A restore that is scheduled says so in the message **Snapshot restore
  scheduled**, with the name of the snapshot and **Restart** beside **Close**,
  as an install by Git URL or of pip packages does. The Snapshot Manager wrote
  a sentence under its list with a RESTART button in the middle of it. On
  Comfy Desktop that button restarted the app and then raised an error in the
  page.

- `cm-cli save-snapshot --output <path>` says the path it saved to. For a
  `.json` path it said the part of the file name between its last two dots,
  without the folder: `--output backups/snapshot.json` said `snapshot.json`,
  and `--output backup.2026.12.25.json` said `25.json`. It now says the path
  it was given, as it already did for a `.yaml` path. The file is written
  where it was before.
- A request that removes or restores a snapshot, or reads a batch history,
  gives its name, and a batch of the legacy UI gives the name its history is
  saved under. The name is taken when the file it names is in the folder of
  the snapshots or of the batch histories, and refused otherwise. A batch
  with a refused name is answered 400 and queues nothing.
- Two models that share a name and a reference keep their own download
  results in the Model Manager of the legacy UI. The list has such models:
  they differ in the file they download. The page gave both rows one key, and
  the queue keeps one result per key, so when both were installed together
  the later result replaced the earlier one. A failed download followed by one
  that succeeded was not reported, **Refresh Required** showed on the row
  whose download failed, and the other row still showed **Install**. The key
  of a row is now made of what its download uses: the address, and the type,
  save path and filename that say where the model is saved. One file that is
  listed for two folders keeps a row and a result for each folder.
- A line of `pip_auto_fix.list` is read as pip reads a line of a requirements
  file: the requirement is read with `packaging`, which pip uses for it.
  Before, only a line of the shape `numpy<2`, with or without `--index-url
  URL`, was read as written.

  A line that held only a name, such as `onnxruntime`, a clause with spaces
  around its operator, such as `numpy < 2`, or a direct reference, such as
  `mypkg @ https://example.com/mypkg-1.0-py3-none-any.whl`, ran `pip install`
  with no package. A name alone now installs the package when it is not
  installed, and any installed version meets it. A direct reference is
  installed from its address when the package is not installed. Several clauses
  (`numpy>=1.26,<2`), a wildcard (`numpy==1.26.*`), an extra
  (`uvicorn[standard]>=0.30`) and `===` were skipped with `Failed to restore`;
  they are read now.

  An environment marker was not read: `numpy<2 ; python_version < "3.10"` was
  applied on every Python, and with the `;` right after the clause the line was
  skipped with `Failed to restore`. A line is now applied only where its marker
  is true. The marker is read where pip reads it: after the requirement and
  before any pip option. An empty marker, as in `numpy<2 ;`, is no marker. A
  line whose marker cannot be read is skipped with `Failed to restore`. The
  OpenCV repair leaves an OpenCV package to the list where a line names it.
  Where the marker of that line is false here, or its requirement cannot be
  read, the list does not decide the package, and it is brought to the version
  of the other OpenCV packages.

  A blank line and a comment line were logged as `Failed to restore`; they are
  now passed over. A comment after a requirement is left out as pip leaves it
  out: one with an apostrophe made the line `Failed to restore`, and an
  `--index-url` in it was passed to pip. A line that ends in a backslash goes
  on in the next line, so a marker or an `--index-url` there belongs to the
  requirement. A file that starts with a byte order mark is read; its first
  line was logged as `Failed to restore`.

  These lines are skipped with `Failed to restore`. A line pip refuses, such as
  `numpy 1.26.4`, `numpy>=1.26 <2` or `mypkg @`: of `numpy>=1.26 <2` the first
  clause alone was applied before. A requirement with a `--hash` that the
  installed version does not meet: the list passes no hash to pip, and on one
  line such a requirement was installed without its hash before. An
  `--index-url` without its address, after a requirement that has to be
  installed: the option was dropped before. A line that names no package: a pip
  option on a line of its own, such as `--index-url URL` or `-r other.txt`,
  which ran `pip install` without a package, and a path or an address without a
  name, such as `./mypkg-1.0-py3-none-any.whl` or
  `git+https://example.com/mypkg.git`.

  A requirement in quotes, as it is written for a shell (`"numpy<2"`), is read
  without them, as before. A blank that is no space, such as a tab or a
  no-break space, is read as a space. The file name of an archive alone, such
  as `mypkg-1.0-py3-none-any.whl`, is passed to pip as it is written. Of the
  options after a requirement only `--index-url URL` is passed to pip, and a
  `${NAME}` is not replaced by the environment variable, as before.

- The start writes out what it printed before it restarts ComfyUI. With
  `PYTHONUNBUFFERED=1`, the lines that what the start ran wrote to stderr,
  such as the reason a snapshot restore or a scheduled action failed, were lost
  at the restart.

- The first disable of a git clone on Windows, when `custom_nodes\.disabled`
  did not exist yet, left two copies of the nodepack: the move fell back to a
  copy and a delete, which stopped at git's read-only files. A disable and an
  enable now move the folder by a rename into a parent that exists, and fail
  without a copy when they cannot.

## [4.7] - 2026-12-19

### Changed

- **Update All** of the legacy UI shows its result in a dialog of its own. The
  result was written into the error box of ComfyUI: red text, with the
  Restart button in the middle of a sentence. The stylesheet of ComfyUI takes
  the underline of a link and the bullets of a list, so the link of an
  updated nodepack looked like the text around it. The result now has the
  frame of the Manager menu. It says what happened to ComfyUI and lists the
  nodepacks that were updated and the ones that failed, each a link to its
  repository where the result has one, underlined, with **Close** and
  **Restart** below.

  The result asks for a restart only when ComfyUI or a nodepack was updated. A
  failed update of ComfyUI with nothing updated asked for one. When a nodepack
  failed and ComfyUI was up to date, the result now says that of ComfyUI too.
  On Comfy Desktop, **Restart** of the result also closes the Manager menu,
  which raised an error in the page.

- Every other message of the legacy UI shows in that dialog too. They were
  still written into the error box of ComfyUI: red text whether something
  failed or a nodepack was installed, log lines such as
  `[Installation Errors]`, and the Restart button inside a sentence after an
  install by Git URL or of pip packages. The dialog has the look of a node of
  Nodes 2.0. The title says what happened, such as **Model not installed**,
  and the icon and its color say whether it failed, needs attention, is done
  or still runs; a failure or a warning also has a ring of its color, as a
  node with an error has. What it happened to is a list of rows, each with its
  reason: the answer of the server, its HTTP status or the exception. Text the
  Manager did not write, such as a traceback, a path or an address, is in a
  block of its own with a **Copy** button; for a traceback its last line, the
  error, shows first. The title and the buttons stay on the screen however
  long the message is, and only the body scrolls. **Restart** stands out when
  a restart is needed, **Close** otherwise, and on Comfy Desktop **Restart**
  closes the message and the Manager menu.

  A failed update of ComfyUI is listed with the nodepacks that were not
  updated. A model whose download failed no longer shows Refresh Required,
  and the Model Manager shows **Refresh** only when a model was installed. An
  import failure for which no error was recorded now says so; it showed
  nothing. When the Snapshot Manager cannot read the list of snapshots, it
  closes and the message says why; it stayed open and empty, and said
  nothing. A list of pip packages that the Manager calls invalid is no longer
  sent to the server: it said so and sent it anyway. The messages say nodepack
  for what is distributed and installed as one, and custom node for a node in
  it; on Comfy Desktop **Update All Custom Nodes** is **Update All Nodepacks**.

  A request that the Manager refuses shows the same in every window. A
  refusal by the security level reads `The security level of the Manager does
  not allow this action.` and needs attention; **Switch ComfyUI** showed
  another sentence in a toast, and a refused **Restart** of the Manager menu
  showed nothing. Where the server gives its own reason for a
  refusal, that reason is shown, and the refusal is a failure; with no reason,
  the failure shows its HTTP status. Such a refusal said that the security
  level did not allow it, or, for an install by Git URL or of pip packages,
  that the install was turned off.

- A failure in the legacy UI says why. When the queue refused a nodepack or a
  model, the dialog said only "The queue refused it. The terminal log has the
  reason.", in the color of an error even when the security level refused
  it. Each row now has the reason of the server: "The security level of the
  Manager does not allow this action." is a warning, and the message is an
  error only when the queue took none of the rows and refused one for another
  reason. A request to the queue that failed shows the plain-text answer of
  the server or its HTTP status, not `Error: Internal Server Error`.

  An install by Git URL that failed, a model download that failed and an
  update of ComfyUI that failed showed no reason: the dialog had the HTTP
  status of the answer and pointed to the terminal log, or listed ComfyUI
  with no reason. They now show why in the row of what failed: the message of
  git, without the user and the password of an address whatever characters
  they have, such as `fatal: repository '…' not found`; the error of the
  download, without the user and the password of its address, or of its
  unpacking, such as `Permission denied` for a model
  folder ComfyUI cannot write or `File is not a zip file`; and why ComfyUI
  was not updated, such as the message of git, without the user and the
  password of an address, when ComfyUI cannot be fetched, which the result of
  the queue for ComfyUI now holds where it held `fail`. An update of ComfyUI
  that cannot fetch, nightly or stable, now fails with that message; it said
  ComfyUI was already up to date, or that no version tag of ComfyUI was
  found. The list of versions of ComfyUI still shows the local versions when
  the fetch fails. `cm-cli update comfyui` prints the same reason. An error
  that says nothing has the reason `The terminal log has the reason.`, and
  the dialogs no longer add that sentence themselves. A failed install by Git
  URL also has the hint
  `If git asks for a login, check the address: the repository does not exist or is private.`

  Install via Git URL of a nodepack that is already installed said it was
  installed and asked for a restart. It now says it is already installed and
  nothing was changed.

- When several nodepacks of the registry name one repository, a clone of it
  is the nightly of the one whose `repository` is written without a `/` at
  the end, before one written with it, and otherwise of the last one in the
  registry, as before.

- A URL of a branch, a folder, a page or a file of a repository of GitHub,
  such as `https://github.com/owner/repo/tree/main/nodes/pack`,
  `.../tree/dev`, `.../wiki/Home`, `.../releases/download/v1/pack.zip` or
  `.../blob/main/pack.py`, names no repository. It was read by its last two
  parts: the nightly install of a registry nodepack whose `repository` is
  such a URL, and **Install via Git URL** of it, cloned
  `https://github.com/nodes/pack`, which can be the repository of someone
  else. Such a URL is now given to git as it is written, which git refuses
  unless it is a repository, and a clone of the repository is not taken for
  the nodepack of its branch or folder.

- An empty `GITHUB_ENDPOINT` is no mirror. It used to make the Manager read a
  URL of any host as one of GitHub, and clone `/owner/repo`. A clone whose
  origin is a URL of GitHub behind a proxy, such as
  `https://mirror.ghproxy.com/https://github.com/owner/repo`, is now the
  nightly of the nodepack of that repository whatever `GITHUB_ENDPOINT` is;
  when it was not set, such a clone was listed as `unknown`. Install via Git
  URL and a snapshot restore clone such a URL as it is written, as before.

### Fixed

- The page of the legacy UI asks to be loaded again after a restart of
  ComfyUI, and only then. A change that a restart applies, such as an install
  or an update, is shown by the page only after the page is loaded again, so
  the Manager asks for that when ComfyUI is back. It took every connection
  that came back for a restart. After the computer slept, or a proxy dropped
  the connection, it asked although ComfyUI had not restarted, and then did
  not ask after the restart that followed. The page now asks only after a
  restart. It tells one by the new route `/v2/manager/boot_id` of the legacy
  UI's server, which answers with another value at every start of ComfyUI.
  **Install via Git URL**, **Install PIP packages** and the restore of a
  snapshot ask for a restart as well, and the page did not ask to be loaded
  again after it. It asks now. The message **Nodepack enabled**, which follows
  **Enable and restart** of a nodepack that another one asked for, waits for
  the restart in the same way. It also comes when ComfyUI did not restart
  then, because the restart was refused or other tasks were running, and is
  restarted later.
- Temporary pack files that a fetch left behind no longer pile up. A fetch
  writes the pack it receives to a temporary file in `.git/objects/pack` and
  renames it at the end: `tmp_pack_<random>` with git, `pack_git2_<hex>` with
  the pygit2 backend (`CM_USE_PYGIT2=1`, which Comfy Desktop sets). git left
  its file when the fetch failed in the middle of the pack, and both left it
  when ComfyUI was closed or stopped during the fetch. `git gc` removes
  git's after two weeks and never those of pygit2. When a fetch, a pull or an
  update of the submodules fails, the Manager now removes the file that came
  during it, unless something still writes to that file two seconds later,
  as another fetch that began meanwhile does. The next fetch of a clone
  removes what earlier fetches left in it and in its submodules, and a start
  removes it from ComfyUI and from every nodepack in the background, so it
  does not wait for that, and says in the log how many files it removed and
  how large they were. Such an older file is removed when nothing wrote to it
  for an hour, which is taken for the sign that its fetch is over; a fetch
  that writes stays untouched.

- A nodepack can ask for another nodepack from its nodes and its routes, on
  both servers. A nodepack asks for another nodepack it needs through the API
  `cm.try-install-custom-node`, and the page then asks the user to enable it.
  A call from a node, `async` or not, or from a route handler failed with
  `RuntimeError: asyncio.run() cannot be called from a running event loop`,
  and the page asked nothing: ComfyUI runs nodes inside the event loop of its
  prompt worker, and route handlers inside the event loop of the server. Only
  a call from a thread of the nodepack's own reached the page. The page is now
  asked from each of these places. The call returns at once, and the page is
  asked as soon as the list of nodepacks is read. When the list cannot be
  read, the server log says why in a line
  `[ComfyUI Manager API] Failed to try install`. The question of the legacy UI
  is a message of the Manager now, **Enable nodepack?**. It names the nodepack
  that asks and the nodepack it needs, shows what the asking nodepack says,
  and has the buttons **Cancel** and **Enable and restart**. It was the
  confirm dialog of ComfyUI, with a title line of its own in the text. A
  nodepack that is enabled but does not work is reported as **Nodepack not
  working**, with where to look, instead of an alert. The question takes the
  focus, on **Cancel**, keeps it while it is open, and gives it back; Escape
  answers no. When ComfyUI is back after **Enable and restart**, the message
  **Nodepack enabled** takes the place of **Restarting ComfyUI**, which used
  to stay, and offers to load the page again.
- A click of the legacy UI whose request gets no answer, for example because
  ComfyUI was stopped, shows **No connection to ComfyUI**: ComfyUI does not
  answer, so the action cannot be done now. The message is the same for every
  click and has the reason the browser gives. **IMPORT FAILED** of a row,
  **Install via Git URL**, **Install PIP packages**, **Update ComfyUI**,
  **Update All**, **Switch ComfyUI** and **Share** showed nothing; **Install**
  of a registry nodepack also left the Custom Nodes Manager loading, and
  **Switch ComfyUI** stayed grey. The list and the buttons are usable again.
  An action on rows of the Custom Nodes Manager, such as **Disable**, and
  **Install** of a model showed **Request to the queue failed**; they show
  **No connection to ComfyUI** too, and the red line under the list says the
  same. After a request to the queue that was answered with an error, that
  red line said `Failed to submit installation request` whatever the action
  was; it now says `Request to the queue failed` and the reason.
- A failed update gives back the local changes of a nodepack, on both servers,
  in `cm-cli update` and on both git backends. An update of a git nodepack,
  and an update of ComfyUI that pulls its branch, stashes the changes of the
  tracked files before it pulls. An update of ComfyUI to a stable version
  checks out a tag without a stash and is not part of this. When the update
  then failed, the changes stayed in the stash: the files were the committed
  ones again, the update said only that it failed, and nothing named the
  stash. A failed update now gives the changes back: the files are as they
  were before the update, at the commit the nodepack was at, a change that was
  staged is staged again, and no stash of the Manager is left. This holds when
  the update fails before the pull, in the pull, and after it, when the pull
  is undone because the submodules cannot be updated. A clone on a detached
  commit is moved to its default branch before the pull; when its update then
  fails it stays on that branch, and the changes are given back there. On
  Windows the pull runs in a helper process: when the branch of the nodepack
  is not on its remote, the helper ends without an error and the changes stay
  in the stash, as before. A stash that the user made stays where it is. An
  update that succeeds leaves the changes in the stash, as before, and the
  failure that is shown is the same as before. When the changes cannot be
  given back, because the nodepack is no longer at the commit that they were
  made on, they stay in the stash, the files are the committed ones without
  conflict markers, and the terminal log says `The local changes are in the
  git stash of '<path>'`. A pull that stopped halfway left the nodepack
  between two commits: files of the new commit on disk while the commit was
  the old one, also in a nodepack without local changes. The tracked files are
  now the committed ones again, and the files that the new commit adds are
  removed, with the folders that this empties, except files that the
  `.gitignore` of the nodepack names. A file of the user that git does not
  track stays, unless the new commit has a file of the same name: the pull
  replaces such a file, as before.
- `cm-cli update` and both servers print `Updating: <name>` as a line of its
  own. It had no line end, so the next line ran into it: `cm-cli update`
  printed `Updating: <name>ERROR: An error occurred while updating '<name>'.`,
  and the log of a server kept the updates of one run on one line, each after
  the codes that clear a line of a terminal.
  `[1/1] Post update: <name>` was printed for every nodepack, also one whose
  update failed or that was already up to date; it is now printed only for a
  nodepack that was updated, before its install script runs. An update of a
  nodepack folder that has no `.git`, such as a link to a folder, said
  `Path not found: <path>` of a folder that is there. It now says
  `Not a git repository: <path>`, on both servers too.
- `cm-cli install <url>` of a URL that git cannot clone gives the message of
  git as the reason, such as `fatal: repository '<url>' not found`, without
  the user and the password of an address. It gave
  `Cmd('git') failed due to: exit code(128)` and the command line of git. The
  same holds for the install of a nodepack by its URL on the default server.
  The legacy server already gave the message of git.
- The result of **Update ComfyUI** in the Manager menu of the legacy UI was
  shown in a dialog titled **Update All**. It is now titled **Update
  ComfyUI**. The result of **Update All** keeps its title.
- An update of a row in the Custom Nodes Manager of the legacy UI that
  changed nothing asks for no restart. Such an update, one that failed, for
  example because its fetch failed, or one of a nodepack that was already up
  to date, still marked the row `Restart Required`, and the end of the batch
  showed the Restart button and `To apply the
  installed/updated/disabled/enabled nodepack, please restart ComfyUI.`,
  though nothing had changed. The legacy server now asks for a restart after
  an update that did not succeed only when the installed nodepacks changed,
  as it does after a failed install, enable or disable: the row goes back to
  its button. An update that moved the nodepack to another commit still asks
  for a restart, as before, including one whose install script failed after
  the pull and one of a clone on a detached commit, which is moved to the tip
  and reported as having nothing to update.
- An update of a nodepack whose fetch fails is reported as failed, on both
  servers and in `cm-cli update`. When the fetch failed, for example because
  the origin of the nodepack could not be reached, the update went on with
  what an earlier fetch had brought. When that was the commit of the
  nodepack, the update was reported as up to date: the task of the queue
  ended as `skip`, **Update All** of the legacy UI said `You are already up to
  date.`, and `cm-cli update` said `Up to date`. When an earlier fetch had
  brought a newer commit, the update made a backup branch, reset the nodepack
  to that commit, ran its install script and was reported as done. Such an
  update now fails and leaves the nodepack and its branches as they are, and
  no install script runs. A nodepack on a detached HEAD is still checked out
  to its default branch before the fetch, as before, and stays on that branch
  when the fetch fails. The task ends as an error with `Failed to fetch:`, the
  path of the nodepack and the message of git, without the user and the
  password of an address. The legacy UI lists it with that reason in
  **Update All** and in the Custom Nodes Manager, and `cm-cli update` prints
  the reason under `ERROR: An error occurred while updating '<name>'.`, as it
  now does for every update that fails. The same holds when the fetch fails
  again after the Manager added the folder to `safe.directory`. On the
  default server, an update of ComfyUI whose fetch fails is a failure too:
  the task of `POST /v2/manager/queue/update_comfyui` said ComfyUI was up to
  date, and now ends as an error, with the message of git in the terminal
  log. The stable update fetches before it checks out anything, so a failed
  fetch changes nothing. The list of versions of ComfyUI still shows the
  local versions when the fetch fails. The legacy server already fails such
  an update of ComfyUI with the message of git, as the entry above describes.
- A stable update of ComfyUI works on a clone without a local `master`
  branch. A ComfyUI clone whose HEAD is detached at a tag and that has only
  `origin/master` is how the portable build ships. Updating ComfyUI there with
  the `stable` update policy failed: the log said `Failed to checkout 'master'
  branch.` and the update of ComfyUI was reported as failed, in the new UI and
  in the legacy UI. The stable update no longer checks out `master` on its
  way: it checks out the latest stable tag from where the clone is, and
  compares that tag with the version the clone was at. A clone at an older tag
  whose local `master` was at the latest tag moved to that tag but was
  reported as already up to date, and the requirements of the new version
  were not installed; it is now reported as updated and they are installed. A
  clone already at the latest tag whose local `master` had later commits was
  reported as updated and its requirements were installed again; it is now
  reported as up to date. The log line `Updating ComfyUI: … -> …` names the
  version the clone was at, where it said `nightly`.
- The start reads the installed packages when `pip list` ends with a color
  reset. On some consoles the output of `pip list` ends with a line that holds
  only the color reset `ESC[0m`. The startup script of the Manager failed on
  that line with `IndexError: list index out of range` when it read the
  installed packages. A line of that output that has no version is now
  skipped.
- The Manager uses pip when `use_uv` is on and uv is not installed. With
  `use_uv = True` in `config.ini`, pip in the Python of ComfyUI and no uv,
  neither as a module of that Python nor as a command on the `PATH`, such as
  a new venv that kept the old `config.ini`, ComfyUI did not start: it stopped
  in the startup script of the Manager with `Neither python -m pip nor uv are
  available`. The Manager now warns
  `uv not available. Falling back to python -m pip.` and uses pip.
- A snapshot that cannot be restored, removed or saved says why in the
  Snapshot Manager of the legacy UI. When **Restore** or **Remove** failed,
  the message gave `HTTP 400 Bad Request` as the reason. **Save** that failed
  showed no message and said `Current snapshot saved.` at the foot of the
  Snapshot Manager. The message now gives the reason, such as
  `Permission denied` for a snapshot file that cannot be read or a snapshot
  folder that cannot be written, or `Snapshot file not found` for a snapshot
  that is gone. A save that fails shows **Snapshot not saved** with its
  reason, and the Snapshot Manager says the snapshot is saved only when it is.
  The terminal log has the full error.
- The Restart button of the Manager menu of the legacy UI restarts also when
  an extension translates its label. It restarted ComfyUI only when its label
  read `Restart`. When an extension translated the label, a click asked the
  queue to stop instead and showed "Remaining tasks will stop after completing
  the current task.", and ComfyUI kept running. The button now restarts or
  stops by whether the queue is running, whatever its label says.
- A dialog of the legacy UI is drawn with a custom theme. A custom theme of
  ComfyUI has an id that its author writes, such as `Dark (Better)`. The
  Custom Nodes Manager and the Model Manager of the legacy UI put that id into
  a class name of the dialog, and a browser refuses a class name that holds a
  space: with such a theme the dialog stayed at its loading message and showed
  no rows. The dialogs also took their light look only for the theme with the
  id `light`, so a custom light theme got the dark grid and the link colors
  that are meant for a dark background. A dialog now takes its look from the
  theme itself: light for the built-in light theme and for a custom theme that
  declares `light_theme`, dark for every other theme. The id of a theme is no
  longer used as a class name.
- An install by git URL is cloned into the folder of the whole repository
  name. **Install via Git URL** of the legacy UI and `cm-cli install <git url>`
  named the folder after the repository name up to its last dot:
  `ComfyUI-Qwen3.5-VL` was cloned into `custom_nodes/ComfyUI-Qwen3`, while an
  install of the same nodepack from the list clones it into
  `ComfyUI-Qwen3.5-VL`. A URL that ends in `.git` was not affected. When the
  list had been loaded before the install by URL, an install of the nodepack
  from it cloned the repository a second time. A repository that an earlier
  install by URL cloned into the shorter folder stays there and is still
  recognised as installed: an install of its URL again is refused with
  `Already exists:` and that folder, as before.
- A URL of GitHub is read one way for its key, its clone address, its folder
  and its nodepack, in the new UI, the legacy UI and `cm-cli` alike. A URL of
  GitHub was read by its last two parts, and the address of a clone and the
  name of its folder were each taken from the URL in a way of their own. A
  `repository` of the registry that ends with `/`, such as
  `https://github.com/owner/repo/`, was read as `repo/`, so a clone of the
  repository was listed as `unknown` and not as the nightly of the nodepack.
  It is now `owner/repo` (as #3664 for `main`). An entry of a channel written
  with `.git` or a `/` at the end is now the row of its clone: its row stayed
  `not installed` after its install. With `GITHUB_ENDPOINT` written with a `/`
  at the end, a clone address had `//` before the owner.

  **Install via Git URL** of the legacy UI, `cm-cli install <url>` and
  `cm-cli reinstall <url>` with a URL that has a query or a fragment, such as
  `https://github.com/owner/repo?tab=readme-ov-file`, named the folder
  `repo?tab=readme-ov-file`. They now install the repository into the folder
  `repo`, or as the nightly of the registry nodepack of the repository.

  When an extension asks the Manager to install a nodepack of the node list
  (`cm.try-install-custom-node`), the Manager finds a clone of its repository
  in whichever folder it is in, also one that an earlier install by URL
  cloned into the name up to the last dot or that is a registry nightly, else
  the folder of the whole repository name. It looked only for the name up to
  the last dot, and took a nodepack whose URL ends with `/` for installed
  when it was not. An installed version of the registry is found as well, and
  a nodepack that is enabled is not taken for disabled when a clone of it is
  left in `.disabled`.

  A URL on `raw.githubusercontent.com` or `gist.github.com` names no
  repository. A registry nodepack whose `repository` is a gist is cloned from
  the gist, and no longer from `https://github.com/<owner>/<gist id>`.

  What a clone writes about its address, the line `Download: git clone
  '<address>'` and the reason when it does not go through, is written
  without the user and the password of the address.

- In the legacy Custom Nodes Manager, a node that a workflow records with the
  `owner/repo` of a repository of GitHub (`aux_id`) now finds its nodepack
  also when the registry writes that repository with `.git` or a `/` at the
  end. When several nodepacks name one repository, the
  page shows the one that a clone of the repository is listed as, and no
  longer the one that happened to come last in the list.

- Uninstall deletes a registry or nightly nodepack on Windows. Uninstalling
  one that is a git clone could not delete the files under
  `.git\objects\pack`, which git makes read-only: the folder was moved to
  `custom_nodes\.disabled\.trash` with those files left in it. The uninstall
  now clears the read-only attribute of what Windows refuses to delete and
  deletes it again, so the folder is deleted at once. The deletion of a
  nodepack that is scheduled for a restart does the same. What an earlier
  uninstall left in the trash stays there. This holds for the legacy UI as
  well.

- An update of ComfyUI that worked is a success in the queue of the default
  server. Updated to the stable version, to nightly, or switched to another
  version, the task ended as an error: the new UI showed an error toast with
  the result, such as `Error success-stable-v0.49.1`, and listed the task as
  failed, and the batch record counted it as failed. The task now ends as a
  success, with the same result. An update with nothing to do still ends as
  `skip`, and one that failed as an error.

## [4.6] - 2026-12-09

### Added

- A folder can be a channel of a private network. With
  `network_mode = private`, a line of `channels.list` can name a folder, such
  as `private::\\NAS\comfy\channel` or `private::/srv/comfy/channel`. Such a
  line was refused with `An invalid channel was used`: the channel was in the
  Channel menu of the legacy UI, and its list did not load. The folder is now
  read as a channel, so a closed network needs no web server for its own
  `custom-node-list.json`. As for every channel but the default one, its
  lists are read at the start with `default_cache_as_channel_url = True`, or
  with the database mode `remote`. Only a folder that is written in
  `channels.list` is a channel, and only on a private network. A folder that
  a request names, or that only `channel_url` of `config.ini` names, is
  refused as before.

  With another `network_mode` the folder is refused, and the refusal names the
  channel as `channels.list` names it and the setting that it needs, not the
  folder. The legacy Custom Nodes Manager shows it in place of `Failed to get
  custom node list.`, an install from that channel reports it, `cm-cli show`
  prints it in place of a traceback, and the start logs it as a warning. A
  refused channel no longer stops the tasks of the start with a traceback. For
  a channel that `channels.list` does not have, the legacy Custom Nodes
  Manager, `cm-cli` and an install say that a channel has to be in
  `channels.list`, without its URL or folder.

- An aria2 on the same machine can be the downloader. With aria2 as the
  downloader, the Manager asks aria2 to save a file into `/models/...` or
  `/custom_nodes`, which is where the container of `docs/en/use_aria2.md`
  sees the folders of ComfyUI. An aria2 that runs on the same machine without
  a container cannot write there, and its downloads failed (#2999). With
  `COMFYUI_MANAGER_ARIA2_SAME_PATHS=true` the Manager gives aria2 each folder
  as ComfyUI sees it. Without the variable nothing changes.

- `dependency_management = off` turns off the changes that the Manager makes
  to Python packages on its own. On a Python that cannot be changed, such as
  one of Nix, Guix or a distribution, the Manager ran pip at every start and
  after an install. It could uninstall `comfy`, install torch again and
  install the packages of `pip_auto_fix.list`, and with
  `use_unified_resolver = True` the startup batch of the resolver installed
  packages (#2851). With `dependency_management = off` in the `[default]`
  section of `config.ini`, or `COMFYUI_MANAGER_DEPENDENCY_MANAGEMENT=off`,
  none of this runs, in the server or in `cm-cli`, and installs use pip for
  each nodepack in place of the resolver. The environment variable wins over
  `config.ini`. An install or update that is asked for, also one applied at
  the next restart, still installs its requirements, and the `install.py` of
  a nodepack still runs. The setting is on by default, and while it is unset
  nothing changes.

### Changed

- The log file has no color codes of the console. The Manager writes what
  ComfyUI prints to the console and to the log file, `comfyui.log` in the
  user directory. The color codes of the console, such as `ESC[32m`, went
  into the file as well, where an editor or `grep` shows them as text
  (#3466). They are now left out of the file, and the console keeps its
  colors. To keep them in the file as before, set
  `strip_ansi_file_logging = false` in `config.ini`.

### Fixed

- The nightly of a registry nodepack is cloned from the repository of the
  registry. A channel entry of a repository that the registry does not list
  is known by the name of its repository. When that name is the id of a
  registry nodepack of another repository, a nightly install of the id on the
  default channel took the channel entry: `cm-cli install <id>@nightly`
  cloned the other repository as the nodepack, and the Custom Nodes Manager
  of the legacy UI cloned it or the repository of the registry, depending on
  whether its list had been loaded. The nightly is now cloned from the
  repository that the registry gives for the nodepack, in both cores. A
  nightly install that the legacy Custom Nodes Manager queued is cloned from
  the repository that its request found, also when the registry gives another
  one by the time the queue runs. A registry nodepack that has no repository
  has no nightly, also when a channel entry has its name. On another channel,
  such as `forked`, the entry of that channel with the name is used as before,
  and so is the lookup of an `unknown` install.
- Choosing `nightly` in **Custom Nodes Manager** of the legacy UI for a
  nodepack of the registry that has no repository is refused as a nodepack
  that has no nightly. It failed before as well, but the log asked for
  `allow_git_url_install`, and with that setting on the install was let into
  the queue and failed there. The list of that page keeps such a nodepack
  with an empty repository, and the lookup of the repository of a nightly
  gave that empty text for one. It finds none now, in both cores (as #3660
  for `main`).
- A failed install that installed nothing no longer leaves its row at
  `Restart Required` in the legacy Custom Nodes Manager. Every task that ended
  marked its row `Restart Required`, and the end of the queue showed the
  Restart button and `To apply the installed/updated/disabled/enabled custom
  node, please restart ComfyUI.` So an install whose clone failed asked for a
  restart with nothing installed. The legacy server now tells the page for
  each task, and again at the end of the batch, whether a restart is needed.
  An install, an enable or a disable that failed and left the installed
  nodepacks as they were needs none: the row goes back to its button, and the
  Restart button is shown only when a task of the batch needs it. Every other
  task asks for a restart as before, also a failed fix, uninstall, update or
  reinstall, which can have changed what the list of installed nodepacks does
  not show.
- The log file keeps the traceback of `logging.exception`. A record logged
  with its exception, by `logging.exception` or `exc_info=True`, reached the
  log file, `comfyui.log` in the user directory, as its message alone:
  `Failed to prepare ...: [Errno 13] Permission denied`, with no traceback and
  no file or line that raised it, while the console showed the traceback. The
  log file now has the traceback after the message, and the stack of a record
  logged with `stack_info=True`, as a `Formatter` writes them (as #3642 for
  `main`).
- `cm-cli deps-in-workflow` names the nodepack that the workflow records for
  a node. For a node type that several nodepacks register, such as
  `SDXLPromptStyler`, it named the first of them in `extension-node-map.json`,
  whatever the workflow said, so the dependencies file could install another
  nodepack than the one the workflow was made with. A node of a workflow has
  the registry id of its nodepack as `cnr_id`, or its GitHub repository as
  `aux_id`: of the nodepacks that register the type, the one with that
  repository is named, by `cnr_id` first. Two nodes of one type that record
  two nodepacks give both. A node that records neither, or a nodepack that
  does not register the type, is the first nodepack as before. A `cnr_id` is
  looked up in the list of the registry that the command has, which with
  `--mode cache` is the cache of the Manager (#2666, as #3658 for `main`).
- An install by a git URL takes a commit, and a URL with a user. `cm-cli
  install <url>` and **Install via Git URL** of the legacy UI cloned the whole
  text as the URL, so `https://host/owner/repo@<commit>` failed, where `main`
  installs that commit. They now clone the repository and check out what
  follows the last `@` of the path, a commit, a tag or a branch such as
  `feature/x`. The `@` of a user is not that one:
  `git@host:owner/repo.git`, `ssh://git@host/owner/repo.git` and
  `https://user:token@host/owner/repo.git` are cloned whole, and each takes
  `@<commit>` after it (#3627, as #3628 for `main`). An install whose commit
  is not in the repository fails and leaves no clone. With the pygit2 backend,
  a branch of the repository and a short commit id are checked out as well.

  An SSH URL of a host other than GitHub, `git@host:owner/repo.git`, was
  cloned from `https://github.com/git@host:owner/repo.git` and failed: a text
  with one `/` was read as the short `owner/repo` of a GitHub repository. A
  text with a `:` is no longer read that way. A URL is taken for a GitHub
  repository by its host: a URL of another host with the word `github` in its
  user or its path, such as `https://gitlab.example.com/owner/github-tools.git`,
  was cloned from `https://github.com/owner/github-tools`.

  The user and the password of an `http` or `https` URL are given to git apart
  from the URL, for the host of that URL only, and the repository is cloned
  from the URL without them. A clone from the URL with them kept them in the
  URL of `origin`, from where a snapshot took them, and in the URL of a
  submodule with a relative URL, and the install and git printed them. A
  credential helper of the user is not asked for them and is not given them.
  An update of such a nodepack asks the credential helper of git. A GitHub URL
  with a user and a token is cloned without them, as before: a token of GitHub
  is for the credential helper of git. A user without a password is the user
  that git asks the credential helper for. git reads this from its environment
  since 2.31, and an older git clones without the user and the password. The
  pygit2 backend asks no credential helper, and it also gives the user and the
  password to a host that the host of the URL sends the first request on to.
  A clone that a snapshot restores is made as before.
- A nightly install over an enabled version of the registry enables that
  version again when the clone fails. The version was disabled first, and the
  nodepack was left with no enabled version. This was so for
  `cm-cli install <url>` of a repository that the registry lists, for
  **Install via Git URL** of the legacy UI, and for an install of `nightly`
  over a version.
- `cm-cli install <url>` and **Install via Git URL** of the legacy UI clone
  the URL that was given when the registry lists the repository. They cloned
  the repository that the channel has under the name of the nodepack, which is
  another repository when the channel lists two of that name.
- `cm-cli install <url> --no-deps` leaves the requirements of a repository
  that the registry lists. The install of such a repository by its URL dropped
  `--no-deps`, and installed the requirements. `cm-cli install-deps` passes
  its flags the same way, and they were dropped as well.

- A list request without `mode` is answered. `GET /v2/customnode/getmappings`
  and, with the legacy UI, `/v2/customnode/getlist` and
  `/v2/externalmodel/getlist` answered 500 with `KeyError: 'mode'` when the
  request had no `mode` (#2740). Such a request is now answered as one with
  `mode=cache`. The legacy pages always send `mode`, so nothing changes for
  them.

- The Version column of the legacy Custom Nodes Manager no longer shows an
  older registry version as an update. The column showed `[↑<version>]`
  whenever the installed version was not the latest version of the registry,
  so a nodepack installed at 1.78.1 showed `[↑1.47.0]` when the registry had
  1.47.0 as its latest (#3272). The arrow is now shown only when the version
  of the registry is newer. For a version that is not only numbers, such as
  `2.0.0-rc1`, an enabled nodepack shows the arrow when an update is offered
  for it, and a disabled one is as before. The **Update** button is not
  changed: it was already offered only for a newer version.

- Report the `desktop-linux` form factor to the registry for Desktop installs
  on Linux, which previously reported `other`.

- aria2 does not download a file that is already there. With aria2 as the
  downloader, an install of a model whose file was already in its folder
  downloaded the model once more. aria2 saved the download next to the file
  under another name (`<name>.1.<ext>`), and the install was reported as
  done. Nothing is downloaded now and the file that is there is kept, as with
  an install without aria2. A part of a file that aria2 keeps a control file
  for (`<name>.aria2`) is still continued.

- `--mode remote` reads the channel when the Manager is installed as a pip
  package. On such an install every mode read the cached list, or the list
  that comes with the package, so a nodepack that was added to the channel
  after the package was built did not show (#3590). Remote mode now reads the
  list from the channel and caches it, in `cm-cli` and in the server. When
  the channel cannot be read, a message says so and the list is the one from
  before: the cached list, else the list of the package. The other modes and
  `network_mode = offline` are unchanged.

- The legacy Model Manager finds a model in a subfolder of an extra model path.
  A model whose folder in the list has a subfolder, such as `checkpoints/SD1.5`,
  was shown as not installed when its file was in that subfolder of a folder
  that `extra_model_paths.yaml` adds (#1844). The Model Manager now also asks
  ComfyUI where the file is. ComfyUI looks in every folder it has for the first
  part of the path, the extra ones included, so the model is shown as
  installed. A model that was shown as installed before still is.

- A download through aria2 works again, and one that fails is reported as
  failed. With `COMFYUI_MANAGER_ARIA2_SERVER` set, the install of a registry
  nodepack or of a model failed with `No module named 'manager_core'` (#3064,
  #3246). The download goes through aria2 again. The install waits for a
  download that aria2 has queued, and fails with the error of aria2 when
  aria2 fails the download, or when the download is paused or removed in
  aria2 before it is complete. It also fails when the file is not where
  ComfyUI reads it, as when aria2 does not see the ComfyUI folder as `/`
  (`docs/en/use_aria2.md`): the terminal names the folder that aria2 wrote
  to. When the download of the archive of a registry nodepack fails, the
  part that was downloaded and the control file of aria2 no longer stay in
  `custom_nodes`.

- A conflict in the legacy Custom Nodes Manager counts only enabled
  nodepacks. The Nodes column counted a conflict for every node name that
  another nodepack in the list also has, whether that nodepack is installed
  or not. An enabled nodepack showed `N conflicts` for nodepacks that are
  disabled or not installed, which ComfyUI does not load (#3092, #3273). A
  conflict now counts only another enabled nodepack. An enabled nodepack
  shows `N conflicts`, and its node list says `Conflict with enabled packs`.
  A disabled or not installed nodepack shows `N potential conflicts` for the
  enabled nodepacks it would conflict with, and its node list says
  `Potential conflict if installed/enabled with`. In the Nodes column
  `N potential conflicts` takes two lines. Two nodepacks that are both not
  enabled show nothing for each other. The Nodes Manager does not run this
  code.

- An install without a version enables a disabled registry nodepack, and
  Enable fails for one the registry data does not list. An install without a
  version did not see a registry nodepack that was disabled: with the nodepack
  disabled at 1.0.0 and the registry at 2.0.0, `cm-cli install <id>` installed
  2.0.0. It now enables 1.0.0, with no download (#3469, #3528). Where the
  folder of the newest disabled version is gone, it enables the newest version
  whose folder is there. **Enable** reported success for a disabled nodepack
  that the registry data does not list: nothing was enabled. It now reports
  `Failed to enable: '<id>'`, and the terminal says
  `Specified inactive node not exists: <id>`.

- The list of the legacy Custom Nodes Manager is drawn when two node mappings
  name one nodepack, and a nodepack lists its own nodes. A node mapping is put
  on a nodepack by its id or the URL of its repository, and also when the last
  part of its git URL or its `title_aux` is the name of the nodepack. So two
  node mappings can name one nodepack. The second mapping replaced the nodes
  of the first. When another nodepack had a node of the first mapping, the
  page failed with `TypeError: Cannot read properties of undefined (reading
  'conflicts')` and drew no list (#2502). A node that both mappings name
  showed a conflict with no other nodepack, or each other nodepack twice. The
  list is now drawn, and each conflict names each other nodepack once. A
  nodepack that has nodes in a mapping of its own, by its id or by the URL of
  its repository, lists the nodes of those mappings. A mapping that only
  names it, by the last part of a git URL of another repository or by
  `title_aux`, is left out for it. A nodepack without nodes of its own lists
  the nodes of the mappings that name it. The Nodes Manager does not run this
  code.

- An install from a Git URL installs the dependencies when Windows cannot
  read `requirements.txt`. An install of a nodepack from a Git URL
  (**Install via Git URL** of the legacy Custom Nodes Manager,
  `cm-cli install <url>`, `cm-cli install-deps`) read its `requirements.txt`
  in the encoding of the locale, which on Windows is the ANSI code page. A
  UTF-8 file with a Chinese or Korean comment failed with
  `UnicodeDecodeError`, and the nodepack was cloned without its dependencies
  (#3520). When the locale cannot read the file, the install now reads it in
  the encoding that `chardet` names, if every line is printable ASCII outside
  its comment. Otherwise, as for a file that is not text or a requirement
  with a non-ASCII path, it fails with the same error as before. Such a
  failure no longer installs the lines in front of the byte it fails on.

- A nodepack that only the registry lists shows Update in the legacy Custom
  Nodes Manager when the registry has a newer version. A nodepack that is in
  the registry and not in the node list never showed **Update** there, and
  the Update filter did not list it (#3220, #3261). The row showed
  **Try update**, which did update it, but nothing said that an update was
  there. The row of an enabled nodepack of this kind now shows **Update**,
  and the Update filter lists it. A nodepack installed as nightly gets no
  **Update** this way, as for a nodepack of the node list. When such a
  nodepack failed to import and has a newer version, its row shows
  **Update** in place of `IMPORT FAILED ↗` and **Try fix**, as the row of a
  nodepack of the node list already did. The Import Failed filter still
  lists it. The Nodes Manager already offered **Update** for such a nodepack
  and is not changed.

- The PyTorch restore after a nodepack installs the builds that were installed
  before. When a nodepack changed torch or torchvision and the torch from
  before had no local label, Manager installed the newest releases, and
  through uv nothing. For a torch with a label it installed the versions of a
  table that ends at 2.7.0, or the newest nightly build. A nodepack that
  removed torch, or removed torchvision and left torch as it was, ended the
  restore with `Failed to restore PyTorch`. Now Manager installs each of
  torch, torchvision and torchaudio that is not the build it was before as
  that build, such as `torch===2.14.0+cu130` from
  `https://download.pytorch.org/whl/cu130`. A torchvision or torchaudio whose
  build cannot be had is replaced by one that fits that torch. A package that
  this torch requires is installed again with it when another package wrote
  over one of its files, as a torch of another CUDA version does with the CUDA
  libraries. A last command resolves torch with torchvision and torchaudio:
  what fits that torch stays, what does not is replaced, and a dependency that
  the nodepack removed comes back. Then Manager checks in a separate process
  that torch, torchvision and torchaudio work. For a torch that does not, the
  packages it requires that lack a file are installed again. A torchvision or
  torchaudio that does not is installed again from torch's index. What still
  does not work is named in an ERROR line. When the torch from before cannot
  be had, Manager restores by its version table as before; the table now goes
  up to 2.15.0. With uv, the command that installs torch, or a changed
  torchvision or torchaudio, at its build is sent only in a form that a dry
  run resolved, and once more when it fails while it installs. For safety the
  restore does not start when the disk has less free space than it can take:
  twice the size of what it installs again with pip, one and a half times with
  uv. pip runs without its cache during the restore, so that it holds each
  wheel once.

## [4.5] - 2026-11-30

### Removed

- Remove the "Alternatives of A1111" choice from the Filter of the legacy
  Custom Nodes Manager, with its Alternatives column and the legacy route
  `GET /customnode/alternatives`. The page asked `/v2/customnode/alternatives`,
  which no server registers, so the choice showed no rows and an error. Manager
  no longer fetches `alter-list.json` at start or in `cm-cli update-cache`, and
  no longer ships it.

### Fixed

- The legacy Manager checks the install of a nightly by the repository that
  the install clones. It looks that repository up by the id of the nodepack
  before the install is queued, with the lookup the install itself uses. A
  nightly of a nodepack that no list has is refused at once, where it failed
  in the queue.

- `cm-cli reinstall` keeps the version that is installed. `cm-cli reinstall
  <nodepack>` without a version removed the nodepack and installed the latest
  version of the registry, whatever was installed: 1.0.1 became 1.0.2, and a
  nightly clone became a registry version. It now installs the version that is
  installed, enabled or disabled, and a nightly clone is cloned again. A
  nodepack that is not installed gets the latest version, and
  `<nodepack>@latest`, `<nodepack>@<version>` or a URL installs what it names,
  as before. When the registry no longer has the version that is installed,
  the reinstall fails with `not available node: <nodepack>@<version>` and the
  nodepack stays as it is; `<nodepack>@latest` installs the latest one.

- cm-cli prints a value in square brackets, and a line for each nodepack it
  counts. cm-cli printed every line through rich, which reads a lowercase word
  in square brackets as markup and drops it, and typer shows a help text the
  same way. `cm-cli fix` named no version for a git nodepack (`[unknown]`,
  `[nightly]`), and an install of an id that no list has ended with `not found
  in` and nothing after it. The name of a nodepack, a reason, a title or an
  author of the node list, a changelog line, a path or the name of a snapshot
  lost a part in square brackets that starts with a lowercase letter, and with
  `--uv-compile` the report of a failed resolution dropped the extra of a
  requirement, such as `[ffmpeg]` of `opencv-python-headless[ffmpeg]`. A path
  lost a backslash before a bracket. cm-cli now writes every line as it is, as
  the Manager writes its own, a coloured line in its colour. A line longer than
  the console is wide is no longer broken in two, which was at 80 columns where
  no terminal is attached, as in a script, and a code such as `:bug:` in a
  value is no longer turned into an emoji. `--help` showed no text for `--mode`
  and for the argument of `show`, `simple-show`, `update`, `enable`, `disable`
  and `fix`. These texts are now written without their brackets, as
  `remote|local|cache`, and read the same with and without rich. `cm-cli
  simple-show` refused a word that is no list with the tags of a colour around
  the line: `[bold red]Invalid command: ...[/bold red]`. The reason of a failed
  `cm-cli fix` had an `f` before it. `cm-cli disable all` printed no line for
  the Manager and `cm-cli fix all` none for a disabled nodepack, so each
  skipped a number; both print a line now, as `update all` does. `cm-cli
  restore-dependencies` counted `__pycache__` as a nodepack. The `cm-cli`
  command printed an empty line before the output of each command, also before
  the script of `--show-completion`.

- A git nodepack that a snapshot lists as disabled is restored as disabled. A
  snapshot lists each git nodepack with whether it was disabled when the
  snapshot was saved, and a restore did not read that, with `cm-cli
  restore-snapshot` and from the Snapshot Manager alike. A nodepack saved as
  disabled was enabled when it was disabled, left enabled when it was enabled,
  and cloned when it was not installed. It is now left disabled, disabled, and
  not cloned. A nodepack saved at a version of the registry keeps its git clone
  disabled: that clone is restored when the version could not be, as before,
  where the node list of the machine that restores knows the URL of the clone.
  Where a URL has an enabled and a disabled clone installed, a snapshot lists
  it as enabled, with the commit of the enabled clone; it listed the clone it
  read last.

- A disable or an enable does not move a nodepack into a folder that exists.
  Disabling a nodepack moves its folder into `custom_nodes/.disabled`, and
  enabling moves it back. Where the folder it moves to was already there, as
  with an enabled nodepack and a disabled copy of it, the nodepack was moved
  inside that folder (`.disabled/<name>/<name>`) and reported as disabled.
  `cm-cli disable`, the Disable button of both UIs, a restore that disables a
  nodepack, and an enable or an install that first disables the enabled version
  all did so. The disable or enable now fails with
  `Destination already exists: <folder>` and the nodepack stays in its folder.
  An enable or an install that first disables the enabled version now looks at
  its own folder before it does so, and stops when that version cannot be
  disabled, so one that is refused changes nothing. The Disable and Enable
  buttons reported success for a disable or an enable that the Manager refused;
  they now report the failure, and the terminal says why. `cm-cli install`
  printed its `ENABLED` line for an enable that failed; it now prints the error.
  An install that first enables a disabled version stops when that enable fails;
  it went on to switch the version of whatever was in the folder.

- Both URLs of the default channel,
  `https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main` and
  `https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main`, are one
  channel. The server of the new UI cached the lists under the ltdrdata URL,
  while the legacy server and cm-cli used the Comfy-Org URL, so
  `cm-cli update-cache` refreshed lists that the new UI never read. A first
  start with the new UI writes the ltdrdata URL into `config.ini`. With that
  `config.ini` the legacy Custom Nodes Manager left out every nodepack that is
  only in the registry, and the channel menu of the legacy Manager showed no
  channel. Both servers and cm-cli now write and read one set of cache files
  under the Comfy-Org URL, whichever URL `config.ini` or `channels.list`
  names, and `default` is selected. Neither file is rewritten. Lists cached
  under the ltdrdata URL are no longer read: the next start fetches them
  again under the Comfy-Org URL. With `network_mode = offline`, or `private`
  when the start cannot reach the channel, a user who only used the new UI
  reads the lists that come with the installed version until a start fetches
  the lists or `cm-cli update-cache` is run.
- Every place that installs the `requirements.txt` of a nodepack line by line
  reads a line the same way. In an install, an update and a fix, the legacy
  core, which `cm-cli` uses, gave a requirement with a comment, such as
  `pygit2>=1.18  # clone_repository(proxy=...) requires 1.18.0+` in the
  Manager's own `requirements.txt`, to pip or uv as one argument, which both
  refuse, so `cm-cli fix all` and `cm-cli restore-dependencies` ended with a
  traceback and exit 1. Every other place cut a URL at its `#`, so
  `git+https://host/repo#subdirectory=sub` installed the root of the
  repository, which pip and uv refuse as no Python project. A requirement
  followed by `--index-url URL` went to the installer as one argument in an
  install from the registry, an update and a fix of a nodepack, `cm-cli`
  included. An entry of `pip_overrides.json` did not apply to a line with a
  comment there either, nor in a reserved install that runs at the next
  start. Now a comment starts at a `#` at the start of the line or after
  whitespace, as pip reads it, and a requirement followed by
  `--index-url URL` is installed from that index in every place. A
  requirement followed by another option, such as
  `flash-attn --no-build-isolation`, still goes to the installer as one
  argument and fails as before.
- An option in `requirements.txt` applies to its own row only. A row of the
  `requirements.txt` of a nodepack that has only an option, such as
  `--extra-index-url URL`, `--trusted-host host` or `-r other.txt`, went to
  pip or uv as one argument, which both refuse. In an install from the
  registry, an update and a fix of a nodepack, `cm-cli` included, that
  failure stopped every row after it: none of them was installed, and the
  nodepack was reported as failed. The Manager installs requirements one row
  at a time. A row with only an option has nothing to install: it is now
  left out with the line `skip '<row>': the Manager installs requirements one
  row at a time and does not apply this row`, and the rows after it are
  installed. `-r` and `-c` install nothing. A row `-e path` or
  `--editable path` is an editable requirement and goes to the installer as
  `-e` and its target, which pip and uv install as editable; before, uv
  installed `-e path` and pip refused it. With a git URL, pip installs `-e`
  as it is written. uv installs an editable from a local folder only, so with
  uv a row `-e git+URL`, with or without index options after it, is installed
  without `-e`, and a line says so; before, uv refused the row.
  `--extra-index-url URL` after a requirement now goes to the installer with
  that requirement, as `--index-url URL` does.
- A row of `requirements.txt` that names a path, such as `-e .`,
  `-e ./local` or `./wheels/demo-1.0-py3-none-any.whl`, is installed for each
  nodepack. In one session the Manager installs a row once: a row that an
  earlier nodepack has installed is not installed again, and such a row
  counted as the same row in every nodepack, although the installer reads the
  path from the folder of each nodepack. In an install, an update and a fix
  without the unified resolver, the second nodepack with such a row was
  reported as done without its row being installed. A row counts as one that
  names a path when an argument of it, without extras and marker, exists as a
  path seen from that folder. Any other row is installed once in a session,
  as before.
- `cm-cli show snapshot` and `cm-cli simple-show snapshot` print the snapshot
  of the current state: as JSON with `show`, and with `simple-show` a line
  with the commit hash of ComfyUI and of each git nodepack. They printed only
  a `RuntimeWarning` that a coroutine was never awaited, and ended with exit
  code 0. The hashes, the URLs and the JSON are written as they are, so a hash
  that starts with a letter is no longer left out and a long line is not
  broken.
- `cm-cli enable all` enables the disabled nodepacks. It enabled nothing and
  said `Already enabled` for every nodepack, the disabled ones too: `all`
  names each nodepack with its version, and a nodepack named with a version
  counted as enabled and as disabled at once. `enable`, `disable`, `update`
  and `fix` now look at the state of the version that is named, also in
  `<id>@<version>` on the command line, so `disable all` says
  `Already disabled` for a disabled registry nodepack instead of
  `Not installed`, and `fix all` leaves the disabled nodepacks out instead of
  printing an error for each. `<id>@latest` names no installed version, so
  with it these four commands act on the installed nodepack, as with the id
  alone. A disabled version with a pre-release part, such as `1.0.0-rc1`, is
  enabled as well: it was named `1.0.0rc1`, which no installed version is
  called, so `cm-cli enable` did not find it. The legacy Custom Nodes Manager
  shows the version of a disabled nodepack under that name too. For a
  registry nodepack that is not installed, `update` and `fix` say
  `Not installed` and `enable` and `disable` say `Not found`, instead of
  `Disabled` and `Already disabled`.
- `cm-cli install --exit-on-fail` ends with exit code 1 when an id that
  neither the registry nor the node list knows, or a git URL, could not be
  installed. It goes on with the other nodepacks of the command, then lists
  the ones that failed. The option did not reach the install, and the command
  ended with exit code 0.
- `cm-cli show installed`, `show enabled` and `show disabled`, and the same
  lists of `simple-show`, list a git nodepack that neither the node list of the
  channel nor the registry knows, with its id and `author: N/A`. They left it
  out, enabled or disabled, where the documentation says that `installed`
  shows all nodes that have been installed.
- `cm-cli` no longer writes the line `[ComfyUI-Manager] Using GitPython
  backend`, or its pygit2 form. The line was written whenever the Manager was
  loaded, so it came first in the output of every `cm-cli` command:
  `cm-cli --show-completion` did not print the completion script alone, a
  shell that evaluated it said `[ComfyUI-Manager]: command not found`, and
  with the completion installed a Tab offered the line among its candidates.
  The server writes the line at its start, on stderr as the other messages
  about git.
- `cm-cli deps-in-workflow` tells whether a nodepack installed from the
  registry is installed. It wrote `"state": "not-installed"` for such a
  nodepack, enabled or disabled, and for a git nodepack disabled into
  `custom_nodes/.disabled`: it looked for a folder named after the
  repository, but a registry install has a folder named by its id, and a
  disable moves the folder into `.disabled`. The state now comes from the
  nodepacks the Manager knows to be installed, as in the Custom Nodes
  Manager. `cm-cli install-deps`, which reads the same state, enables a
  disabled nodepack as `cm-cli enable` does. For a disabled registry
  nodepack it cloned the repository as a nightly beside it, and a git
  nodepack in `.disabled` stayed disabled. It no longer runs an `enable.py`
  of the nodepack, which `cm-cli enable` and the Custom Nodes Manager do not
  run either.
- `cm-cli restore-snapshot` with `--pip-non-url`, `--pip-non-local-url` or
  `--pip-local-url` restores a package installed in editable mode, as
  `pip install -e` makes it. It ended with exit code 1: the pip list of the
  snapshot has it as `-e <path or url>` (pip adds a comment line before it),
  and the restore gave those lines to pip as packages of PyPI, which pip
  refused; every package was then installed again one at a time. An editable
  install is now restored as editable with the option of where it is:
  `--pip-local-url` for a path, `--pip-non-local-url` for a repository URL.
  With uv, a git URL is installed without `-e`, as such a row of
  `requirements.txt` is, and a line says so. A path that the machine does not
  have is listed under `Installation failed for pip packages`, as a `file:`
  URL is. The comment line is skipped.
- The Filter "In Workflow" of the legacy Model Manager lists only the models
  whose file a widget of the workflow names, also in a subfolder. It took the
  name of each model file of the workflow without its extension and showed
  every row that had that text anywhere in its name, type, base, description,
  file name or save path. The default workflow loads `ae.safetensors`, and the
  filter showed 29 rows, every TAESD model among them, where only FLUX.1 VAE
  model is that file. It also cleared the marks of a search, and did not list
  a model whose file has none of eight extensions, such as a `.gguf` file.
- The Filter of the legacy Model Manager works together with Type and Base.
  With a choice other than All it ignored them: Type TAESD with the Filter at
  Not Installed showed all 569 models that are not installed, instead of the
  8 TAESD models. The list now shows the rows that match the Filter, Type,
  Base and the search together.
- After Stop, the legacy Custom Nodes Manager shows Install again on the rows
  whose install did not start, hides the Stop button, and offers Restart when
  a nodepack of the batch was installed. Those rows stayed shown as being
  installed and the Stop button stayed: the page waited for the report of the
  end of its batch, and the server sends none for a batch that Stop drops. When
  the queue reports its own end and is no longer running, the page now ends the
  install, as the Model Manager already does.
- Try fix in the legacy Custom Nodes Manager is refused when it is pressed at
  a `security_level` that does not allow it, as the other actions of the list
  are. At the default `security_level = normal` the server took the request
  and then did not run it: the box said only `failed`, the row said
  `Restart Required` with a Restart button, and after the restart the
  nodepack still failed to import. Try fix needs `security_level = normal-` or
  `weak` with a loopback `--listen`, or `weak` with
  `network_mode = personal_cloud`. At any other level the box now says
  `[FAIL]` with the name of the nodepack, the terminal log says which setting
  is needed, nothing is queued, and no restart is asked for.
- An update of ComfyUI by the legacy Manager skips ComfyUI's
  `manager_requirements.txt` when `COMFYUI_MANAGER_SKIP_MANAGER_REQUIREMENTS`
  is set, as one by the new Manager does. It installed the file anyway, and
  with it the Manager version that ComfyUI pins in place of the installed one.
  Without the variable an update installs that pin, as before.
- An install without torchaudio is no longer reported as one without
  PyTorch, and gets the PyTorch restore after a nodepack. ComfyUI no longer
  needs torchaudio (Comfy-Org/ComfyUI#16457). On an install without it,
  Manager logged `[ComfyUI-Manager] PyTorch is not installed` at every start
  and after an install, an update or a fix of a nodepack that has
  requirements, and did not restore PyTorch when a nodepack changed torch or
  torchvision (#3388). That line is no longer logged, and after such a
  nodepack Manager runs the PyTorch restore that an install with torchaudio
  gets. The restore installs torchaudio only when the install had it or the
  nodepack added it. A nodepack that changes only torchaudio no longer starts
  that restore.

- The legacy server lists a nodepack installed from the registry with its id
  as the registry writes it, as `ComfyUI_SigmoidOffsetScheduler`, as the
  server of the new UI already does. It gave the id in lowercase, a node
  added to a workflow took that id, and the legacy Custom Nodes Manager,
  which names the nodepack as the registry writes it, did not find it from
  that node. Custom Nodes In Workflow and Used In Workflow showed
  `0 custom nodes` for such a workflow, and Check Missing and Install Missing
  Custom Nodes said `Failed to find the following ComfyRegistry list` for the
  id and then listed the same nodepack.
- The legacy Custom Nodes Manager also finds the nodepack of a workflow node
  whose id differs from the registry's only in case, as the lowercased id in
  a workflow saved with an earlier install. When that nodepack was not
  installed, Check Missing and Install Missing Custom Nodes said `Failed to
  find the following ComfyRegistry list` for the id, and did not list the
  nodepack at all when the node map did not know the node. The id of a node
  is now matched without regard to case when the list has no exact match.
- Update All in the legacy Manager menu shows its result again when its tasks
  are done: a box that lists the nodepacks that were updated and those whose
  update failed, with a RESTART button, or says that everything is up to
  date. The menu sent the batch without the id by which it recognizes the
  report of the batch's end, so it ignored that report and showed nothing.
  Update All Custom Nodes of the desktop app, which does not update ComfyUI,
  shows its result as well.

## [4.4.3] - 2026-11-24

### Changed

- A search in the legacy Custom Nodes Manager lists the best matches first.
  It only filtered the list, so the rows stayed in the listed order and for
  `face` a nodepack with `Interface` in its title could stand above one with
  the word `Face` (#1191). The rows of a search are now ordered by a score.
  A whole word counts more than a part of a word, in whichever searched column
  matches best, and a match in more columns and more stars raise the score.
  Rows with the same score stay in the listed order. A search replaces a column
  sort that was made before it. Clicking a column header during a search sorts
  by that column, and typing in the search box again goes back to the best
  matches. Clearing the search box brings back the listed order, or keeps the
  column sort that was made during the search. The list is filtered 300 ms
  after the last key. The first click on the Nodes, ★ and Last Update headers
  sorts from the highest value down.

### Fixed

- Check Update in the legacy Custom Nodes Manager no longer stops the server,
  and shows how far it is. It fetched every git nodepack inside the request
  for the node list. Until the last fetch had ended the server answered
  nothing else, and with many git nodepacks the page gave up after a minute
  with `Failed to get custom node list.` (#3574). The check now runs in the
  background. The page shows `Checking updates (n/total) ...` while the
  repositories are fetched, the server goes on answering, and the nodepacks
  that have an update are listed when the check has ended. A task on
  nodepacks that is started during a check, such as Update All, runs when the
  check has ended, as before. A model download and an update of ComfyUI do
  not wait for it. When the connection to the server is lost and comes back
  during a check, as when the server restarts, the page asks for the check
  again.

  A git nodepack that the registry does not know was left out of the check,
  unless the node list gave it an `id` that is its repository name. Every
  enabled git nodepack of the list is fetched now, so a check can take longer
  than before.

  On Windows, a check that found an update for a git nodepack put the
  install script of that nodepack down to run at the next start, though
  nothing had been updated. A check no longer does that.

  `GET /v2/customnode/getlist` no longer fetches, with or without
  `skip_update`, and `GET /v2/customnode/fetch_updates` of the legacy server
  answers 410, as that of the new one does. A check is asked for with
  `POST /v2/customnode/check_update` of the legacy server and reports by the
  `cm-check-update` event.

- A reserved install does not install a URL requirement again. A requirement
  that is a URL, as `git+https://github.com/owner/repo` or the URL of a wheel,
  was installed again by every reserved install of its nodepack, and for a
  repository that is a clone and a build at the start of the server (#3575). On
  Windows, or with `always_lazy_install`, every install, update and fix that
  the server is asked for is reserved. The requirement is now skipped when a
  package installed from that URL is there. It is then left as it is, as a name
  without a version is: new commits of the repository are not followed.
- A fix installs a URL requirement again by force. A fix of a nodepack
  (**Try fix**, `cm-cli fix`) is the way to have a package from a URL
  installed again. It installs what the package needs now, and then the
  package itself from its URL, by force and without the cache of pip or uv.
  When the repository cannot be reached, what is installed is kept, and uv
  installs the installed commit once more from its cache when it has it. A fix
  also installs the requirements that an install, an update or an earlier fix
  of the same session has installed.
- A fix that failed is reported as failed. A fix of a nodepack that the
  server is asked for (**Try fix** of the legacy page, a `fix` task of the
  queue) was reported as a success also when a requirement could not be
  installed or `install.py` failed: only the log said `install script failed`.
  Such a fix is now reported as failed. A fix that is reserved for the next
  start, as on Windows or with `always_lazy_install`, is reported as soon as it
  is reserved, as before. With `use_unified_resolver` the requirements of a
  nodepack wait for the next start as well, and the fix answers for
  `install.py` alone; the legacy core runs them at the fix.
- No deprecation warning of aiohttp with `bypass_ssl`. With
  `bypass_ssl = true`, the fetch of the legacy notice and the fetch of a list
  passed `verify_ssl=False` to aiohttp, which warns that the argument is
  deprecated: `DeprecationWarning: verify_ssl is deprecated, use ssl=False
  instead` (#2281). They now pass `ssl=False`. Without `bypass_ssl` nothing
  changes: the certificate is checked as before.
- A console that is gone does not fail a prompt. A server that was started
  with pipes for its console goes on running when the process that read them
  exits, and a write to such a pipe fails. The log hook passed that failure
  on to whatever had printed: the prompt of a node that prints, or of a
  sampler at its progress bar, ended with
  `BrokenPipeError: [Errno 32] Broken pipe`, on Windows with
  `OSError: [Errno 22] Invalid argument` (#3223). The hook now drops what the
  console does not take and does not write to that console again, and what
  is written still goes to the log file. A log record that cannot be
  formatted is no longer written to the console by the Manager, where it
  could fail the node the same way: for a record that the console shows,
  Python's logging reports it there already. The line that the Manager puts
  into the log file for such a record names the file and the line of the
  call; it named the record itself, which failed the node when the message
  of the call could not be turned into text. While stderr is gone, ComfyUI's
  own log handler fails on each record, and Python's report of that failure
  is now in the log file in full, where it broke off after its first line.
  This is the hook of the log file (`file_logging`, on by default): with it
  off, the streams are those of ComfyUI, and the progress bar still fails
  there.
- A snapshot restore clones a git node pack from the url of the snapshot.
  For a url that the registry knows, it asked for a nightly install by the id
  of the registry, which takes its url from the node list first: when the
  node list had another repository under the same name, that one was cloned.
  The restore no longer reads the node list.
- A snapshot restore leaves a node pack at the version of the registry that
  the snapshot names. A node pack that was switched from its clone to a
  version keeps the clone, disabled, and a snapshot saves both: the restore
  enabled or cloned the clone and disabled that version. When that version
  cannot be installed, the clone is restored as before.
- A clone of a snapshot restore that is refused says why in the log, as
  `Invalid git url: ...`. The summary said `[  FAILED   ]` with no word of
  why.
- A folder in `custom_nodes` with neither `.git` nor `.tracking`, left by an
  install that broke midway or by a download unpacked by hand, was taken for a
  git nodepack: Update All logged
  `ERROR: An error occurred while updating ...` for it, and its nodepack
  showed as not installed (#3330). It is now an invalid installation. Update
  All and `cm-cli update all` leave it alone, `/v2/customnode/installed`
  lists it with `invalid_installation: true`, the legacy node list marks its row
  `INVALID INSTALLATION ↗` and offers Reinstall, and the startup notice names
  it. `kind: "reinstall"` in `/v2/manager/queue/task` installs the nodepack
  again in its place. By its folder name it is enabled, disabled and
  uninstalled as before.
- A reinstall, of any nodepack, keeps the folders it replaces until the new
  installation is in place, and puts them back when the install fails. It
  deleted them first, so a failed download lost the nodepack.
  `cm-cli reinstall` makes the same reinstall and prints `[REINSTALLED]`.
- What is in the way of a reinstall, such as a clone of a fork at the install
  path or under the name of the nodepack, is moved to
  `custom_nodes/.disabled/.archived/` and the log says where it is. It is not
  deleted and no longer loaded, and it goes back when the install fails. The
  legacy server failed there with `Install path already exists`, and
  `cm-cli reinstall` deleted it.
- The console line of a failed update says why the update failed.

## [4.4.2] - 2026-11-19

### Security

- Keep the saved Matrix password on the server.
  `GET /v2/manager/get_matrix_auth` answered with the saved homeserver, username
  and password, to any client that could reach the server. It now answers
  without the password. With the legacy UI, the share dialog leaves the password
  field empty for the saved account, and the server uses the saved password for
  the username it was saved with; for another account a password has to be
  typed. An account is saved once it has logged in; a share request no longer
  replaces the saved account before that. If others could reach the server while
  a Matrix password was saved, change that password.
- Share to Matrix through matrix.org only, where the share room is. The server
  logged in to any homeserver that a share request named, with the password of
  the request. The homeserver of the legacy UI's share dialog can no longer be
  changed, a share request that names another homeserver is refused, and an
  account that was saved for another homeserver is not used: an account of
  matrix.org has to be entered.
- Keep the YouML API token in the browser that shares, which is what sends it to
  YouML. The server stored it, and `GET /v2/manager/youml/settings` answered
  with it to any client that could reach the server. Both
  `/v2/manager/youml/settings` routes are removed. With the legacy UI, the token
  has to be entered once more in the YouML share dialog. Delete `.youml` in
  `<USER_DIRECTORY>/__manager/`, and if others could reach the server while a
  token was saved, issue a new token.
- Hold a switch of ComfyUI to an older version to the security level when it is
  asked for through `POST /v2/manager/queue/task`. The switch route has needed
  `normal-` or lower on a loopback listener, or `weak` in `personal_cloud` mode,
  since 4.2.1; an `update-comfyui` task with a version was not checked. Such a
  task now needs the same when the version is an older release or is not a
  release tag. A task for `nightly` or for a newer release is an update and runs
  at every level, as before. A ComfyUI with commits after its release, as on
  `nightly`, would go back by a switch to that release, so that counts as older;
  in a repository without release tags, such as a clone without tags, every
  version but `nightly` does. `Switch ComfyUI` in the legacy UI's menu changed
  the update policy before it asked for the switch, so a switch that was refused
  still changed it; it now changes it after the switch is accepted, and says so
  when the security level does not allow the switch.
- Hold an enable that puts a nightly in the place of a registry version to the
  security level of a nightly install (`middle+`). An `enable` names a node pack
  and no version; with a registry version of the pack enabled and its nightly
  disabled, it enabled the nightly instead, at any security level through
  `queue/task` and at `middle` through the legacy UI's install route.
- Hold a snapshot restore to the security level of the switch route (`high+`).
  A restore takes the node packs back to the versions that the
  snapshot recorded. `POST /v2/snapshot/restore` needed `middle+`, which the
  default `security_level = normal` gives on a loopback listener. It now needs
  `normal-` or lower on a loopback listener, or `weak` in `personal_cloud`
  mode, and is refused otherwise. `cm-cli restore-snapshot` is not changed.
- Read a value of `config.ini` as plain text, and use the default of a setting
  for a value that it cannot have. Manager read `%(name)s` in a value as a
  reference to another setting, and a `%` that is not of that form made the
  whole file unreadable: every setting was then at its default,
  `security_level` too, and nothing said so. A value is now read as it is
  written; `%%`, which was read as one `%`, is now two. `security_level`,
  `network_mode`, `db_mode` and `update_policy` have their default when
  `config.ini` gives a value that they cannot have, and Manager logs a warning
  that names it; the other settings are read as before, and `config.ini` keeps
  the value. Before, a `security_level` that is not a level refused every
  action that needs one; now it is `normal`. A `config.ini` that cannot be read
  at all still gives the default settings, and is still written anew from them
  when a setting is saved; Manager now logs a warning when it reads one.
- Take a JSON body only as `application/json`. A POST route that reads a JSON
  body parsed it whatever the Content-Type of the request. These routes, among
  them `POST /v2/manager/queue/task` and `POST /v2/manager/queue/batch`, now
  answer 400 unless the Content-Type is `application/json`. The legacy routes
  `POST /v2/customnode/install/git_url` and `POST /v2/customnode/install/pip`
  now take `{"url": ...}` and `{"packages": ...}` as JSON in place of plain
  text. A script or tool that posts to these routes without
  `Content-Type: application/json` has to add it.
- Save only a choice of the share menu as the share option.
  `/v2/manager/share_option` saved any text as the share option. It now saves
  `all`, `none`, `youml` or `matrix`, the choices of the menu, and answers 400
  for another value.
- Write the saved Matrix account as a file of its user only. The share dialog
  saves the account, with its password, in `matrix_auth` in Manager's data
  directory. The file was written with the default mode of new files, which
  other users of the machine can usually read. It is now written with mode
  `0600`, and a file that is already there gets that mode the next time an
  account is saved.
- Take every POST that changes something only as `application/json`, and save
  the share option by POST. A page of another site can make the browser send a
  GET, and a POST without a body and without a Content-Type, for which no
  preflight is made. The routes that take no body
  (`/v2/manager/queue/start`, `/v2/manager/queue/reset`,
  `/v2/manager/queue/update_all`, `/v2/manager/queue/update_comfyui`,
  `/v2/snapshot/save`, `/v2/snapshot/remove`, `/v2/snapshot/restore`,
  `/v2/manager/reboot`) now answer 400 unless the request has
  `Content-Type: application/json`, as the routes that read a JSON body do: a
  browser does not send that header to another site without a preflight. The
  share option is saved with `POST /v2/manager/share_option` and a JSON body
  `{"value": ...}`; `GET /v2/manager/share_option` only answers with the saved
  option, and a `value` given to it is ignored. The legacy UI sends the header.
  A script that calls one of these routes has to send it too, and one that
  saved the share option with `?value=` has to POST.

## [4.4.1] - 2026-11-19

### Fixed

- Restarting ComfyUI from the Manager under comfy-cli no longer prints
  `ValueError: I/O operation on closed file` on the console. The log file is
  closed before the process exits, and what was logged after that was still
  written to it.
- In the legacy UI, Update ComfyUI and Update All with ComfyUI no longer end
  with status 500 and nothing queued. The batch route called the handler of
  the update route without a request.
- With `update_policy = nightly`, the legacy server updates ComfyUI to the
  nightly version. Only `nightly-comfyui` was taken as nightly, and `nightly`
  as stable.
- The legacy server answers 400 again when the list of ComfyUI versions cannot
  be read or a switch to another version fails. The call that logs the cause
  was given an argument it does not take, so the answer was 500 with a
  `TypeError` in the log.

- Update ComfyUI to the latest stable version again when Manager runs git
  through GitPython, which it does whenever the `git` command is available.
  The update ended with `Failed to checkout 'master' branch` and ComfyUI
  stayed at its version: the branch to check out was passed to git as an
  object instead of by its name. An update to the nightly version failed the
  same way when the checkout was detached and the remote's default branch was
  not known locally.

- On the default server, `POST /v2/manager/queue/update_comfyui` follows
  `update_policy` when the request names no version line. Its `stable`
  parameter defaulted to true, so the policy was never read and such a request
  updated ComfyUI to the stable version also under `nightly-comfyui`.
  `nightly` is taken as nightly too.
- On the default server, the same route reads `is_stable`, the name the
  ComfyUI frontend sends, when `stable` is not given. It was ignored.
- `openapi.yaml` lists the values the two setting routes accept: `cache` for
  `db_mode` and `stable-comfyui` for the update policy were missing.

- Print console messages with paths, URLs and package names as they are.
  Manager printed many of its messages through rich, which reads square
  brackets as markup: a package name such as `diffusers[torch]` was shown as
  `diffusers`, a text such as `:100:` as an emoji, and a line longer than the
  console was broken in the middle of a path or a URL. A text with a closing
  tag such as `[/b]` raised `MarkupError` instead of being printed, in the
  middle of the operation that reported it. Numbers and quoted strings keep
  their colors.

- Start with a node pack whose `.git/config` Manager could not read. A url
  with a `%`, such as one with `%20`, a key without a value, such as `bare`
  alone, a key on a line that is indented more than the one before it, a byte
  order mark at the start of the file, or on Windows text that
  the code page of the system cannot decode, such as a Korean user name
  written in UTF-8, raised an error while Manager was loading: ComfyUI did not
  start, or with `--enable-manager-legacy-ui` started without Manager. These
  files are read now, and for a file that cannot be read the url of that pack
  is unknown and a warning names the file once.

- Run the git executable set as `git_exe` in `config.ini`. The path was read
  but not used: with the GitPython backend, git commands kept running the
  `git` found on `PATH`, and without a `git` on `PATH` the pygit2 backend was
  selected, or with the legacy UI Manager did not load. Both servers, the git
  helper and `cm-cli` now run the configured executable. For the servers and
  what they start it no longer has to be on `PATH`; `cm-cli` run by hand still
  needs a git on `PATH`. A value that is not a working git is reported, and
  the default git is used. The value is read as it is written: with a `%` in
  it, as in a path of Windows, Manager read every setting of `config.ini` as
  its default. The configured executable is also run when pygit2
  is asked for with `CM_USE_PYGIT2=1` but is not installed.
- Start without a git. With neither a `git` on `PATH` nor pygit2, ComfyUI did
  not start, or with the legacy UI started without Manager; Manager now loads
  and reports that git is missing, and what needs git fails when it is used.
  With pygit2 and no `git`, the legacy UI started without Manager; it now
  loads on the pygit2 backend, but what the legacy server does with GitPython
  itself still needs a git.

- Update the submodules of a submodule with the pygit2 backend, and fail when
  the submodules could not be updated. pygit2 updated the submodules of the
  nodepack and not those below them, which git does. When it could not update
  them and there was no `git` to do it in its place, or that `git` did not
  answer in time, a message was printed and the install or the update went on
  as if they were updated.
- Fetch the submodules of a nodepack through the proxy with the pygit2
  backend. The nodepack was cloned through the `http.proxy` of the global git
  configuration and its submodules were not, so behind a proxy they could not
  be fetched. As for the nodepack, the proxy is used for an `https` url.
- Fetch a submodule with an ssh url over https with the pygit2 backend, as the
  nodepack itself is. It was asked for credentials, which pygit2 does not
  have, and with a public repository does not need.
- Fetch a submodule again with the pygit2 backend after its clone failed, and
  check one out again after its checkout was removed, as by an update that
  was undone. What was left of it in `.git/modules` kept every later update
  from it.
- Update a nodepack whose submodule is at another commit than the nodepack
  names, with the pygit2 backend. The update ended before the pull, at a
  stash with nothing to stash, as it did after a submodule could not be
  fetched once.
- Do not end a clone or a fetch of the pygit2 backend at a progress message
  of the server. pygit2 decodes each piece of such a message as UTF-8, and a
  piece can end in the middle of a character: with a server that writes its
  messages in a language other than English, a clone, a fetch or the update
  of a submodule failed now and then with `UnicodeDecodeError`.
- Bring the submodules of a git nodepack to the commits that its commit names
  when a snapshot restore checks it out, and also when it is at the commit of
  the snapshot already. A submodule that was never fetched is then fetched
  too in a nodepack that Manager installed, as Manager clones a nodepack with
  its submodules; with the pygit2 backend, or in a nodepack cloned without
  them, it is fetched only when the nodepack itself is checked out.
- Record the commit of a git nodepack whose refs are packed, as after
  `git gc`, in a snapshot. It was recorded as `unknown`. A `HEAD` that is not
  UTF-8, as one that names a branch in another encoding, raised an error where
  the commit of a nodepack is read. It is read as bytes now. On Windows the
  commit of a branch whose name is not ASCII, as a Korean one, could be
  unknown as well: the file of the branch is looked for under the name that
  Git for Windows gives it.
- Start with a git nodepack whose commit cannot be read. The commit is read
  while Manager is loading, and an error there kept ComfyUI from starting, or
  with `--enable-manager-legacy-ui` Manager from loading: for a `.git` with a
  folder where the file of the branch would be, as after
  `git checkout --orphan feature` beside a branch `feature/x`, or with a file
  that cannot be read. The commit of such a nodepack is unknown now.
- Fail an update whose pull failed in the git helper. On Windows the pull runs
  in a helper process, which ended with 0 when the pull failed, and its result
  was not read: the update went on to the install script and ended as done.
  The helper ends with 1 now.
- Undo the pull of an update when the update of its submodules fails. The
  nodepack stayed at the new commit: the next update found nothing to do, and
  the install script of the update never ran. The submodules that were updated
  before the one that failed go back with it. A nodepack with a submodule
  that cannot be fetched at all is not updated until it can.

- Carry out a scheduled snapshot restore in the directories of the server.
  With `--base-directory`, the restore that runs at the next start worked on
  the Manager's files and the `custom_nodes` directory inside the ComfyUI
  directory instead of those of the base directory: it did not see the node
  packs of the server.

- Report the steps of a snapshot restore that failed. The summary listed a
  nodepack as `INSTALLED`, `DISABLED` or `ENABLED` without looking at the
  result of the step: a clone that failed, for example because the directory
  already existed or the url could not be reached, was `INSTALLED`. A step that
  fails is listed as `FAILED`, and Manager itself is no longer listed as
  `DISABLED`. A Registry that cannot be reached ended the restore at the first
  nodepack to install from it, and so did a nodepack whose directory could not
  be moved to disable or enable it; such a nodepack is listed as `FAILED`, and
  the restore goes on. `cm-cli restore-snapshot` ends with 1 when a step failed
  or a pip package that a `--pip-*` option selects was not installed, and a
  scheduled restore then says `Restore snapshot failed.`: it ended with 0. A
  url of the snapshot that cannot be parsed ended the restore as well; the
  nodepack is listed as `FAILED`. A git nodepack of the Registry that was
  already installed, or that the restore enabled, was listed a second time as
  `SKIPPED`; it is listed once. An installed one that is checked out is listed
  by its name, as the others are: it was listed by its path.
- Restore the commit of the snapshot for every git nodepack. A git nodepack
  that the restore had to clone stayed at the newest commit; it is checked out
  at the commit of the snapshot, and its install script runs after that. When
  the commit cannot be checked out, the install script still runs, at the
  commit the clone is at, and the nodepack is listed as `FAILED`. An installed
  git nodepack that the Registry does not know was checked out only when
  `cm-cli` was run from `custom_nodes`, as a scheduled restore does; it is
  checked out from any directory.
- Install the requirements and run the install script of a Registry nodepack
  that a snapshot restore installs. The nodepack was unpacked and nothing
  more. It is listed as `FAILED` when they fail.
- Try a requirement or an install script that failed again. It was taken as
  done until the next start: the next nodepack that names the requirement
  skipped it, and installing or fixing the nodepack again did not run the
  script. The install script of a git nodepack was skipped in the same way
  when it was cloned where another version of the nodepack had been installed
  since the start, as a restore does for a snapshot that has both; it runs.
- Write what is reserved for the next start as UTF-8, which is how the
  start-up script reads it. The install script of an update, the removal of a
  nodepack whose files are in use and a switch of version are reserved in a
  file that was written in the encoding of the system. On Windows a path with
  a character outside ASCII was lost: one that the code page cannot write,
  such as a Korean folder name with code page 1252, raised an error and
  nothing was reserved; one that it can write was read back as another path,
  and what was reserved was not carried out at the next start.
- Remove the files of the old version from the nodepack when a switch of
  version is carried out at the next start. The files that the new version no
  longer has were looked for in `custom_nodes` in place of the directory of the
  nodepack: they stayed in the nodepack, and a file of the same name in
  `custom_nodes` was removed. A switch of version, at the next start or at
  once, removes the files that the new version no longer has before it extracts
  the archive of the new version: where two names are one file, as `./a.py` and
  `a.py`, or names that differ in case alone on Windows, a file of the new
  version was removed after it was extracted. A name of the old list that leads
  out of the nodepack, with `..` or as an absolute path, removed a file outside
  it; nothing is removed for such a name. A file that the old version has alone
  and that cannot be removed, as one that another program has open on Windows,
  is left with a warning, and the switch goes on with the files of the new
  version. A nodepack whose directory keeps its name is no longer moved onto
  itself at the next start, which Windows refuses while a file in it is open.
  When the switch moves the nodepack to another directory, the install script
  of the new version runs there; it was looked for in the directory that the
  nodepack was moved from, and did not run.
  A folder that the files of the old version left empty, or with nothing but
  the `__pycache__` of Python, stayed, and a file of the new version could not
  take its place; such a folder is removed.
- Read the list of the files of a Registry nodepack as UTF-8, which is how it
  is written. It was read in the encoding of the system: on Windows a switch of
  version of a nodepack with a file name that the code page of the system
  cannot decode ended in the middle, with the files of the new version
  unpacked, its install script not run and the files of the old version left. A
  name of the list is read as it is written: a space at its start or its end
  was dropped, and the file of the other name was the one removed.

- Refuse a `db_mode` or an `update_policy` that Manager does not know in the
  legacy server. With `--enable-manager-legacy-ui`, the two setting routes
  stored whatever value a request carried and wrote it to `config.ini`. They
  answer 400 for a value that is not one of the known ones, as the default
  server does.
- Answer 400 from the two setting routes of both servers for a JSON body that
  is not an object. It ended with status 500.
- Name the security level `normal-` and the database mode `channel` as the
  servers do in `common/enums.py`, which had `normal-minus` and no `channel`.
  Nothing read these two members.

- Keep a database mode, update policy or share option that is chosen in the
  legacy Manager menu while the menu is still loading the stored value. The
  value was saved, but the menu went back to showing the old one when it
  arrived.

- Draw the dialogs of the legacy UI with styles of Manager's own. The Manager
  menu, the Custom Nodes Manager, the Model Manager and the Snapshot Manager
  were built with the classes of PrimeVue dialogs and buttons, and a ComfyUI
  frontend that no longer ships those styles drew them without a background:
  the buttons lay over the canvas and the nodes behind them. `main` has had
  this change since #3392.

## [4.4] - 2026-11-16

### Changed

- Require Python 3.10 or newer to match ComfyUI's minimum supported version.
  Python 3.9 is no longer supported.

### Removed

- Remove four share destinations of the legacy UI that no longer take workflows
  from Manager: ComfyWorkflows (its domain registration has expired), Copus (its
  API answers that publishing from ComfyUI is no longer supported), OpenArt (its
  workflow API and pages are gone), and eSheep (its site no longer resolves).
  Sharing to YouML and to the Matrix server is unchanged. A saved `Share`
  setting that names a removed site now acts as `All`, and the Workflow Gallery
  button no longer opens a removed site that was visited last. The files saved
  for the removed sites are no longer read; `comfyworkflows_sharekey`,
  `.openart_key`, and `esheep_share_message.json` under
  `<USER_DIRECTORY>/__manager/` can be deleted.

### Security

- Allow administrators to exempt selected Registry IDs from the flagged CNR
  install restriction using `nodepack-whitelist.list` beside Manager's `config.ini`.
  Entries are case-insensitive, apply to all versions, and take effect without a
  restart. Server startup creates a commented template with no default exceptions;
  other installation security checks still apply.
- Verify the TLS certificate when the legacy UI fetches its notice from GitHub;
  verification was off for every user. A response whose certificate is not
  trusted is discarded and the notice area shows `Unable to retrieve Notice`. It
  shows the same when the connection fails, where it used to show a server
  error. Behind a proxy that re-signs TLS traffic, point the `SSL_CERT_FILE`
  environment variable at a CA bundle that includes the proxy's CA, or set
  `bypass_ssl = True` in `config.ini`, which turns verification off for this
  fetch too (#3302).
- Check every model install against the model list, including the download URL:
  the folder, base, file name, and URL must match an entry. With the legacy UI,
  a request with a listed name and another URL was accepted. Without it, the
  list was not checked, and neither was the rule that a model in a format other
  than `.safetensors` must be in the default channel's list unless the security
  level is `normal-` or lower on a loopback listener, or `weak` in
  `personal_cloud` mode (#3428).
- Share to the Matrix server only a file inside ComfyUI's output or temp
  directory. The file name and subfolder of the output to share come from the
  request and were not checked, so a request could have any file that ComfyUI
  can read uploaded to the Matrix homeserver named in the same request. Only
  installations with `matrix-nio`, which Manager does not install, were
  affected (#3427).

### Fixed

- Apply `downgrade_blacklist` to packages whose names contain a hyphen, such as
  `opencv-python`; they were never protected. Names in `downgrade_blacklist`,
  `pip_blacklist.list`, and requirements are now compared without regard to case
  or to `-`, `_`, and `.` (#3458).
- Read every version clause of a requirement, so `numpy>=1.24,<2` no longer
  passes because its lower bound comes first, and read requirements written with
  spaces, parentheses, an environment marker, or as a direct reference
  (`name @ url`). Versions with a local label such as `0.0.30+cu126` or a fourth
  component such as `5.0.0.93` are compared correctly.
- Install a requirement with extras for a `downgrade_blacklist` package unless it
  would downgrade the package, so the extras' dependencies are still installed.
- Skip a `downgrade_blacklist` package when the requirement cannot be compared
  with the installed version, such as a malformed version or a direct reference,
  and log the reason with how to install it. The list check previously raised an
  error or let the install proceed.
- Apply `downgrade_blacklist` and `pip_blacklist.list` to requirements that carry
  pip options such as `--index-url`, and to installs run through uv in embedded
  Python or as a standalone tool. These installs were not checked.
- At startup, recognize an installed package however its requirement spells the
  name. Pending installs no longer downgrade or reinstall packages whose names
  contain `-` or `.`, and a requirement older than its `~=` version is upgraded.
- Restore the OpenCV repair that runs at startup and after installs. When
  `opencv-python`, `opencv-python-headless`, `opencv-contrib-python`, and
  `opencv-contrib-python-headless` are installed at different versions, the older
  ones are reinstalled at the newest installed version, without their
  dependencies, so numpy is left as it is. A headless package is installed
  after one with the GUI, so `cv2` stays importable on a Linux without the
  graphics libraries; within each kind, the package with the contrib modules is
  installed last. OpenCV packages listed in `pip_auto_fix.list` are left to
  that list. The repair found no installed OpenCV package and did nothing; it
  now also compares four-part versions such as `4.11.0.100` numerically.
- In the legacy core, except on Windows, give the backup branch the next free
  name when an update cannot fast-forward and a backup branch of the same second
  already exists. The existing name was reused, so creating the branch failed
  and the update was not applied.
- On Windows, keep command-line arguments intact when ComfyUI restarts, from the
  Restart button or after an install that runs at startup. An argument with a
  space, such as `--output-directory "D:\My Outputs"`, was split in two, so
  ComfyUI failed to start with `unrecognized arguments`; quotation marks and
  empty arguments were lost as well. A ComfyUI started as a module (`python -m`)
  from a Python path with a space now restarts too (#3339).
- In the legacy UI, make `Fix node (recreate)` work on a node with a connected
  input on frontends whose node ids are strings. It stopped with
  `findInputSlot is not a function` and left two copies of the node on the
  canvas: the original, still wired, and an unwired replacement (#3126).
- In the legacy UI, make `Fix node (recreate)` work on a node inside a
  subgraph. It read the node's links from the root graph, so it stopped with an
  error and left the same two copies of the node. Links to the inputs and
  outputs of the subgraph are kept as well.
- Read the version of a node pack installed from the registry when it has a
  pre-release, such as `1.8.0-beta.1` or `0.7.2-b2`; such a pack was not
  recognized as a registry pack. A version with a fourth part, such as
  `0.1.3.post1`, stopped the scan of installed node packs with
  `invalid literal for int()`, in the server and in `cm-cli` (#3431).
- Compare the versions in `pip_auto_fix.list` as pip does. An entry for a
  package installed with a local label or as a pre-release, such as
  `torch==2.5.1` beside an installed `2.5.1+cu124`, was skipped with
  `Failed to restore`. Such an entry is now applied: that installed version
  meets it, and one that does not, such as `2.6.0+cu124`, is replaced with
  `pip install`. `~=` is a compatible-release clause: it was taken as met by
  any other version, and as not met by the same version.
- Keep the custom node list and the model list loading when the channel answers
  with something other than JSON, such as a block page or `404: Not Found`. The
  startup cache update stored an empty result in the cache, in place of a list
  cached earlier, and the lists then failed to load from it until a later start
  got the lists from the channel; with the legacy UI the Model Manager showed
  `Failed to get external model list.`. Such a response is now handled like a
  failed connection: the cache is left as it is, and without a cached list the
  one bundled with the Manager is used. An empty result that an earlier version
  cached is replaced at the next start that reaches the channel, or goes away
  when the files in `<USER_DIRECTORY>/__manager/cache` are deleted (#3480).
- Judge a requirement for a `downgrade_blacklist` package by all of its clauses.
  One that allows the installed version is installed when another clause sets a
  minimum above it, as in `transformers==4.*,>=4.58.0` beside an installed
  `4.57.0`, or excludes it with `!=` while a newer version is allowed, as in
  `transformers~=4.57.0,!=4.57.0`; without extras both were skipped, so the
  upgrade did not happen. One that the installed version does not meet and
  that allows no newer version, as in `transformers[torch]<=4.57.0,!=4.57.0` or
  `transformers<4.58,!=4.57.*`, is skipped; it was installed, and pip replaced
  the package with an older version. A pre-release counts as a newer version
  only when `==`, `>=`, `<=`, `~=` or `===` names one: pip before 25.0 takes no
  other.
- At startup, read `>` as pip reads it: a post-release of the version, such as
  `1.0.post1` for `>1.0`, does not meet it, and the requirement is installed. A
  wildcard such as `==0.21.*` is met by an installed pre-release `0.21.0rc1`,
  and the requirement is no longer passed to pip.
- At startup, install a requirement that excludes the installed version with
  `!=` and allows a newer one, as in `numpy>=2.2.0,!=2.2.0` beside an installed
  `2.2.0`, as an immediate install does; it was taken as installed already. pip
  chooses the version, and that is an older one when no newer release exists.
- Leave an installed local build, such as the CUDA build `2.5.1+cu124`, alone
  on all of these grounds. For a `downgrade_blacklist` package, keep it as well
  when a requirement excludes it with `!=`, as in `xformers!=0.0.30` beside
  `0.0.30+cu126`, unless the requirement sets a minimum above it; pip replaced
  the build with whatever it found. For such a build, these changes only add
  requirements that are skipped.
- In the legacy UI, enable a disabled node pack that another extension
  requires before restarting. After the user agreed to enable it and restart,
  ComfyUI restarted with the pack still disabled, because the request went to
  a route that no longer exists. The pack is now enabled through the queue, as
  the Custom Nodes Manager does, and ComfyUI restarts only when that
  succeeded; otherwise the reason is shown. While other tasks are queued
  behind the pack, ComfyUI is not restarted, and the user is asked to restart
  after them. `Rebooting...` is shown as well: the restart request is never
  answered, which ended the handler before it.
- In the legacy UI, say so when that restart is refused at the current
  security level. Nothing was shown; the browser console had
  `show_message is not defined`.
- With `cm-cli restore-snapshot` and its `--pip-non-url`, `--pip-non-local-url`
  or `--pip-local-url` options, report a pip package as failed only when pip
  fails for it. Every package was listed under `Installation failed for pip
  packages`, and pip was run a second time for each package named by version
  (#3425).
- When restoring a snapshot, check a git node pack out at the commit the
  snapshot names when the snapshot was saved while that pack's HEAD was
  detached. The hash was saved with the newline that follows it in `.git/HEAD`,
  so the checkout failed and the pack was reported as skipped at the commit it
  had. New snapshots hold the bare hash, and the newline in an existing
  snapshot is ignored. A registry node pack already at the snapshot's version
  is left alone without asking the registry; when the registry could not be
  reached, that lookup stopped the restore (#3426).
- Replace a cache file in one step when it is updated, so a write that stops
  part-way leaves the previous list. It left a truncated file, which Manager
  reads as an empty list. The age of a cached list is counted from its last
  write; it was read from the file's creation time, which Windows keeps when a
  file is rewritten (#3432).
- When the archive of a registry node pack cannot be extracted, report the
  failure and remove the directory created for the pack and the downloaded
  archive. Both were left behind, and installing the pack again stopped with
  `Install path already exists` until the directory was removed by hand (#3433).
- In the legacy UI, show a node's name, inputs, default values, outputs and
  description as text in the preview that appears over a node name in a pack's
  node list. They were inserted as HTML, so a default such as
  `<lora:name:0.8>` was missing from the preview and markup in a node
  definition was rendered (#3434).
- In the legacy UI, keep the Model Manager waiting for its downloads when
  another batch finishes, such as a node pack install queued before them or a
  model install started earlier. It showed the downloads as done while they
  were still running, hid the Stop button, and ignored their real completion.
  After Stop, the dialog returns to idle; it stayed waiting, with its Stop
  button. A failed download is no longer followed by the request to click
  Refresh (#3303, #3437).
- In the legacy UI, say why restoring or removing a snapshot failed. For a
  request the server refused, the message was `Restore snapshot failed:
  undefined / ReferenceError: exception is not defined`, also for a removal,
  and a refused restore still asked for a restart. An answer with another
  error status was taken as success (#3436).
- With file logging on, tell libraries that ask whether the console is a
  terminal the state of the real console. The logger that captures the output
  always answered that it was not one, so after `colorama.init()` the colors of
  every `print()` were removed, and tqdm and rich took a terminal for a pipe
  (#3259, #3423).

## [4.3] - 2026-09-19

### Security

- Prevent HTML and URL injection in the legacy Manager UI while preserving
  supported formatting and links.
- Require loopback-only listeners or `allow_flagged_nodepack_install = true`
  to install Flagged CNR versions through either Manager API. This requirement
  is additional to the existing installation security checks.

### Fixed

- Preserve administrator settings when saving configuration from the Manager UI.
- Clear legacy install progress state when batch submission fails.
- Attribute multiline uv dependency conflicts to the affected nodepacks while
  filtering unrelated stderr output.

## [4.2.2] - 2026-06-15

### Security

- **Dedicated install flags decouple git-URL / pip installs from `security_level`**:
  `POST /v2/customnode/install/git_url` and `POST /v2/customnode/install/pip`
  (and the batch install path for git URLs not in the custom-node DB) are now
  gated by two new `config.ini` `[default]` flags — `allow_git_url_install`
  and `allow_pip_install` — instead of `security_level`. Both default to
  `false` (secure by default), and a non-loopback listener stays denied unless
  `network_mode = personal_cloud` (the existing network-position invariant is
  retained — the flags never widen exposure beyond what was possible before).
  `security_level` no longer has any effect on these two endpoints, in either
  direction. The unknown-pip-package block in batch installs remains
  unconditional. Activation requires a restart (no hot reload).

### Migration notes

- **Users running `security_level = weak` or `normal-`**: these environments
  could previously use the git-URL / pip install endpoints; after upgrading
  they are denied (HTTP 403) until you explicitly opt in by setting
  `allow_git_url_install = true` and/or `allow_pip_install = true` in the
  `[default]` section of `config.ini`. The flags are NOT auto-seeded from
  your `security_level` — explicit opt-in is intentional.

### Fixed

- **pygit2 fallback hardening (Desktop 2.0)**: under `CM_USE_PYGIT2=1` the
  pygit2 backend ran `clone_repository` / `remote.fetch` honoring the user's
  global git config, so an `insteadOf` rewrite (https→ssh) or credential
  helper forced authentication and failed with *"authentication required but
  no callback set"*. The system/global/XDG config search path is now blanked
  at import time (hermetic libgit2 operations) and SSH-form GitHub URLs are
  normalized to anonymous HTTPS on clone and when opening a repo. System
  `git` is preferred when available.
- **pygit2 fallback follow-ups**: `list_remotes()` fetches now route through
  `_fetch_remote` so the proxy and SSH→HTTPS rewrite apply to every fetch
  entry point, with `pull` provided on the proxies via a shared
  `_pull_remote` helper. `_to_https_url` now handles `ssh://git@host:port/...`
  URLs (drops the custom SSH port instead of mangling it) and collapses
  leading slashes; non-scp-form and port-only/IPv6 `ssh://` URLs are returned
  unchanged. `clone_repo` omits the `proxy=` kwarg when no proxy is
  configured (proxy-less installs keep working on pygit2 < 1.18), and pygit2
  is now pinned to `>= 1.18`.

## [4.2.1] - 2026-04-22

Security-hardening release. Contains breaking-ish API changes for
state-mutating endpoints. See **Migration notes** below before upgrading
programmatic clients.

### Security

- **CSRF Content-Type gate**: 18 state-mutation POST handlers (9 in `glob`, 9 in
  `legacy`) now reject the three CORS "simple request" Content-Types
  (`application/x-www-form-urlencoded`, `multipart/form-data`, `text/plain`).
  This closes the residual `<form method="POST">` bypass route that remained
  after the GET→POST transition. Legitimate clients using `application/json`
  (or no body) are unaffected.
- **`do_fix` security level raised from `high` to `high+`**: aligns the
  enforcement gate (`is_allowed_security_level`) with the log text emitted by
  `SECURITY_MESSAGE_HIGH_P`. Both `glob/manager_server.py` and
  `legacy/manager_server.py` updated in lockstep. Environments running at
  `security_level = high` can no longer fix a nodepack — use
  `security_level = normal` or lower.
- **Config setters now gated at `middle` security level**:
  `POST /v2/manager/db_mode`, `POST /v2/manager/policy/update`, and
  `POST /v2/manager/channel_url_list` now check
  `is_allowed_security_level('middle')` before mutating configuration (both
  `glob` and `legacy`). Closes a pre-existing gap where the write path was
  reachable at any security level. Reads (`GET`) remain unrestricted.

### Changed

- **State-changing endpoints converted from `GET` to `POST`** (CSRF hardening):
  `/v2/manager/queue/{update_all, reset, start, update_comfyui}`,
  `/v2/snapshot/{remove, restore, save}`,
  `/v2/comfyui_manager/comfyui_switch_version`,
  `/v2/manager/reboot`.
  Query-string parameters are preserved where they existed; only the HTTP
  method changes.
- **`POST /v2/comfyui_manager/comfyui_switch_version` parameters moved from
  query string to JSON body** (REST idiom + body-reading CSRF posture):
  The handler now consumes `application/json` with the body shape
  `{"ver": "...", "client_id": "...", "ui_id": "..."}` instead of reading
  `?ver=...&client_id=...&ui_id=...` from the URL. Because body-reading
  handlers are already covered by the CORS-preflight mechanism for
  cross-origin protection, the Content-Type rejection gate introduced for
  the other state-mutation endpoints is intentionally NOT applied here
  (see `comfyui_manager/common/manager_security.py` module docstring).
  The first-party JS client in `comfyui_manager/js/comfyui-manager.js`
  was updated in the same change; third-party callers must migrate.
- **Config endpoints split into `GET` (read) + `POST` (write)**:
  `/v2/manager/{db_mode, policy/update, channel_url_list}`. `GET` returns the
  current value; `POST` accepts a JSON body `{"value": "..."}`. The prior
  single-method form that accepted a `?value=...` query parameter on either
  verb is retired.
- **`openapi.yaml` fully resynchronized** with the server: HTTP methods, the
  dual-method splits above, request-body schemas for the new POST setters,
  and the `TaskHistoryItem.params` field now match `manager_server.py`.
- **Legacy `restart(self)` → `restart(request)`**: parameter name corrected.
  No behavioral change.

### Added

- **Server-push feature flag `extension.manager.supports_csrf_post`** registered
  at startup, allowing ComfyUI-frontend (and other clients) to detect
  CSRF-POST backend support as a semantic capability contract, without
  relying on version string parsing. Manager versions prior to 4.2.1 do not
  set the flag — clients should treat its absence as 'incompatible with
  POST-only state-mutation endpoints'.
- **E2E test harness variants** for security-level and legacy-mode scenarios:
  `tests/e2e/scripts/start_comfyui_legacy.sh`,
  `tests/e2e/scripts/start_comfyui_permissive.sh`,
  `tests/e2e/scripts/start_comfyui_strict.sh`. See
  `docs/guide/GUIDE_E2E_TEST.md` for usage.
- **`COMFYUI_MANAGER_SKIP_MANAGER_REQUIREMENTS` environment variable**: when
  set, skips the `manager_requirements.txt` reinstall path. Intended for E2E
  environments where those dependencies are provisioned separately.
- **`TaskHistoryItem.params` field** (Pydantic + `openapi.yaml`): mirrors
  `QueueTaskItem.params` so that task history retains the original request
  payload (nullable when unavailable).
- **Automated endpoint coverage** — pytest E2E + Playwright specs covering all
  39 unique `(method, path)` endpoints across `glob` and `legacy`. Coverage is
  tracked in `reports/api-coverage-matrix.md` and
  `reports/e2e_test_coverage.md`.

### Removed

- **Legacy per-operation POST routes consolidated into `POST /v2/manager/queue/batch`**:
  `/v2/manager/queue/{install, uninstall, update, fix, disable, reinstall, abort_current}`.
  The first-party JS client already uses `queue/batch`; only third-party
  scripts that call the per-operation routes directly are affected.
- **`GET /manager/notice`** (v1, pip-install redirect banner).
  `GET /v2/manager/notice` remains available.

### Migration notes

- Third-party clients calling `POST /v2/manager/queue/install` (and the other
  per-operation queue routes) must switch to
  `POST /v2/manager/queue/batch` with a body such as
  `{"install": [{id, ver, ...}], "batch_id": "..."}`. See
  `reports/endpoint_scenarios.md` for the full payload shape.
- Programmatic clients that posted to the CSRF-hardened endpoints with
  `application/x-www-form-urlencoded`, `multipart/form-data`, or `text/plain`
  must switch to `application/json` (or omit the body entirely when the
  endpoint takes its parameters from the query string).
- Clients that called any of the methods listed under **Changed → State-changing
  endpoints** with `GET` must switch to `POST`. Query parameters remain valid.
- Clients that wrote configuration via
  `GET /v2/manager/{db_mode, policy/update, channel_url_list}?value=...`
  must switch to `POST` with JSON body `{"value": "..."}`.
- Third-party scripts calling
  `POST /v2/comfyui_manager/comfyui_switch_version?ver=...&client_id=...&ui_id=...`
  must switch to `POST` with `Content-Type: application/json` and body
  `{"ver": "...", "client_id": "...", "ui_id": "..."}`. The query-string
  form no longer works.
- Environments running at `security_level = high` can no longer run
  `do_fix`. Either lower the security level (`normal`, `normal-`, or `weak`
  as appropriate) or skip the fix operation.
- Environments running at `security_level = high` can no longer mutate
  `db_mode`, `policy/update`, or `channel_url_list` via POST (returns `403`).
  Lower the security level to `normal` or below to change configuration, or
  perform the change from a trusted entry point. Read access via `GET` is
  unaffected.

[4.8]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.7...v4.8
[4.7]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.6...v4.7
[4.6]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.5...v4.6
[4.5]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.4.3...v4.5
[4.4.3]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.4.2...v4.4.3
[4.4.2]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.4.1...v4.4.2
[4.4.1]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.4...v4.4.1
[4.4]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.3...v4.4
[4.3]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.2.2...v4.3
[4.2.2]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.2.1...v4.2.2
[4.2.1]: https://github.com/Comfy-Org/ComfyUI-Manager/compare/v4.1b6...v4.2.1
