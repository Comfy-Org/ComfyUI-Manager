# ComfyUI Manager

**ComfyUI-Manager** is an extension designed to enhance the usability of [ComfyUI](https://github.com/comfyanonymous/ComfyUI). It offers management functions to **install, remove, disable, and enable** various custom nodes of ComfyUI. Furthermore, this extension provides a hub feature and convenience functions to access a wide range of information within ComfyUI.

![menu](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/refs/heads/Main/ComfyUI-Manager/images/dialog.jpg)

## NOTICE
* V4.0: Modify the structure to be installable via pip instead of using git clone.
* V3.16: Support for `uv` has been added. Set `use_uv` in `config.ini`.
* V3.10: `double-click feature` is removed
  * This feature has been moved to https://github.com/ltdrdata/comfyui-connection-helper
* V3.3.2: Overhauled. Officially supports [https://registry.comfy.org/](https://registry.comfy.org/).
* You can see whole nodes info on [ComfyUI Nodes Info](https://ltdrdata.github.io/) page.

## Installation

Requires Python 3.10 or newer, matching ComfyUI's minimum Python version.

* When installing the latest ComfyUI, it will be automatically installed as a dependency, so manual installation is no longer necessary.

* Manual installation of the nightly version:
    * Clone to a temporary directory (**Note:** Do **not** clone into `ComfyUI/custom_nodes`.)
      ```  
      git clone https://github.com/Comfy-Org/ComfyUI-Manager  
      ```  
    * Install via pip
      ```  
      cd ComfyUI-Manager  
      pip install .  
      ```

* See also: https://github.com/Comfy-Org/comfy-cli


## Front-end

* The built-in front-end of ComfyUI-Manager is the legacy front-end. The front-end for ComfyUI-Manager is now provided via [ComfyUI Frontend](https://github.com/Comfy-Org/ComfyUI_frontend).
* To enable the legacy front-end, set the environment variable `ENABLE_LEGACY_COMFYUI_MANAGER_FRONT` to `true` before running.


## How To Use

1. Click "Manager" button on main menu

    ![mainmenu](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/topbar.jpg)


2. If you click on 'Install Custom Nodes' or 'Install Models', an installer dialog will open.

    ![menu](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/refs/heads/Main/ComfyUI-Manager/images/dialog.jpg)

    * There are three DB modes: `DB: Channel (1day cache)`, `DB: Local`, and `DB: Channel (remote)`. 
      * `Channel (1day cache)` utilizes Channel cache information with a validity period of one day to quickly display the list.
        * This information will be updated when there is no cache, when the cache expires, or when external information is retrieved through the Channel (remote).
        * Whenever you start ComfyUI anew, this mode is always set as the **default** mode.
      * `Local` uses information stored locally in ComfyUI-Manager.
        * This information will be updated only when you update ComfyUI-Manager.
        * For custom node developers, they should use this mode when registering their nodes in `custom-node-list.json` and testing them.
      * `Channel (remote)` retrieves information from the remote channel, always displaying the latest list.
      * In cases where retrieval is not possible due to network errors, it will forcibly use local information.

    * The ```Fetch Updates``` menu retrieves update data for custom nodes locally. Actual updates are applied by clicking the ```Update``` button in the ```Install Custom Nodes``` menu.

3. Click 'Install' or 'Try Install' button.

    ![node-install-dialog](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/custom-nodes.jpg)

    ![model-install-dialog](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/models.jpg)

    * Installed: This item is already installed.
    * Install: Clicking this button will install the item.
    * Try Install: This is a custom node of which installation information cannot be confirmed. Click the button to try installing it.

    * If a red background `Channel` indicator appears at the top, it means it is not the default channel. Since the amount of information held is different from the default channel, many custom nodes may not appear in this channel state.
      * Channel settings have a broad impact, affecting not only the node list but also all functions like "Update all."
    * Conflicted Nodes with a yellow background show a list of nodes conflicting with other extensions in the respective extension. This issue needs to be addressed by the developer, and users should be aware that due to these conflicts, some nodes may not function correctly and may need to be installed accordingly.

4. Share
  ![menu](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/topbar.jpg) ![share](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/share.jpg) 

  * You can share the workflow by clicking the Share button at the bottom of the main menu or selecting Share Output from the Context Menu of the Image node.
  * Currently, it supports sharing via [https://youml.com](https://youml.com)
    as well as through the Matrix channel.

  ![menu](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/share-setting.jpg)
  
  * Through the Share settings in the Manager menu, you can configure the behavior of the Share button in the Main menu or Share Output button on Context Menu.
    * `None`: hide from Main menu
    * `All`: Show a dialog where the user can select a title for sharing.


## Paths
In `ComfyUI-Manager` V4.0.3b4 and later, configuration files and dynamically generated files are located under `<USER_DIRECTORY>/__manager/`.

* <USER_DIRECTORY>
  * If executed without any options, the path defaults to ComfyUI/user.
  * It can be set using --user-directory <USER_DIRECTORY>.

* Basic config files: `<USER_DIRECTORY>/__manager/config.ini`
* Configurable channel lists: `<USER_DIRECTORY>/__manager/channels.ini`
* Configurable pip overrides: `<USER_DIRECTORY>/__manager/pip_overrides.json`
* Configurable pip blacklist: `<USER_DIRECTORY>/__manager/pip_blacklist.list`
* Configurable pip auto fix: `<USER_DIRECTORY>/__manager/pip_auto_fix.list`
* Configurable flagged nodepack whitelist: `<USER_DIRECTORY>/__manager/nodepack-whitelist.list`
* Saved snapshot files: `<USER_DIRECTORY>/__manager/snapshots`
* Startup script files: `<USER_DIRECTORY>/__manager/startup-scripts`
* Component files: `<USER_DIRECTORY>/__manager/components`


## `extra_model_paths.yaml` Configuration
The following settings are applied based on the section marked as `is_default`.

* `custom_nodes`: Path for installing custom nodes
    * Importing does not need to adhere to the path set as `is_default`, but this is the path where custom nodes are installed by the `ComfyUI Nodes Manager`.
* `download_model_base`: Path for downloading models


## Snapshot-Manager
* When you press `Save snapshot` or use `Update All` on `Manager Menu`, the current installation status snapshot is saved.
  * Snapshot file dir: `<USER_DIRECTORY>/__manager/snapshots`
  * You can rename snapshot file.
* Press the "Restore" button to revert to the installation status of the respective snapshot.
  * However, for custom nodes not managed by Git, snapshot support is incomplete.
* When you press `Restore`, it will take effect on the next ComfyUI startup.
  * The selected snapshot file is saved in `<USER_DIRECTORY>/__manager/startup-scripts/restore-snapshot.json`, and upon restarting ComfyUI, the snapshot is applied and then deleted.

![model-install-dialog](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/snapshot.jpg)


## cm-cli: command line tools for power users
* A tool is provided that allows you to use the features of ComfyUI-Manager without running ComfyUI.
* For more details, please refer to the [cm-cli documentation](docs/en/cm-cli.md).


## How to register your custom node into ComfyUI-Manager

* Add an entry to `custom-node-list.json` located in the root of ComfyUI-Manager and submit a Pull Request.
* NOTE: Before submitting the PR after making changes, please check `Use local DB` and ensure that the extension list loads without any issues in the `Install custom nodes` dialog. Occasionally, missing or extra commas can lead to JSON syntax errors.
* The remaining JSON will be updated through scripts in the future, so you don't need to worry about it.


## Custom node support guide

* **NOTICE:**
    - You should no longer assume that the GitHub repository name will match the subdirectory name under `custom_nodes`. The name of the subdirectory under `custom_nodes` will now use the normalized name from the `name` field in `pyproject.toml`.
    - Avoid relying on directory names for imports whenever possible.

* https://docs.comfy.org/registry/overview
* https://github.com/Comfy-Org/rfcs

**Special purpose files** (optional)
  * `pyproject.toml` - Spec file for comfyregistry.
  * `node_list.json` - When your custom nodes pattern of NODE_CLASS_MAPPINGS is not conventional, it is used to manually provide a list of nodes for reference. ([example](https://github.com/melMass/comfy_mtb/raw/main/node_list.json))
  * `requirements.txt` - When installing, this pip requirements will be installed automatically 
  * `install.py` - When installing, it is automatically called
  * **All scripts are executed from the root path of the corresponding custom node.**


## Component Sharing
* **Copy & Paste**
  * [Demo Page](https://ltdrdata.github.io/component-demo/)
  * When pasting a component from the clipboard, it supports text in the following JSON format. (text/plain)
    ```
    {
      "kind": "ComfyUI Components",
      "timestamp": <current timestamp>,
      "components": 
        {
          <component name>: <component nodedata>
        }
    }
    ```
  * `<current timestamp>` Ensure that the timestamp is always unique.
    * "components" should have the same structure as the content of the file stored in `<USER_DIRECTORY>/__manager/components`.
      * `<component name>`: The name should be in the format `<prefix>::<node name>`.
        * `<component node data>`: In the node data of the group node.
          * `<version>`: Only two formats are allowed: `major.minor.patch` or `major.minor`. (e.g. `1.0`, `2.2.1`)
          * `<datetime>`: Saved time
          * `<packname>`: If the packname is not empty, the category becomes packname/workflow, and it is saved in the <packname>.pack file in `<USER_DIRECTORY>/__manager/components`.
          * `<category>`: If there is neither a category nor a packname, it is saved in the components category.
          ```
              "version":"1.0",
              "datetime": 1705390656516,
              "packname": "mypack",
              "category": "util/pipe",
          ```
* **Drag & Drop**
  * Dragging and dropping a `.pack` or `.json` file will add the corresponding components.
  * Example pack: [Impact.pack](misc/Impact.pack)

* Dragging and dropping or pasting a single component will add a node. However, when adding multiple components, nodes will not be added.


## Support for installing missing nodes

![missing-menu](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/missing-menu.jpg)

* When you click on the ```Install Missing Custom Nodes``` button in the menu, it displays a list of extension nodes that contain nodes not currently present in the workflow.

![missing-list](https://raw.githubusercontent.com/ltdrdata/ComfyUI-extension-tutorials/Main/ComfyUI-Manager/images/missing-list.jpg)


# Config
* You can modify the `config.ini` file to apply the settings for ComfyUI-Manager.
    * The path to the `config.ini` used by ComfyUI-Manager is displayed in the startup log messages.
    * See also: [https://github.com/ltdrdata/ComfyUI-Manager#paths]
* Configuration options:
    ```
    [default]
    git_exe = <Manually specify the path to the git executable. If left empty, the default git executable path will be used.>
    use_uv = <Use uv instead of pip for dependency installation.>
    dependency_management = <on|off; defaults to on. Disable automatic startup package changes in externally-managed Python environments.>
    default_cache_as_channel_url = <Determines whether to retrieve the DB designated as channel_url at startup>
    bypass_ssl = <Set to True if SSL errors occur to disable SSL.>
    file_logging = <Configure whether to create a log file used by ComfyUI-Manager.>
    windows_selector_event_loop_policy = <If an event loop error occurs on Windows, set this to True.>
    model_download_by_agent = <When downloading models, use an agent instead of torchvision_download_url.>
    downgrade_blacklist = <Set a list of packages to prevent downgrades. List them separated by commas.>
    security_level = <Set the security level => strong|normal|normal-|weak>
    allow_git_url_install = <Allow installing custom nodes from arbitrary git URLs. Independent of security_level. Default: False>
    allow_pip_install = <Allow installing arbitrary pip packages via the Manager. Independent of security_level. Default: False>
    allow_flagged_nodepack_install = <Allow flagged CNR versions on non-local listeners in trusted private networks. Default: False>
    always_lazy_install = <Whether to perform dependency installation on restart even in environments other than Windows.>
    network_mode = <Set the network mode => public|private|offline|personal_cloud>
    git_clone_depth = <Number of commits to fetch when installing a nodepack from git. 0 (default) clones the full history; 1 downloads only the latest version.>
    login_session = <When the Manager needs a login => disable|always|non-loopback. Default: disable. See "Manager login">
    login_reset_token = <Lets whoever knows it set the password of the login. See "Manager login">
    ```

    * network_mode:
      - public: An environment that uses a typical public network.
      - private: An environment that uses a closed network, where a private node DB is configured via `channel_url`. (Uses cache if available)
      - offline: An environment that does not use any external connections when using an offline network. (Uses cache if available)
      - personal_cloud: Applies relaxed security features in cloud environments such as Google Colab or Runpod, where strong security is not required.

    * `dependency_management = off` skips PIPFixer auto-healing (in the server and in cm-cli) and the startup unified dependency resolver; with the resolver skipped, installs use per-node pip. Read-only package inventory operations remain available.
      - `COMFYUI_MANAGER_DEPENDENCY_MANAGEMENT=on|off` overrides the config setting. `false`, `0`, `no`, and `disabled` also disable it (case-insensitive).
      - Explicit install/update commands, including those applied at the next restart, and custom-node `install.py` scripts remain available and can modify the environment. This setting is not a sandbox; externally-managed installations should use `--no-deps` for explicit node operations where supported and provision dependencies separately.


## Additional Feature
* Logging to file feature
  * This feature is enabled by default and can be disabled by setting `file_logging = False` in the `config.ini`.

* Fix node (recreate): When right-clicking on a node and selecting `Fix node (recreate)`, you can recreate the node. The widget's values are reset, while the connections maintain those with the same names.
  * It is used to correct errors in nodes of old workflows created before, which are incompatible with the version changes of custom nodes.

* Double-Click Node Title: You can set the double-click behavior of nodes in the ComfyUI-Manager menu.
  * `Copy All Connections`, `Copy Input Connections`: Double-clicking a node copies the connections of the nearest node.
    * This action targets the nearest node within a straight-line distance of 1000 pixels from the center of the node.
    * In the case of `Copy All Connections`, it duplicates existing outputs, but since it does not allow duplicate connections, the existing output connections of the original node are disconnected.
    * This feature copies only the input and output that match the names.
  
  * `Possible Input Connections`: It connects all outputs that match the closest type within the specified range.
    * This connection links to the closest outputs among the nodes located on the left side of the target node.
    
  * `Possible(left) + Copy(right)`: When you Double-Click on the left half of the title, it operates as `Possible Input Connections`, and when you Double-Click on the right half, it operates as `Copy All Connections`.

* Prevent downgrade of specific packages
  * List the package names in the `downgrade_blacklist` section of the `config.ini` file, separating them with commas.
    * e.g
    ```
      downgrade_blacklist = diffusers, kornia
    ```
    * Names are matched without regard to case or to `-`, `_`, and `.`, so `opencv-python` and `opencv_python` are the same package.

* Custom pip mapping
  * When you create the `pip_overrides.json` file, it changes the installation of specific pip packages to installations defined by the user.
    * Please refer to the `pip_overrides.json.template` file.

* Prevent the installation of specific pip packages
  * List the package names one per line in the `pip_blacklist.list` file.

* Automatically Restoring pip Installation
 * If you list pip spec requirements in `pip_auto_fix.list`, similar to `requirements.txt`, it will automatically restore the specified versions when starting ComfyUI or when versions get mismatched during various custom node installations.
 * `--index-url` can be used.

* Use `aria2` as downloader
  * [howto](docs/en/use_aria2.md)


## Environment Variables

The following features can be configured using environment variables:

* **COMFYUI_PATH**: The installation path of ComfyUI
* **GITHUB_ENDPOINT**: Reverse proxy configuration for environments with limited access to GitHub
* **HF_ENDPOINT**: Reverse proxy configuration for environments with limited access to Hugging Face


### Example 1:
Redirecting `https://github.com/ltdrdata/ComfyUI-Impact-Pack` to `https://mirror.ghproxy.com/https://github.com/ltdrdata/ComfyUI-Impact-Pack`

```
GITHUB_ENDPOINT=https://mirror.ghproxy.com/https://github.com
```

#### Example 2:
Changing `https://huggingface.co/path/to/somewhere` to `https://some-hf-mirror.com/path/to/somewhere`

```
HF_ENDPOINT=https://some-hf-mirror.com 
```

## Scanner
When you run the `scan.sh` script:

* It updates the `extension-node-map.json`.
  * To do this, it pulls or clones the custom nodes listed in `custom-node-list.json` into `~/.tmp/default`.
  * To skip this step, add the `--skip-update` option.
  * If you want to specify a different path instead of `~/.tmp/default`, run `python scanner.py [path]` directly instead of `scan.sh`.

* It updates the `github-stats.json`.
  * This uses the GitHub API, so set your token with `export GITHUB_TOKEN=your_token_here` to avoid quickly reaching the rate limit and malfunctioning.
  * To skip this step, add the `--skip-stat-update` option.

* The `--skip-all` option applies both `--skip-update` and `--skip-stat-update`.


## Troubleshooting
* If your `git.exe` is installed in a specific location other than system git, please install ComfyUI-Manager and run ComfyUI. Then, specify the path including the file name in `git_exe = ` in the `<USER_DIRECTORY>/__manager/config.ini` file that is generated.
* If updating ComfyUI-Manager itself fails, please go to the **ComfyUI-Manager** directory and execute the command `git update-ref refs/remotes/origin/main a361cc1 && git fetch --all && git pull`.
* If you encounter the error message `Overlapped Object has pending operation at deallocation on ComfyUI Manager load` under Windows
  * Edit `config.ini` file: add `windows_selector_event_loop_policy = True`
* If the `SSL: CERTIFICATE_VERIFY_FAILED` error occurs.
  * Edit `config.ini` file: add `bypass_ssl = True`


## Security policy

The security settings are applied based on whether the ComfyUI server's listener is non-local and whether the network mode is set to `personal_cloud`.

* **non-local**: When the server is launched with `--listen` and is bound to a network range other than the local `127.` range, allowing remote IP access.
* **personal\_cloud**: When the `network_mode` is set to `personal_cloud`.


### Risky Level Table

| Risky Level | features                                                                                                                              |
|-------------|---------------------------------------------------------------------------------------------------------------------------------------|
| high+       | * **Switch ComfyUI version**<BR>* **Restore Snapshot**<BR>* **Fix nodepack** |
| high        | _(no features at this tier — `Fix nodepack` promoted to `high+` to align the enforcement gate with the `SECURITY_MESSAGE_HIGH_P` log text)_ |
| middle+     | * Uninstall/Update<BR>* Installation of Git/nightly nodepacks registered in the `default channel`.<BR>* Enabling a disabled nightly in the place of an enabled Registry version.<BR>* Install model |
| middle      | * Restart<BR>* Remove Snapshot<BR>* Installation of CNR release versions (subject to the flagged-version policy below) |
| low         | * Update ComfyUI                                                                                                                      |

* **Note**: `Install via git url` and `pip install` are no longer gated by `security_level` — they moved to the dedicated flags `allow_git_url_install` / `allow_pip_install`. Installation of a nodepack registered not in the `default channel` likewise requires `allow_git_url_install` (in addition to the `middle+` level preconditions) instead of a `high+` security level. See the [Dedicated install flags](#dedicated-install-flags-allow_git_url_install--allow_pip_install) subsection below.


### Security Level Table

| Security Level | local                                                                                                                    | non-local (personal_cloud)                                                                                               | non-local (not personal_cloud) |
|----------------|--------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------|--------------------------------|
| strong         | * Only `weak` level risky features are allowed                                                                           | * Only `weak` level risky features are allowed                                                                           | * Only `weak` level risky features are allowed                               |
| normal         | * `high+` and `high` level risky features are not allowed<BR>* `middle+` and `middle` level risky features are available | * `high+` and `high` level risky features are not allowed<BR>* `middle+` and `middle` level risky features are available | * `high+`, `high` and `middle+` level risky features are not allowed<BR>* `middle` level risky features are available
| normal-        | * All features are available                                                                                             | * `high+` and `high` level risky features are not allowed<BR>* `middle+` and `middle` level risky features are available | * `high+`, `high` and `middle+` level risky features are not allowed<BR>* `middle` level risky features are available 
| weak           | * All features are available                                                                                             | * All features are available                                                                                             | * `high+` and `middle+` level risky features are not allowed<BR>* `high`, `middle` and `low` level risky features are available


### Manager login

The Manager can ask for a login. A browser then has to log in, with the password of this ComfyUI or with one of the [Comfy accounts that you allow](#login-with-a-comfy-account), and every request to the Manager without a login is refused. The rest of ComfyUI, such as running a workflow, is not covered. The login is one more check: what `security_level` and the flags below do not allow stays refused after it.

`login_session` says when a login is needed:

| login_session | A browser on the machine that runs ComfyUI | Every other browser |
|---------------|--------------------------------------------|---------------------|
| disable (default) | No login | No login |
| always | Needs a login, over HTTPS | Needs a login, over HTTPS |
| non-loopback | No login, over HTTP too | Needs a login, over HTTPS |

To turn the login with a password on:

1. Start ComfyUI over HTTPS, with `--tls-keyfile` and `--tls-certfile`. Over HTTP the Manager stays off for every browser that needs a login. `cm-cli make-cert --out <folder>` makes a certificate of your own.
2. In the `[default]` section of `config.ini`, take the `#` away from these two lines and type a token of 8 or more letters and digits. `cm-cli reset-login` does the same.
   ```ini
   login_session = always
   login_reset_token = YOUR-TOKEN
   ```
3. Restart ComfyUI, open the Manager and set the password with the token. The Manager then empties the line of the token and puts the `#` back.

* The UI of the frontend has no login dialog yet. Log in at `https://<address>/api/v2/manager/auth/page`, then use the Manager. After a restart of ComfyUI, log in there again. The legacy UI asks when the Manager is opened.
* To set another password later, put a new token into `login_reset_token`. No restart is needed.
* A session lasts 7 days at most. Every session ends when somebody logs out, when a password is set, and when ComfyUI restarts. An install or an update takes effect with a restart of ComfyUI, so the Manager asks for the password again after it.
* The password is not sent and not stored. `login.password`, beside `config.ini`, has what is needed to check it.
* After the third wrong password or token in a row, the next try has to wait.
* With `non-loopback`, a browser needs no login when it opens ComfyUI at `localhost` or `127.0.0.1` on the machine that runs it. At the network address of that machine it needs one. It can set the password for the others at `http://localhost:8188/api/v2/manager/auth/page`, with the token.
* Use `always` when a proxy or a tunnel on that machine leads other browsers to ComfyUI. The Manager knows a proxy by the headers `Forwarded`, `X-Forwarded-For`, `X-Real-IP` and `Via`. With `non-loopback`, a proxy that sends none of them lets everybody in without a login.
* Any other value of `login_session` turns the Manager off until it is put right.
* A mistake elsewhere in `config.ini` does not turn the login off: a line that sets `login_session` counts even when the rest of the file cannot be read.

#### Login with a Comfy account

With a file `allowed_comfy_accounts.list` in the folder of `config.ini`, the login is by Comfy account and the password is not used. The file names the accounts that may use the Manager. A person who is signed in to ComfyUI with one of them opens the Manager and it opens, with no other sign-in.

To turn this login on:

1. Start ComfyUI over HTTPS, with `--tls-keyfile` and `--tls-certfile`. Over HTTP the Manager stays off for every browser that needs a login. `cm-cli make-cert --out <folder>` makes a certificate of your own.
2. Write `allowed_comfy_accounts.list`, a text file in UTF-8. Each line has the e-mail address of one Comfy account:
   ```
   # who may use the Manager
   alice@example.com
   bob@example.com
   ```
3. Set `login_session = always` or `login_session = non-loopback` in `config.ini`.
4. Start ComfyUI with `--enable-manager --enable-manager-legacy-ui`. The new UI has no login with a Comfy account yet, so it cannot be used while the file exists.
5. Recommended: lock the permissions of the file, so that the account that runs ComfyUI can read it and cannot change it. On Linux and macOS: `chmod a-w allowed_comfy_accounts.list`. On Windows this is done in the Properties of the file, under Security.

What a person sees when they open the Manager:

| In ComfyUI the person is | The Manager |
|--------------------------|-------------|
| signed in with an account of the list | opens |
| signed out | opens the sign-in dialog of ComfyUI, and then opens by itself |
| signed in with another account | names that account and says that it may not use the Manager. To change it, sign out in ComfyUI and sign in with another one |
| signed in with an API key only | opens the sign-in dialog of ComfyUI, because an API key does not say who the person is |
| at a ComfyUI whose frontend is too old for this login | says so. Update ComfyUI together with its requirements |

* The session ends when the person signs out in ComfyUI, and the sessions of other people go on. It lasts 7 days at most.
* Every session ends when ComfyUI restarts. A person who is still signed in to ComfyUI does nothing then: at the next action the Manager asks Comfy Cloud for the account again by itself, and goes on.
* The Manager reads the file when ComfyUI starts, so restart ComfyUI after a change. The restart ends every session, so an account that you took out has no access after it. The Manager never writes this file.
* In the file, a `#` begins a comment, empty lines do not count, and upper and lower case count as the same.
* The browser gets a signed statement about the account from Comfy Cloud, and the Manager checks it with the public keys of Comfy Cloud. The Manager gets no password, no API key and no sign-in of the account. It needs the internet for the keys, so with `network_mode = offline` nobody can log in.
* The Manager does not ask whether the e-mail address of the account is verified. An address in the list is enough.
* The login cannot be disabled while the file exists. With `login_session = disable`, or without the line, the Manager is off for everybody.
* When the file cannot be read, the Manager is off for everybody. When it names no account, the Manager is off for every browser that needs a login.
* To turn this login off, take the file away and restart ComfyUI. The login is then the one with the password, or none with `login_session = disable`.

### Dedicated install flags (`allow_git_url_install` / `allow_pip_install`)

The `Install via git url` and `pip install` features are governed by two dedicated `config.ini` flags instead of `security_level`:

* `allow_git_url_install`: Allows installing custom nodes from arbitrary git URLs.
* `allow_pip_install`: Allows installing arbitrary pip packages via the Manager.

* Both flags default to `False` — secure by default. A missing or invalid value (anything other than `true`, case-insensitive) is read as `False`.
* These flags fully **replace** `security_level` for these two features. `security_level` no longer affects them in either direction: a strict security level cannot deny them when the flag is `true`, and a weak security level cannot allow them when the flag is `false`.
* The network-position rule still applies independently: even with a flag enabled, the feature is denied when the server listener is **non-local**, unless `network_mode = personal_cloud`.
* Batch installs of git URLs not registered in the `default channel` are also gated by `allow_git_url_install`, and additionally require the normal batch-install preconditions (the `middle+` rules in the tables above). Unknown pip packages in batch installs remain blocked unconditionally — the flags do not open them.
* Changes to these flags require a restart of ComfyUI to take effect.
* Migration note: if you previously relied on `security_level = weak` or `normal-` to use these features, you must now opt in explicitly by setting the flags in the `[default]` section of `config.ini`. The flags are not auto-seeded from your `security_level`.

### Flagged CNR nodepacks

Before downloading a CNR release, Manager checks the selected version's `status`
in the existing `/nodes/{id}/install` response. No additional Registry request is
needed. The check applies to both the default and legacy Manager implementations,
including CNR version changes, updates, and snapshot restores. Legacy batch
reinstallation checks the target before removing the existing nodepack, and a
policy refusal preserves the current installation. For flagged-policy denials,
the UI reports that the current security configuration does not allow the action
and directs users to the terminal. Only the terminal provides loopback-only
`--listen` examples, the private network override setting, the pack whitelist,
and restart instructions.

* Active versions continue through the normal install flow. New HTTP requests
  to install CNR releases use the `middle` security level, so they are available
  on non-local listeners with `security_level = normal`, `normal-`, or `weak`.
  `strong` denies these new requests, including requests for whitelisted packs.
* Flagged versions (`NodeVersionStatusFlagged`) must satisfy the same installation
  conditions as Active versions. In addition, **all** addresses in `--listen`
  must resolve to loopback, such as `127.0.0.1` and `::1`, unless the explicit
  override below is enabled or the pack ID is whitelisted.
* To allow specific packs on any listener without enabling all flagged installs,
  edit `nodepack-whitelist.list` beside Manager's `config.ini`
  (normally `<USER_DIRECTORY>/__manager/nodepack-whitelist.list`).
  At server startup, Manager creates a commented template if the file is missing;
  existing files are preserved. The template grants no exceptions by default.
  Enter one Registry pack ID per line:

  ```text
  # Nodepack whitelist
  # Add one Registry ID per line; each entry applies to all CNR versions.
  # Registry IDs are case-insensitive.

  comfyui-impact-pack
  comfyui-inspire-pack # Inline comments are supported.
  ```

  Entries are case-insensitive and apply to all CNR versions of that pack. Use
  Registry IDs, not display names, Git URLs, or `id@version`; wildcards are not
  expanded. Blank lines and `#` comments are ignored. Delete an entry or comment
  out its line with `#` to revoke that exception. Manager reads the file
  for each installation check, so edits and removals apply without restarting.
  A missing, unreadable, or NUL-containing file grants no whitelist exceptions.
  If mixed encodings introduce NUL characters, Manager logs a warning to save
  the file as UTF-8. Whitelist-based permission is logged at WARNING level with
  the Registry ID, including in snapshot restore children. This records the policy
  decision, not successful installation. Packs absent from the list continue to
  use the listener and global option rules.
* To allow flagged versions on a non-local listener in a **trusted private
  network**, an administrator can explicitly opt in:

  ```ini
  [default]
  allow_flagged_nodepack_install = true
  ```

* The option defaults to `false`. Only `true` (case-insensitive) enables it;
  missing or invalid values are treated as `false`. Restart ComfyUI after editing it.
* With this option enabled, the flagged-version check allows installation
  regardless of the listen address. Manager does not automatically detect a
  private network. This option does not require `network_mode = private`, and
  `network_mode = personal_cloud` alone does not allow flagged versions.
* CNR API refusals, including banned or unavailable packages, still prevent
  installation. Neither the option nor the whitelist bypasses the `strong`
  restriction on new HTTP install requests or the separate Git/nightly and pip
  installation policies.
* Enabling an already installed version does not query the Registry or reinstall it.
* Older deferred switches without a stored status require loopback-only listeners,
  the override, or a whitelisted pack ID. Otherwise they are rejected without
  changing the installed pack; request the installation again so Manager can
  check its current Registry status.
* Newly scheduled deferred version switches retain the returned version status
  and check it against the current listen address, option, and whitelist again
  at restart.
  This uses the saved status; it does not query CNR again for later status changes.
  Server-scheduled snapshot restores inherit the permission computed from the
  server's current listener and setting, and read the whitelist from the server's
  Manager configuration directory.
* Startup execution of deferred CNR switches and server-scheduled snapshot
  restores does not recheck `security_level`. Changing it to `strong` does not
  cancel previously scheduled work. For example, a flagged version switch
  scheduled under `normal` can still run after restarting with `strong` if the
  pack remains whitelisted. The startup flagged-version checks described above
  still apply. This is existing behavior of scheduled execution.
* Standalone `cm-cli` commands remain local administrator operations and do not
  use the server listener policy.


# Disclaimer

* This extension simply provides the convenience of installing custom nodes and does not guarantee their proper functioning.


## Credit
ComfyUI/[ComfyUI](https://github.com/comfyanonymous/ComfyUI) - A powerful and modular stable diffusion GUI.

**And, for all ComfyUI custom node developers**
