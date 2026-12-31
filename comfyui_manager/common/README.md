# ComfyUI-Manager: Core Backend (glob)

This directory contains the Python backend modules that power ComfyUI-Manager, handling the core functionality of node management, downloading, security, and server operations.

## Core Modules

- **manager_downloader.py**: Handles downloading operations for models, extensions, and other resources.
- **manager_util.py**: Provides utility functions used throughout the system.

## Specialized Modules

- **cm_global.py**: Maintains global variables and state management across the system.
- **cnr_utils.py**: Helper utilities for interacting with the custom node registry (CNR).
- **comfy_login.py**: The login with a Comfy account: the nonce and the check of the token of Comfy Cloud. It is loaded only while `allowed_comfy_accounts.list` exists.
- **git_utils.py**: Git-specific utilities for repository operations.
- **manager_login.py**: The login: the record of the password, the SCRAM exchange, `allowed_comfy_accounts.list`, the sessions and the decision whether a request is refused.
- **manager_login_routes.py**: The routes of the login and the check in front of every other route of the Manager.
- **node_package.py**: Handles the packaging and installation of node extensions.
- **self_signed_cert.py**: Makes the certificate of `cm-cli make-cert`.
- **security_check.py**: Implements the multi-level security system for installation safety.
