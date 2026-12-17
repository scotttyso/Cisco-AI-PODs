"""Compute > Intersight > Optics Update: mitigate Cisco Field Notice FN74435 on standalone servers by booting the optics
firmware ISO. The ISO stages the new module firmware by itself; this page selects the servers, mounts and boots the ISO
through the CIMC (the Optics Update actions) and tracks which servers are done."""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import quote

from nicegui import ui

from . import stage_inventory as si
from .custom_pages import card
from .seeds import host_key

FIELD_NOTICE = "https://www.cisco.com/c/en/us/support/docs/field-notices/744/fn74435.html"
# Fixed firmware for each affected module (Field Notice FN74435, "How to Identify Affected Products").
MODULES = (("OSFP-800G-DR8", "3.10 and above"), ("OSFP-800G-DR8P", "3.8 and above"),
           ("OSFPR-800G-DR8", "2.10 and above"), ("OSFP-2X400G-FR4", "3.8 and above"))
STATUS_TEXT = {"mounted": "ISO mounted, server booting", "complete": "Wizard finished", "ejected": "ISO ejected",
               "failed": "Failed", "": "Not started"}
COLUMNS = [
    {"name": "hostname", "label": "Server", "field": "hostname", "align": "left", "sortable": True},
    {"name": "address", "label": "CIMC address", "field": "address", "align": "left"},
    {"name": "status", "label": "Status", "field": "status", "align": "left", "sortable": True},
    {"name": "detail", "label": "Last result", "field": "detail", "align": "left"},
    {"name": "kvm", "label": "KVM", "field": "kvm", "align": "left"},
]

GUIDANCE = f"""
Cisco Field Notice [FN74435]({FIELD_NOTICE}) (impact rating High): on some OSFP / OSFPR 800G optical modules the
transmit power does not come back after a trigger event (a port shut / no shut, loss of signal because the peer was
disabled or rebooted or a fiber was removed, or a link flap). The link stays down until the module is reset or its
firmware is upgraded. The cause is a timer overflow in the module firmware.

**Affected modules and fixed firmware**

| Module | Firmware that fixes it |
| --- | --- |
{chr(10).join(f"| {module} | {version} |" for module, version in MODULES)}

The firmware is staged from the Cisco special-release ISO, an Ubuntu Live image. Booting a server from it runs a wizard
that checks every optic and updates the ones that need it, with no interaction; modules from other vendors or already
at the fixed version are skipped. The wizard ends with **All modules requiring an update activated successfully**,
and the server restarts by itself after 180 seconds unless a key is pressed.
"""

STEPS = """
1. Upload the firmware ISO on the **File Server** page (**Compute > Intersight** servers download it from this server's
   `/os-images/` folder), then select it in **Firmware ISO**.
2. In **Servers**, leave selected the servers that still need the update. Unselect the ones that are already
   mitigated. The list is the standalone servers on **Claim Targets**.
3. Run **Check servers**. It reads each CIMC and tests that the ISO downloads.
4. Run **Mount ISO and boot**. Each selected server gets the ISO as virtual media, a one-time boot from it, and a
   **restart**. Do this only on servers that are not running workloads.
5. Open the KVM (**Open CIMC**, then **Launch vKVM**) on any server to watch the wizard. When a server shows
   **All modules requiring an update activated successfully**, it is done; select it and choose **Mark selected
   complete**.
6. Run **Eject ISO and clear boot override** for the completed servers. The one-time boot is already used, so the
   server restarts into its operating system.
"""


def servers(rows: list[dict], registration: dict | None = None) -> list[dict]:
    """The standalone servers on Claim Targets: id, host name, and CIMC address."""
    found = []
    for target in si.registration_targets(rows, registration or {}):
        if target.get("role") != "ucs-server":
            continue
        address = str(target.get("static_ip") or target.get("address") or "").strip()
        found.append({"id": host_key(target["hostname"]), "hostname": target["hostname"], "address": address,
                      "kvm": f"https://{address}/" if address else ""})
    return found


def image_files(media_dir: Path) -> list[str]:
    try:
        return sorted((path.name for path in Path(media_dir).iterdir()
                       if path.is_file() and not path.name.startswith(".") and path.suffix.lower() == ".iso"),
                      key=str.casefold)
    except OSError:
        return []


def image_url(base: str, name: str) -> str:
    base = (base or "").strip().rstrip("/")
    return f"{base}/{quote(name)}" if base and name else ""


