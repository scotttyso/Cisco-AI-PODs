#!/usr/bin/env python
"""Change the factory default CIMC / BMC password ('password') to the password stored in the vault, over Redfish.

Only hosts whose ``ucs.factory_default`` is true (the Factory default checkbox on the Claim Targets page) are
changed. The new password comes from the environment variable named by ``ucs.cimc.pass_ref``. Hosts that already
accept the new password are reported as done. Without ``--apply`` the script only reports the plan.

After successfully changing the password, the ``factory_default`` flag is cleared in the inventory.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from shared.lib.redfish import Redfish, RedfishError, endpoints, password  # noqa: E402
from shared.lib.password_validation import validate_cimc_password, CIMCPasswordError  # noqa: E402

FACTORY_PASSWORD = "password"
REDFISH_ROLES = ("ucs-server", "hgx-node")


def accepts(address: str, user: str, secret: str) -> bool:
    try:
        Redfish(address, user, secret, timeout=10).get("/redfish/v1/AccountService/Accounts")
        return True
    except (RedfishError, requests.RequestException, ValueError):
        return False


def clear_factory_default_flag(inventory_dir: Path, name: str) -> None:
    """Clear the factory_default flag for a host in the inventory."""
    host_vars_file = inventory_dir / "host_vars" / f"{name}.yml"
    if not host_vars_file.is_file():
        return
    
    data = yaml.safe_load(host_vars_file.read_text(encoding="utf-8")) or {}
    if isinstance(data.get("ucs"), dict):
        data["ucs"]["factory_default"] = False
        host_vars_file.write_text(
            yaml.safe_dump(data, sort_keys=False, default_flow_style=False),
            encoding="utf-8"
        )


def change(name: str, ucs: dict, inventory_dir: Path, apply: bool) -> str:
    cimc = ucs.get("cimc") or {}
    if not ucs.get("factory_default") or ucs.get("device_role") not in REDFISH_ROLES:
        return "skip: not marked factory default"
    address, user = cimc.get("dhcp_ip") or cimc.get("ip"), cimc.get("user", "admin")
    new = password(ucs)
    try:
        validate_cimc_password(new, username=user)
    except CIMCPasswordError as e:
        return f"failed: {e}"
    if accepts(address, user, new):
        if apply:
            clear_factory_default_flag(inventory_dir, name)
        return "ok: already uses the vault password"
    client = Redfish(address, user, FACTORY_PASSWORD)
    
    # Try to get the account path. Some CMCs (like C8XX) require a password change before allowing account enumeration.
    # For those, try common paths like /redfish/v1/AccountService/Accounts/1 (admin account).
    account_path = None
    try:
        accounts = [client.get(path) for path in client.members("/redfish/v1/AccountService/Accounts")]
        account = next((item for item in accounts if item.get("UserName") == user), None)
        if account:
            account_path = account["@odata.id"]
    except RedfishError as e:
        # If we get a PasswordChangeRequired error, try the standard admin account path
        if "PasswordChangeRequired" in str(e) or user == "admin":
            account_path = "/redfish/v1/AccountService/Accounts/1"
    
    if not account_path:
        return f"failed: no account {user} on {address}"
    print(f"  {name}: {address} {account_path} ({user})", flush=True)
    if not apply:
        return "planned"
    response = client.patch(account_path, {"Password": new})
    if response.status_code >= 400:
        return f"failed: HTTP {response.status_code} {response.text[:300]}"
    success = accepts(address, user, new)
    if success:
        clear_factory_default_flag(inventory_dir, name)
    return "ok: password changed" if success else "failed: the new password is not accepted"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory-dir", type=Path, required=True, help="UI-generated stage inventory directory")
    parser.add_argument("--host", action="append", default=[], help="limit to these inventory hosts")
    parser.add_argument("--apply", action="store_true", help="make the change (default: report only)")
    args = parser.parse_args()
    hosts = {name: ucs for name, ucs in endpoints(args.inventory_dir, REDFISH_ROLES).items()
             if ucs.get("factory_default") and (not args.host or name in args.host)}
    if not hosts:
        print("No targets are marked factory default on the Claim Targets page.")
        return 0
    failures = 0
    print(("Changing" if args.apply else "Planning") + f" factory default passwords for {len(hosts)} hosts", flush=True)
    for name, ucs in hosts.items():
        try:
            result = change(name, ucs, args.inventory_dir, args.apply)
        except (RedfishError, requests.RequestException, KeyError) as error:
            result = f"failed: {error}"
        failures += result.startswith("failed")
        print(f"{name:<28} {result}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
