"""Page-specific forms that sit above the YAML workbench: settings that are not in the schema, guided editors that
write into the YAML, key and CSR generation, and summaries of data collected by the automation."""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
from pathlib import Path

from nicegui import run, ui

from . import intersight_policies, ocp_access, seeds, ssh_keys
from .panels import CredentialsPanel, write_text
from .vault import VaultError

OPERATORS = {
    "aap": "Ansible Automation Platform",
    "cert-manager-operator": "cert-manager Operator",
    "cisco-intersight": "Cisco Intersight Operator",
    "external-secrets-operator": "External Secrets Operator",
    "openshift-cnv": "OpenShift Virtualization",
    "openshift-nfd": "Node Feature Discovery",
    "openshift-nmstate": "Kubernetes NMState",
    "openshift-sriov-network-operator": "SR-IOV Network Operator",
    "redhat-ods-operator": "Red Hat OpenShift AI",
}
NVIDIA_OPERATORS = {
    "nvidia-gpu-operator": "NVIDIA GPU Operator",
    "nvidia-network-operator": "NVIDIA Network Operator",
    "nvidia-nim-operator": "NVIDIA NIM Operator",
}
MAC_VLAN_COUNT = 8

# Zone and pointer-record options written into a generated Active Directory DNS provider
AD_ZONE_DEFAULTS = {
    "create_ptr_records": True,
    "create_zones": True,
    "reverse_zone_prefix": 24,
    "zone_replication_scope": "Domain",
}
# Route host for the gitea-with-admin instance in the gitea-operator namespace; the
# instance creates one user named lab-user (roles/openshift_gitea/templates/instance.yaml.j2).
GITEA_URL_PREFIX = "https://gitea-with-admin-gitea-operator.apps."
GITEA_USER = "lab-user"
GITEA_REPOSITORY = "openshift-gitops-repo"
EXAMPLE_GITOPS_DIRECTORY = "/home/user/my_repos/openshift-gitops-repo"


def gitops_directory(context) -> Path:
    """Default working copy of the GitOps repository, inside the environment folder (not committed)."""
    return context.output_dir / "gitops-repo"


def gitea_repo_url(cluster: str | None, domain: str | None) -> str:
    if not cluster or not domain:
        return ""
    return f"{GITEA_URL_PREFIX}{cluster}.{domain}/{GITEA_USER}/{GITEA_REPOSITORY}.git"


def card(title: str, subtitle: str = "", icon: str = "tune", value: bool = True):
    """Collapsible page section; returns its body column (usable as a context manager)."""
    with ui.expansion(title, icon=icon, value=value).classes("w-full env-card page-section"):
        body = ui.column().classes("w-full gap-3 p-4")
    if subtitle:
        with body:
            ui.label(subtitle).classes("muted text-sm")
    return body


def default_nd_url(cluster: dict) -> str:
    for node in cluster.get("nodes") or []:
        if isinstance(node, dict) and node.get("role") == "bootstrap" and (node.get("mgmt") or {}).get("ip"):
            return f"https://{node['mgmt']['ip']}"
    return ""


# ------------------------------------------------------------------------------------------------------- Network

def nd_access_form(handle) -> None:
    """URL, username, and admin password every Nexus Dashboard page uses, whether or not this page deploys the cluster."""
    from .pages import ND_ADMIN, nd_access

    url_value, user_value = nd_access(handle.context)
    with card("Nexus Dashboard access", "Required even when the cluster already exists and is not deployed from here: "
              "the backend, frontend, and management fabric pages and the post-checks connect with these settings.",
              icon="link"):
        with ui.row().classes("w-full gap-3 items-start"):
            url = ui.input("Nexus Dashboard URL", value=url_value, placeholder="https://nd.example.com",
                           validation={"Required": lambda value: bool((value or "").strip()),
                                       "Use https://": lambda value: not value or value.startswith(("https://", "http://"))}
                           ).props("outlined dense").classes("grow")
            user = ui.input("Username", value=user_value,
                            validation={"Required": lambda value: bool((value or "").strip())}
                            ).props("outlined dense").style("width:200px")

            def save() -> None:
                if not url.validate() or not user.validate():
                    ui.notify("Enter the Nexus Dashboard URL and username", type="warning")
                    return
                handle.save_state({"nd_url": url.value.strip().rstrip("/"), "nd_username": user.value.strip()})
                ui.notify("Nexus Dashboard access saved", type="positive")

            ui.button("Save", icon="save", on_click=save).props("outline")
        ui.label("Defaults to the bootstrap node management address in the cluster file.").classes("muted text-xs")
        CredentialsPanel(handle.context, lambda: [ND_ADMIN], embedded=True, on_change=handle.refresh_credentials)


SWITCH_COLUMNS = [
    {"name": "hostname", "label": "Hostname", "field": "hostname", "align": "left", "sortable": True},
    {"name": "ip", "label": "Management address", "field": "ip", "align": "left"},
    {"name": "model", "label": "Model", "field": "model", "align": "left"},
    {"name": "serialNumber", "label": "Serial number", "field": "serialNumber", "align": "left"},
    {"name": "switchRole", "label": "Role", "field": "switchRole", "align": "left"},
    {"name": "softwareVersion", "label": "NX-OS version", "field": "softwareVersion", "align": "left"},
    {"name": "source", "label": "Source", "field": "source", "align": "left"},
    {"name": "actions", "label": "", "field": "id", "align": "right"},
]
PORT_COLUMNS = [
    {"name": "name", "label": "Interface", "field": "name", "align": "left"},
    {"name": "transceiver", "label": "Optic", "field": "transceiver", "align": "left"},
    {"name": "state", "label": "State", "field": "state", "align": "left"},
    {"name": "speed", "label": "Speed", "field": "speed", "align": "left"},
    {"name": "neighbor", "label": "LLDP neighbor", "field": "neighbor", "align": "left"},
    {"name": "role", "label": "Port role", "field": "role", "align": "left"},
]
SWITCH_ROLE_OPTIONS = {"": "(auto)", "leaf": "Leaf", "spine": "Spine", "border": "Border", "controller": "Controller"}


def fabric_form(handle) -> None:
    """Fabric pages: the switches that make up the fabric's YAML and the port roles from port discovery."""
    import json

    from .pages import fabric_report

    context = handle.context
    kind = handle.spec.key.removesuffix("-fabric")
    rows = context.store.inventory()
    model = {"switches": seeds.fabric_switches(rows, handle.state(), kind)}

    async def apply_yaml(message: str) -> None:
        if handle.workbench:
            await handle.workbench.reseed()
        ui.notify(message, type="positive")

    async def persist(message: str) -> None:
        handle.save_state({"switches": model["switches"]})
        switch_table.refresh()
        await apply_yaml(message)

    def edit(switch: dict | None) -> None:
        current = dict(switch or {"hostname": "", "ip": "", "model": "", "serialNumber": "", "switchRole": "",
                                  "softwareVersion": "", "source": "added"})
        with ui.dialog() as dialog, ui.card().style("min-width:560px"):
            ui.label("Edit switch" if switch else "Add switch").classes("text-lg font-medium")
            with ui.element("div").classes("services-grid w-full"):
                hostname = ui.input("Hostname", value=current["hostname"]).props("outlined dense")
                address = ui.input("Management address", value=current.get("ip", "")).props("outlined dense")
                pid = ui.input("Model", value=current.get("model", ""), placeholder="N9K-C9364D-GX2A").props(
                    "outlined dense")
                serial = ui.input("Serial number", value=current.get("serialNumber", "")).props("outlined dense")
                role = ui.select(SWITCH_ROLE_OPTIONS, value=current.get("switchRole") or "", label="Role").props(
                    "outlined dense")
                version = ui.input("NX-OS version", value=current.get("softwareVersion", ""),
                                   placeholder="10.4(5)").props("outlined dense")
            ui.label("POAP claims match the serial number; the management address and hostname are assigned "
                     "during the claim.").classes("muted text-xs")

            async def apply() -> None:
                name = (hostname.value or "").strip()
                if not name or not (address.value or "").strip():
                    ui.notify("Hostname and management address are required", type="negative")
                    return
                key = seeds.host_key(name)
                if any(item.get("id") == key and item is not switch for item in model["switches"]):
                    ui.notify(f"{name} is already in the list", type="negative")
                    return
                values = {"id": key, "hostname": name, "ip": address.value.strip(), "model": (pid.value or "").strip(),
                          "serialNumber": (serial.value or "").strip(), "switchRole": role.value or "",
                          "softwareVersion": (version.value or "").strip(), "source": current.get("source", "added")}
                if switch is None:
                    model["switches"].append(values)
                else:
                    switch.clear()
                    switch.update(values)
                dialog.close()
                await persist(f"Saved {name}")

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", icon="save", on_click=apply)
        dialog.open()

    def find(key: str) -> dict | None:
        return next((item for item in model["switches"] if item.get("id") == key), None)

    async def remove(key: str) -> None:
        model["switches"][:] = [item for item in model["switches"] if item.get("id") != key]
        await persist("Switch removed")

    async def add_missing() -> None:
        present = {item.get("id") for item in model["switches"]}
        missing = [item for item in seeds.inventory_switches(rows, kind) if item["id"] not in present]
        if not missing:
            ui.notify("Every inventory switch for this fabric is already in the list", type="info")
            return
        model["switches"].extend(missing)
        await persist(f"Added {len(missing)} switches from the initial inventory")

    role_name = next((role for role, name in seeds.SWITCH_ROLES.items() if name == kind), kind)
    with card("Switches", f"The YAML switches list. Starts from the initial inventory rows with the "
              f"{seeds.ROLES.get(role_name, role_name)} role; add switches that are not in the inventory "
              "here. Changes are applied to the YAML below (Save the file to keep them).", icon="dns"):
        @ui.refreshable
        def switch_table() -> None:
            table = ui.table(columns=SWITCH_COLUMNS, rows=model["switches"], row_key="id").props(
                "flat bordered dense").classes("w-full")
            table.add_slot("body-cell-actions", """
                <q-td :props="props" auto-width>
                  <q-btn flat round dense icon="edit" @click="$parent.$emit('edit', props.row.id)" />
                  <q-btn flat round dense icon="delete" color="negative" @click="$parent.$emit('remove', props.row.id)" />
                </q-td>""")
            table.on("edit", lambda event: edit(find(event.args)))
            table.on("remove", lambda event: remove(event.args))
            if not model["switches"]:
                ui.label("No switches. Add one, or give inventory rows this fabric's switch role.").classes(
                    "text-warning")

        switch_table()
        with ui.row().classes("w-full gap-2"):
            ui.button("Add switch", icon="add", on_click=lambda: edit(None))
            ui.button("Add missing from inventory", icon="playlist_add", on_click=add_missing).props("outline")

    # ------------------------------------------------------------------ ports
    report_path = fabric_report(context, kind)
    ports = {"rows": []}

    def load_ports() -> None:
        try:
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
        except (OSError, ValueError):
            report = {}
        current = {}
        for data in handle.models():
            for fabric in ((data.get("nexus_dashboard") or {}).get("fabrics") or []):
                for switch in fabric.get("switches") or [] if isinstance(fabric, dict) else []:
                    if isinstance(switch, dict) and switch.get("hostname"):
                        current[switch["hostname"]] = switch
        ports["rows"] = seeds.port_rows(report, model["switches"], handle.state().get("ports") or {}, current)
        ports["generated"] = report.get("generated", "")

    def set_role(args: dict) -> None:
        for row in ports["rows"]:
            if row["id"] == args.get("id"):
                row["role"] = args.get("role")

    async def save_ports() -> None:
        handle.save_state({"ports": seeds.port_assignments(ports["rows"])})
        await apply_yaml("Port roles applied to fabricLinkInterfaces / hostInterfaces")

    with card("Ports", "Run Discover ports to list the interfaces with optics installed and their LLDP neighbors. "
                       "Fabric ports are switch-to-switch links (listed under fabricLinkInterfaces and checked by "
                       "the cabling report); host ports get the host trunk policy from Apply port roles.",
              icon="settings_input_hdmi", value=False):
        @ui.refreshable
        def port_table() -> None:
            load_ports()
            if not ports["rows"]:
                ui.label("No port report yet. Claim or add the switches, then run Discover ports below.").classes(
                    "muted")
                return
            ui.label(f"Report {report_path.name}, generated {ports['generated'] or 'unknown'}. Roles default to "
                     "the YAML, else fabric when the LLDP neighbor is a switch in this list, host for any other "
                     "neighbor.").classes("muted text-xs")
            for hostname in dict.fromkeys(row["switch"] for row in ports["rows"]):
                with ui.expansion(hostname, icon="lan").classes("w-full"):
                    table = ui.table(columns=PORT_COLUMNS, row_key="id", pagination=0,
                                     rows=[row for row in ports["rows"] if row["switch"] == hostname]).props(
                        "flat bordered dense").classes("w-full")
                    table.add_slot("body-cell-role", """
                        <q-td :props="props">
                          <q-btn-toggle dense unelevated no-caps size="sm" toggle-color="primary"
                            :model-value="props.row.role"
                            :options="[{label: 'Fabric', value: 'fabric'}, {label: 'Host', value: 'host'},
                                       {label: 'Unused', value: 'unused'}]"
                            @update:model-value="value => { props.row.role = value;
                              $parent.$emit('role', {id: props.row.id, role: value}) }" />
                        </q-td>""")
                    table.on("role", lambda event: set_role(event.args))

        port_table()
        with ui.row().classes("w-full gap-2"):
            ui.button("Apply port roles to YAML", icon="playlist_add_check", on_click=save_ports)
            ui.button("Reload report", icon="refresh", on_click=port_table.refresh).props("outline")


