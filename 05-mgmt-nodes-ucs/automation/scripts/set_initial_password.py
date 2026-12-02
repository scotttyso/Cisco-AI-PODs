#!/usr/bin/env python
"""Change the factory default CIMC / BMC password ('password') to the password stored in the vault, over Redfish.

Only hosts whose ``ucs.factory_default`` is true (the Factory default checkbox on the Claim Targets page) are
changed. The new password comes from the environment variable named by ``ucs.cimc.pass_ref``. Hosts that already
accept the new password are reported as done. Without ``--apply`` the script only reports the plan.

After a password is changed (or already accepted) with ``--apply``, the host is listed in
``<inventory-dir>/factory_default_done.json`` so the Claim Targets page clears its Factory default flag.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from shared.lib.redfish import Redfish, RedfishError, endpoints, password  # noqa: E402
from shared.lib.password_validation import validate_cimc_password, CIMCPasswordError  # noqa: E402

FACTORY_PASSWORD = "password"
REDFISH_ROLES = ("ucs-server", "hgx-node")
RESULTS_FILE = "factory_default_done.json"


def accepts(address: str, user: str, secret: str) -> bool:
    try:
        Redfish(address, user, secret, timeout=10).get("/redfish/v1/AccountService/Accounts")
        return True
    except (RedfishError, requests.RequestException, ValueError):
        return False


def record_done(inventory_dir: Path, names: list[str]) -> None:
    """Add hosts to the results file the UI reads (replaced atomically so it never sees a partial file)."""
    path = inventory_dir / RESULTS_FILE
    try:
        known = json.loads(path.read_text(encoding="utf-8")).get("hosts", [])
    except (OSError, ValueError, AttributeError):
        known = []
    descriptor, temporary = tempfile.mkstemp(prefix=f".{RESULTS_FILE}.", dir=inventory_dir)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"hosts": sorted({*known, *names})}, stream)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def change(name: str, ucs: dict, apply: bool) -> str:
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
        return "ok: already uses the vault password"
    client = Redfish(address, user, FACTORY_PASSWORD)
    account_path = None
    try:
        accounts = [client.get(path) for path in client.members("/redfish/v1/AccountService/Accounts")]
        account = next((item for item in accounts if item.get("UserName") == user), None)
        if account:
            account_path = account["@odata.id"]
    except RedfishError as error:
        # A server with the factory password answers every request with 403 PasswordChangeRequired until account 1
        # (admin) is patched, so the account list cannot be read.
        if "HTTP 403" in str(error) and user == "admin":
            account_path = "/redfish/v1/AccountService/Accounts/1"
        else:
            raise
    if not account_path:
        return f"failed: no account {user} on {address}"
    print(f"  {name}: {address} {account_path} ({user})", flush=True)
    if not apply:
        return "planned"
    response = client.patch(account_path, {"Password": new})
    if response.status_code >= 400:
        return f"failed: HTTP {response.status_code} {response.text[:300]}"
    return "ok: password changed" if accepts(address, user, new) else "failed: the new password is not accepted"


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
    failures, done = 0, []
    print(("Changing" if args.apply else "Planning") + f" factory default passwords for {len(hosts)} hosts", flush=True)
    for name, ucs in hosts.items():
        try:
            result = change(name, ucs, args.apply)
        except (RedfishError, requests.RequestException, KeyError) as error:
            result = f"failed: {error}"
        failures += result.startswith("failed")
        if args.apply and result.startswith("ok"):
            done.append(name)
        print(f"{name:<28} {result}", flush=True)
    if done:
        record_done(args.inventory_dir, done)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
