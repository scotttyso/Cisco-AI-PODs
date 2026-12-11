"""Multi-user management for CIMC/BMC systems over Redfish.

Supports creating, updating, and managing local user accounts on CIMC/BMC interfaces.
"""

from __future__ import annotations
from __future__ import (absolute_import, division, print_function)

__metaclass__ = type

from typing import Optional

from .redfish import Redfish, RedfishError

try:
    import requests
except ImportError:  # imported by the plugin loader, which runs without the Python requirements
    requests = None

REQUEST_ERRORS = (requests.RequestException,) if requests else ()


class UserManagementError(RuntimeError):
    pass


def create_user(client: Redfish, username: str, password: str, role: str = "Administrator",
                enabled: bool = True) -> dict:
    """Create a new local user account on the CIMC/BMC.

    Args:
        client: Redfish client instance
        username: Username for the new account
        password: Password for the new account
        role: User role (Administrator, ReadOnly, User, etc.)
        enabled: Whether the account is enabled

    Returns:
        Response from the account creation

    Raises:
        UserManagementError: If account creation fails
    """
    accounts_path = "/redfish/v1/AccountService/Accounts"
    try:
        response = client.session.post(
            client.base + accounts_path,
            json={
                "UserName": username,
                "Password": password,
                "RoleId": role,
                "Enabled": enabled,
            },
            timeout=client.timeout,
        )
        if response.status_code >= 400:
            raise UserManagementError(
                f"Failed to create user {username}: HTTP {response.status_code} {response.text[:300]}"
            )
        return response.json() if response.text else {}
    except REQUEST_ERRORS as e:
        raise UserManagementError(f"Failed to create user {username}: {e}")


def update_user(client: Redfish, user_path: str, password: Optional[str] = None,
                enabled: Optional[bool] = None, role: Optional[str] = None) -> dict:
    """Update a user account on the CIMC/BMC.

    Args:
        client: Redfish client instance
        user_path: Redfish path to the user account (e.g., /redfish/v1/AccountService/Accounts/1)
        password: New password (if updating)
        enabled: Enable/disable the account
        role: New role

    Returns:
        Response from the account update

    Raises:
        UserManagementError: If account update fails
    """
    update_dict = {}
    if password is not None:
        update_dict["Password"] = password
    if enabled is not None:
        update_dict["Enabled"] = enabled
    if role is not None:
        update_dict["RoleId"] = role

    if not update_dict:
        raise UserManagementError("No fields to update")

    try:
        response = client.patch(user_path, update_dict)
        if response.status_code >= 400:
            raise UserManagementError(
                f"Failed to update user: HTTP {response.status_code} {response.text[:300]}"
            )
        return response.json() if response.text else {}
    except REQUEST_ERRORS as e:
        raise UserManagementError(f"Failed to update user: {e}")


def delete_user(client: Redfish, user_path: str) -> None:
    """Delete a user account from the CIMC/BMC.

    Args:
        client: Redfish client instance
        user_path: Redfish path to the user account

    Raises:
        UserManagementError: If account deletion fails
    """
    try:
        response = client.session.delete(
            client.base + user_path,
            timeout=client.timeout,
        )
        if response.status_code >= 400:
            raise UserManagementError(
                f"Failed to delete user: HTTP {response.status_code} {response.text[:300]}"
            )
    except REQUEST_ERRORS as e:
        raise UserManagementError(f"Failed to delete user: {e}")


def list_users(client: Redfish) -> list[dict]:
    """List all user accounts on the CIMC/BMC.

    Args:
        client: Redfish client instance

    Returns:
        List of user account dictionaries

    Raises:
        UserManagementError: If listing users fails
    """
    try:
        accounts_path = "/redfish/v1/AccountService/Accounts"
        accounts = []
        for path in client.members(accounts_path):
            account = client.get(path)
            accounts.append(account)
        return accounts
    except RedfishError as e:
        raise UserManagementError(f"Failed to list users: {e}")


def get_user(client: Redfish, username: str) -> Optional[tuple[str, dict]]:
    """Get a user account by username.

    Args:
        client: Redfish client instance
        username: Username to find

    Returns:
        Tuple of (path, account_dict) or None if not found

    Raises:
        UserManagementError: If lookup fails
    """
    try:
        accounts_path = "/redfish/v1/AccountService/Accounts"
        for path in client.members(accounts_path):
            account = client.get(path)
            if account.get("UserName") == username:
                return path, account
        return None
    except RedfishError as e:
        raise UserManagementError(f"Failed to get user {username}: {e}")