# ------------------------------------------------------------------------------------------------------- Compute

TARGET_COLUMNS = [
    {"name": "hostname", "label": "Hostname", "field": "hostname", "align": "left", "sortable": True},
    {"name": "role", "label": "Role", "field": "role_label", "align": "left"},
    {"name": "address", "label": "DHCP address", "field": "address", "align": "left"},
    {"name": "static_ip", "label": "Static address", "field": "static_ip", "align": "left"},
    {"name": "netmask", "label": "Netmask", "field": "netmask", "align": "left"},
    {"name": "gateway", "label": "Gateway", "field": "gateway", "align": "left"},
    {"name": "credentials", "label": "Credentials", "field": "credentials", "align": "left"},
    {"name": "actions", "label": "", "field": "id", "align": "right"},
]


def registration_form(handle) -> None:
    """Claim Targets: Intersight account, default device credentials, and the editable list of targets to claim."""
    from .pages import INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY
    from .panels import secret
    from . import stage_inventory as si

    context = handle.context
    state = handle.state()
    rows = context.store.inventory()
    model = {"targets": si.registration_targets(rows, state)}

    def persist(message: str = "") -> None:
        handle.save_state({"api_uri": (url.value or "").strip().rstrip("/") or "https://intersight.com",
                           "fi_username": (fi_user.value or "").strip() or "admin",
                           "cimc_username": (cimc_user.value or "").strip() or "admin",
                           "connector_proxy": bool(connector_proxy.value),
                           "targets": model["targets"]})
        for name in ("devices", "account_name", "organization", "resource_group", "organizations"):
            handle.state().pop(name, None)
        handle.refresh_credentials()
        overrides.render()
        if message:
            ui.notify(message, type="positive")

    # ------------------------------------------------------------------ account
    with card("Intersight account", "Every target in the list below is claimed into this account. The account name is "
                                    "read from the API key.", icon="cloud"):
        url = ui.input("Intersight URL", value=state.get("api_uri", "https://intersight.com")).props(
            "outlined dense").classes("w-full")
        url.on("blur", lambda: persist(message=""))
        connector_proxy = ui.checkbox(
            "Set the shared-services proxy on each server's Device Connector",
            value=bool(state.get("connector_proxy"))).props("dense")
        connector_proxy.on_value_change(lambda: persist(message=""))
        ui.label("Leave this off when the servers reach Intersight directly. The shared-services proxy is usually this "
                 "server's own proxy; turn it on only when the servers must use it, and each claim then checks and "
                 "corrects it.").classes("muted text-xs")
        CredentialsPanel(context, lambda: [INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY], title="API key", embedded=True,
                         on_change=handle.refresh_credentials)
        ui.label("Targets are claimed into the default organization and resource group. Create other "
                 "organizations and move targets to their resource groups on Intersight - System (Orgs).").classes(
            "muted text-xs")

    # ------------------------------------------------------------------ credentials
    with card("Device credentials", "Defaults for every target. A target can override the username and password in its "
                                    "Edit dialog. FI and CIMC passwords require at least 8 characters in the GUI. "
                                    "Cisco UCS guidelines specify 8-80 characters, at least three of lowercase, "
                                    "uppercase, digits, and special characters; no character repeated more than "
                                    "three times consecutively; and no $, ?, or = symbols. Passwords must not match "
                                    "the username or its reverse, or be based on dictionary words. Strength checks "
                                    "and configurable device policies are enforced by the device.", icon="key"):
        with ui.row().classes("w-full gap-3"):
            fi_user = ui.input("Fabric Interconnect username", value=state.get("fi_username", "admin")).props(
                "outlined dense").classes("grow")
            cimc_user = ui.input("CIMC / BMC username", value=state.get("cimc_username", "admin")).props(
                "outlined dense").classes("grow")
            fi_user.on("blur", lambda: persist(message=""))
            cimc_user.on("blur", lambda: persist(message=""))
        CredentialsPanel(context, lambda: [
            secret(si.vault_key(si.FI_PASSWORD_REF), "Fabric Interconnect password", min_length=si.FI_PASSWORD_MIN),
            secret(si.vault_key(si.CIMC_PASSWORD_REF), "CIMC / BMC password", min_length=si.CIMC_PASSWORD_MIN,
                   help="Targets marked factory default are logged into with password 'password' and changed to this.")],
            title="Default passwords", embedded=True, on_change=handle.refresh_credentials)

    # ------------------------------------------------------------------ targets
    roles = {role: seeds.ROLES.get(role, role) for role in si.TARGET_ROLES}

    def display(target: dict) -> dict:
        redfish = target.get("role") in si.REDFISH_ROLES
        credentials = "override" if target.get("override") else "default"
        if target.get("factory_default") and redfish:
            credentials += ", factory default"
        if not si.target_claimable(target):
            credentials += " (not claimable; Redfish only)"
        return {**target, "role_label": roles.get(target.get("role"), target.get("role")),
                "credentials": credentials}

    def edit(target: dict | None) -> None:
        current = dict(target or {"id": "", "hostname": "", "role": "ucs-server", "pid": "", "serial_number": "",
                                  "address": "", "static_ip": "", "netmask": "", "gateway": "",
                                  "factory_default": False, "override": False, "username": ""})
        with ui.dialog() as dialog, ui.card().style("min-width:640px"):
            ui.label("Edit target" if target else "Add target").classes("text-lg font-medium")
            with ui.element("div").classes("services-grid w-full"):
                hostname = ui.input("Hostname", value=current["hostname"]).props("outlined dense")
                role = ui.select(roles, value=current["role"], label="Role").props("outlined dense")
                pid = ui.input("Model (PID)", value=current.get("pid", "")).props("outlined dense")
                serial = ui.input("Serial number", value=current.get("serial_number", "")).props("outlined dense")
                address = ui.input("DHCP / current address", value=current.get("address", "")).props("outlined dense")
                static = ui.input("Static address", value=current.get("static_ip", ""),
                                  placeholder="same as current").props("outlined dense")
                netmask = ui.input("Netmask", value=current.get("netmask", ""),
                                   placeholder="read from the device").props("outlined dense")
                gateway = ui.input("Gateway", value=current.get("gateway", ""),
                                   placeholder="read from the device").props("outlined dense")
            ui.label("Leave Netmask and Gateway empty to keep the values the device has from DHCP. Fabric "
                     "Interconnect and X-Direct addresses are set during their initial setup.").classes("muted text-xs")
            factory = ui.checkbox("Factory default password ('password'); change it to the CIMC / BMC password (HGX: the HGX BMC password)",
                                  value=bool(current.get("factory_default")))
            override = ui.checkbox("Override username and password for this target", value=bool(current.get("override")))
            username = ui.input("Username", value=current.get("username", ""), placeholder="admin").props(
                "outlined dense").classes("w-full")
            username.bind_visibility_from(override, "value")
            ui.label("The override password is entered under Target password overrides after saving.").classes(
                "muted text-xs").bind_visibility_from(override, "value")

            def sync_role() -> None:
                redfish = role.value in si.REDFISH_ROLES
                factory.set_enabled(redfish)
                if not redfish:
                    factory.value = False

            role.on_value_change(sync_role)
            sync_role()

            def apply() -> None:
                name = (hostname.value or "").strip()
                if not name:
                    ui.notify("Hostname is required", type="negative")
                    return
                key = seeds.host_key(name)
                if any(item["id"] == key and item is not target for item in model["targets"]):
                    ui.notify(f"{name} is already in the list", type="negative")
                    return
                values = {"id": key, "hostname": name, "role": role.value, "pid": (pid.value or "").strip(),
                          "serial_number": (serial.value or "").strip(), "address": (address.value or "").strip(),
                          "static_ip": (static.value or "").strip(), "netmask": (netmask.value or "").strip(),
                          "gateway": (gateway.value or "").strip(),
                          "factory_default": bool(factory.value), "override": bool(override.value),
                          "username": (username.value or "").strip() if override.value else ""}
                if target is None:
                    model["targets"].append(values)
                else:
                    target.clear()
                    target.update(values)
                persist(f"Saved {name}")
                target_table.refresh()
                dialog.close()

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", icon="save", on_click=apply)
        dialog.open()

    def find(key: str) -> dict | None:
        return next((item for item in model["targets"] if item["id"] == key), None)

    def remove(key: str) -> None:
        model["targets"][:] = [item for item in model["targets"] if item["id"] != key]
        persist("Target removed")
        target_table.refresh()

    def add_missing() -> None:
        missing = si.missing_targets(rows, model["targets"])
        model["targets"].extend(missing)
        persist(f"Added {len(missing)} targets from the initial inventory" if missing else "")
        if not missing:
            ui.notify("Every inventory target is already in the list", type="info")
        target_table.refresh()

    with card("Targets", "Everything in this list is registered: CIMC / BMC addresses move to the static address, "
                         "factory default passwords are changed, and the targets are claimed into Intersight. Rows start "
                         "from the initial inventory (Fabric Interconnects, X-Direct, standalone C-Series, HGX nodes).", icon="dns"):
        @ui.refreshable
        def target_table() -> None:
            table = ui.table(columns=TARGET_COLUMNS, rows=[display(item) for item in model["targets"]],
                             row_key="id").props("flat bordered dense").classes("w-full")
            table.add_slot("body-cell-actions", """
                <q-td :props="props" auto-width>
                  <q-btn flat round dense icon="edit" @click="$parent.$emit('edit', props.row.id)" />
                  <q-btn flat round dense icon="delete" color="negative" @click="$parent.$emit('remove', props.row.id)" />
                </q-td>""")
            table.on("edit", lambda event: edit(find(event.args)))
            table.on("remove", lambda event: remove(event.args))
            if not model["targets"]:
                ui.label("No targets. Add one, or add the inventory rows with a Fabric Interconnect, X-Direct, UCS "
                         "server, or HGX node role.").classes("text-warning")

        target_table()

        def clear_completed_passwords() -> None:
            cleared = si.clear_factory_default(model["targets"], si.consume_factory_results(context.output_dir))
            if cleared:
                persist(f"Cleared the factory default flag on {cleared} target{'s' if cleared != 1 else ''} "
                        "whose password was changed")
                target_table.refresh()

        # The password job runs in a separate process; it leaves a results file for this page to apply.
        ui.timer(3.0, clear_completed_passwords)

        def set_factory_default_bulk() -> None:
            redfish_targets = [item for item in model["targets"] if item.get("role") in si.REDFISH_ROLES]
            if not redfish_targets:
                ui.notify("No Redfish targets (UCS servers or HGX nodes) available", type="info")
                return

            with ui.dialog() as dialog, ui.card().style("min-width:640px"):
                ui.label("Set Factory Default Password").classes("text-lg font-medium")
                ui.label(f"Select targets to mark with factory default password ({len(redfish_targets)} available):").classes("text-sm")

                selected = {}
                with ui.scroll_area().classes("w-full h-64 border"):
                    for target in redfish_targets:
                        checkbox = ui.checkbox(f"{target['hostname']} ({target['role']})", value=False)
                        selected[target["id"]] = checkbox

                def apply() -> None:
                    count = 0
                    for target in model["targets"]:
                        if target["id"] in selected and selected[target["id"]].value:
                            target["factory_default"] = True
                            count += 1
                    if count > 0:
                        persist(f"Marked {count} target{'s' if count != 1 else ''} as factory default")
                        target_table.refresh()
                        dialog.close()
                    else:
                        ui.notify("No targets selected", type="warning")

                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=dialog.close).props("flat")
                    ui.button("Apply", icon="check", on_click=apply)
            dialog.open()

        with ui.row().classes("w-full gap-2"):
            ui.button("Add target", icon="add", on_click=lambda: edit(None))
            ui.button("Add missing from inventory", icon="playlist_add", on_click=add_missing).props("outline")
            ui.button("Set factory default", icon="security", on_click=set_factory_default_bulk).props("outline")

        def override_fields() -> list:
            return [secret(si.vault_key(si.target_pass_ref(item)), f"{item['hostname']} password",
                           min_length=si.CIMC_PASSWORD_MIN if item.get("role") == "hgx-node"
                           else si.CIMC_PASSWORD_MIN) for item in model["targets"] if item.get("override")]

        overrides = CredentialsPanel(context, override_fields, title="Target password overrides", embedded=True,
                                     on_change=handle.refresh_credentials)


def macs_summary(handle) -> None:
    container = card("Collected MAC addresses", icon="settings_ethernet")

    def render() -> None:
        container.clear()
        with container:
            ui.label("Written by the Collect MACs actions; the OpenShift node inventory and the NVIDIA Network Operator "
                     "rules pre-fill from them.").classes("muted text-sm")
            macs = handle.context.collected_macs()
            if not macs:
                ui.label("Nothing collected yet.").classes("muted text-sm")
            else:
                rows = [{"host": host, "ports": len(ports),
                         "mellanox": sum(name.startswith(("mlx-", "ens", "enp")) for name in ports)}
                        for host, ports in sorted(macs.items())]
                ui.table(columns=[{"name": "host", "label": "Host", "field": "host", "align": "left"},
                                  {"name": "ports", "label": "Interfaces", "field": "ports"},
                                  {"name": "mellanox", "label": "High-speed NICs", "field": "mellanox"}],
                         rows=rows).props("dense flat").classes("w-full")
            ui.button("Refresh", icon="refresh", on_click=render).props("flat dense")

    render()


