"""Corporate sign-in and OIDC configuration for CIMC/BMC systems over Redfish.

Supports configuring OpenID Connect (OIDC) for corporate authentication on CIMC/BMC interfaces.
"""

from __future__ import annotations
from __future__ import (absolute_import, division, print_function)

__metaclass__ = type

from .redfish import Redfish, RedfishError

try:
    import requests
except ImportError:  # imported by the plugin loader, which runs without the Python requirements
    requests = None

REQUEST_ERRORS = (requests.RequestException,) if requests else ()


class OIDCConfigError(RuntimeError):
    pass


def configure_oidc(client: Redfish, oidc_config: dict) -> dict:
    """Configure OIDC (OpenID Connect) on the CIMC/BMC.

    Args:
        client: Redfish client instance
        oidc_config: Dictionary with OIDC configuration:
            - issuer_uri: OIDC provider issuer URI (required)
            - client_id: OIDC client ID (required)
            - client_secret: OIDC client secret (required)
            - username_attribute: OIDC attribute mapping to username (default: 'preferred_username')
            - group_claim: OIDC attribute containing group membership (optional)
            - enabled: Enable/disable OIDC (default: True)

    Returns:
        Response from the OIDC configuration update

    Raises:
        OIDCConfigError: If configuration fails
    """
    if not oidc_config.get("issuer_uri"):
        raise OIDCConfigError("issuer_uri is required for OIDC configuration")
    if not oidc_config.get("client_id"):
        raise OIDCConfigError("client_id is required for OIDC configuration")
    if not oidc_config.get("client_secret"):
        raise OIDCConfigError("client_secret is required for OIDC configuration")

    oidc_path = "/redfish/v1/AccountService/OIDC"

    update_dict = {
        "Enabled": oidc_config.get("enabled", True),
        "IssuerURI": oidc_config["issuer_uri"],
        "ClientID": oidc_config["client_id"],
        "ClientSecret": oidc_config["client_secret"],
        "UsernameAttribute": oidc_config.get("username_attribute", "preferred_username"),
    }

    if oidc_config.get("group_claim"):
        update_dict["GroupsClaim"] = oidc_config["group_claim"]

    try:
        response = client.patch(oidc_path, update_dict)
        if response.status_code >= 400:
            raise OIDCConfigError(
                f"Failed to configure OIDC: HTTP {response.status_code} {response.text[:300]}"
            )
        return response.json() if response.text else {}
    except REQUEST_ERRORS as e:
        raise OIDCConfigError(f"Failed to configure OIDC: {e}")


def get_oidc_config(client: Redfish) -> dict:
    """Get current OIDC configuration from the CIMC/BMC.

    Args:
        client: Redfish client instance

    Returns:
        Current OIDC configuration

    Raises:
        OIDCConfigError: If retrieval fails
    """
    oidc_path = "/redfish/v1/AccountService/OIDC"
    try:
        return client.get(oidc_path)
    except RedfishError as e:
        raise OIDCConfigError(f"Failed to get OIDC configuration: {e}")


def enable_oidc(client: Redfish) -> dict:
    """Enable OIDC authentication.

    Args:
        client: Redfish client instance

    Returns:
        Updated OIDC configuration

    Raises:
        OIDCConfigError: If enabling fails
    """
    oidc_path = "/redfish/v1/AccountService/OIDC"
    try:
        response = client.patch(oidc_path, {"Enabled": True})
        if response.status_code >= 400:
            raise OIDCConfigError(
                f"Failed to enable OIDC: HTTP {response.status_code} {response.text[:300]}"
            )
        return response.json() if response.text else {}
    except REQUEST_ERRORS as e:
        raise OIDCConfigError(f"Failed to enable OIDC: {e}")


def disable_oidc(client: Redfish) -> dict:
    """Disable OIDC authentication.

    Args:
        client: Redfish client instance

    Returns:
        Updated OIDC configuration

    Raises:
        OIDCConfigError: If disabling fails
    """
    oidc_path = "/redfish/v1/AccountService/OIDC"
    try:
        response = client.patch(oidc_path, {"Enabled": False})
        if response.status_code >= 400:
            raise OIDCConfigError(
                f"Failed to disable OIDC: HTTP {response.status_code} {response.text[:300]}"
            )
        return response.json() if response.text else {}
    except REQUEST_ERRORS as e:
        raise OIDCConfigError(f"Failed to disable OIDC: {e}")


def configure_role_mapping(client: Redfish, role_mappings: dict[str, str]) -> dict:
    """Configure OIDC group-to-role mapping.

    Args:
        client: Redfish client instance
        role_mappings: Dictionary mapping OIDC group names to CIMC roles
            Example: {"admin_group": "Administrator", "viewer_group": "ReadOnly"}

    Returns:
        Response from the role mapping update

    Raises:
        OIDCConfigError: If configuration fails
    """
    if not role_mappings:
        raise OIDCConfigError("At least one role mapping is required")

    # Note: Role mapping format varies by CIMC version
    # This is a generic implementation that works with most recent versions
    oidc_path = "/redfish/v1/AccountService/OIDC"

    role_map = []
    for group, role in role_mappings.items():
        role_map.append({"Group": group, "Role": role})

    update_dict = {"RoleMappings": role_map}

    try:
        response = client.patch(oidc_path, update_dict)
        if response.status_code >= 400:
            raise OIDCConfigError(
                f"Failed to configure role mappings: HTTP {response.status_code} {response.text[:300]}"
            )
        return response.json() if response.text else {}
    except REQUEST_ERRORS as e:
        raise OIDCConfigError(f"Failed to configure role mappings: {e}")
