#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Manage local users and OIDC configuration on Cisco CIMC/BMC systems via Redfish."""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: cimc_local_user
short_description: Manage local user accounts and OIDC configuration on Cisco CIMC/BMC
version_added: "2.0"
description:
  - Manage local user accounts on Cisco CIMC/BMC systems via Redfish API.
  - Configure OIDC (OpenID Connect) for corporate authentication.
  - Support for multiple local users with different roles and permissions.

options:
  hostname:
    description:
      - Hostname or IP address of the CIMC/BMC interface.
    type: str
    required: true
  username:
    description:
      - Username to authenticate with CIMC/BMC.
    type: str
    default: admin
  password:
    description:
      - Password to authenticate with CIMC/BMC.
    type: str
    required: true
  state:
    description:
      - If C(present), creates or updates a user account.
      - If C(absent), deletes a user account.
    type: str
    choices: [present, absent]
    default: present
  user:
    description:
      - Username for the local account to manage.
    type: str
  user_password:
    description:
      - Password for the user account (required when state=present).
    type: str
  role:
    description:
      - Role for the user account.
      - Valid roles depend on CIMC version (typically Administrator, ReadOnly, User).
    type: str
    default: User
  enabled:
    description:
      - Whether the user account is enabled.
    type: bool
    default: true
  oidc_config:
    description:
      - OIDC configuration dictionary.
      - Keys: issuer_uri, client_id, client_secret, username_attribute, group_claim
    type: dict
  oidc_enabled:
    description:
      - Enable or disable OIDC authentication.
    type: bool
  verify_ssl:
    description:
      - Whether to verify SSL certificates.
    type: bool
    default: false
  timeout:
    description:
      - Timeout in seconds for Redfish API calls.
    type: int
    default: 20

author:
  - Cisco AI-PODs
"""

EXAMPLES = r"""
- name: Create a local user on CIMC
  cimc_local_user:
    hostname: 10.0.0.1
    username: admin
    password: "{{ vault_cimc_password }}"
    state: present
    user: testuser
    user_password: "{{ vault_testuser_password }}"
    role: Administrator
    enabled: yes

- name: Configure OIDC for corporate sign-in
  cimc_local_user:
    hostname: 10.0.0.1
    username: admin
    password: "{{ vault_cimc_password }}"
    oidc_config:
      issuer_uri: https://idp.example.com
      client_id: cimc-app
      client_secret: "{{ vault_oidc_secret }}"
      username_attribute: preferred_username
      group_claim: groups
    oidc_enabled: yes

- name: Delete a local user
  cimc_local_user:
    hostname: 10.0.0.1
    username: admin
    password: "{{ vault_cimc_password }}"
    state: absent
    user: testuser
"""

RETURN = r"""
user:
  description: Details of the user account operation
  returned: always
  type: dict
  sample:
    username: testuser
    role: Administrator
    enabled: true

oidc_config:
  description: Current OIDC configuration
  returned: when oidc operations are performed
  type: dict
  sample:
    enabled: true
    issuer_uri: https://idp.example.com
"""

from ansible.module_utils.basic import AnsibleModule

IMPORT_ERROR = ""
try:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    from module_utils.shared.lib.redfish import Redfish, RedfishError
    from module_utils.shared.lib.user_management import (
        create_user, update_user, delete_user, get_user,
        UserManagementError
    )
    from module_utils.shared.lib.oidc_config import (
        configure_oidc, get_oidc_config, enable_oidc, disable_oidc,
        OIDCConfigError
    )
except ImportError as e:
    HAS_SHARED_LIBS = False
    IMPORT_ERROR = str(e)
else:
    HAS_SHARED_LIBS = True


def main():
    module = AnsibleModule(
        argument_spec=dict(
            hostname=dict(type="str", required=True),
            username=dict(type="str", default="admin"),
            password=dict(type="str", required=True, no_log=True),
            state=dict(type="str", choices=["present", "absent"], default="present"),
            user=dict(type="str"),
            user_password=dict(type="str", no_log=True),
            role=dict(type="str", default="User"),
            enabled=dict(type="bool", default=True),
            oidc_config=dict(type="dict"),
            oidc_enabled=dict(type="bool"),
            verify_ssl=dict(type="bool", default=False),
            timeout=dict(type="int", default=20),
        ),
        supports_check_mode=False,
    )

    if not HAS_SHARED_LIBS:
        module.fail_json(msg=f"Failed to import required libraries: {IMPORT_ERROR}")

    hostname = module.params["hostname"]
    username = module.params["username"]
    password = module.params["password"]
    state = module.params["state"]
    user = module.params["user"]
    user_password = module.params["user_password"]
    role = module.params["role"]
    enabled = module.params["enabled"]
    oidc_config = module.params["oidc_config"]
    oidc_enabled = module.params["oidc_enabled"]
    verify_ssl = module.params["verify_ssl"]
    timeout = module.params["timeout"]

    try:
        client = Redfish(hostname, username, password, timeout=timeout, verify=verify_ssl)
    except RedfishError as e:
        module.fail_json(msg=f"Failed to connect to CIMC: {e}")

    result = {"changed": False}

    # Handle user management
    if user:
        try:
            if state == "present":
                if user_password is None:
                    module.fail_json(msg="user_password is required when state=present")

                existing = get_user(client, user)
                if existing:
                    path, account = existing
                    # Update existing user
                    try:
                        update_user(client, path, password=user_password,
                                    enabled=enabled, role=role)
                        result["user"] = {"username": user, "role": role, "enabled": enabled}
                        result["changed"] = True
                    except UserManagementError as e:
                        module.fail_json(msg=f"Failed to update user: {e}")
                else:
                    # Create new user
                    try:
                        create_user(client, user, user_password, role=role, enabled=enabled)
                        result["user"] = {"username": user, "role": role, "enabled": enabled}
                        result["changed"] = True
                    except UserManagementError as e:
                        module.fail_json(msg=f"Failed to create user: {e}")

            elif state == "absent":
                existing = get_user(client, user)
                if existing:
                    path = existing[0]
                    try:
                        delete_user(client, path)
                        result["user"] = {"username": user, "deleted": True}
                        result["changed"] = True
                    except UserManagementError as e:
                        module.fail_json(msg=f"Failed to delete user: {e}")

        except UserManagementError as e:
            module.fail_json(msg=f"User management error: {e}")

    # Handle OIDC configuration
    if oidc_config or oidc_enabled is not None:
        try:
            if oidc_config:
                result_config = configure_oidc(client, oidc_config)
                result["oidc_config"] = result_config
                result["changed"] = True

            if oidc_enabled is not None:
                if oidc_enabled:
                    enable_oidc(client)
                else:
                    disable_oidc(client)
                result["changed"] = True

            if not oidc_config:
                result["oidc_config"] = get_oidc_config(client)

        except OIDCConfigError as e:
            module.fail_json(msg=f"OIDC configuration error: {e}")

    module.exit_json(**result)


if __name__ == "__main__":
    main()