# ---------------------------------------------------------------------------------------------------- OpenShift

def policy_secrets_selector(handle) -> None:
    """Intersight / Everpure policies that need vault values, shown at the top of Passwords and secrets; checking one
    adds its inputs below."""
    page = handle.spec.key
    saved = dict(handle.state().get(intersight_policies.STATE_KEY) or {})

    def store(**values) -> None:
        saved.update(values)
        handle.save_state({intersight_policies.STATE_KEY: dict(saved)})
        handle.refresh_credentials()

    def update(key: str, value) -> None:
        store(**{key: int(value or 0)})

    try:
        vault = handle.context.vault.load()
    except VaultError:
        vault = {}
    ldap_set = handle.context.vault.is_set(vault, *intersight_policies.LDAP_SOURCE)
    with ui.expansion("Policy passwords and secrets", icon="policy", value=False,
                      caption="Check each policy that uses a password, key, or community string; its inputs are added "
                              "below").classes("w-full"):
        ui.label("Reference the values in the policy YAML by number (for example password: 1, 2, ...). Set Entries "
                 "to the number of values the policy uses.").classes("muted text-xs")
        for key in intersight_policies.PAGE_POLICIES[page]:
            policy = intersight_policies.POLICIES[key]
            count = int(saved.get(key) or 0)
            with ui.row().classes("w-full items-center gap-4"):
                box = ui.checkbox(policy.title, value=count > 0).classes("w-56")
                entries = None
                if policy.multi and not policy.per_field:
                    entries = ui.number("Entries", value=max(count, 1), min=1, max=intersight_policies.MAX_ENTRIES,
                                        step=1, format="%d").props("dense outlined").classes("w-28")
                    entries.bind_visibility_from(box, "value")
                    entries.on_value_change(lambda event, key=key, box=box: box.value and update(key, event.value))
                box.on_value_change(lambda event, key=key, entries=entries:
                                    update(key, (int(entries.value or 1) if entries else 1) if event.value else 0))
                if policy.linked:
                    with ui.row().classes("items-center gap-1"):
                        ui.icon("check_circle" if ldap_set else "error_outline",
                                color="positive" if ldap_set else "warning")
                        ui.label("LDAP bind password " + ("stored" if ldap_set else "not set") +
                                 " in Initial Inventory - Shared services").classes("text-sm")
                elif policy.help:
                    ui.label(policy.help).classes("muted text-xs grow").style("max-width:640px")
            if policy.per_field:
                with ui.row().classes("w-full gap-3 pl-10") as counts:
                    for prefix, label in policy.fields:
                        number = ui.number(label, value=intersight_policies.field_count(saved, key, prefix), min=0,
                                           max=intersight_policies.MAX_ENTRIES, step=1, format="%d").props(
                            "dense outlined").classes("w-44")
                        number.on_value_change(lambda event, field=intersight_policies.field_key(key, prefix):
                                               store(**{field: int(event.value or 0)}))
                counts.bind_visibility_from(box, "value")
            if key in intersight_policies.CERTIFICATE_POLICIES:
                with ui.column().classes("w-full pl-10") as files:
                    certificate_files(handle)
                files.bind_visibility_from(box, "value")


def certificate_example(folder: Path, everpure: bool) -> str:
    if everpure:
        return ("everpure:\n"
                "  settings:\n"
                "    security:\n"
                "      certificates:\n"
                "        array_certificates:\n"
                "          - name: management\n"
                "            array_fqdns: [array01.example.com]\n"
                f"            certificate_file: {folder}/<certificate>.crt\n"
                f"            intermediate_certificate_file: {folder}/<intermediate>.crt\n"
                f"            private_key_file: {folder}/<key>.key\n"
                "            private_key_passphrase: 1")
    return ("certificate_management:\n"
            "  - name: IMC-Certificates\n"
            "    certificates:\n"
            "      - name: IMC-Certificate\n"
            "        type: IMC\n"
            f"        certificate_file: {folder}/<certificate>.crt\n"
            f"        private_key_file: {folder}/<key>.key\n"
            "  - name: LDAP-Certificates\n"
            "    certificates:\n"
            "      - name: LDAPRootCA\n"
            "        type: RootCA\n"
            f"        certificate_file: {folder}/<root-ca>.crt")


def certificate_files(handle) -> None:
    """Upload certificate files (PEM certificates and keys) and show the path to use for each in the YAML."""
    everpure = handle.spec.key == "everpure"
    folder = intersight_policies.certificate_dir(handle.context.output_dir, handle.spec.key)

    def stored() -> list[Path]:
        return sorted(path for path in folder.glob("*") if path.is_file()) if folder.is_dir() else []

    @ui.refreshable
    def listing() -> None:
        paths = stored()
        if not paths:
            ui.label(f"No files uploaded yet. Files are saved in {folder}.").classes("muted text-xs")
            return
        with ui.column().classes("w-full gap-1"):
            for path in paths:
                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    ui.icon("key" if path.suffix == ".key" else "workspace_premium").classes("muted")
                    ui.label(str(path)).classes("mono text-sm grow").style("word-break:break-all")
                    ui.button(icon="content_copy", on_click=lambda path=path: (
                        ui.clipboard.write(str(path)), ui.notify("Path copied"))).props(
                        "flat dense round size=sm").tooltip("Copy path")
                    ui.button(icon="delete", on_click=lambda path=path: remove(path)).props(
                        "flat dense round size=sm color=negative").tooltip("Delete file")

    def remove(path: Path) -> None:
        path.unlink(missing_ok=True)
        listing.refresh()
        ui.notify(f"Deleted {path.name}")

    batch: list[tuple[Path, str]] = []

    with ui.dialog() as dialog, ui.card().classes("dialog-surface").style("width:min(760px,94vw)"):
        ui.label("Certificate files uploaded").classes("section-title")
        if everpure:
            ui.label("Use these paths in settings.security.certificates.array_certificates. Each certificate needs "
                     "certificate_file and private_key_file; intermediate_certificate_file is optional. If the key is "
                     "encrypted, set private_key_passphrase to its number under Array Certificates.").classes(
                "text-sm")
        else:
            ui.label("Use these paths in the certificate management policy YAML. An IMC certificate needs "
                     "certificate_file and private_key_file; a RootCA certificate needs only certificate_file.").classes(
                "text-sm")

        @ui.refreshable
        def uploaded_rows() -> None:
            for path, kind in batch:
                key = "private_key_file" if kind == "private_key" else "certificate_file"
                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    ui.label(f"{key}: {path}").classes("mono text-sm grow").style("word-break:break-all")
                    ui.button(icon="content_copy", on_click=lambda path=path: (
                        ui.clipboard.write(str(path)), ui.notify("Path copied"))).props("flat dense round size=sm")

        uploaded_rows()
        ui.code(certificate_example(folder, everpure), language="yaml").classes("w-full")
        with ui.row().classes("w-full justify-end"):
            ui.button("Done", on_click=dialog.close).props("flat")

    def clear_batch() -> None:
        batch.clear()

    dialog.on("hide", clear_batch)

    async def received(event) -> None:
        if hasattr(event, "file"):
            name, content = event.file.name, await event.file.read()
        else:
            name, content = event.name, event.content.read()
        try:
            text, kind = intersight_policies.check_certificate(content)
        except ValueError as error:
            ui.notify(f"{name}: {error}", type="negative")
            return
        path = folder / intersight_policies.certificate_file_name(name)
        await run.io_bound(write_text, path, text)
        os.chmod(folder, 0o700)
        os.chmod(path, 0o600)
        batch[:] = [item for item in batch if item[0] != path] + [(path, kind)]
        uploaded_rows.refresh()
        listing.refresh()
        dialog.open()

    ui.label("Certificate and key files (PEM). The automation reads them from this server by the absolute path in the "
             "policy YAML.").classes("text-sm")
    ui.upload(multiple=True, auto_upload=True, max_file_size=intersight_policies.CERTIFICATE_MAX_BYTES,
              on_upload=received,
              on_rejected=lambda _event: ui.notify("File rejected: larger than 256 KB", type="negative")).props(
        "accept=.crt,.cer,.pem,.key flat bordered label='Drop or choose certificate / key files'").classes("w-full")
    listing()


def console_form(handle) -> None:
    with card("Red Hat console access", "iserver uses the console.redhat.com API to create the cluster and download "
                                        "the discovery ISO.", icon="key"):
        ui.markdown("1. Copy the API token from [console.redhat.com/openshift/token]"
                    "(https://console.redhat.com/openshift/token) (Load Token).\n"
                    "2. Copy the pull secret from [console.redhat.com/openshift/install/pull-secret]"
                    "(https://console.redhat.com/openshift/install/pull-secret).\n"
                    "3. Store both in the Credentials panel, then run **Configure iserver console access**.")
        if not shutil.which("iserver"):
            ui.label("iserver is not installed on this server (https://github.com/datacenter/iserver).").classes(
                "text-warning text-sm")


# ------------------------------------------------------------------------------------------ Cilium registry

ISOVALENT_REGISTRY = "registry.isovalent.com"
REGISTRY_HOST = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*(:\d{1,5})?$")


def _unlisted(current: str, is_supported) -> str:
    return f"{current} ({'older patch' if is_supported and is_supported(current) else 'not supported'})"


def version_choices(versions: list[str], recommended: str, current: str = "", floating: str = "",
                    is_supported=None) -> dict[str, str]:
    """Pick-list options: the floating default first, then supported versions with the recommended one marked.

    A current value outside the list stays selectable (marked) so the form can show what the YAML holds."""
    options = {floating: "Latest production release (default)"} if floating else {}
    for version in versions:
        options[version] = version + (" (recommended)" if version == recommended else "")
    if current and current not in options:
        options[current] = _unlisted(current, is_supported)
    return options


def channel_choices(channels: list[dict], floating: str = "") -> dict[str, str]:
    """OpenShift pick-list: the floating default, then the latest stable release of each supported channel."""
    options = {floating: "Latest production release (default)"} if floating else {}
    for row in sorted(channels, key=lambda item: [int(part) for part in item["minor"].split(".")], reverse=True):
        if row["supported"]:
            options[row["latest"]] = f"{row['latest']} (latest stable {row['minor']})"
    return options


def registry_host_problem(host: str) -> str:
    """Why a registry host name cannot be used with iserver, or an empty string."""
    host = (host or "").strip()
    if not host:
        return "Enter the registry host name"
    if "://" in host or "/" in host or " " in host:
        return "Enter the host name only, without https:// or a path"
    if not REGISTRY_HOST.match(host):
        return "Not a valid host name"
    return ""


def cilium_registry_form(handle) -> None:
    state = handle.state()
    saved = (state.get("registry") or ISOVALENT_REGISTRY).strip()
    custom = saved != ISOVALENT_REGISTRY
    with card("Registry", "Isovalent Enterprise Platform images and manifests come from a registry that requires "
                          "authentication. iserver stores the registry and a token, and the OpenShift installer adds "
                          "the registry to the cluster pull secret.", icon="inventory_2"):
        kind = ui.radio({"isovalent": "Isovalent registry (customers)",
                         "other": "Other registry (for example an internal or mirrored registry)"},
                        value="other" if custom else "isovalent").props("dense")
        host = ui.input("Registry host name", value=saved if custom else ISOVALENT_REGISTRY,
                        placeholder="registry.example.com", validation={"Host name only": lambda value: not registry_host_problem(value)}
                        ).props("outlined dense").classes("w-full max-w-xl")
        host.bind_enabled_from(kind, "value", backward=lambda value: value == "other")
        ui.label("Host name only, with no https:// and no path.").classes("muted text-xs")
        catalog = ui.input("Version catalog URL (optional)", value=str(state.get("catalog_url") or ""),
                           placeholder="https://registry.example.com/.../index.yaml"
                           ).props("outlined dense").classes("w-full max-w-xl")
        ui.label("Helm repository index of this registry. Cluster Deployment uses it, with the identity token, to list "
                 "the Cilium versions the registry offers; leave empty to use the supported list.").classes("muted text-xs")

        def choose() -> None:
            if kind.value == "isovalent":
                host.set_value(ISOVALENT_REGISTRY)

        kind.on_value_change(choose)

        def save() -> None:
            value = ISOVALENT_REGISTRY if kind.value == "isovalent" else (host.value or "").strip()
            problem = registry_host_problem(value)
            if problem:
                ui.notify(problem, type="negative")
                return
            url = (catalog.value or "").strip()
            if url and not url.startswith("https://"):
                ui.notify("The version catalog URL must start with https://", type="negative")
                return
            handle.save_state({"registry": value, "catalog_url": url})
            ui.notify(f"Registry saved: {value}", type="positive")

        ui.button("Save registry", icon="save", on_click=save).props("outline")

    with card("Get the identity token", icon="vpn_key"):
        ui.markdown(
            "**Customers:** sign in to the Isovalent Enterprise documentation and follow *Isovalent Registry Access* "
            "([docs.isovalent.com](https://docs.isovalent.com/iep/latest/platform/registry.html)) to create an "
            "identity token.\n\n"
            "**Other registries:** use that registry's own procedure for an identity token, then select *Other "
            "registry* above and enter its host name.\n\n"
            "Store the identity token in the Credentials panel, save the registry, then run **Register Cilium "
            "registry**. iserver proves the token works by creating and deleting a temporary access token; "
            "the access tokens it later creates last 90 days, so run it again when the token expires. Only the host "
            "name is saved here; the token stays in the encrypted vault and is masked in job logs.")
        if not shutil.which("iserver"):
            ui.label("iserver is not installed on this server (https://github.com/datacenter/iserver).").classes(
                "text-warning text-sm")


