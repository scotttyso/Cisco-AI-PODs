"""Additional Tasks > OS Installation: register an OS image from the File Server, prepare the installation file, and
install Linux, VMware ESXi, or Windows on servers claimed in Intersight (the Intersight OS installation)."""

from __future__ import annotations

from nicegui import run, ui

from . import os_install as oi
from . import scu_support
from .custom_pages import card
from .optics_page import image_url as build_url
from .panels import CredentialsPanel
from .yaml_editor import YamlEditor
from .vault import VaultError

SERVER_COLUMNS = [
    {"name": "name", "label": "Server", "field": "name", "align": "left", "sortable": True},
    {"name": "model", "label": "Model", "field": "model", "align": "left", "sortable": True},
    {"name": "serial", "label": "Serial", "field": "serial", "align": "left"},
    {"name": "mode", "label": "Managed by", "field": "mode", "align": "left"},
    {"name": "power", "label": "Power", "field": "power", "align": "left"},
]
INTERFACE_COLUMNS = [
    {"name": "server", "label": "Server", "field": "server", "align": "left", "sortable": True},
    {"name": "name", "label": "Interface", "field": "name", "align": "left", "sortable": True},
    {"name": "mac", "label": "MAC address", "field": "mac", "align": "left"},
    {"name": "source", "label": "Found in", "field": "source", "align": "left"},
]
INSTALL_COLUMNS = [
    {"name": "server", "label": "Server", "field": "server", "align": "left"},
    {"name": "workflow", "label": "Status", "field": "workflow", "align": "left"},
    {"name": "progress", "label": "Progress", "field": "progress", "align": "left"},
    {"name": "kvm", "label": "KVM", "field": "kvm", "align": "left"},
    {"name": "error", "label": "Message", "field": "error", "align": "left",
     "style": "white-space: normal; min-width: 320px"},
]
KVM_LINKS = ('<q-td :props="props"><a v-for="link in props.row.kvm" :key="link.url" :href="link.url" target="_blank" '
             'rel="noopener" class="q-mr-sm">{{ link.name }}</a><span v-if="!props.row.kvm.length" class="muted">none</span></q-td>')
NETWORK_FIELDS = (("Netmask", "Netmask"), ("Gateway", "Gateway"), ("NameServer", "DNS server"),
                  ("AlternateNameServer", "Alternate DNS server (optional)"))
KNOWN = {"Hostname", "IpAddress", "IpConfigType", *(name for name, _label in NETWORK_FIELDS), "IpVersion", "IpV6Address",
         "IpV6Prefix", "IpV6Gateway", "secure.RootPassword", "secure.LogonPassword", "MACAddress"}
GUIDE = """
1. **Connect** with an Intersight API key (write access is needed to register images and save installation files).
2. **OS image**: choose the vendor and version, pick an ISO from the File Server, and register it. Intersight stores the
   link; the server downloads the ISO from this address while it installs, so the servers must reach it.
3. **Installation file**: use an Intersight template (it takes the standard answers) or copy one into **My files** to
   edit it, upload your own, or save a cloud-init, kickstart, or unattended file. Intersight only accepts placeholders of
   your own in a saved file (`{{ .HostName }}`, and `{{ .secure.Password }}` for a secret), so a copy of a template has its
   `.answers.` placeholders renamed.
4. **Servers**: select the servers and give each one a host name and address; the other values are shared.
5. **Install** erases the selected boot drive. The progress of every install is shown below.
"""


def option_label(item: dict) -> str:
    return item.get("label") or item.get("name") or item.get("version") or ""


