#!/usr/bin/env python
"""Mitigate Cisco Field Notice FN74435 on standalone UCS servers by booting the optics firmware ISO.

``check`` reads each server's CIMC (model, power state, virtual media) and tests that the ISO URL answers.
``mount`` inserts the ISO as CIMC virtual media over HTTPS, sets a one-time boot from it, and restarts the server; the
Ubuntu Live image then stages the optics firmware by itself. ``eject`` removes the ISO and clears the boot override once
the wizard has finished. The result of every server is written to ``--status-file`` for the Optics Update page.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from shared.lib.redfish import Redfish, RedfishError, endpoints, password  # noqa: E402

ROLES = ("ucs-server",)
BOOT_ONCE_CD = {"Boot": {"BootSourceOverrideTarget": "Cd", "BootSourceOverrideEnabled": "Once",
                         "BootSourceOverrideMode": "UEFI"}}
BOOT_DISABLED = {"Boot": {"BootSourceOverrideEnabled": "Disabled"}}


def post(client: Redfish, path: str, body: dict | None = None) -> requests.Response:
    response = client.session.post(client.base + path, json=body or {}, timeout=client.timeout)
    if response.status_code >= 400:
        raise RedfishError(f"POST {path}: HTTP {response.status_code} {response.text[:200]}")
    return response


def patch(client: Redfish, path: str, body: dict) -> None:
    response = client.patch(path, body)
    if response.status_code >= 400:
        raise RedfishError(f"PATCH {path}: HTTP {response.status_code} {response.text[:200]}")


def system_path(client: Redfish) -> str:
    systems = client.members("/redfish/v1/Systems")
    if not systems:
        raise RedfishError("no Redfish system found")
    return systems[0]


def cd_slot(client: Redfish) -> tuple[str, dict]:
    """The virtual media slot that accepts a CD / DVD image."""
    for path in client.members(client.manager() + "/VirtualMedia"):
        slot = client.get(path)
        if {"CD", "DVD"} & set(slot.get("MediaTypes") or []):
            return path, slot
    raise RedfishError("no CD/DVD virtual media slot found")


def eject_media(client: Redfish) -> bool:
    """Eject whatever the slot holds (CIMC refuses a new image while the old URL is still set)."""
    _path, slot = cd_slot(client)
    if not slot.get("Inserted") and not slot.get("Image"):
        return False
    post(client, slot["Actions"]["#VirtualMedia.EjectMedia"]["target"])
    return True


def insert_media(client: Redfish, url: str, timeout: int = 120, interval: int = 5, sleep=time.sleep) -> None:
    eject_media(client)
    path, slot = cd_slot(client)
    body = {"Image": url, "WriteProtected": True, "TransferProtocolType": urlsplit(url).scheme.upper(),
            "TransferMethod": "Stream", "Inserted": True}
    post(client, slot["Actions"]["#VirtualMedia.InsertMedia"]["target"], body)
    deadline = time.monotonic() + timeout
    while True:
        slot = client.get(path)
        health = (slot.get("Status") or {}).get("Health")
        if slot.get("Inserted") and health in (None, "OK"):
            return
        if health not in (None, "OK"):
            raise RedfishError(f"the CIMC could not mount {url}: health {health}; check that the file is readable "
                               "by the web server and reachable from the CIMC")
        if time.monotonic() >= deadline:
            raise RedfishError(f"the ISO was not mounted after {timeout} seconds")
        sleep(interval)


def boot_from_iso(client: Redfish) -> str:
    """One-time boot from the virtual CD, then start or restart the server; returns the action taken."""
    system = system_path(client)
    patch(client, system, BOOT_ONCE_CD)
    action = "On" if client.get(system).get("PowerState") == "Off" else "ForceRestart"
    post(client, system + "/Actions/ComputerSystem.Reset", {"ResetType": action})
    return action


def clear_boot_override(client: Redfish) -> None:
    patch(client, system_path(client), BOOT_DISABLED)


def head_request(url: str) -> str:
    """What this server gets when it asks for the ISO, which is also what the CIMC will see."""
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.head(url, verify=False, timeout=15, allow_redirects=True)
    except requests.RequestException as error:
        return f"not reachable from this server ({error.__class__.__name__})"
    size = response.headers.get("Content-Length")
    note = f", {int(size) / 1024 ** 3:.2f} GB" if size and size.isdigit() else ""
    return f"HTTP {response.status_code}{note}"


def summary(client: Redfish) -> dict:
    system = client.get(system_path(client))
    _path, slot = cd_slot(client)
    return {"model": system.get("Model"), "serial": system.get("SerialNumber"), "power": system.get("PowerState"),
            "inserted": bool(slot.get("Inserted")), "image": slot.get("Image") or ""}


def record(status_file: Path | None, host: str, status: str, message: str = "") -> None:
    if not status_file:
        return
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    hosts = data.get("hosts") if isinstance(data.get("hosts"), dict) else {}
    hosts[host] = {"status": status, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "message": message}
    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps({"hosts": hosts}, indent=2), encoding="utf-8")


def run(command: str, client: Redfish, url: str) -> tuple[str, str]:
    """(status, message) for one server."""
    if command == "check":
        details = summary(client)
        text = ", ".join(f"{key}={value}" for key, value in details.items() if value not in ("", None, False))
        return "checked", text
    if command == "mount":
        insert_media(client, url)
        action = boot_from_iso(client)
        return "mounted", f"ISO mounted; one-time boot set; server {'powered on' if action == 'On' else 'restarted'}"
    ejected = eject_media(client)
    clear_boot_override(client)
    return "ejected", "ISO ejected and boot override cleared" if ejected else "no ISO was mounted; boot override cleared"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "mount", "eject"))
    parser.add_argument("--inventory-dir", type=Path, required=True)
    parser.add_argument("--host", action="append", default=[], help="inventory host key; repeat for each server")
    parser.add_argument("--image-url", default="")
    parser.add_argument("--status-file", type=Path)
    args = parser.parse_args()
    if args.command != "eject" and not args.image_url.startswith(("https://", "http://")):
        print("The firmware ISO URL is required (https://<this server>/os-images/<file>.iso).")
        return 2
    hosts = {name: ucs for name, ucs in endpoints(args.inventory_dir, ROLES).items()
             if not args.host or name in args.host}
    missing = sorted(set(args.host) - set(hosts))
    for name in missing:
        print(f"{name:<28} is not a standalone server in the inventory", flush=True)
    if not hosts:
        print("No standalone servers selected. Select servers on the Optics Update page.")
        return 1
    if args.command in ("check", "mount"):
        print(f"ISO {args.image_url}\n    from this server: {head_request(args.image_url)}\n", flush=True)
    failures = len(missing)
    for name, ucs in hosts.items():
        cimc = ucs.get("cimc") or {}
        try:
            client = Redfish(cimc["ip"], cimc.get("user", "admin"), password(ucs))
            status, message = run(args.command, client, args.image_url)
        except (RedfishError, requests.RequestException, KeyError, ValueError) as error:
            failures += 1
            status, message = "failed", str(error)
        print(f"{name:<28} {status}: {message}", flush=True)
        if args.command != "check" or status == "failed":
            record(args.status_file, name, status, message)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