def _ssh_reference(handle) -> int:
    for model in handle.models():
        bare = (((model.get("openshift") or {}).get("install") or {}).get("bare_metal")) or {}
        if isinstance(bare.get("ssh_public_key"), int):
            return bare["ssh_public_key"]
    return 1


def ocp_cluster_form(handle) -> None:
    context = handle.context
    state = handle.state("ocp-cluster")
    with card("Cluster access", "Captured from the installer's output when Install cluster finishes. The kubeadmin password "
                                "and the kubeconfig are hidden in the job log and stored in the encrypted vault; the "
                                "post-checks and every later OpenShift, GitOps, and Splunk page use the kubeconfig "
                                "automatically.", icon="admin_panel_settings"):
        info = ocp_access.load_info(context.host_vars_dir)
        if info:
            ui.label(f"Cluster {info.get('cluster') or '?'}, captured {info.get('captured_at', '')}. "
                     f"Console: {info.get('console_url') or '?'} (user {info.get('username') or 'kubeadmin'}).").classes("text-sm")
        else:
            ui.label("Nothing captured yet. Run Install cluster; the access details are saved when it finishes."
                     ).classes("text-sm muted")

        async def stored(key: str, label: str) -> str:
            try:
                data = await run.io_bound(context.vault.load)
            except Exception as error:  # an unreadable vault is reported, not raised
                ui.notify(f"Vault: {error}", type="negative")
                return ""
            value = str((data.get("openshift") or {}).get(key) or "")
            if not value:
                ui.notify(f"No {label} is stored yet; it is saved when Install cluster finishes", type="warning")
            return value

        async def copy(key: str, label: str) -> None:
            value = await stored(key, label)
            if value:
                ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(value)})")
                ui.notify(f"{label.capitalize()} copied to the clipboard", type="positive")

        async def show_password() -> None:
            value = await stored(ocp_access.VAULT_PASSWORD_KEY, "kubeadmin password")
            if not value:
                return
            with ui.dialog() as dialog, ui.card().classes("gap-2"):
                ui.label("kubeadmin password").classes("text-subtitle1")
                ui.input(value=value).props("readonly outlined dense").classes("w-80")
                with ui.row():
                    ui.button("Copy", icon="content_copy", on_click=lambda: (
                        ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(value)})"),
                        ui.notify("Copied", type="positive"))).props("outline")
                    ui.button("Close", on_click=dialog.close).props("flat")
            dialog.open()

        async def download_kubeconfig() -> None:
            value = await stored(ocp_access.VAULT_KUBECONFIG_KEY, "kubeconfig")
            if value:
                ui.download.content(value, "kubeconfig")

        with ui.row().classes("gap-2"):
            ui.button("Show kubeadmin password", icon="visibility", on_click=show_password).props("outline")
            ui.button("Copy password", icon="content_copy",
                      on_click=lambda: copy(ocp_access.VAULT_PASSWORD_KEY, "kubeadmin password")).props("flat")
            ui.button("Copy kubeconfig", icon="content_copy",
                      on_click=lambda: copy(ocp_access.VAULT_KUBECONFIG_KEY, "kubeconfig")).props("flat")
            ui.button("Download kubeconfig", icon="download", on_click=download_kubeconfig).props("flat")

        with ui.expansion("Use a different kubeconfig file", icon="folder_open").classes("w-full"):
            ui.label("Only needed for a cluster that was not installed here. A path saved here is used instead of the "
                     "captured kubeconfig; clear it and Save to go back.").classes("muted text-xs")
            with ui.row().classes("w-full items-center gap-3"):
                kubeconfig = ui.input("Kubeconfig path", value=state.get("kubeconfig", ""),
                                      placeholder=str(ocp_access.kubeconfig_path(context.host_vars_dir))
                                      ).props("outlined dense").classes("grow")

                def save() -> None:
                    path = (kubeconfig.value or "").strip()
                    if path and not Path(path).expanduser().is_file():
                        ui.notify(f"{path} does not exist yet; saved anyway", type="warning")
                    handle.save_state({"kubeconfig": str(Path(path).expanduser()) if path else ""}, "ocp-cluster")
                    ui.notify("Saved", type="positive")

                ui.button("Save", icon="save", on_click=save).props("outline")

    with card("Node MAC addresses", "Run Collect MACs from Intersight (domain and standalone servers) and Collect MACs "
                                    "from BMC Redfish (HGX/MGX C845A / C880A / C885A) in Tools, then Refresh from inventory.", icon="settings_ethernet"):
        macs = context.collected_macs()
        nodes = seeds.by_role(context.store.inventory(), *seeds.COMPUTE_ROLES)
        found = sum(1 for row in nodes if macs.get(seeds.host_key(row["hostname"])))
        ui.label(f"{found} of {len(nodes)} compute nodes in the inventory have collected MACs.").classes("text-sm")

    with card("Node SSH key", "The public key is added to every node for the core user. iServer logs in with the matching "
                              "private key from this server's ~/.ssh, so the private key must be installed there: "
                              "generate a pair here, or upload your own private key (without a passphrase).",
              icon="vpn_key"):
        key_status = ui.label("").classes("text-sm")

        async def refresh_key_status() -> None:
            number = _ssh_reference(handle)
            try:
                data = await run.io_bound(context.vault.load)
            except Exception as error:  # an unreadable vault is shown, not raised
                key_status.set_text(f"Vault: {error}")
                return
            public = str((data.get("openshift") or {}).get(f"ssh_public_key_{number}") or "")
            stored_private = bool((data.get("openshift") or {}).get(f"ssh_private_key_{number}"))
            if not public:
                key_status.set_text(f"No public key #{number} yet: generate a pair or upload a private key.")
                return
            found = await run.io_bound(ssh_keys.find_installed, public)
            where = f"installed as {found}" if found else f"NOT installed in {ssh_keys.ssh_dir()}"
            key_status.set_text(f"Public key #{number}: private key {where}; "
                                f"{'stored in the vault' if stored_private else 'not stored in the vault'}.")

        async def store_and_install(private: str, public: str) -> list[str]:
            number = _ssh_reference(handle)
            await run.io_bound(context.vault.update, {("openshift", f"ssh_public_key_{number}"): public,
                                                      ("openshift", f"ssh_private_key_{number}"): private})
            return await run.io_bound(ssh_keys.install_key, private, public)

        async def generate() -> None:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ed25519

            key = ed25519.Ed25519PrivateKey.generate()
            private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                        serialization.NoEncryption()).decode()
            public = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                   serialization.PublicFormat.OpenSSH).decode() + " aipod-openshift"
            try:
                notes = await store_and_install(private, public)
            except (VaultError, ssh_keys.SshKeyError, OSError) as error:
                ui.notify(f"Could not store the key: {error}", type="negative", multi_line=True)
                return
            ui.download.content(private, "aipod-openshift-id_ed25519")
            handle.refresh_credentials()
            ui.notify("Key pair generated and stored in the vault; " + "; ".join(notes) + ". The private key is also "
                      "downloading.", type="positive", multi_line=True)
            await refresh_key_status()

        async def upload_private(event) -> None:
            raw = await event.file.read() if hasattr(event, "file") else event.content.read()
            try:
                parsed = ssh_keys.parse_private_key(raw.decode("utf-8", "replace"))
                notes = await store_and_install(parsed.private, parsed.public)
            except (VaultError, ssh_keys.SshKeyError, OSError) as error:
                ui.notify(f"Private key not used: {error}", type="negative", multi_line=True)
                return
            handle.refresh_credentials()
            ui.notify("Private key stored in the vault and public key derived; " + "; ".join(notes), type="positive",
                      multi_line=True)
            await refresh_key_status()

        async def install_stored() -> None:
            number = _ssh_reference(handle)
            try:
                data = await run.io_bound(context.vault.load)
                env = {key: str(value) for key, value in (data.get("openshift") or {}).items() if value}
                notes = await run.io_bound(ssh_keys.install_from_environment, env, number)
            except (VaultError, ssh_keys.SshKeyError, OSError) as error:
                ui.notify(str(error), type="negative")
                return
            ui.notify("; ".join(notes) or "Nothing to install", type="warning" if any("WARNING" in n for n in notes) else "positive",
                      multi_line=True)
            await refresh_key_status()

        async def download() -> None:
            number = _ssh_reference(handle)
            try:
                data = await run.io_bound(context.vault.load)
            except VaultError as error:
                ui.notify(str(error), type="negative")
                return
            private = (data.get("openshift") or {}).get(f"ssh_private_key_{number}")
            if not private:
                ui.notify("No private key is stored for this cluster", type="warning")
                return
            ui.download.content(private, "aipod-openshift-id_ed25519")

        with ui.row().classes("gap-2 items-center"):
            ui.button("Generate key pair", icon="vpn_key", on_click=generate).props("outline")
            ui.upload(label="Upload private key", auto_upload=True, max_files=1, max_file_size=64 * 1024,
                      on_upload=upload_private).props("flat bordered dense").style("width:240px")
            ui.button("Install stored key in ~/.ssh", icon="drive_file_move", on_click=install_stored).props("flat")
            ui.button("Download private key", icon="download", on_click=download).props("flat")
        ui.timer(0.3, refresh_key_status, once=True)

    install_target = "openshift/install.ezai.yaml"
    workbench = handle.workbench
    if workbench and install_target in workbench.specs:
        import version_support_matrix as support

        install = ((seeds.load(workbench.load(install_target)[0]).get("openshift") or {}).get("install") or {}).get(
            "bare_metal") or {}
        networking = install.get("cluster_networking") or {}
        registry_state = handle.state("ocp-cilium-registry")
        current_openshift = str(install.get("cluster_version") or support.LATEST_PRODUCTION)
        current_cni = networking.get("container_network_interface") or "OVNKubernetes"
        saved_cilium = networking.get("cilium") if isinstance(networking.get("cilium"), dict) else {}
        current_cilium = str(saved_cilium.get("version") or networking.get("container_network_version")
                             or support.recommended("cilium"))

        def cilium_ok(version: str) -> bool:
            return support.is_supported("cilium", version)[0]

        openshift_choices = channel_choices(support.openshift_channels(offline=True)[0], support.LATEST_PRODUCTION)
        if current_openshift not in openshift_choices:
            current_openshift = support.LATEST_PRODUCTION
        cilium_choices = version_choices(support.cilium_versions(offline=True)[0], support.recommended("cilium"),
                                         current_cilium if current_cni == "Cilium" else "", is_supported=cilium_ok)
        with card("Versions and container network", "Only releases that Cisco AI PODs supports can be chosen. The "
                  "latest production release is the default; pin a version to "
                  "stay on it.", icon="hub"):
            with ui.row().classes("w-full items-center gap-3"):
                openshift = ui.select(openshift_choices, label="OpenShift version", value=current_openshift
                                      ).props("outlined dense").style("width:360px")
                openshift_source = ui.label("Loading the latest stable release of each channel...").classes(
                    "muted text-xs")
            openshift_status = ui.label("").classes("text-sm")
            channel_table = ui.table(
                columns=[{"name": "channel", "label": "Channel", "field": "channel", "align": "left"},
                         {"name": "latest", "label": "Latest stable", "field": "latest", "align": "left"},
                         {"name": "support", "label": "Red Hat support", "field": "support", "align": "left"},
                         {"name": "until", "label": "Phase ends", "field": "until", "align": "left"},
                         {"name": "supported", "label": "Cisco AI PODs", "field": "supported", "align": "left"},
                         {"name": "installer", "label": "Assisted Installer", "field": "installer", "align": "left"}],
                rows=[], row_key="channel").props("dense flat").classes("w-full")
            channel_table.set_visibility(False)
            channels: list[dict] = []

            def describe_openshift(*_) -> None:
                value = openshift.value or ""
                row = next((item for item in channels if value.startswith(item["minor"] + ".")), None)
                if value == support.LATEST_PRODUCTION:
                    text = "iserver installs the latest production release the Assisted Installer offers."
                else:
                    text = ""
                openshift_status.set_text(text)

            openshift.on_value_change(describe_openshift)

            async def refresh_openshift() -> None:
                rows, source = await run.io_bound(support.openshift_channels)
                channels[:] = rows
                options = channel_choices(rows, support.LATEST_PRODUCTION)
                openshift.set_options(options, value=openshift.value if openshift.value in options
                                      else support.LATEST_PRODUCTION)
                channel_table.rows = [{**row, "supported": "supported" if row["supported"] else "",
                                       "until": row["until"] or "", "installer": row.get("installer", "")}
                                      for row in rows]
                channel_table.update()
                channel_table.set_visibility(bool(rows))
                openshift_source.set_text(f"Latest stable release of each channel: {source}")
                describe_openshift()

            ui.button("Refresh", icon="refresh", on_click=refresh_openshift).props("flat dense")
            ui.timer(0.2, refresh_openshift, once=True)

            with ui.row().classes("w-full items-center gap-3"):
                cni = ui.select(["OVNKubernetes", "Cilium"], label="CNI", value=current_cni
                                ).props("outlined dense").style("width:200px")
                cilium = ui.select(cilium_choices, label="Cilium version", value=current_cilium
                                   ).props("outlined dense").style("width:240px")
                cilium_source = ui.label("Supported list (refresh for the registry list)").classes("muted text-xs")
                for item in (cilium, cilium_source):
                    item.bind_visibility_from(cni, "value", backward=lambda value: value == "Cilium")

                async def refresh_cilium() -> None:
                    try:
                        token = (await run.io_bound(context.vault.load)).get("openshift", {}).get(
                            "isovalent_registry_token", "")
                    except Exception:  # an unreadable vault only means the public list is used
                        token = ""
                    versions, source = await run.io_bound(
                        support.cilium_versions, str(registry_state.get("catalog_url") or ""), token)
                    cilium.set_options(version_choices(versions, support.recommended("cilium"), cilium.value,
                                                       is_supported=cilium_ok), value=cilium.value)
                    cilium_source.set_text(f"{len(versions)} supported releases from {source}")

                refresh_button = ui.button("Refresh", icon="refresh", on_click=refresh_cilium).props("flat dense")
                refresh_button.bind_visibility_from(cni, "value", backward=lambda value: value == "Cilium")

            with ui.row().classes("w-full items-center gap-6"):
                hubble = ui.checkbox("Enable Hubble metrics", value=bool(saved_cilium.get("enable_hubble_metrics")))
                proxy_replacement = ui.checkbox("Replace kube-proxy",
                                                value=bool(saved_cilium.get("enable_kube_proxy_replacement")))
                for item in (hubble, proxy_replacement):
                    item.bind_visibility_from(cni, "value", backward=lambda value: value == "Cilium")

            async def apply_network() -> None:
                problems = []
                if openshift.value != support.LATEST_PRODUCTION:
                    problems.append(support.is_supported("openshift", openshift.value)[1])
                if cni.value == "Cilium":
                    problems.append(support.is_supported("cilium", cilium.value)[1])
                problems = [problem for problem in problems if problem]
                if problems:
                    ui.notify(" ".join(problems), type="negative", multi_line=True)
                    return
                if any(row["latest"] == openshift.value and row.get("installer") == "not offered" for row in channels):
                    ui.notify(f"The Assisted Installer does not offer {openshift.value} yet; the install will fail "
                              "until it does. Choose another release or the latest production release.",
                              type="warning", multi_line=True)
                current = seeds.load(await workbench.content(install_target))
                bare_metal = seeds.ensure(current, "openshift", "install", "bare_metal")
                if openshift.value == support.LATEST_PRODUCTION:
                    bare_metal.pop("cluster_version", None)
                else:
                    bare_metal["cluster_version"] = openshift.value
                node = seeds.ensure(bare_metal, "cluster_networking")
                node["container_network_interface"] = cni.value
                node.pop("container_network_version", None)
                if cni.value == "Cilium":
                    node["cilium"] = {"enable_hubble_metrics": bool(hubble.value),
                                      "enable_kube_proxy_replacement": bool(proxy_replacement.value),
                                      "version": cilium.value}
                else:
                    node.pop("cilium", None)
                workbench.set_content(install_target, seeds.dump(current),
                                      "Versions and container network updated from the form (not saved yet)")
                ui.notify("YAML updated. Review it, then Save.", type="info")

            ui.button("Apply to YAML", icon="playlist_add_check", on_click=apply_network).props("outline")
            ui.label("Cilium needs Isovalent registry access first (OpenShift > Cilium Registry). iserver downloads "
                     "the Cilium manifests for the chosen version and applies its automated fixups."
                     ).classes("muted text-xs")


