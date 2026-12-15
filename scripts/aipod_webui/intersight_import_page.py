"""Compute > Intersight > Import Configuration: choose organizations and object types, review the schema YAML, then
save it as the files of the System, UCS Domains, or UCS Servers page."""

from __future__ import annotations

import yaml
from nicegui import run, ui

from . import intersight_import as ii
from .custom_pages import card
from .panels import CredentialsPanel, write_text
from .vault import VaultError
from .yaml_editor import YamlEditor

# Pools, policies, profiles, and templates go to one of these pages; organizations and resource groups always go to
# System (Orgs).
DESTINATIONS = {page: title for page, title in ii.PAGES.items() if page != "system"}
MODES = {"replace": "Replace the page's default files", "upload": "Add as uploaded files (keep the default files)"}
COLUMNS = [
    {"name": "org", "label": "Organization", "field": "org", "align": "left", "sortable": True},
    {"name": "category", "label": "Category", "field": "category_title", "align": "left", "sortable": True},
    {"name": "label", "label": "Type", "field": "label", "align": "left", "sortable": True},
    {"name": "name", "label": "Name", "field": "name", "align": "left", "sortable": True},
]
_models: dict = {}


def schema_model(path) -> ii.SchemaModel:
    stamp = path.stat().st_mtime
    if _models.get("key") != (str(path), stamp):
        _models.update(key=(str(path), stamp), model=ii.SchemaModel.load(path))
    return _models["model"]


def credentials(vault) -> tuple[str, str]:
    """(API key ID, secret key) from the vault; either may be empty."""
    data = vault.load()
    section = data.get("intersight") or {}
    return (str(data.get("vault_intersight_api_key_id") or section.get("intersight_api_key_id") or ""),
            str(data.get("vault_intersight_api_private_key") or section.get("intersight_secret_key") or ""))