def status_path(output_dir: Path) -> Path:
    return Path(output_dir) / "optics" / "status.json"


def load_status(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    hosts = data.get("hosts") if isinstance(data, dict) else None
    return {str(key): value for key, value in (hosts or {}).items() if isinstance(value, dict)}


def mark(path: Path, hosts: list[str], status: str, message: str = "") -> None:
    data = load_status(path)
    for host in hosts:
        data[host] = {"status": status, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "message": message}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"hosts": data}, indent=2), encoding="utf-8")


def table_rows(found: list[dict], status: dict[str, dict]) -> list[dict]:
    rows = []
    for server in found:
        entry = status.get(server["id"]) or {}
        rows.append({**server, "status": STATUS_TEXT.get(entry.get("status", ""), entry.get("status", "")),
                     "detail": f"{entry.get('time', '')} {entry.get('message', '')}".strip()})
    return rows


def selected_servers(state: dict, found: list[dict]) -> list[str]:
    """The saved selection, or every server on a page that has not been used yet."""
    ids = [server["id"] for server in found]
    saved = state.get("servers")
    return [item for item in saved if item in ids] if isinstance(saved, list) else ids


def optics_form(handle) -> None:
    context = handle.context
    state = handle.state()
    path = status_path(context.output_dir)

    def persist() -> None:
        handle.save_state({"servers": [row["id"] for row in table.selected], "image": image.value or "",
                           "image_base_url": (base.value or "").strip()})

    with card("Field Notice FN74435", "Why the optics need a firmware update and what the update does.", icon="warning"):
        ui.markdown(GUIDANCE)
    with card("Procedure", icon="checklist"):
        ui.markdown(STEPS)

    with card("Firmware ISO", "Upload the ISO on the File Server page. It is mounted from this server over HTTPS.",
              icon="album"):
        files = image_files(context.media_dir)
        saved = state.get("image")
        image = ui.select(files, value=saved if saved in files else (files[0] if len(files) == 1 else None),
                          label="Firmware ISO").props("outlined dense").classes("w-full")
        if not files:
            ui.label("No .iso file in the File Server folder yet. Upload the optics firmware ISO there first.").classes(
                "text-warning text-sm")
        base = ui.input("Address the servers use to download it", value=state.get("image_base_url") or context.media_url,
                        placeholder="https://<this server>/os-images").props("outlined dense").classes("w-full")
        url_label = ui.label().classes("muted text-xs break-all")

        def show_url() -> None:
            url_label.set_text(f"Mount URL: {image_url(base.value, image.value)}" if image.value else "")
            persist()

        image.on_value_change(show_url)
        base.on("blur", lambda _event: show_url())

    found = servers(context.store.inventory(), handle.state("intersight-registration"))
    with card("Servers", "Standalone servers from Claim Targets. Unselect the servers that are already mitigated.",
              icon="dns"):
        table = ui.table(columns=COLUMNS, rows=table_rows(found, load_status(path)), row_key="id",
                         selection="multiple").props("dense flat").classes("w-full")
        link = '<q-td :props="props"><a v-if="props.row.kvm" :href="props.row.kvm" target="_blank" rel="noopener">Open CIMC</a></q-td>'
        table.add_slot("body-cell-kvm", link)
        chosen = set(selected_servers(state, found))
        table.selected = [row for row in table.rows if row["id"] in chosen]
        table.on("selection", lambda _event: persist())
        if not found:
            ui.label("No standalone servers. Add inventory rows with the UCS server role and review Claim Targets.").classes(
                "muted text-sm")

        def refresh() -> None:
            keep = {row["id"] for row in table.selected}
            table.rows = table_rows(found, load_status(path))
            table.selected = [row for row in table.rows if row["id"] in keep]
            table.update()

        def finish(status: str, message: str) -> None:
            hosts = [row["id"] for row in table.selected]
            if not hosts:
                ui.notify("Select the servers first", type="warning")
                return
            mark(path, hosts, status, message)
            refresh()

        with ui.row().classes("items-center gap-3"):
            ui.button("Mark selected complete", icon="task_alt",
                      on_click=lambda: finish("complete", "Marked complete by the user")).props("outline dense")
            ui.button("Reset status", icon="restart_alt", on_click=lambda: finish("", "")).props("flat dense")
            ui.button("Refresh", icon="refresh", on_click=refresh).props("flat dense")
        ui.timer(10, refresh)
    show_url()