# ---------------------------------------------------------------------------------------------------- Certificates

SUBJECT_FIELDS = (("organization", "Organization (O)"), ("unit", "Organizational unit (OU)"), ("locality", "City (L)"),
                  ("state", "State (ST)"), ("country", "Country (C, 2 letters)"))


def subject_inputs(state: dict) -> dict:
    inputs = {name: ui.input(label, value=state.get(name, "")) for name, label in SUBJECT_FIELDS}
    for item in inputs.values():
        item.props("outlined dense").classes("w-full")
    return inputs


def subject_values(inputs: dict) -> dict | None:
    """Stripped subject values, or None (after a warning) when the country is not a 2-letter code."""
    values = {name: (item.value or "").strip() for name, item in inputs.items()}
    if values.get("country") and len(values["country"]) != 2:
        ui.notify("Country must be a 2-letter code", type="warning")
        return None
    return values


def certificate_alt_names(stem: str, cluster: str, domain: str) -> list[str]:
    """Subject alternative names for a CSR; each starts with its common name (api.<base> or apps.<base>)."""
    base = f"{cluster.strip()}.{domain.strip()}"
    return [f"api.{base}"] if stem == "api" else [f"apps.{base}", f"*.apps.{base}"]


def _csr(common_name: str, subject: dict, directory: Path, stem: str, alt_names: list[str] | None = None) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=subject.get("key_size", 4096))
    names = [x509.NameAttribute(NameOID.COMMON_NAME, common_name)]
    for oid, field in ((NameOID.ORGANIZATION_NAME, "organization"), (NameOID.ORGANIZATIONAL_UNIT_NAME, "unit"),
                       (NameOID.LOCALITY_NAME, "locality"), (NameOID.STATE_OR_PROVINCE_NAME, "state"),
                       (NameOID.COUNTRY_NAME, "country")):
        if subject.get(field):
            names.append(x509.NameAttribute(oid, subject[field]))
    request = (x509.CertificateSigningRequestBuilder().subject_name(x509.Name(names))
               .add_extension(x509.SubjectAlternativeName([x509.DNSName(name) for name in alt_names or [common_name]]),
                              critical=False)
               .sign(key, hashes.SHA256()))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_path = directory / f"{stem}.key"
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                       serialization.NoEncryption()))
    write_text(directory / f"{stem}.csr", request.public_bytes(serialization.Encoding.PEM).decode())


