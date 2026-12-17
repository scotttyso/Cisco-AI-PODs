"""Additional Tasks > OS Installation: register an OS image from the File Server, prepare the installation file, and
install Linux, VMware ESXi, or Windows on servers claimed in Intersight (the Intersight OS installation)."""

from __future__ import annotations

from nicegui import run, ui

from . import os_install as oi
from .custom_pages import card
from .optics_page import image_files
from .optics_page import image_url as build_url
from .panels import CredentialsPanel
from .vault import VaultError

SERVER_COLUMNS = [
    {"name": "name", "label": "Server", "field": "name", "align": "left", "sortable": True},
    {"name": "model", "label": "Model", "field": "model", "align": "left", "sortable": True},
    {"name": "serial", "label": "Serial", "field": "serial", "align": "left"},
    {"name": "mode", "label": "Managed by", "field": "mode", "align": "left"},
    {"name": "power", "label": "Power", "field": "power", "align": "left"},
]
INSTALL_COLUMNS = [
    {"name": "server", "label": "Server", "field": "server", "align": "left"},
    {"name": "state", "label": "Install", "field": "state", "align": "left"},
    {"name": "workflow", "label": "Workflow", "field": "workflow", "align": "left"},
    {"name": "progress", "label": "Progress", "field": "progress", "align": "left"},
    {"name": "error", "label": "Message", "field": "error", "align": "left"},
]
NETWORK_FIELDS = (("Netmask", "Netmask"), ("Gateway", "Gateway"), ("NameServer", "DNS server"),
                  ("AlternateNameServer", "Alternate DNS server (optional)"),
                  ("NetworkDevice", "Network device or MAC address (optional)"))
KNOWN = {"Hostname", "IpAddress", "IpConfigType", *(name for name, _label in NETWORK_FIELDS), "IpVersion", "IpV6Address",
         "IpV6Prefix", "IpV6Gateway", "secure.RootPassword", "secure.LogonPassword", "MACAddress"}
TERMINAL = ("CompletedOk", "CompletedError", "Failed")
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
                     "files": [], "content": {}, "servers": [], "drives": {}, "utility": {}, "installs": {}, "utility_links": []}
    first_load = {"yes": True}
    entries: dict = dict(state.get("servers") or {})
    common: dict = dict(state.get("common") or {})

    def persist() -> None:
        handle.save_state({"api_uri": (url.value or "").strip().rstrip("/") or "https://intersight.com",
                           "organization": organization.value or "", "vendor": vendor.value or "",
                           "version": version.value or "", "image_name": image_name.value or "",
                           "image_base_url": (base.value or "").strip(), "source": source.value,
                           "utility_models": list(utility_models.value or []),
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
        if utility_file.value:
            utility_name.set_value(utility_file.value)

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
            if row["model"] not in session["utility"] and session["api"] is not None:
                session["utility"][row["model"]] = await call(oi.utility_images, session["api"], session["catalog"], row["model"]) or []
        settings.refresh()
        persist()

    def file_names() -> list[str]:
        return oi.placeholders(editor.value or "") if source.value == "mine" else []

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

    async def install() -> None:
        try:
            requests = build_requests()
        except oi.OsInstallProblem as error:
            message(str(error), "warning")
            return
        names = ", ".join(row["name"] for row, _body in requests)
        with ui.dialog() as dialog, ui.card().classes("dialog-surface").style("width:min(640px,94vw)"):
            ui.label("Erase and install").classes("text-lg font-medium")
            ui.label(f"Installs {images.selected[0]['name']} on {names}. The selected boot drive of each server is "
                     "erased and the servers restart. This cannot be undone.").classes("text-sm")

            async def confirmed() -> None:
                dialog.close()
                for row, body in requests:
                    moid = await call(oi.start_install, api(), body)
                    if moid:
                        session["installs"][moid] = {"server": row["name"]}
                        ui.notify(f"Install started on {row['name']}", type="positive")
                await poll()

            with ui.row().classes("justify-end w-full"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Erase and install", icon="warning", on_click=confirmed).props("color=negative")
        dialog.open()

    async def poll() -> None:
        if session["api"] is None or not session["installs"]:
            return
        rows = []
        for moid, info in session["installs"].items():
            if info.get("state") in TERMINAL:
                rows.append(info)
                continue
            status = await call(oi.install_status, session["api"], moid)
            if status:
                info.update(state=status["state"], error=status["error"], workflow=status["workflow"],
                            progress=f"{status['progress']:.0f}%" if status["progress"] is not None else "")
            rows.append({"server": info["server"], **info})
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
        files = image_files(context.media_dir)
        iso = ui.select(files, value=state.get("image_name") if state.get("image_name") in files else None,
                        label="Image on the File Server", with_input=True).props("outlined dense").classes("w-full")
        if not files:
            ui.label("No .iso file in the File Server folder yet. Upload the OS image on the File Server page.").classes(
                "text-warning text-sm")
        base = ui.input("Address the servers use to download it", value=state.get("image_base_url") or context.media_url,
                        placeholder="https://<this server>/os-images").props("outlined dense").classes("w-full")
        image_name = ui.input("Name of the OS image link", value=state.get("image_name", "")).props(
            "outlined dense").classes("w-full")
        iso.on_value_change(lambda _event: pick_iso())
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
        utility_files = sorted((path.name for path in context.media_dir.glob("*")
                                if path.is_file() and path.suffix.lower() in (".iso", ".bin") and not path.name.startswith(".")),
                               key=str.casefold) if context.media_dir.is_dir() else []
        utility_file = ui.select(utility_files, label="Utility image on the File Server", with_input=True).props(
            "outlined dense").classes("w-full")
        with ui.row().classes("w-full gap-3 no-wrap"):
            utility_name = ui.input("Name of the utility image link").props("outlined dense").classes("grow")
            utility_version = ui.input("Version", placeholder="6.3(2c)").props("outlined dense").classes("min-w-40")
        utility_models = ui.select(list(state.get("utility_models") or []), value=list(state.get("utility_models") or []),
                                   label="Server models it supports", multiple=True, with_input=True,
                                   new_value_mode="add-unique").props("outlined dense use-chips").classes("w-full")
        utility_file.on_value_change(lambda _event: pick_utility())
        ui.button("Register utility image", icon="app_registration", on_click=register_utility)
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
        ui.label("Values shared by all selected servers, then each server's host name, address, boot drive, and the Server "
                 "Configuration Utility image.").classes("muted text-xs")
        settings()
        password = ui.input("Root / administrator password", password=True, password_toggle_button=True).props(
            "outlined dense").classes("w-full")
        ui.label("The password is hashed for Linux and ESXi installs and is never stored here.").classes("muted text-xs")
        override_boot = ui.switch("Override Secure Boot", value=False).tooltip(
            "Turn on when the installer must boot with Secure Boot disabled")

    with card("Install", "Starts the Intersight OS installation on every selected server.", icon="play_arrow"):
        ui.button("Install", icon="play_arrow", on_click=install).props("color=primary")
        installs = ui.table(columns=INSTALL_COLUMNS, rows=[], row_key="server").props("dense flat").classes("w-full")
        installs.visible = False
        ui.timer(15, poll)
    show_files()


def credentials(vault) -> tuple[str, str]:
    from .intersight_import_page import credentials as load

    return load(vault)