def import_form(handle) -> None:
    from .pages import INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY, registration_state

    context = handle.context
    model = schema_model(context.schema_path)
    catalog = model.catalog()
    state = handle.state()
    session: dict = {"importer": None, "orgs": {}, "rows": [], "result": None}
    editors: dict[str, YamlEditor] = {}
    stale: list[str] = []
    selectors: dict = {}

    def persist() -> None:
        handle.save_state({"api_uri": (url.value or "").strip().rstrip("/") or "https://intersight.com",
                           "organizations": list(organizations.value or []),
                           "types": {category: list(select.value or []) for category, select in selectors.items()},
                           "contains": (contains.value or "").strip(), "destination": destination.value,
                           "mode": mode.value, "include_tags": bool(include_tags.value)})

    # ------------------------------------------------------------------ actions
    def message(text: str, kind: str = "negative") -> None:
        ui.notify(text, type=kind, multi_line=True)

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
            api = await run.io_bound(ii.IntersightApi, url.value, key_id, secret_key)
            importer = ii.Importer(api, model, context.repository / ii.TEMPLATES)
            orgs = await run.io_bound(importer.organizations)
        except ii.ImportProblem as error:
            connected.set_text("")
            message(str(error))
            return
        finally:
            connect_button.enable()
        session.update(importer=importer, orgs={item["Name"]: item for item in orgs})
        names = list(session["orgs"])
        organizations.set_options(names, value=[name for name in state.get("organizations", []) if name in names] or
                                  names[:1])
        connected.set_text(f"Connected: {len(names)} organizations.")
        persist()

    async def find() -> None:
        importer = session["importer"]
        if importer is None:
            message("Connect to Intersight first.", "warning")
            return
        selected = [(category, key) for category, select in selectors.items() for key in select.value or []]
        chosen = [session["orgs"][name] for name in organizations.value or [] if name in session["orgs"]]
        if not chosen or not selected:
            message("Select at least one organization and one type.", "warning")
            return
        find_button.disable()
        found.set_text("Searching...")
        try:
            rows = []
            for org in chosen:
                rows += await run.io_bound(importer.discover, org, selected, (contains.value or "").strip())
        except ii.ImportProblem as error:
            found.set_text("")
            message(str(error))
            return
        finally:
            find_button.enable()
        for row in rows:
            row["category_title"] = ii.UI_CATEGORIES[row["category"]]
        session["rows"] = rows
        table.rows = rows
        table.selected = list(rows)
        table.visible = bool(rows)
        table.update()
        notes.clear()
        found.set_text(f"Found {len(rows)} objects." if rows else "Nothing matched.")
        if rows:
            import_button.enable()
        else:
            import_button.disable()

    async def import_selected() -> None:
        importer = session["importer"]
        chosen = list(table.selected)
        if importer is None or not chosen:
            message("Select at least one object to import.", "warning")
            return
        import_button.disable()
        notes.clear()
        try:
            outcome = await run.io_bound(importer.run, chosen, bool(include_tags.value))
        except ii.ImportProblem as error:
            message(str(error))
            return
        finally:
            import_button.enable()
        session["result"] = outcome
        with notes:
            for warning in outcome.warnings:
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("warning").style("color:var(--muted)")
                    ui.label(warning).classes("muted text-sm")
        empty = not (outcome.documents or outcome.system)
        save_card.set_visibility(not empty)
        if empty:
            message("No object produced configuration.", "warning")
        preview.refresh()

    @ui.refreshable
    async def preview() -> None:
        """The files the import would write, each in a schema-aware editor so they can be reviewed and changed."""
        editors.clear()
        result = session["result"]
        if result is None:
            return
        replace = mode.value == "replace"
        placements = ii.place(result, destination.value, replace, url.value,
                              ii.route_table(context.repository, destination.value))
        stale.clear()
        if replace:
            pages = [destination.value] + (["system"] if result.system else [])
            stale.extend(ii.previous_imports(context.host_vars_dir, pages, {item.path for item in placements}))
            if stale:
                ui.label("Files from an earlier import are deleted when you save, so nothing is defined twice: " +
                         ", ".join(stale)).classes("muted text-xs")
        for placement in placements:
            exists = (context.host_vars_dir / placement.path).is_file()
            state_text = "replaces the saved file" if exists else "new file"
            problems = await run.io_bound(ii.validate, model, placement.text)
            with ui.expansion(f"{placement.path} - {state_text}", icon="description",
                              value=len(placements) <= 3).classes("w-full env-card"):
                ui.label("Schema check passed." if not problems else
                         "Schema check found problems - review before deploying:").classes("text-sm")
                for problem in problems:
                    ui.label(problem).classes("muted text-xs")
                ui.label("Hover for field descriptions, Ctrl+Space for completion. Changes made here are saved.").classes(
                    "muted text-xs")
                editors[placement.path] = YamlEditor(placement.text, context.schema_uri, height="420px")

    async def save_files() -> None:
        if not editors:
            message("Import first.", "warning")
            return
        texts = {}
        for path, editor in editors.items():
            texts[path] = await editor.get_value()
            try:
                yaml.safe_load(texts[path])
            except yaml.YAMLError as error:
                message(f"{path} is not valid YAML: {error}")
                return
        for path, text in texts.items():
            write_text(context.host_vars_dir / path, text)
        deleted = list(stale)
        for path in deleted:
            (context.host_vars_dir / path).unlink(missing_ok=True)
        saved.clear()
        with saved:
            ui.label(f"Saved {len(texts)} file(s):").classes("text-sm")
            for path in texts:
                ui.label(path).classes("muted text-xs break-all")
            if deleted:
                ui.label(f"Deleted {len(deleted)} file(s) from an earlier import:").classes("text-sm")
                for path in deleted:
                    ui.label(path).classes("muted text-xs break-all")
            ui.button("Reload to see them on the pages", icon="refresh", on_click=ui.navigate.reload).props("outline")
        ui.notify(f"Saved {len(texts)} file(s). Reload the page to see them on System, UCS Domains, and UCS Servers.",
                  type="positive", multi_line=True)

    # ------------------------------------------------------------------ account
    with card("Intersight account", "Configuration is read from this account with the API key below; nothing is changed "
                                    "in Intersight.", icon="cloud"):
        url = ui.input("Intersight URL", value=state.get("api_uri") or registration_state(context).get(
            "api_uri", "https://intersight.com")).props("outlined dense").classes("w-full")
        CredentialsPanel(context, lambda: [INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY], title="API key", embedded=True,
                         on_change=handle.refresh_credentials)
        with ui.row().classes("items-center gap-3"):
            connect_button = ui.button("Connect and load organizations", icon="power", on_click=connect)
            connected = ui.label().classes("muted text-sm")

    # ------------------------------------------------------------------ selection
    with card("Choose what to import", "Select the organizations and the kinds of configuration to look for.",
              icon="filter_alt"):
        organizations = ui.select([], value=[], label="Organizations", multiple=True, with_input=True).props(
            "outlined dense use-chips").classes("w-full")
        for category, title in ii.UI_CATEGORIES.items():
            options = {item.key: item.label for item in catalog if item.category == category}
            if not options:
                continue
            saved = [key for key in (state.get("types") or {}).get(category, []) if key in options]
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                selectors[category] = ui.select(options, value=saved, label=title, multiple=True, with_input=True).props(
                    "outlined dense use-chips").classes("grow")
                ui.button("All", on_click=lambda select=selectors[category], options=options: select.set_value(
                    list(options))).props("flat dense")
                ui.button("None", on_click=lambda select=selectors[category]: select.set_value([])).props("flat dense")
        contains = ui.input("Name contains (optional)", value=state.get("contains", "")).props(
            "outlined dense clearable").classes("w-full")
        include_tags = ui.switch("Import tags", value=bool(state.get("include_tags", False))).tooltip(
            "Tags are left out by default: the automation adds its own tags to everything it deploys, so they do not "
            "need to be defined in the files")
        with ui.row().classes("items-center gap-3"):
            find_button = ui.button("Find configuration", icon="search", on_click=find)
            found = ui.label().classes("muted text-sm")

    # ------------------------------------------------------------------ results
    with card("Import", "Everything found is selected. Uncheck what you do not want, then import. Values equal to the "
                        "schema default and attributes the schema does not define are left out.", icon="download"):
        table = ui.table(columns=COLUMNS, rows=[], row_key="moid", selection="multiple", pagination=15).classes("w-full")
        table.visible = False
        import_button = ui.button("Import selected", icon="file_download", on_click=import_selected)
        import_button.disable()
        notes = ui.column().classes("w-full gap-1")

    with card("Save to the Intersight pages", "Review the generated files, then save them. Organizations and resource "
                                              "groups go to System (Orgs).", icon="save") as save_body:
        with ui.row().classes("w-full items-center gap-3"):
            destination = ui.select(DESTINATIONS, value=state.get("destination") if state.get(
                "destination") in DESTINATIONS else "domains", label="Pools, policies, profiles, templates to").props(
                "outlined dense").classes("min-w-72")
            mode = ui.radio(MODES, value=state.get("mode") if state.get("mode") in MODES else "replace").props("inline")
        ui.label("Replace puts the imported objects in the page's own files (for example policies.ezai.yaml), "
                 "overwriting them, and deletes files an earlier import left in the uploads folder. Add keeps the "
                 "default files and writes uploads. Files not listed below are not touched.").classes("muted text-xs")
        preview()
        ui.button("Save files", icon="save", on_click=save_files)
        saved = ui.column().classes("w-full gap-1")
    save_card = save_body.parent_slot.parent
    save_card.set_visibility(False)

    for control in (url, organizations, contains, destination, mode, include_tags, *selectors.values()):
        control.on_value_change(persist)
    destination.on_value_change(preview.refresh)
    mode.on_value_change(preview.refresh)