def check_chain(chain: bytes, key_path: Path | None, name: str) -> list[str]:
    """Problems with an uploaded PEM chain: parse errors, key mismatch, expiry, and missing host name."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    try:
        certificates = x509.load_pem_x509_certificates(chain)
    except ValueError as error:
        return [f"Not a PEM certificate chain: {error}"]
    leaf, problems = certificates[0], []
    if key_path and key_path.is_file():
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        if key.public_key().public_numbers() != leaf.public_key().public_numbers():
            problems.append(f"The certificate does not match {key_path.name}")
    if leaf.not_valid_after_utc < datetime.datetime.now(datetime.timezone.utc):
        problems.append("The certificate has expired")
    if name:
        try:
            dns = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        except x509.ExtensionNotFound:
            dns = []
        if name not in dns:
            problems.append(f"{name} is not in the certificate subject alternative names ({', '.join(dns) or 'none'})")
    return problems


CERTIFICATE_FILES = {"api_key_file": "api.key", "api_cert_chain_file": "api.chain.pem",
                     "ingress_key_file": "ingress.key", "ingress_cert_chain_file": "ingress.chain.pem",
                     "user_ca_bundle_file": "ca-bundle.pem"}
CERTIFICATES_VARS = "openshift/certificates.ezai.yaml"


def certificate_directory(context, cluster: str) -> Path:
    return context.output_dir / "certificates" / (cluster or "cluster").strip()


def write_certificates_vars(context, cluster: str, domain: str) -> Path:
    """Write host_vars openshift/certificates.ezai.yaml from the generated keys and uploaded chains."""
    cluster, domain = (cluster or "").strip(), (domain or "").strip()
    if not (cluster and domain):
        raise ValueError("Enter the cluster name and base DNS domain on this page first")
    directory = certificate_directory(context, cluster)
    missing = [name for name in CERTIFICATE_FILES.values() if not (directory / name).is_file()]
    if missing:
        raise ValueError(f"Missing in {directory}: {', '.join(missing)}. Generate the keys and CSRs, then upload the "
                         "signed chains and the CA bundle.")
    values = {"api_server_hostname": f"api.{cluster}.{domain}",
              **{key: str(directory / name) for key, name in sorted(CERTIFICATE_FILES.items())}}
    path = context.host_vars_dir / CERTIFICATES_VARS
    write_text(path, seeds.dump({"openshift": {"certificates": values}}))
    return path


def certificates_form(handle) -> None:
    context = handle.context
    state = handle.state()
    cluster_state = {**handle.state("ocp-cluster"), **{key: state[key] for key in ("cluster_name", "base_dns_domain")
                                                       if state.get(key)}}
    with card("Certificate requests", "Private keys stay on this server (mode 0600). Send the CSRs to your certificate "
                                      "authority, then upload the signed chains below.", icon="description"):
        with ui.element("div").classes("services-grid"):
            cluster = ui.input("Cluster name", value=cluster_state.get("cluster_name", ""))
            domain = ui.input("Base DNS domain", value=cluster_state.get("base_dns_domain")
                              or context.store.shared_services().get("domain_name", ""))
            subject = subject_inputs(state)
            for item in (cluster, domain):
                item.props("outlined dense").classes("w-full")
        status = ui.column().classes("w-full gap-1")

    def directory() -> Path:
        return certificate_directory(context, cluster.value)

    def names() -> dict[str, str]:
        base = f"{(cluster.value or '').strip()}.{(domain.value or '').strip()}"
        return {"api": f"api.{base}", "ingress": f"apps.{base}"}

    def render_status() -> None:
        status.clear()
        with status:
            if not ((cluster.value or "").strip() and (domain.value or "").strip()):
                ui.label("Enter the cluster name and base DNS domain (saved from OpenShift - Cluster Deployment when "
                         "available) to generate requests.").classes("muted text-sm")
                return
            for stem, name in names().items():
                files = [f"{stem}.{suffix}" for suffix in ("key", "csr", "chain.pem") if (directory() / f"{stem}.{suffix}").is_file()]
                ui.label(f"{name}: {', '.join(files) or 'nothing generated yet'}").classes("text-sm")
                alt = certificate_alt_names(stem, cluster.value or "", domain.value or "")
                ui.label("Subject alternative names: " + ", ".join(f"DNS.{index} = {value}" for index, value in
                                                                   enumerate(alt, 1))).classes("muted text-xs mono")
            ui.label("ca-bundle.pem " + ("uploaded" if (directory() / "ca-bundle.pem").is_file() else "not uploaded yet")
                     ).classes("text-sm")
            try:
                path = write_certificates_vars(context, cluster.value, domain.value)
            except ValueError:
                ui.label("Apply certificates is available once every file above exists.").classes("muted text-xs")
            else:
                ui.label(f"Ready: {path} written for Apply certificates.").classes("text-sm text-positive")

    async def generate() -> None:
        if not (cluster.value and domain.value):
            ui.notify("Enter the cluster name and base DNS domain", type="warning")
            return
        values = subject_values(subject)
        if values is None:
            return
        if any((directory() / f"{stem}.key").is_file() for stem in names()):
            with ui.dialog() as dialog, ui.card().classes("dialog-surface"):
                ui.label("Replace the existing private keys and CSRs? Certificates signed for the old keys stop "
                         "matching.").classes("text-sm")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
                    ui.button("Replace", color="negative", on_click=lambda: dialog.submit(True))
            if not await dialog:
                return
        handle.save_state({**values, "cluster_name": cluster.value.strip(), "base_dns_domain": domain.value.strip()})
        for stem, name in names().items():
            await run.io_bound(_csr, name, values, directory(), stem,
                               certificate_alt_names(stem, cluster.value, domain.value))
        render_status()
        ui.notify(f"Generated keys and CSRs in {directory()}", type="positive")

    def download(stem: str) -> None:
        path = directory() / f"{stem}.csr"
        if path.is_file():
            ui.download.file(str(path), f"{cluster.value}-{stem}.csr")
        else:
            ui.notify("Generate the CSRs first", type="warning")

    async def upload(event, stem: str) -> None:
        content = await event.file.read() if hasattr(event, "file") else event.content.read()
        target_name = names().get(stem, "")
        problems = await run.io_bound(check_chain, content, directory() / f"{stem}.key" if stem != "ca-bundle" else None,
                                      target_name if stem != "ca-bundle" else "")
        if problems and any("PEM" in problem or "match" in problem for problem in problems):
            ui.notify("; ".join(problems), type="negative", multi_line=True)
            return
        if not ((cluster.value or "").strip() and (domain.value or "").strip()):
            ui.notify("Enter the cluster name and base DNS domain first", type="warning")
            return
        path = directory() / ("ca-bundle.pem" if stem == "ca-bundle" else f"{stem}.chain.pem")
        await run.io_bound(write_text, path, content.decode("utf-8"))
        render_status()
        ui.notify(f"Saved {path.name}" + (f" ({'; '.join(problems)})" if problems else ""),
                  type="warning" if problems else "positive", multi_line=True)

    with card("Signed certificates", "Upload the full chain (server certificate first, then intermediates) for each "
                                     "request, and the enterprise CA bundle when the issuing CA is private.", icon="verified_user"):
        with ui.row().classes("gap-2 items-center"):
            ui.button("Generate keys and CSRs", icon="key", on_click=generate)
            ui.button("API CSR", icon="download", on_click=lambda: download("api")).props("outline")
            ui.button("Ingress CSR", icon="download", on_click=lambda: download("ingress")).props("outline")
        with ui.row().classes("w-full gap-3"):
            for stem, label in (("api", "API certificate chain"), ("ingress", "Ingress (*.apps) certificate chain"),
                                ("ca-bundle", "CA bundle")):
                ui.upload(label=label, auto_upload=True, max_files=1, max_file_size=1024 * 1024,
                          on_upload=lambda event, stem=stem: upload(event, stem)).props("flat bordered").classes("grow")

    def changed() -> None:
        handle.save_state({"cluster_name": (cluster.value or "").strip(), "base_dns_domain": (domain.value or "").strip()})
        render_status()

    cluster.on_value_change(lambda _: changed())
    domain.on_value_change(lambda _: changed())
    render_status()


# ------------------------------------------------------------------------------------------- Everpure certificates

EVERPURE_TARGET = "everpure/everpure.ezai.yaml"


def everpure_appliances(models: list[dict]) -> list[str]:
    """FlashArray / FlashBlade FQDNs in the Everpure YAML, in file order."""
    found = []
    for model in models:
        everpure = model.get("everpure") if isinstance(model, dict) else None
        for kind in ("flash_arrays", "flash_blades"):
            for item in (everpure or {}).get(kind) or []:
                if isinstance(item, dict) and str(item.get("array_fqdn") or "").strip():
                    found.append(str(item["array_fqdn"]).strip().lower())
    return list(dict.fromkeys(found))


def everpure_certificate_name(fqdn: str) -> str:
    label = re.sub(r"[^A-Za-z0-9_-]", "-", fqdn.split(".")[0]).strip("-_")[:58] or "array"
    return f"{label}-cert"


def split_chain(content: bytes) -> tuple[str, str]:
    """(server certificate PEM, intermediate certificates PEM or "") from a PEM chain, server certificate first."""
    blocks = re.findall(rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", content, re.S)
    if not blocks:
        raise ValueError("No PEM certificate found")
    return blocks[0].decode() + "\n", "".join(block.decode() + "\n" for block in blocks[1:])


def everpure_certificate_paths(folder: Path, fqdn: str) -> dict[str, Path]:
    return {"private_key_file": folder / f"{fqdn}.key", "csr": folder / f"{fqdn}.csr",
            "certificate_file": folder / f"{fqdn}.crt", "intermediate_certificate_file": folder / f"{fqdn}.intermediate.crt"}


def apply_everpure_certificates(text: str, folder: Path, fqdns: list[str]) -> tuple[str, list[str]]:
    """Add or update one array_certificates entry per appliance that has a generated key and a signed certificate."""
    data = seeds.load(text)
    holder = seeds.ensure(data, "everpure", "settings", "security", "certificates")
    entries = holder.get("array_certificates")
    if not isinstance(entries, list):
        entries = holder["array_certificates"] = seeds.seq([])
    applied = []
    for fqdn in fqdns:
        paths = everpure_certificate_paths(folder, fqdn)
        if not (paths["private_key_file"].is_file() and paths["certificate_file"].is_file()):
            continue
        name = everpure_certificate_name(fqdn)
        entry = seeds.cmap(array_fqdns=seeds.seq([fqdn]), certificate_file=str(paths["certificate_file"]))
        if paths["intermediate_certificate_file"].is_file():
            entry["intermediate_certificate_file"] = str(paths["intermediate_certificate_file"])
        entry["name"] = name
        entry["private_key_file"] = str(paths["private_key_file"])
        index = next((position for position, item in enumerate(entries) if isinstance(item, dict) and (
            item.get("name") == name or list(item.get("array_fqdns") or []) == [fqdn])), None)
        if index is None:
            entries.append(entry)
        else:
            entries[index] = entry
        applied.append(fqdn)
    return seeds.dump(data), applied


def everpure_certificates_form(handle) -> None:
    """Private keys and CSRs per FlashArray / FlashBlade, signed chain uploads, and array_certificates entries."""
    context = handle.context
    state = handle.state()
    folder = intersight_policies.certificate_dir(context.output_dir, "everpure")
    subject_state = {**handle.state("ocp-certificates"), **(state.get("csr_subject") or {})}
    extra_names: dict = dict(state.get("csr_alt_names") or {})
    selected: dict[str, bool] = {}

    def appliances() -> list[str]:
        added = [value.strip().lower() for value in str(state.get("csr_extra_appliances") or "").split(",")
                 if value.strip()]
        return list(dict.fromkeys(everpure_appliances(handle.models()) + added))

    def alt_names(fqdn: str) -> list[str]:
        extra = [value.strip() for value in str(extra_names.get(fqdn) or "").split(",") if value.strip()]
        return list(dict.fromkeys([fqdn, *extra]))

    def store() -> None:
        handle.save_state({"csr_subject": {name: (item.value or "").strip() for name, item in subject.items()},
                           "csr_alt_names": dict(extra_names), "csr_extra_appliances": (extra.value or "").strip()})

    def render() -> None:
        table.clear()
        names = appliances()
        with table:
            if not names:
                ui.label("No appliances yet: add flash_arrays / flash_blades with array_fqdn to the YAML and Save, or "
                         "enter them above.").classes("muted text-sm")
                return
            for fqdn in names:
                paths = everpure_certificate_paths(folder, fqdn)
                have = [label for label, key in (("key", "private_key_file"), ("CSR", "csr"),
                                                 ("certificate", "certificate_file"),
                                                 ("intermediates", "intermediate_certificate_file"))
                        if paths[key].is_file()]
                with ui.row().classes("w-full items-center gap-3 no-wrap"):
                    box = ui.checkbox(value=selected.get(fqdn, True)).tooltip("Include when generating")
                    box.on_value_change(lambda event, fqdn=fqdn: selected.__setitem__(fqdn, bool(event.value)))
                    with ui.column().classes("gap-0").style("min-width:240px"):
                        ui.label(fqdn).classes("mono text-sm")
                        ui.label(", ".join(have) or "nothing generated yet").classes("muted text-xs")
                    names_input = ui.input("Extra DNS names (comma separated)", value=str(extra_names.get(fqdn) or "")
                                           ).props("outlined dense").classes("grow")
                    names_input.on_value_change(lambda event, fqdn=fqdn: (
                        extra_names.__setitem__(fqdn, (event.value or "").strip()), store()))
                    ui.upload(label="Signed chain", auto_upload=True, max_files=1, max_file_size=1024 * 1024,
                              on_upload=lambda event, fqdn=fqdn: upload(event, fqdn)).props(
                        "flat bordered dense accept=.crt,.cer,.pem").style("width:220px")

    async def generate() -> None:
        values = subject_values(subject)
        if values is None:
            return
        chosen = [fqdn for fqdn in appliances() if selected.get(fqdn, True)]
        if not chosen:
            ui.notify("Select at least one appliance", type="warning")
            return
        existing = [fqdn for fqdn in chosen if everpure_certificate_paths(folder, fqdn)["private_key_file"].is_file()]
        if existing:
            with ui.dialog() as dialog, ui.card().classes("dialog-surface"):
                ui.label(f"Replace the existing private keys and CSRs for {', '.join(existing)}? Certificates signed "
                         "for the old keys stop matching.").classes("text-sm")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
                    ui.button("Replace", color="negative", on_click=lambda: dialog.submit(True))
            if not await dialog:
                return
        store()
        for fqdn in chosen:
            await run.io_bound(_csr, fqdn, values, folder, fqdn, alt_names(fqdn))
            for stale in ("certificate_file", "intermediate_certificate_file"):
                everpure_certificate_paths(folder, fqdn)[stale].unlink(missing_ok=True)
        os.chmod(folder, 0o700)
        render()
        ui.notify(f"Generated {len(chosen)} keys and CSRs in {folder}", type="positive")

    def download() -> None:
        import io
        import zipfile

        csrs = [everpure_certificate_paths(folder, fqdn)["csr"] for fqdn in appliances()]
        csrs = [path for path in csrs if path.is_file()]
        if not csrs:
            ui.notify("Generate the CSRs first", type="warning")
            return
        if len(csrs) == 1:
            ui.download.file(str(csrs[0]), csrs[0].name)
            return
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in csrs:
                archive.write(path, path.name)
        ui.download.content(buffer.getvalue(), "everpure-csrs.zip")

    async def upload(event, fqdn: str) -> None:
        content = await event.file.read() if hasattr(event, "file") else event.content.read()
        paths = everpure_certificate_paths(folder, fqdn)
        problems = await run.io_bound(check_chain, content, paths["private_key_file"], fqdn)
        if any("PEM" in problem or "match" in problem for problem in problems):
            ui.notify("; ".join(problems), type="negative", multi_line=True)
            return
        server, intermediates = split_chain(content)
        await run.io_bound(write_text, paths["certificate_file"], server)
        if intermediates:
            await run.io_bound(write_text, paths["intermediate_certificate_file"], intermediates)
        else:
            paths["intermediate_certificate_file"].unlink(missing_ok=True)
        render()
        ui.notify(f"Saved the certificate for {fqdn}" + (f" ({'; '.join(problems)})" if problems else ""),
                  type="warning" if problems else "positive", multi_line=True)

    async def add_to_yaml() -> None:
        workbench = handle.workbench
        if not workbench or EVERPURE_TARGET not in workbench.specs:
            return
        text, applied = await run.io_bound(apply_everpure_certificates, await workbench.content(EVERPURE_TARGET),
                                           folder, appliances())
        if not applied:
            ui.notify("No appliance has both a generated key and an uploaded signed certificate yet", type="warning")
            return
        workbench.set_content(EVERPURE_TARGET, text, "array_certificates updated from Appliance certificates (not saved yet)")
        ui.notify(f"Added certificates for {', '.join(applied)}. Review, then Save.", type="positive")

    with card("Appliance certificates", "Generate a private key and CSR for each FlashArray / FlashBlade, send the "
                                        "CSRs to your certificate authority, upload the signed chains, then add them "
                                        "to array_certificates in the YAML. Private keys stay on this server (mode "
                                        "0600).", icon="workspace_premium", value=False):
        with ui.element("div").classes("services-grid"):
            subject = subject_inputs(subject_state)
        extra = ui.input("Additional appliance FQDNs (comma separated)", value=str(state.get("csr_extra_appliances") or ""),
                         placeholder="array03.example.com").props("outlined dense").classes("w-full")
        ui.label("Appliances come from flash_arrays and flash_blades in everpure.ezai.yaml (the example until you Save; "
                 "one row per array_fqdn, so add or remove appliances there). Each CSR uses "
                 "the FQDN as the common name and first subject alternative name.").classes("muted text-xs")
        table = ui.column().classes("w-full gap-1")
        with ui.row().classes("gap-2 items-center"):
            ui.button("Generate keys and CSRs", icon="key", on_click=generate)
            ui.button("Download CSRs", icon="download", on_click=download).props("outline")
            ui.button("Add to YAML", icon="playlist_add", on_click=add_to_yaml).props("outline").tooltip(
                "Add or update array_certificates entries for appliances with a signed certificate")
            ui.button(icon="refresh", on_click=render).props("flat round").tooltip("Reload the appliance list")

    extra.on_value_change(lambda _: (store(), render()))
    render()


# ------------------------------------------------------------------------------------------------------- GitOps

def schema_property(context, name: str) -> dict:
    """First property definition called ``name`` in the source schema (walks allOf lists too)."""
    import json

    def walk(node):
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict) and isinstance(properties.get(name), dict):
                return properties[name]
            children = node.values()
        elif isinstance(node, list):
            children = node
        else:
            return None
        for child in children:
            found = walk(child)
            if found is not None:
                return found
        return None

    try:
        schema = json.loads((context.repository / "schemas/source/cisco-ai-pods.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return walk(schema) or {}


def network_operator_default(context, nvaie: str) -> str:
    """Network Operator release certified for an NVIDIA AI Enterprise version (scripts/nvidia_support_matrix.py)."""
    import sys

    scripts = str(context.repository / "scripts")
    if scripts not in sys.path:
        sys.path.append(scripts)
    try:
        from nvidia_support_matrix import NVIDIA_SUPPORT_MATRIX
    except Exception:  # optional helper (tabulate missing, ...): keep whatever the user entered
        return ""
    version = ((NVIDIA_SUPPORT_MATRIX.get(nvaie) or {}).get("infrastructure_software") or {}).get("NVIDIA Network Operator")
    return f"v{version}" if version else ""


def gitops_form(handle) -> None:
    target = "openshift/operators.ezai.yaml"
    workbench = handle.workbench
    if not workbench or target not in workbench.specs:
        return
    context = handle.context
    data = seeds.load(workbench.load(target)[0]) or {}
    openshift = data.get("openshift") or {}
    operators = openshift.get("operators") or {}
    selected = set(operators.get("operators_to_install") or [])
    gitops = operators.get("openshift_gitops") or {}
    network = operators.get("nvidia_network_operator") or {}
    cluster_state = handle.state("ocp-cluster")
    nvaie_schema = schema_property(context, "nvidia_ai_enterprise_version")
    gpu_schema = schema_property(context, "gpu_models")
    controls: dict = {}
    pending = {"loading": True, "dirty": False}

    def changed(*_) -> None:
        if not pending["loading"]:
            pending["dirty"] = True

    with card("Operators", "Select the operators that Argo CD installs. The YAML in Variables updates as you change "
                           "these settings; review and Save it before running.", icon="extension"):
        with ui.element("div").classes("services-grid"):
            for key, label in OPERATORS.items():
                controls[key] = ui.checkbox(label, value=key in selected, on_change=changed)

    with card("NVIDIA AI Enterprise", icon="memory"):
        versions = list(nvaie_schema.get("enum") or [])
        current_nvaie = str(openshift.get("nvidia_ai_enterprise_version") or nvaie_schema.get("default") or "")
        if current_nvaie and current_nvaie not in versions:
            versions.append(current_nvaie)
        controls["nvaie"] = ui.select(versions, value=current_nvaie or None, label="NVIDIA AI Enterprise version"
                                      ).props("outlined dense").style("width:260px")
        with ui.column().classes("w-full gap-1 pl-4"):
            controls["nvidia-gpu-operator"] = ui.checkbox(NVIDIA_OPERATORS["nvidia-gpu-operator"],
                                                          value="nvidia-gpu-operator" in selected, on_change=changed)
            with ui.column().classes("w-full gap-2 pl-8") as gpu_options:
                controls["rdma"] = ui.switch("Enable GPUDirect RDMA", on_change=changed,
                                             value=bool((operators.get("nvidia_gpu_operator") or {}).get("enable_rdma", True)))
                models = list((gpu_schema.get("items") or {}).get("enum") or [])
                chosen_models = [str(item) for item in openshift.get("gpu_models") or []]
                controls["gpu_models"] = ui.select(sorted(set(models) | set(chosen_models)), value=chosen_models,
                                                   multiple=True, label="Supported GPU models in the cluster",
                                                   on_change=changed).props("outlined dense use-chips").classes("w-full")
            controls["nvidia-nim-operator"] = ui.checkbox(NVIDIA_OPERATORS["nvidia-nim-operator"] + " (adds the GPU Operator)",
                                                          value="nvidia-nim-operator" in selected, on_change=changed)
            controls["nvidia-network-operator"] = ui.checkbox(NVIDIA_OPERATORS["nvidia-network-operator"],
                                                              value="nvidia-network-operator" in selected, on_change=changed)
            with ui.column().classes("w-full gap-2 pl-8") as network_options:
                controls["network_version"] = ui.input(
                    "Network Operator version", on_change=changed,
                    value=str(network.get("network_operator_version") or network_operator_default(context, current_nvaie)),
                    validation={"Use vNN.N.N": lambda value: not value or bool(re.fullmatch(r"v\d{2,3}\.\d{1,2}\.\d{1,2}", value))},
                ).props("outlined dense").style("width:260px")
                ui.label("Defaults to the release certified for the selected NVIDIA AI Enterprise version; edit to "
                         "override.").classes("muted text-xs")
                ui.label("MAC VLAN networks (8 required)").classes("font-medium mt-2")
                entries = list(network.get("mac_vlan") or [])
                vlan_rows = []
                for index in range(MAC_VLAN_COUNT):
                    entry = entries[index] if index < len(entries) else {}
                    vlan_rows.append({"id": str(index), "master_interface": entry.get("master_interface", ""),
                                      "ip_range": entry.get("ip_range", ""),
                                      "exclude_ips": ", ".join(str(value) for value in entry.get("exclude_ips") or [])})
                vlan_grid = ui.aggrid({
                    "defaultColDef": {"editable": True, "resizable": True},
                    "columnDefs": [dict(headerName="Master interface", field="master_interface", width=200),
                                   dict(headerName="IP range (CIDR)", field="ip_range", width=200),
                                   dict(headerName="Excluded IPs (comma separated)", field="exclude_ips", flex=1)],
                    "rowData": vlan_rows, "rowHeight": 32, "headerHeight": 34, "stopEditingWhenCellsLoseFocus": True,
                    "singleClickEdit": True, ":getRowId": "params => params.data.id",
                }, theme="balham").classes("w-full").style("height:330px")

                def vlan_changed(event) -> None:
                    row = event.args.get("data") or {}
                    for item in vlan_rows:
                        if item["id"] == row.get("id"):
                            item.update({key: row.get(key, "") for key in ("master_interface", "ip_range", "exclude_ips")})
                    changed()

                vlan_grid.on("cellValueChanged", vlan_changed, args=["data"])
                rules = network.get("persistent_net_rules") or []
                ui.label(f"Persistent NIC naming rules: {len(rules)} hosts in the YAML. Collect MACs (Tools), then use "
                         "Build from inputs to rebuild them from the collected Mellanox MACs.").classes("muted text-xs")

    def nvaie_changed(event) -> None:
        default = network_operator_default(context, event.value or "")
        if default:
            controls["network_version"].set_value(default)
        changed()

    controls["nvaie"].on_value_change(nvaie_changed)

    with card("OpenShift GitOps (Argo CD)", icon="account_tree"):
        with ui.row().classes("w-full items-center gap-4"):
            controls["gitea"] = ui.switch("Deploy Gitea in the cluster", on_change=changed,
                                          value=bool((operators.get("gitea") or {}).get("enable")))
            controls["prune"] = ui.switch("Prune", value=bool(gitops.get("prune")), on_change=changed)
            controls["self_heal"] = ui.switch("Self heal", value=bool(gitops.get("self_heal")), on_change=changed)
        controls["repo"] = ui.input("GitOps repository URL", value=str(gitops.get("gitops_repo_url") or ""),
                                    on_change=changed).props("outlined dense").classes("w-full")
        hint = ui.label().classes("muted text-xs")

        def gitea_hint() -> None:
            cluster, domain = cluster_state.get("cluster_name"), cluster_state.get("base_dns_domain")
            if controls["gitea"].value:
                suggestion = gitea_repo_url(cluster, domain)
                hint.set_text("Gitea hosts the repository. " + (f"Suggested URL: {suggestion} - create the repository "
                                                                "for the lab-user account after Gitea is deployed."
                                                                if suggestion else
                                                                "Save the Cluster Deployment page to suggest its URL."))
                current_url = controls["repo"].value or ""
                if suggestion and (not current_url or current_url.startswith(GITEA_URL_PREFIX)):
                    controls["repo"].set_value(suggestion)
            else:
                hint.set_text("Use an external Git repository that Argo CD can reach (HTTPS URL).")

        controls["gitea"].on_value_change(lambda _: gitea_hint())
        gitea_hint()

        repository = dict(handle.state().get("gitops_repository") or {})
        default_directory = str(gitops_directory(context))
        current_directory = str(openshift.get("destination_directory") or "")
        with ui.column().classes("w-full gap-2 mt-2") as external:
            with ui.row().classes("w-full items-start gap-2 no-wrap git-warning"):
                ui.icon("lock", size="sm").classes("text-negative")
                ui.markdown("**Use a private repository.** Argo CD reads the operator applications from it; they "
                            "describe your cluster (names, networks, GPU models).").classes("text-sm")
            ui.label("Deploy GitOps renders the operator applications into the working copy below; Push to GitOps "
                     "repository (Automation) commits them and pushes to the URL above. Files that exist only in the "
                     "repository are kept. Store an access token in Passwords and secrets for HTTPS URLs.").classes(
                "muted text-xs")
            with ui.element("div").classes("proxy-grid"):
                controls["destination"] = ui.input(
                    "Working copy (destination_directory)", on_change=changed,
                    value=current_directory if current_directory and current_directory != EXAMPLE_GITOPS_DIRECTORY
                    else default_directory).props("outlined dense")
                controls["branch"] = ui.input("Branch", value=str(repository.get("branch") or "main")).props("outlined dense")
                controls["username"] = ui.input("Username (HTTPS)", value=str(repository.get("username") or ""),
                                                placeholder="GitHub username").props("outlined dense")
                controls["author_name"] = ui.input("Commit author name", value=str(repository.get("author_name") or "")
                                                   ).props("outlined dense")
                controls["author_email"] = ui.input("Commit author email", value=str(repository.get("author_email") or ""),
                                                    placeholder="user@example.com").props("outlined dense")
            visibility_label = ui.label().classes("text-sm")

        def save_repository(*_) -> None:
            handle.save_state({"gitops_repository": {key: (controls[key].value or "").strip() for key in
                                                     ("branch", "username", "author_name", "author_email")}})

        for key in ("branch", "username", "author_name", "author_email"):
            controls[key].on("blur", save_repository)

        async def check_visibility() -> None:
            from .environments import repository_visibility

            url = (controls["repo"].value or "").strip()
            result = await run.io_bound(repository_visibility, url) if url else "unknown"
            if result == "public":
                visibility_label.set_text("WARNING: this GitHub repository is PUBLIC. Make it private before pushing.")
                visibility_label.classes(replace="text-sm text-negative text-weight-bold")
            elif result == "private":
                visibility_label.set_text("Repository is not publicly visible.")
                visibility_label.classes(replace="text-sm text-positive")
            else:
                visibility_label.set_text("")

        external.bind_visibility_from(controls["gitea"], "value", backward=lambda value: not value)
        controls["repo"].on("blur", check_visibility)
        ui.timer(0.1, check_visibility, once=True)
    warnings = ui.label().classes("text-sm text-warning")

    def visibility() -> None:
        gpu_options.set_visibility(bool(controls["nvidia-gpu-operator"].value or controls["nvidia-nim-operator"].value))
        network_options.set_visibility(bool(controls["nvidia-network-operator"].value))

    for key in ("nvidia-gpu-operator", "nvidia-nim-operator", "nvidia-network-operator"):
        controls[key].on_value_change(lambda _: visibility())
    visibility()

    async def render() -> None:
        problems = []
        filled = [row for row in vlan_rows if str(row.get("master_interface") or "").strip()]
        if controls["nvidia-network-operator"].value and len(filled) != MAC_VLAN_COUNT:
            problems.append(f"The NVIDIA Network Operator needs all {MAC_VLAN_COUNT} MAC VLAN networks.")
        if not (controls["repo"].value or "").strip():
            problems.append("Enter the GitOps repository URL.")
        gpu_wanted = controls["nvidia-gpu-operator"].value or controls["nvidia-nim-operator"].value
        if gpu_wanted and not controls["gpu_models"].value:
            problems.append("Select the GPU models in the cluster.")
        warnings.set_text(" ".join(problems))
        current = seeds.load(await workbench.content(target))
        root = seeds.ensure(current, "openshift")
        for key in ("cluster_name", "base_dns_domain"):
            if cluster_state.get(key):
                root[key] = cluster_state[key]
        root["destination_directory"] = ((controls["destination"].value or "").strip()
                                         if not controls["gitea"].value else "") \
            or (str(root.get("destination_directory") or "") if root.get("destination_directory")
                not in (None, "", EXAMPLE_GITOPS_DIRECTORY) else str(gitops_directory(context)))
        if controls["nvaie"].value:
            root["nvidia_ai_enterprise_version"] = str(controls["nvaie"].value)
        if controls["gpu_models"].value:
            root["gpu_models"] = seeds.seq(controls["gpu_models"].value)
        node = seeds.ensure(root, "operators")
        chosen = [key for key in (*OPERATORS, *NVIDIA_OPERATORS) if controls[key].value]
        node["operators_to_install"] = seeds.seq(chosen)
        # Cilium is selected on the Cluster Deployment page; drop the setting an older operators file may hold.
        node.pop("cilium", None)
        seeds.ensure(node, "gitea")["enable"] = bool(controls["gitea"].value)
        argo = seeds.ensure(node, "openshift_gitops")
        argo["enable"] = True
        argo["gitops_repo_url"] = (controls["repo"].value or "").strip()
        argo["prune"] = bool(controls["prune"].value)
        argo["self_heal"] = bool(controls["self_heal"].value)
        if gpu_wanted:
            seeds.ensure(node, "nvidia_gpu_operator")["enable_rdma"] = bool(controls["rdma"].value)
        else:
            node.pop("nvidia_gpu_operator", None)
        if controls["nvidia-network-operator"].value:
            net = seeds.ensure(node, "nvidia_network_operator")
            if (controls["network_version"].value or "").strip():
                net["network_operator_version"] = controls["network_version"].value.strip()
            net["mac_vlan"] = seeds.seq(seeds.cmap(
                exclude_ips=seeds.seq(value.strip() for value in str(row.get("exclude_ips") or "").split(",") if value.strip()),
                ip_range=str(row.get("ip_range") or "").strip(),
                master_interface=str(row.get("master_interface") or "").strip()) for row in filled)
        workbench.set_content(target, seeds.dump(current), "Rendered from the selections above (not saved yet)")

    async def tick() -> None:
        # Debounce: render once the user pauses instead of on every keystroke.
        if pending["dirty"]:
            pending["dirty"] = False
            await render()

    ui.timer(0.5, tick)
    workbench.use_build(render)
    pending["loading"] = False


# ------------------------------------------------------------------------------------------------------- DNS Manager

def dns_manager_form(handle) -> None:
    """DNS Manager provider selection and inventory source configuration."""
    import yaml
    from pathlib import Path

    context = handle.context
    workbench = handle.workbench
    state = handle.state

    # DNS provider options
    # DNS provider options (in alphabetical order)
    DNS_PROVIDERS = {
        "active_directory": {
            "name": "Active Directory",
            "description": "LDAP-based DNS management for Windows environments",
        },
        "bind": {
            "name": "BIND DNS",
            "description": "Open-source DNS server (nsupdate)",
        },
        "bluecat": {
            "name": "BlueCat",
            "description": "BlueCat Proteus DNS platform",
        },
        "efficient_ip": {
            "name": "Efficient IP",
            "description": "EfficientIP DDI solution",
        },
        "infoblox": {
            "name": "Infoblox",
            "description": "Enterprise DNS/IPAM platform",
        },
    }

    def saved_file(relative: str) -> Path | None:
        """A page file saved in the active environment (any environment name), whose folder is context.output_dir."""
        for folder in (context.host_vars_dir, context.output_dir):
            path = folder / relative
            if path.is_file():
                return path
        return None

    def extract_dns_records_from_files():
        """Extract DNS A records from selected inventory files."""
        records = []
        # Hostnames without a domain get the OpenShift base domain, then the Active Directory domain.
        ldap_domain = (load_ldap_from_inventory() or {}).get("domain", "")
        base_domain = context.store.page_state("ocp-cluster").get("base_dns_domain") or ldap_domain

        try:
            # Extract from OpenShift if selected
            if import_openshift.value:
                openshift_path = saved_file("openshift/install.ezai.yaml")

                if openshift_path:
                    with open(openshift_path) as f:
                        ocp_data = yaml.safe_load(f)

                    if ocp_data and 'openshift' in ocp_data:
                        ocp_install = ocp_data['openshift']['install']['bare_metal']
                        base_domain = ocp_install.get('base_dns_domain', 'example.com')
                        cluster_name = ocp_install.get('cluster_name', 'cluster')

                        # Extract server hostnames and IPs
                        for server in ocp_install.get('servers', []):
                            hostname = server.get('hostname', '')
                            if not hostname:
                                continue

                            # Get first IP from interfaces
                            ip_addr = None
                            interfaces = server.get('interfaces', {})

                            # Try bond interfaces first
                            if 'bond' in interfaces and interfaces['bond']:
                                for bond in interfaces['bond']:
                                    ipv4 = bond.get('ipv4', '').split('/')[0]
                                    if ipv4:
                                        ip_addr = ipv4
                                        break

                            # Fall back to ethernet
                            if not ip_addr and 'ethernet' in interfaces:
                                for eth in interfaces['ethernet']:
                                    ipv4 = eth.get('ipv4', '').split('/')[0]
                                    if ipv4:
                                        ip_addr = ipv4
                                        break

                            if ip_addr:
                                fqdn = f"{hostname}.{base_domain}"
                                records.append({
                                    "hostname": fqdn,
                                    "ipv4": ip_addr,
                                })

                        # Add API and ingress VIPs
                        cluster_net = ocp_install.get('cluster_networking', {})
                        api_ip = cluster_net.get('api', {}).get('v4')
                        ingress_ip = cluster_net.get('ingress', {}).get('v4')

                        if api_ip:
                            records.append({
                                "hostname": f"api.{cluster_name}.{base_domain}",
                                "ipv4": api_ip,
                            })

                        if ingress_ip:
                            records.append({
                                "hostname": f"*.apps.{cluster_name}.{base_domain}",
                                "ipv4": ingress_ip,
                            })

            # Extract from the environment's Initial Inventory (workspace)
            if import_initial_inventory.value:
                for device in context.store.inventory():
                    hostname = str(device.get('hostname', '')).strip()
                    ip = str(device.get('ip', '')).strip()
                    if hostname and ip:
                        records.append({
                            "hostname": hostname if "." in hostname or not base_domain else f"{hostname}.{base_domain}",
                            "ipv4": ip,
                        })

        except Exception as e:
            print(f"Error extracting DNS records: {e}")
            import traceback
            traceback.print_exc()

        return records

    def load_ldap_from_inventory():
        """Load LDAP settings from initial_inventory.ezai.yaml shared_services."""
        try:
            shared_services = context.store.shared_services()
            ldap = shared_services.get("ldap", {})
            if ldap:
                # Extract server and port from URL if present
                url = ldap.get("url", "")
                server = ""
                port = 389
                use_ssl = False

                if url:
                    # Parse ldap://server:port or ldaps://server:port
                    if url.startswith("ldaps://"):
                        use_ssl = True
                        url = url[8:]
                    elif url.startswith("ldap://"):
                        url = url[7:]

                    # Split server and port
                    if ":" in url:
                        server, port_str = url.rsplit(":", 1)
                        try:
                            port = int(port_str)
                        except ValueError:
                            pass
                    else:
                        server = url.rstrip("/")

                # Extract domain from base_dn (e.g., DC=rich,DC=ciscolabs,DC=com -> rich.ciscolabs.com)
                base_dn = ldap.get("base_dn", "")
                domain = ""
                if base_dn:
                    # Convert DC=rich,DC=ciscolabs,DC=com to rich.ciscolabs.com
                    domain = ".".join([part[3:] for part in base_dn.split(",") if part.startswith("DC=")])

                # Note: bind_dn from LDAP config is the service account DN (e.g., CN=Network Services,...)
                # For DNS manager, we need a username, which the user will enter in the credentials section
                bind_dn = ldap.get("bind_dn", "")

                return {
                    "server": server,
                    "domain": domain,
                    "bind_dn": bind_dn,
                    "ldap_port": port,
                    "use_ssl": use_ssl or ldap.get("secure_ldap", False),
                }
        except Exception:
            pass
        return None

    def file_exists(file_path: str) -> bool:
        """Check if a file has been saved in the active environment."""
        return saved_file(file_path) is not None

    def generate_dns_config():
        """Generate dns_config.ezai.yaml based on user selections."""
        provider_key = selected_provider.value
        if not provider_key:
            return

        config = {"dns": {"providers": {}}}
        provider_name = DNS_PROVIDERS[provider_key]["name"]

        # Add selected provider configuration
        if provider_key == "active_directory":
            ldap_data = load_ldap_from_inventory()
            if ldap_data and use_shared_ldap.value:
                config["dns"]["providers"]["ad_primary"] = {
                    "type": "active_directory",
                    "use_shared_ldap": True,
                    "server": ldap_data.get("server", "dc1.example.com"),
                    "domain": ldap_data.get("domain", "example.com"),
                    "bind_dn": ldap_data.get("bind_dn", "CN=dns-automation,CN=Users,DC=example,DC=com"),
                    "ldap_port": ldap_data.get("ldap_port", 389),
                    "secure_ldap_port": 636,
                    "use_ssl": ldap_data.get("use_ssl", False),
                    "timeout": 10,
                    **AD_ZONE_DEFAULTS,
                }
            else:
                config["dns"]["providers"]["ad_primary"] = {
                    "type": "active_directory",
                    "use_shared_ldap": False,
                    "server": "dc1.example.com",
                    "domain": "example.com",
                    "bind_dn": "CN=dns-automation,CN=Users,DC=example,DC=com",
                    "ldap_port": 389,
                    "secure_ldap_port": 636,
                    "use_ssl": False,
                    "timeout": 10,
                    **AD_ZONE_DEFAULTS,
                }
        elif provider_key == "infoblox":
            config["dns"]["providers"]["infoblox_primary"] = {
                "type": "infoblox",
                "server": "infoblox.example.com",
                "api_version": "2.11",
                "username": "api_user",
                "use_ssl": True,
                "verify_ssl": True,
                "wapi_port": 443,
                "timeout": 30,
            }
        elif provider_key == "bluecat":
            config["dns"]["providers"]["bluecat_primary"] = {
                "type": "bluecat",
                "server": "bluecat.example.com",
                "username": "api_user",
                "timeout": 30,
            }
        elif provider_key == "efficient_ip":
            config["dns"]["providers"]["efficientip_primary"] = {
                "type": "efficientip",
                "server": "efficientip.example.com",
                "username": "api_user",
                "timeout": 30,
            }
        elif provider_key == "bind":
            config["dns"]["providers"]["bind_primary"] = {
                "type": "bind",
                "server": "ns1.example.com",
                "zone_file_path": "/var/lib/named/zones",
                "nsupdate": True,
                "tsig_keyfile": "/etc/named.keys/update.key",
                "timeout": 10,
            }

        # Add extracted DNS records from selected inventory sources
        dns_records = extract_dns_records_from_files()
        config["dns"]["records"] = dns_records if dns_records else []

        if not config["dns"]["records"]:
            ui.notify("No A records were found in the selected inventory sources. Save the OpenShift install file or "
                      "add devices to the Initial Inventory, then generate again.", type="warning", multi_line=True)

        # Generate YAML
        yaml_content = yaml.dump(config, default_flow_style=False, sort_keys=False, allow_unicode=True)
        workbench.set_content("dns/dns_config.ezai.yaml", yaml_content,
                              f"Generated configuration for {provider_name}")

    # Form controls
    with card("DNS Provider Selection",
              "Choose your DNS provider and select which inventory sources to import",
              icon="dns"):

        with ui.column().classes("w-full gap-4"):
            # Provider selection
            ui.label("Select DNS Provider").classes("text-base font-semibold")
            selected_provider = ui.select(
                {k: v["name"] for k, v in DNS_PROVIDERS.items()},
                label="DNS Provider",
                on_change=lambda: (ui.notify(DNS_PROVIDERS[selected_provider.value]["description"]),
                                   generate_dns_config())
            ).props("outlined dense").classes("w-full")

            ui.label("DNS Provider details").classes("muted text-xs mt-2")
            with ui.row().classes("w-full gap-2"):
                for key, provider in DNS_PROVIDERS.items():
                    ui.chip(provider["name"], on_click=lambda k=key: (
                        selected_provider.set_value(k),
                        generate_dns_config()
                    )).props("outline")

            ui.separator().classes("my-4")

            # LDAP auto-import for Active Directory
            ldap_data = load_ldap_from_inventory()
            if ldap_data:
                ui.label("LDAP Configuration from Initial Inventory").classes("text-base font-semibold mt-4")
                use_shared_ldap = ui.checkbox(
                    "Use LDAP settings from Initial Inventory's Shared Services",
                    value=True,
                    on_change=generate_dns_config
                )
                with ui.card().classes("w-full"):
                    with ui.column().classes("w-full gap-2"):
                        ui.label(f"Server: {ldap_data.get('server', 'N/A')}").classes("text-sm")
                        ui.label(f"Domain: {ldap_data.get('domain', 'N/A')}").classes("text-sm")
                        ui.label(f"Bind DN: {ldap_data.get('bind_dn', 'N/A')}").classes("text-sm muted")
                        try:
                            vault_values = context.vault.load()
                        except VaultError:
                            vault_values = {}
                        ldap_password_set = context.vault.is_set(vault_values, *intersight_policies.LDAP_SOURCE)
                        with ui.row().classes("items-center gap-1"):
                            ui.icon("check_circle" if ldap_password_set else "error_outline",
                                    color="positive" if ldap_password_set else "warning")
                            ui.label("Bind password stored in Initial Inventory - Shared services; Validate and "
                                     "Synchronize use it, so no separate Active Directory password is needed."
                                     if ldap_password_set else
                                     "Bind password not set. Store it in Initial Inventory - Shared services, or "
                                     "enter an Active Directory password under Passwords and secrets.").classes("text-sm")
                        ui.label("You can still override these settings by editing the YAML below.").classes("text-xs muted mt-2")
            else:
                use_shared_ldap = ui.checkbox("Use LDAP settings from Initial Inventory", value=False)
                use_shared_ldap.enabled = False
                ui.label("No LDAP configuration found in Initial Inventory").classes("muted text-sm")

            ui.separator().classes("my-4")

            # Inventory source selection
            ui.label("Import Inventory Sources").classes("text-base font-semibold mt-4")
            ui.label("Select which inventory files to include in the DNS configuration").classes("muted text-sm mb-2")

            with ui.column().classes("w-full gap-2"):
                import_openshift = ui.checkbox(
                    "OpenShift Cluster Deployment (openshift/install.ezai.yaml)",
                    value=file_exists("openshift/install.ezai.yaml"),
                    on_change=generate_dns_config
                )
                ui.label("Check this box to include OpenShift cluster nodes, API, and ingress from openshift/install.ezai.yaml").classes("text-xs muted ml-6")

                import_initial_inventory = ui.checkbox(
                    "Initial Inventory devices, including storage arrays",
                    value=bool(context.store.inventory()),
                    on_change=generate_dns_config
                )
                ui.label("Includes every device with a hostname and IP in this environment's Initial Inventory. Add Everpure, NetApp, "
                         "VAST, or other storage arrays there with the Storage array role").classes("text-xs muted ml-6")

            ui.separator().classes("my-4")

            # Generate button
            ui.button("Generate Configuration", icon="auto_fix_high",
                      on_click=generate_dns_config).props("unelevated")
            ui.label("Click to generate dns_config.ezai.yaml with the inventory sources checked above. "
                     "The script will automatically find and parse your inventory files to extract A records.").classes("text-xs muted")
