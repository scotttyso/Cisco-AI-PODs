# Cisco AI-PODs Release v0.1.56

**Release Date:** December 1, 2026

## Overview

This release enhances password management and authentication capabilities for CIMC/BMC systems with comprehensive password validation, multi-user support, and corporate sign-in (OIDC) integration.

## Key Features

### 1. CIMC Password Validation Module (`password_validation.py`)

A new, standards-compliant password validation module that enforces Cisco CIMC security policies:

**Requirements:**
- **Length:** 8-20 characters (default; configurable to 127 for non-IPMI users)
- **Character Categories:** At least 3 of 4 required:
  - Uppercase letters (A-Z)
  - Lowercase letters (a-z)
  - Digits (0-9)
  - Special characters (!@#$%^&*-_+=)
- **Additional Rules:**
  - Cannot contain the username
  - Configurable minimum and maximum length

**Usage:**
```python
from shared.lib.password_validation import validate_cimc_password, CIMCPasswordError

try:
    validate_cimc_password("MyPass123!", username="admin")
    print("Password is valid")
except CIMCPasswordError as e:
    print(f"Password validation failed: {e}")
```

### 2. Bulk Factory Default Flag Button (Web UI)

Enhanced the Targets page in the Intersight Claim Targets section with a new "Set factory default" button that allows bulk selection of multiple CIMC/BMC devices to mark with the factory default flag.

**Features:**
- Select multiple Redfish targets (UCS servers and HGX nodes) at once
- Dialog-based multi-select interface
- Automatic target_table refresh after bulk update
- Prevents selecting non-Redfish device types

### 3. Local User Management (`user_management.py`)

New module for managing local user accounts on CIMC/BMC systems via Redfish API:

**Supported Operations:**
- `create_user()` - Create new local user accounts
- `update_user()` - Update existing user passwords, roles, and enabled status
- `delete_user()` - Remove user accounts
- `list_users()` - List all users on the device
- `get_user()` - Retrieve specific user by username

**Example:**
```python
from shared.lib.user_management import create_user

client = Redfish("10.0.0.1", "admin", "password")
create_user(client, "automation", "NewPass123!", role="Administrator")
```

### 4. OIDC Corporate Sign-In (`oidc_config.py`)

New module for configuring OpenID Connect (OIDC) on CIMC/BMC systems for corporate authentication:

**Supported Operations:**
- `configure_oidc()` - Configure OIDC provider settings
- `get_oidc_config()` - Retrieve current OIDC configuration
- `enable_oidc()` / `disable_oidc()` - Enable/disable OIDC authentication
- `configure_role_mapping()` - Map OIDC groups to CIMC roles

**Configuration Parameters:**
- `issuer_uri` - OIDC provider issuer URI
- `client_id` - OIDC client ID
- `client_secret` - OIDC client secret
- `username_attribute` - OIDC attribute for username mapping
- `group_claim` - OIDC attribute containing group membership

**Example:**
```python
from shared.lib.oidc_config import configure_oidc

oidc_config = {
    "issuer_uri": "https://idp.example.com",
    "client_id": "cimc-client",
    "client_secret": "secret123",
    "username_attribute": "preferred_username",
    "group_claim": "groups"
}
configure_oidc(client, oidc_config)
```

### 5. CIMC Local User Ansible Module (`cimc_local_user.py`)

New Ansible module for orchestrating user management and OIDC configuration:

**Features:**
- Create, update, and delete local user accounts
- Configure OIDC for corporate authentication
- Support for user roles (Administrator, ReadOnly, User)
- Enable/disable user accounts
- Role-to-group mapping for OIDC

**Playbook Example:**
```yaml
- name: Configure CIMC authentication
  cimc_local_user:
    hostname: 10.0.0.1
    username: admin
    password: "{{ vault_cimc_password }}"
    state: present
    user: corp-automation
    user_password: "{{ vault_automation_password }}"
    role: Administrator
    enabled: yes

- name: Configure OIDC
  cimc_local_user:
    hostname: 10.0.0.1
    username: admin
    password: "{{ vault_cimc_password }}"
    oidc_config:
      issuer_uri: https://idp.company.com
      client_id: cisco-cimc
      client_secret: "{{ vault_oidc_secret }}"
      username_attribute: preferred_username
      group_claim: groups
    oidc_enabled: yes
```

## Bug Fixes

### Fixed CIMC Password Validation

- **Issue:** The `set_initial_password.py` script was rejecting valid CIMC passwords with a minimum length requirement of 12 characters
- **Root Cause:** Cisco CIMC actually requires a minimum of 8 characters, not 12
- **Fix:** Updated the script to use the new password validation module with correct Cisco CIMC parameters
- **Impact:** Factory default password changes now work with 8+ character passwords that meet Cisco's requirements

### Updated Password Constants

- Corrected `CIMC_PASSWORD_MIN = 8` (was incorrectly using `UCS_PASSWORD_MIN = 8` with comments suggesting 12)
- Updated all password minimum length references in `stage_inventory.py`
- Consistent password validation across all CIMC/BMC management workflows

## Breaking Changes

None. The changes are backward-compatible with existing deployments.

## Migration Notes

### For Existing Deployments

1. **Password Validation:** If you have passwords stored in your vault that are between 8-11 characters and meet the 3-of-4 category requirement, they will now be accepted (previously rejected)

2. **Factory Default Passwords:** You can now use the new bulk flag feature instead of editing each device individually on the Targets page

3. **OIDC Integration:** New optional feature; existing local authentication methods continue to work

### For New Deployments

No special migration needed. The new features are automatically available.

## Testing

**Included Test Coverage:**
- 22 comprehensive password validation tests in `tests/test_password_validation.py`
- Tests cover:
  - Valid passwords with all 3-4 character category combinations
  - Minimum and maximum length enforcement
  - Username substring detection
  - Edge cases and boundary conditions

**Run Tests:**
```bash
cd /home/tyscott/scotttyso/Cisco-AI-PODs
python -m pytest tests/test_password_validation.py -v
```

## Files Changed

### New Files
- `plugins/module_utils/shared/lib/password_validation.py` - Password validation module
- `plugins/module_utils/shared/lib/user_management.py` - Local user management
- `plugins/module_utils/shared/lib/oidc_config.py` - OIDC configuration
- `roles/intersight_ucs_provision/library/cimc_local_user.py` - Ansible module
- `tests/test_password_validation.py` - Comprehensive password validation tests
- `changelogs/fragments/v0.1.56.yml` - Changelog entry

### Modified Files
- `05-mgmt-nodes-ucs/automation/scripts/set_initial_password.py` - Updated to use new password validation
- `scripts/aipod_webui/stage_inventory.py` - Corrected password minimum lengths
- `scripts/aipod_webui/custom_pages.py` - Added bulk factory default button UI

## Documentation

- Password validation requirements documented in module docstrings
- Ansible module fully documented with examples
- Usage examples provided for all public APIs
- Security best practices documented inline

## Security Considerations

1. **Password Validation:** Enforces Cisco CIMC security policies to prevent weak passwords
2. **OIDC Support:** Enables corporate authentication without storing passwords in CIMC
3. **Multi-User Support:** Allows creation of separate admin and automation accounts
4. **Redfish API:** All operations use standard Redfish API over HTTPS

## Known Limitations

1. **Firmware Compatibility:** OIDC configuration endpoints may vary by CIMC firmware version; verify compatibility with your specific CIMC/BMC firmware
2. **Role Availability:** Available roles depend on CIMC firmware version and licensing
3. **Certificate Validation:** Default configuration does not verify SSL certificates for HTTPS connections (can be enabled with `verify_ssl: true`)

## Upgrading

No special upgrade steps required. This is a minor version release with additive features.

## Feedback and Support

For issues, questions, or feature requests, please file an issue on GitHub:
- Repository: `scotttyso/Cisco-AI-PODs`
- Use labels: `password-validation`, `cimc`, `oidc`, `multi-user`

## Contributors

- Cisco AI-PODs Development Team
- Copilot AI Assistant

---

**Previous Release:** [v0.1.55 Release Notes](./RELEASE_v0.1.55.md)