def os_form(handle) -> None:
    from .pages import INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY, registration_state

    context = handle.context
    state = handle.state()
    session: dict = {"api": None, "orgs": {}, "org": None, "catalog": {}, "vendors": {}, "versions": [], "images": [],
                     "files": [], "content": {}, "servers": [], "drives": {}, "utility": {}, "installs": {},
                     "utility_links": [], "editor": None, "interfaces": {}, "interface_rows": []}
    answers_mode = None
    bulk = {"ip": "", "device": "", "drive": None, "utility": None}
    device_inputs: dict = {}
    interface_holder: dict = {}
    interface_filter = {"text": ""}
    first_load = {"yes": True}
    entries: dict = dict(state.get("servers") or {})
    common: dict = dict(state.get("common") or {})

    def persist() -> None:
        handle.save_state({"api_uri": (url.value or "").strip().rstrip("/") or "https://intersight.com",
                           "organization": organization.value or "", "vendor": vendor.value or "",
                           "version": version.value or "", "image_name": image_name.value or "",
                           "image_base_url": (base.value or "").strip(), "source": source.value,
                           "utility_models": list(utility_models.value or []),
                           "answers_mode": answers_mode.value if answers_mode else "fields",
                           "file": file_select.value or "", "servers": entries, "common": common,
                           "chosen": [row["id"] for row in table.selected] if table else []})

    def message(text: str, kind: str = "negative") -> None:
        ui.notify(text, type=kind, multi_line=True)

    def api():
        if session["api"] is None:
            raise oi.OsInstallProblem("Connect to Intersight first.")
        return session["api"]

    async def call(function, *arguments):
        """Run a blocking Intersight call; problems are reported to the user and return None."""
        try:
            return await run.io_bound(function, *arguments)
        except oi.ImportProblem as error:
            message(str(error))
            return None

    # ------------------------------------------------------------------ connection and lists
    async def connect() -> None:
        try:
            key_id, secret_key = credentials(context.vault)
        except VaultError as error:
            message(str(error))
            return
        if not key_id or not secret_key:
            message("Save the Intersight API key ID and secret key first.")
            return
        connect_button.disable()
        connected.set_text("Connecting...")
        try:
            session["api"] = await run.io_bound(oi.WritableApi, url.value, key_id, secret_key)
            orgs = await run.io_bound(session["api"].organizations)
            session["vendors"] = await run.io_bound(oi.vendors, session["api"])
        except oi.ImportProblem as error:
            connected.set_text("")
            message(str(error))
            return
        finally:
            connect_button.enable()
        session["orgs"] = {item["Name"]: item for item in orgs}
        organization.set_options(list(session["orgs"]), value=state.get("organization") if state.get(
            "organization") in session["orgs"] else next(iter(session["orgs"]), None))
        names = [name for name in oi.LINUX_VENDORS + ("VMware", "Microsoft") if name in session["vendors"]]
        vendor.set_options(names, value=state.get("vendor") if state.get("vendor") in names else None)
        connected.set_text(f"Connected: {len(session['orgs'])} organizations.")
        await load_organization()

    async def load_organization() -> None:
        name = organization.value
        if not name or session["api"] is None:
            return
        session["org"] = session["orgs"][name]
        session["catalog"] = await call(oi.catalogs, session["api"], session["org"]) or {}
        if session["catalog"]:
            session["images"] = await call(oi.image_links, session["api"], session["catalog"]["repository"]) or []
            session["files"] = await call(oi.config_files, session["api"], session["catalog"]) or []
        session["servers"] = await call(oi.servers, session["api"], session["org"]["Moid"]) or []
        await load_utility()
        show_images()
        show_files()
        fill_filters()
        apply_filter(set(state.get("chosen") or []) if first_load.pop("yes", False) else None)

    async def load_versions() -> None:
        if not vendor.value or session["api"] is None:
            version.set_options([])
            return
        session["versions"] = await call(oi.versions, session["api"], session["vendors"][vendor.value]) or []
        options = {item["moid"]: item["version"] for item in session["versions"]}
        saved = state.get("version") if state.get("version") in options else None
        version.set_options(options, value=saved or next(iter(options), None))
        editor.language = oi.FILE_LANGUAGE.get(vendor.value, "Shell")
        show_files()

    # ------------------------------------------------------------------ File Server lists
    def media_names(suffixes: tuple[str, ...], utility: bool) -> list[str]:
        """File names on the File Server read now, so a file uploaded after the page opened is offered too."""
        if not context.media_dir.is_dir():
            return []
        names = (path.name for path in context.media_dir.glob("*") if path.is_file() and not path.name.startswith(".")
                 and path.suffix.lower() in suffixes and oi.is_utility_image(path.name) == utility)
        return sorted(names, key=str.casefold)

    def refresh_images() -> None:
        iso.set_options(media_names((".iso",), False), value=iso.value)

    def refresh_utility_files() -> None:
        utility_file.set_options(media_names((".iso", ".bin"), True), value=utility_file.value)

    # ------------------------------------------------------------------ Server Configuration Utility
    async def load_utility() -> None:
        session["utility"] = {}
        session["utility_links"] = (await call(oi.utility_links, session["api"], session["catalog"]["repository"])
                                    if session["catalog"] else None) or []
        utility_table.rows = session["utility_links"]
        utility_table.update()
        models = sorted({row["model"] for row in session["servers"] if row.get("model")} | set(utility_models.value or []))
        utility_models.set_options(models)

    def pick_utility() -> None:
        """The name, version, and (when the name says which family) the models come from the file name."""
        name = utility_file.value
        if not name:
            return
        utility_name.set_value(name)
        utility_version.set_value(oi.utility_version(name))
        known = sorted({row["model"] for row in session["servers"] if row.get("model")} | set(utility_models.value or []))
        utility_models.set_value(oi.default_models(name, known) or list(utility_models.value or []))

    async def register_utility() -> None:
        if not (utility_file.value and (utility_name.value or "").strip() and (utility_version.value or "").strip()
                and utility_models.value):
            message("Choose the file, a name, the version, and the server models it supports.", "warning")
            return
        link = build_url(base.value, utility_file.value)
        if not link:
            message("Enter the address the servers use to download the image.", "warning")
            return
        done = await call(oi.register_utility, api(), session["catalog"]["repository"], utility_name.value.strip(),
                          utility_version.value.strip(), list(utility_models.value), link)
        if done:
            ui.notify(("Registered " if done["created"] else "Updated ") + utility_name.value, type="positive")
            await load_utility()
            await servers_changed()
        persist()

    def show_supported() -> None:
        """The operating systems the chosen utility image installs, per server model, read from the image itself."""
        if not utility_file.value:
            message("Choose the utility image on the File Server first.", "warning")
            return
        try:
            models = sorted(scu_support.load(context.media_dir / utility_file.value)["models"])
        except (scu_support.ScuError, OSError, ValueError) as error:
            message(f"{utility_file.value} cannot be read: {error}", "warning")
            return
        selected = [row["model"].upper() for row in table.selected if row.get("model")]
        with ui.dialog() as dialog, ui.card().classes("dialog-surface").style("width:min(760px,94vw)"):
            ui.label(f"Operating systems {utility_file.value} installs").classes("text-lg font-medium")
            chooser = ui.select(models, value=next((item for item in selected if item in models), models[0]),
                                label="Server model", with_input=True).props("outlined dense").classes("w-full")

            @ui.refreshable
            def listing() -> None:
                listed = scu_support.systems(context.media_dir / utility_file.value, chooser.value) or {}
                ui.table(columns=[{"name": "os", "label": "Operating system", "field": "os", "align": "left"},
                                  {"name": "versions", "label": "Versions", "field": "versions", "align": "left",
                                   "style": "white-space: normal"}],
                         rows=[{"os": scu_support.DISPLAY.get(name, name), "versions": ", ".join(versions)}
                               for name, versions in sorted(listed.items())],
                         row_key="os").props("dense flat").classes("w-full")

            listing()
            chooser.on_value_change(lambda _event: listing.refresh())
            with ui.row().classes("justify-end w-full"):
                ui.button("Close", on_click=dialog.close).props("flat")
        dialog.open()

    async def delete_utility() -> None:
        if not utility_table.selected:
            message("Select a utility image first.", "warning")
            return
        for row in utility_table.selected:
            await call(oi.delete_utility, api(), row["moid"])
        utility_table.selected = []
        await load_utility()
        await servers_changed()

    # ------------------------------------------------------------------ OS image
    def show_images() -> None:
        images.rows = session["images"]
        images.update()

    def pick_iso() -> None:
        if iso.value:
            image_name.set_value(iso.value)

    async def register() -> None:
        if not (vendor.value and version.value and iso.value and (image_name.value or "").strip()):
            message("Choose the vendor, the version, an ISO, and a name.", "warning")
            return
        link = build_url(base.value, iso.value or "")
        if not link:
            message("Enter the address the servers use to download the image.", "warning")
            return
        label = next(item["version"] for item in session["versions"] if item["moid"] == version.value)
        done = await call(oi.register_image, api(), session["catalog"]["repository"], image_name.value.strip(),
                          vendor.value, label, link)
        if done:
            ui.notify(("Registered " if done["created"] else "Updated ") + image_name.value, type="positive")
            await load_organization()
        persist()

    async def delete_image() -> None:
        rows = images.selected
        if not rows:
            message("Select an image link first.", "warning")
            return
        for row in rows:
            await call(oi.delete_image_link, api(), row["moid"])
        images.selected = []
        await load_organization()

    # ------------------------------------------------------------------ installation file
    def visible_files() -> list[dict]:
        shared = source.value == "template"
        rows = [item for item in session["files"] if item["shared"] == shared]
        chosen = version.value
        matching = [item for item in rows if chosen in item["distributions"]]
        return matching or rows

    def show_files() -> None:
        rows = visible_files()
        file_select.set_options({item["moid"]: item["name"] + ("" if item["shared"] else " (mine)") for item in rows},
                                value=file_select.value if any(item["moid"] == file_select.value for item in rows) else None)
        file_name.set_visibility(source.value == "mine")
        file_buttons.set_visibility(source.value == "mine")
        template_buttons.set_visibility(source.value == "template")
        upload.set_visibility(source.value == "mine")

    async def open_file() -> None:
        moid = file_select.value
        if not moid:
            return
        content = session["content"].get(moid)
        if content is None:
            content = await call(oi.config_file_content, api(), moid)
            session["content"][moid] = content
        item = next(item for item in session["files"] if item["moid"] == moid)
        editor.set_value(content or "")
        file_name.set_value(item["name"])
        describe()
        settings.refresh()
        persist()

    def describe() -> None:
        if source.value == "template":
            placeholder_label.set_text("An Intersight template takes the standard answers: host name, IP configuration, "
                                       "DNS servers, and the password.")
            return
        names = oi.placeholders(editor.value or "")
        placeholder_label.set_text(("Placeholders: " + ", ".join(names)) if names else "No placeholders in this file.")

    def copy_to_mine() -> None:
        text = oi.custom_copy(editor.value or "")
        source.set_value("mine")
        editor.set_value(text)
        file_name.set_value((file_name.value or "template") + "-custom")
        file_select.set_value(None)
        describe()
        ui.notify("Copied. Review the placeholders, give the file a name, and save it.", type="positive")

    async def save_file() -> None:
        distributions = [version.value] if version.value else []
        done = await call(oi.save_config_file, api(), session["catalog"], file_name.value or "", editor.value or "",
                          distributions)
        if done:
            session["content"][done["moid"]] = editor.value
            ui.notify(("Saved " if done["created"] else "Updated ") + file_name.value, type="positive")
            await load_organization()
            file_select.set_value(done["moid"])

    async def delete_file() -> None:
        if not file_select.value:
            message("Select one of your files first.", "warning")
            return
        await call(oi.delete_config_file, api(), file_select.value)
        file_select.set_value(None)
        await load_organization()

    async def uploaded(event) -> None:
        editor.set_value(await event.file.text())
        file_name.set_value(event.file.name.rsplit(".", 1)[0])
        describe()
        settings.refresh()
        upload.reset()

    # ------------------------------------------------------------------ servers and values
    def fill_filters() -> None:
        for select, field in ((model_filter, "model"), (mode_filter, "mode"), (power_filter, "power")):
            values = sorted({str(row[field]) for row in session["servers"] if row.get(field)})
            select.set_options(values, value=select.value if select.value in values else None)

    def apply_filter(keep: set | None = None) -> None:
        """Show the servers that match every filter; servers that stay visible keep their selection."""
        keep = {row["id"] for row in table.selected} if keep is None else keep
        text = (search.value or "").strip().lower()
        rows = [row for row in session["servers"]
                if (not text or text in " ".join(str(row.get(key, "")) for key in ("name", "model", "serial")).lower())
                and (not model_filter.value or row["model"] == model_filter.value)
                and (not mode_filter.value or row["mode"] == mode_filter.value)
                and (not power_filter.value or row["power"] == power_filter.value)]
        table.rows = rows
        table.selected = [row for row in rows if row["id"] in keep]
        table.update()
        count.set_text(f"{len(rows)} of {len(session['servers'])} servers")
        settings.refresh()

    async def servers_changed() -> None:
        chosen = {row["id"]: row for row in table.selected}
        for moid, row in chosen.items():
            entries.setdefault(moid, {"Hostname": row["name"]})
            if moid not in session["drives"] and session["api"] is not None and row["device"]:
                session["drives"][moid] = await call(oi.boot_drives, session["api"], row["device"]) or []
            if moid not in session["interfaces"] and session["api"] is not None:
                session["interfaces"][moid] = await call(oi.interfaces, session["api"], row) or []
            if row["model"] not in session["utility"] and session["api"] is not None:
                session["utility"][row["model"]] = await call(oi.utility_images, session["api"], session["catalog"], row["model"]) or []
        if answers_mode.value == "yaml" and session["editor"] is not None:
            await apply_answers()
            session["editor"].set_value(answers_text())
        settings.refresh()
        persist()

    def answers_text() -> str:
        """The selected servers' answers as YAML (the password is never included)."""
        servers = {}
        for row in table.selected:
            entry = entries.get(row["id"]) or {}
            values = {key: value for key, value in entry.items() if key not in ("drive", "utility")}
            values.setdefault("Hostname", row["name"])
            models = session["utility"].get(row["model"]) or []
            values["BootDrive"] = entry.get("drive")
            values["UtilityImage"] = next((item["name"] for item in models if item["moid"] == entry.get("utility")), None)
            servers[row["name"]] = values
        extra = [name for name in file_names() if name not in KNOWN and not name.startswith("secure.")]
        shared = ("IpConfigType", *(name for name, _label in NETWORK_FIELDS),
                  *(("Edition", "ProductKey") if vendor.value == "Microsoft" else ()), *extra)
        return oi.answers_yaml(common, servers, shared, ("Hostname", "IpAddress", "NetworkDevice", "BootDrive", "UtilityImage"))

    async def apply_answers() -> bool:
        """Read the YAML back into the values the install uses; false (with a message) when it is not usable."""
        try:
            new_common, servers = oi.parse_answers(await session["editor"].get_value())
        except oi.OsInstallProblem as error:
            message(str(error))
            return False
        common.clear()
        common.update(new_common)
        rows = {row["name"]: row for row in table.selected}
        for name in [name for name in servers if name not in rows]:
            message(f"{name} is not a selected server; its answers are ignored.", "warning")
        for name, values in servers.items():
            row = rows.get(name)
            if row is None:
                continue
            entry = entries.setdefault(row["id"], {})
            values = dict(values)
            drive, utility = values.pop("BootDrive", None), values.pop("UtilityImage", None)
            entry.update(values)
            if drive:
                entry["drive"] = drive
            models = session["utility"].get(row["model"]) or []
            chosen = next((item["moid"] for item in models if item["name"] == utility), None)
            if chosen:
                entry["utility"] = chosen
            elif utility:
                message(f"{name}: no utility image named {utility} supports this model.", "warning")
        return True

    async def answers_mode_changed() -> None:
        if answers_mode.value == "yaml":
            if session["editor"] is None:
                with yaml_box:
                    session["editor"] = YamlEditor(answers_text(), None, height="360px")
            else:
                session["editor"].set_value(answers_text())
            yaml_box.set_visibility(True)
            fields_box.set_visibility(False)
        else:
            if session["editor"] is not None and not await apply_answers():
                answers_mode.set_value("yaml")
                return
            yaml_box.set_visibility(False)
            fields_box.set_visibility(True)
            settings.refresh()
        persist()

    def file_names() -> list[str]:
        return oi.placeholders(editor.value or "") if source.value == "mine" else []

    def number_servers() -> None:
        """The first selected server (in table order) gets the starting values and each next one the following values; the
        boot drive and utility image are chosen by name for every selected server that has them."""
        chosen = {row["id"] for row in table.selected}
        ordered = [row for row in table.rows if row["id"] in chosen]
        if not ordered:
            message("Select the servers first.", "warning")
            return
        ip, device = (bulk["ip"] or "").strip(), (bulk["device"] or "").strip()
        if not (ip or device or bulk["drive"] or bulk["utility"]):
            message("Enter a starting IP address or network device, or choose a boot drive or utility image.", "warning")
            return
        try:
            addresses = oi.sequence_ips(ip, len(ordered)) if ip else None
            devices = oi.sequence_devices(device, len(ordered)) if device else None
        except oi.OsInstallProblem as error:
            message(str(error), "warning")
            return
        skipped = []
        for index, row in enumerate(ordered):
            entry = entries.setdefault(row["id"], {"Hostname": row["name"]})
            if addresses:
                entry["IpAddress"] = addresses[index]
            if devices:
                entry["NetworkDevice"] = devices[index]
            if bulk["drive"]:
                drive = next((item for item in session["drives"].get(row["id"], []) if item["name"] == bulk["drive"]), None)
                if drive:
                    entry["drive"] = drive["id"]
                else:
                    skipped.append(f"{row['name']} has no boot drive {bulk['drive']}")
            if bulk["utility"]:
                image = next((item for item in session["utility"].get(row["model"], [])
                              if item["name"] == bulk["utility"]), None)
                if image:
                    entry["utility"] = image["moid"]
                else:
                    skipped.append(f"{row['name']}: {bulk['utility']} does not support {row['model']}")
        persist()
        settings.refresh()
        ui.notify(f"Applied to {len(ordered)} servers", type="positive")
        if skipped:
            message("Not applied: " + "; ".join(skipped), "warning")

    def set_device(server_id: str, mac: str) -> None:
        entries.setdefault(server_id, {})["NetworkDevice"] = mac
        field = device_inputs.get(server_id)
        if field is not None:
            field.set_value(mac)

    def interface_selected(event) -> None:
        """One interface per server: the newly selected row replaces an earlier choice, and its MAC address fills the
        server's network device."""
        table_ = event.sender
        by_server: dict[str, list[dict]] = {}
        for row in table_.selected:
            by_server.setdefault(row["server_id"], []).append(row)
        kept = []
        for server_id, rows in by_server.items():
            current = entries.get(server_id, {}).get("NetworkDevice")
            fresh = [row for row in rows if row["mac"] != current] or rows
            kept.append(fresh[-1])
            set_device(server_id, fresh[-1]["mac"])
        for row in session["interface_rows"]:
            if row["server_id"] not in by_server and entries.get(row["server_id"], {}).get("NetworkDevice") == row["mac"]:
                set_device(row["server_id"], "")
        table_.selected = kept
        persist()

    def interface_by_name(name: str | None) -> None:
        """Use the interface with this name (for example eno5) on every selected server that has it."""
        if not name:
            return
        chosen, missing = [], []
        for server in table.selected:
            match = next((row for row in session["interface_rows"]
                          if row["server_id"] == server["id"] and row["name"] == name), None)
            if match:
                set_device(server["id"], match["mac"])
                chosen.append(match)
            else:
                missing.append(server["name"])
        interface_holder["table"].selected = chosen
        persist()
        if missing:
            message(f"No interface named {name} on: {', '.join(missing)}", "warning")
        else:
            ui.notify(f"{name} selected on {len(chosen)} servers", type="positive")

    def first_interfaces() -> None:
        first = {}
        for row in session["interface_rows"]:
            first.setdefault(row["server_id"], row)
        for server_id, row in first.items():
            set_device(server_id, row["mac"])
        interface_holder["table"].selected = list(first.values())
        persist()

    @ui.refreshable
    def settings() -> None:
        rows = table.selected if table else []
        if not rows:
            ui.label("Select the servers above.").classes("muted text-sm")
            return
        vendor_name = vendor.value or ""
        extra = [name for name in file_names() if name not in KNOWN and not name.startswith("secure.")]
        with ui.row().classes("w-full gap-3"):
            ui.select(["static", "DHCP"], value=common.get("IpConfigType", "static"), label="IP configuration",
                      on_change=lambda event: (common.update(IpConfigType=event.value), persist())).props(
                "outlined dense").classes("min-w-40")
            for name, label in NETWORK_FIELDS:
                ui.input(label, value=common.get(name, ""), on_change=lambda event, name=name: (
                    common.update({name: event.value}), persist())).props("outlined dense").classes("min-w-60 grow")
            if vendor_name == "Microsoft":
                for name, label in (("Edition", "Windows edition (for example DatacenterCore)"),
                                    ("ProductKey", "Product key (optional)")):
                    ui.input(label, value=common.get(name, ""), on_change=lambda event, name=name: (
                        common.update({name: event.value}), persist())).props("outlined dense").classes("min-w-60 grow")
            for name in extra:
                ui.input(name, value=common.get(name) or oi.PLACEHOLDER_DEFAULTS.get(name, ""),
                         on_change=lambda event, name=name: (common.update({name: event.value}), persist())).props(
                    "outlined dense").classes("min-w-60 grow")
        with ui.row().classes("w-full items-center gap-3"):
            ui.input("Starting IP address", value=bulk["ip"], placeholder="10.0.0.11",
                     on_change=lambda event: bulk.update(ip=event.value)).props("outlined dense").classes("min-w-48")
            ui.input("Starting network device or MAC address", value=bulk["device"], placeholder="00:25:B5:A5:00:01",
                     on_change=lambda event: bulk.update(device=event.value)).props("outlined dense").classes("min-w-72")
            drive_names = sorted({item["name"] for row in rows for item in session["drives"].get(row["id"], [])})
            utility_names = sorted({item["name"] for row in rows for item in session["utility"].get(row["model"], [])})
            ui.select(drive_names, value=bulk["drive"] if bulk["drive"] in drive_names else None, label="Boot drive for all",
                      clearable=True, on_change=lambda event: bulk.update(drive=event.value)).props(
                "outlined dense").classes("min-w-56")
            ui.select(utility_names, value=bulk["utility"] if bulk["utility"] in utility_names else None,
                      label="Utility image for all", clearable=True,
                      on_change=lambda event: bulk.update(utility=event.value)).props("outlined dense").classes("min-w-56")
            ui.button("Apply to the selected servers", icon="playlist_add_check", on_click=number_servers).props(
                "outline dense").tooltip("Applies the values above: the first selected server gets the starting values and each following "
                                         "server the next ones, in the order of the table. A MAC address counts up in "
                                         "hexadecimal; a name such as eno5 counts up its number.")
        ui.label("Each server needs an IP address (unless it uses DHCP) and, optionally, the network device or MAC "
                 "address to configure. The starting values are counted up over the selected servers; the boot drive and "
                 "utility image are set by name on every selected server that has them.").classes("muted text-xs")
        interface_rows = [{**item, "key": f"{item['server_id']}|{item['mac']}"} for row in rows
                          for item in session["interfaces"].get(row["id"], [])]
        session["interface_rows"] = interface_rows
        ui.label("Network interfaces of the selected servers, from Intersight (host interfaces and profile vNICs). Select "
                 "one per server to use its MAC address as the network device.").classes("muted text-xs")
        interface_search = ui.input("Filter interfaces", value=interface_filter["text"],
                                    placeholder="server, interface, or MAC address").props(
            "outlined dense clearable").classes("w-full")
        interface_search.on_value_change(lambda event: interface_filter.update(text=event.value or ""))
        interface_table = ui.table(columns=INTERFACE_COLUMNS, rows=interface_rows, row_key="key", selection="multiple").props(
            "dense flat").classes("w-full")
        interface_table.bind_filter_from(interface_search, "value")
        interface_table.selected = [
            item for item in interface_rows if (entries.get(item["server_id"]) or {}).get("NetworkDevice") == item["mac"]]
        interface_table.on("selection", interface_selected)
        interface_holder["table"] = interface_table
        if not interface_rows:
            ui.label("No interfaces found for the selected servers: enter the network device or MAC address by hand."
                     ).classes("text-warning text-xs")
        with ui.row().classes("items-center gap-3"):
            names = sorted({item["name"] for item in interface_rows if item["name"]}, key=str.casefold)
            ui.select(names, label="Use this interface on every server", clearable=True,
                      on_change=lambda event: interface_by_name(event.value)).props("outlined dense").classes("min-w-64")
            ui.button("Use the first interface of each server", icon="done_all", on_click=first_interfaces).props(
                "outline dense")
        for row in rows:
            entry = entries.setdefault(row["id"], {"Hostname": row["name"]})
            drives = session["drives"].get(row["id"]) or []
            models = session["utility"].get(row["model"]) or []
            with ui.row().classes("w-full items-center gap-3 no-wrap"):
                ui.label(row["name"]).classes("font-medium min-w-36")
                ui.input("Host name", value=entry.get("Hostname", ""), on_change=lambda event, entry=entry: (
                    entry.update(Hostname=event.value), persist())).props("outlined dense").classes("min-w-48")
                ui.input("IP address", value=entry.get("IpAddress", ""), on_change=lambda event, entry=entry: (
                    entry.update(IpAddress=event.value), persist())).props("outlined dense").classes("min-w-40")
                device_inputs[row["id"]] = ui.input(
                    "Network device or MAC address", value=entry.get("NetworkDevice", ""),
                    on_change=lambda event, entry=entry: (entry.update(NetworkDevice=event.value), persist())).props(
                    "outlined dense").classes("min-w-56")
                options = {item["id"]: item["label"] for item in drives}
                ui.select(options, value=entry.get("drive") if entry.get("drive") in options else next(iter(options), None),
                          label="Boot drive (erased)", on_change=lambda event, entry=entry: (
                              entry.update(drive=event.value), persist())).props("outlined dense").classes("min-w-64 grow")
                scu = {item["moid"]: f"{item['name']} {item['version']}" + (" (mine)" if item["own"] else "") for item in models}
                ui.select(scu, value=entry.get("utility") if entry.get("utility") in scu else next(iter(scu), None),
                          label="Utility image", on_change=lambda event, entry=entry: (
                              entry.update(utility=event.value), persist())).props("outlined dense").classes("min-w-56")
                if not options:
                    ui.label("No virtual drive found").classes("text-warning text-xs")
                if not scu:
                    ui.label("No utility image supports this model: register one above").classes("text-warning text-xs")
                entry.setdefault("drive", next(iter(options), None))
                entry.setdefault("utility", next(iter(scu), None))

    # ------------------------------------------------------------------ install
    def build_requests() -> list[tuple[dict, dict]]:
        if not (password.value or "").strip():
            raise oi.OsInstallProblem("Enter the root / administrator password for the installed servers.")
        if not file_select.value:
            raise oi.OsInstallProblem("Select the installation file.")
        image = next((row for row in images.selected), None)
        if image is None:
            raise oi.OsInstallProblem("Select the OS image link in the OS image table.")
        shared = source.value == "template"
        names = None if shared else oi.placeholders(editor.value or "")
        requests = []
        for row in table.selected:
            entry = entries.get(row["id"]) or {}
            drive = next((item for item in session["drives"].get(row["id"], []) if item["id"] == entry.get("drive")), None)
            if drive is None or not entry.get("utility"):
                raise oi.OsInstallProblem(f"{row['name']}: choose the boot drive and the utility image.")
            values = {**common, **{key: value for key, value in entry.items() if key not in ("drive", "utility")}}
            if shared:
                values = {"hostname": values.get("Hostname"), "ip_config": values.get("IpConfigType", "static"),
                          "ip": values.get("IpAddress"), "netmask": values.get("Netmask"),
                          "gateway": values.get("Gateway"), "network_device": values.get("NetworkDevice"),
                          "dns": ", ".join(item for item in (values.get("NameServer"), values.get("AlternateNameServer")) if item),
                          "edition": values.get("Edition"), "product_key": values.get("ProductKey")}
            body = oi.install_body(session["org"]["Moid"], row, image["moid"], file_select.value,
                                   entry["utility"], image["vendor"], values, password.value, oi.drive_target(drive),
                                   bool(override_boot.value), names)
            requests.append((row, body))
        return requests

    def compatibility(rows: list[dict], image: dict) -> list[str]:
        """Servers whose utility image does not list the chosen operating system for their model."""
        problems = []
        for row in rows:
            entry = entries.get(row["id"]) or {}
            chosen = next((item for item in session["utility"].get(row["model"], []) if item["moid"] == entry.get("utility")), None)
            path = context.media_dir / chosen["file"] if chosen and chosen.get("file") else None
            if path is None or not path.is_file():
                continue
            try:
                result = scu_support.check(path, row["model"], image.get("vendor") or "", image.get("version") or "")
            except (scu_support.ScuError, OSError, ValueError):
                continue
            if result["state"] == "unsupported":
                problems.append(f"{row['name']}: {result['message']}")
        return problems

    async def install() -> None:
        if answers_mode.value == "yaml" and session["editor"] is not None and not await apply_answers():
            return
        try:
            requests = build_requests()
        except oi.OsInstallProblem as error:
            message(str(error), "warning")
            return
        names = ", ".join(row["name"] for row, _body in requests)
        problems = compatibility([row for row, _body in requests], images.selected[0])
        with ui.dialog() as dialog, ui.card().classes("dialog-surface").style("width:min(640px,94vw)"):
            ui.label("Erase and install").classes("text-lg font-medium")
            for problem in problems:
                ui.label(problem).classes("text-negative text-sm")
            if problems:
                ui.label("Intersight stops this installation part way through. Choose another OS image or a utility image "
                         "that lists it.").classes("text-sm")
            ui.label(f"Installs {images.selected[0]['name']} on {names}. The selected boot drive of each server is "
                     "erased and the servers restart. This cannot be undone.").classes("text-sm")

            async def confirmed() -> None:
                dialog.close()
                for row, body in requests:
                    moid = await call(oi.start_install, api(), body)
                    if moid:
                        session["installs"][moid] = {"server": row["name"], "kvm": row.get("kvm") or [], "workflow": "STARTING"}
                        ui.notify(f"Install started on {row['name']}", type="positive")
                await poll()

            with ui.row().classes("justify-end w-full"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Install anyway" if problems else "Erase and install", icon="warning",
                          on_click=confirmed).props("color=negative")
        dialog.open()

    async def poll() -> None:
        if session["api"] is None or not session["installs"]:
            return
        rows = []
        for moid, info in session["installs"].items():
            if not info.get("done"):
                status = await call(oi.install_status, session["api"], moid)
                if status:
                    info.update(error=status["error"], workflow=status["workflow"], done=status["done"],
                                progress=f"{status['progress']:.0f}%" if status["progress"] is not None else "")
                    if status["done"]:
                        ui.notify(f"{info['server']}: {status['workflow'].title() or 'finished'}"
                                  + (f". {status['error']}" if status["error"] else ""),
                                  type="negative" if status["workflow"] != "COMPLETED" else "positive", multi_line=True)
            rows.append(info)
        installs.rows = rows
        installs.visible = bool(rows)
        installs.update()

    # ------------------------------------------------------------------ page
    with card("How it works", icon="info", value=False):
        ui.markdown(GUIDE)

    with card("Intersight account", "Registering images and saving installation files changes the Intersight account.",
              icon="cloud"):
        url = ui.input("Intersight URL", value=state.get("api_uri") or registration_state(context).get(
            "api_uri", "https://intersight.com")).props("outlined dense").classes("w-full")
        CredentialsPanel(context, lambda: [INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY], title="API key", embedded=True,
                         on_change=handle.refresh_credentials)
        with ui.row().classes("items-center gap-3 w-full"):
            connect_button = ui.button("Connect", icon="power", on_click=connect)
            connected = ui.label().classes("muted text-sm")
            organization = ui.select([], label="Organization").props("outlined dense").classes("min-w-60")
            organization.on_value_change(lambda _event: load_organization())

    with card("OS image", "Register an ISO from the File Server as an Intersight OS image link.", icon="album"):
        with ui.row().classes("w-full gap-3 no-wrap"):
            vendor = ui.select([], label="Vendor").props("outlined dense").classes("min-w-48")
            version = ui.select([], label="Version", with_input=True).props("outlined dense").classes("grow")
            vendor.on_value_change(lambda _event: load_versions())
            version.on_value_change(lambda _event: (show_files(), persist()))
        files = media_names((".iso",), False)
        iso = ui.select(files, value=state.get("image_name") if state.get("image_name") in files else None,
                        label="Image on the File Server", with_input=True).props("outlined dense").classes("w-full")
        if not files:
            ui.label("No OS image (.iso) in the File Server folder yet. Upload it on the File Server page; the list "
                     "refreshes each time you open it.").classes("text-warning text-sm")
        base = ui.input("Address the servers use to download it", value=state.get("image_base_url") or context.media_url,
                        placeholder="https://<this server>/os-images").props("outlined dense").classes("w-full")
        image_name = ui.input("Name of the OS image link", value=state.get("image_name", "")).props(
            "outlined dense").classes("w-full")
        iso.on_value_change(lambda _event: pick_iso())
        iso.on("popup-show", lambda _event: refresh_images())
        ui.button("Register image link", icon="app_registration", on_click=register)
        images = ui.table(columns=[{"name": "name", "label": "Name", "field": "name", "align": "left"},
                                   {"name": "vendor", "label": "Vendor", "field": "vendor", "align": "left"},
                                   {"name": "version", "label": "Version", "field": "version", "align": "left"},
                                   {"name": "link", "label": "Address", "field": "link", "align": "left"}],
                          rows=[], row_key="moid", selection="single").props("dense flat").classes("w-full")
        ui.label("Select the image link to install, or delete it.").classes("muted text-xs")
        ui.button("Delete selected link", icon="delete", on_click=delete_image).props("flat dense")

    with card("Server Configuration Utility", "The install boots the server into this image first. Intersight's own images "
                                              "cover M6 and newer servers; register one for older servers or another "
                                              "version.", icon="memory"):
        utility_files = media_names((".iso", ".bin"), True)
        utility_file = ui.select(utility_files, label="Utility image on the File Server", with_input=True).props(
            "outlined dense").classes("w-full")
        with ui.row().classes("w-full gap-3 no-wrap"):
            utility_name = ui.input("Name of the utility image link").props("outlined dense").classes("grow")
            utility_version = ui.input("Version (from the file name)", placeholder="6.3(2c)").props("outlined dense").classes("min-w-40")
        utility_models = ui.select(list(state.get("utility_models") or []), value=list(state.get("utility_models") or []),
                                   label="Server models it supports", multiple=True, with_input=True,
                                   new_value_mode="add-unique").props("outlined dense use-chips").classes("w-full")
        utility_file.on_value_change(lambda _event: pick_utility())
        utility_file.on("popup-show", lambda _event: refresh_utility_files())
        with ui.row().classes("gap-2"):
            ui.button("Register utility image", icon="app_registration", on_click=register_utility)
            ui.button("Supported operating systems", icon="checklist", on_click=show_supported).props("outline")
        utility_table = ui.table(columns=[{"name": "name", "label": "Name", "field": "name", "align": "left"},
                                          {"name": "version", "label": "Version", "field": "version", "align": "left"},
                                          {"name": "models", "label": "Models", "field": "models", "align": "left"},
                                          {"name": "link", "label": "Address", "field": "link", "align": "left"}],
                                 rows=[], row_key="moid", selection="multiple").props("dense flat").classes("w-full")
        ui.button("Delete selected", icon="delete", on_click=delete_utility).props("flat dense")

    with card("Installation file", "Intersight templates take the standard answers. Save your own file for anything "
                                   "else; its placeholders are filled in below.", icon="description"):
        source = ui.radio({"template": "Intersight template", "mine": "My files"},
                          value=state.get("source") if state.get("source") in ("template", "mine") else "template").props(
            "inline")
        file_select = ui.select({}, label="Installation file", with_input=True).props("outlined dense").classes("w-full")
        file_name = ui.input("Name of my file").props("outlined dense").classes("w-full")
        editor = ui.codemirror("", language="YAML", theme="oneDark", line_wrapping=True).classes("w-full").style(
            "min-height:420px;max-height:70vh")
        placeholder_label = ui.label().classes("muted text-xs break-all")
        with ui.row().classes("gap-3") as template_buttons:
            ui.button("Copy to my files", icon="content_copy", on_click=copy_to_mine).props("outline dense")
        with ui.row().classes("gap-3") as file_buttons:
            ui.button("Save my file", icon="save", on_click=save_file).props("dense")
            ui.button("Delete my file", icon="delete", on_click=delete_file).props("flat dense")
        upload = ui.upload(label="Upload a file", auto_upload=True, on_upload=uploaded).props("flat dense").classes("w-full")
        source.on_value_change(lambda _event: (show_files(), describe(), settings.refresh(), persist()))
        file_select.on_value_change(lambda _event: open_file())
        editor.on_value_change(lambda _event: describe())

    with card("Servers", "Servers the selected organization can use. Filter the list, then select the ones to install.", icon="dns"):
        with ui.row().classes("w-full items-center gap-3"):
            search = ui.input("Search", placeholder="name, model, or serial").props("outlined dense clearable").classes(
                "min-w-60 grow")
            model_filter = ui.select([], label="Model", clearable=True).props("outlined dense").classes("min-w-48")
            mode_filter = ui.select([], label="Managed by", clearable=True).props("outlined dense").classes("min-w-44")
            power_filter = ui.select([], label="Power", clearable=True).props("outlined dense").classes("min-w-32")
            count = ui.label().classes("muted text-xs")
        table = ui.table(columns=SERVER_COLUMNS, rows=[], row_key="id", selection="multiple", pagination=10).props(
            "dense flat").classes("w-full")
        for control in (search, model_filter, mode_filter, power_filter):
            control.on_value_change(lambda _event: apply_filter())
        table.on("selection", lambda _event: servers_changed())
        ui.label("Answers for the installation file: values shared by all selected servers, then each server's host name, "
                 "address, boot drive, and Server Configuration Utility image.").classes("muted text-xs")
        answers_mode = ui.radio({"fields": "Input fields", "yaml": "YAML"}, value=state.get("answers_mode") if state.get(
            "answers_mode") in ("fields", "yaml") else "fields").props("inline")
        answers_mode.on_value_change(lambda _event: answers_mode_changed())
        ui.label("YAML is the best choice for many servers or a repeatable build: it can be reviewed and pasted in one "
                 "piece. Both views edit the same values.").classes("muted text-xs")
        fields_box = ui.column().classes("w-full gap-3")
        with fields_box:
            settings()
        yaml_box = ui.column().classes("w-full gap-2")
        yaml_box.set_visibility(False)
        password = ui.input("Root / administrator password", password=True, password_toggle_button=True).props(
            "outlined dense").classes("w-full")
        ui.label("The password is hashed for Linux and ESXi installs and is never stored here.").classes("muted text-xs")
        override_boot = ui.switch("Override Secure Boot", value=False).tooltip(
            "Turn on when the installer must boot with Secure Boot disabled")

    with card("Install", "Starts the Intersight OS installation on every selected server.", icon="play_arrow"):
        ui.button("Install", icon="play_arrow", on_click=install).props("color=primary")
        installs = ui.table(columns=INSTALL_COLUMNS, rows=[], row_key="server").props("dense flat").classes("w-full")
        installs.add_slot("body-cell-kvm", KVM_LINKS)
        ui.label("KVM opens the server's console on its own address (sign in with a KVM or local user of the server). "
                 "Use it to watch the installer.").classes("muted text-xs")
        installs.visible = False
        ui.timer(15, poll)
    show_files()
    if answers_mode.value == "yaml":
        ui.timer(0, answers_mode_changed, once=True)


def credentials(vault) -> tuple[str, str]:
    from .intersight_import_page import credentials as load

    return load(vault)
