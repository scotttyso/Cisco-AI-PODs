"""Compute > Intersight > Import Configuration: choose organizations and object types, then write schema YAML files."""

from __future__ import annotations

from nicegui import run, ui

from . import intersight_import as ii
from .custom_pages import card
from .panels import CredentialsPanel, write_text
from .vault import VaultError

DESTINATIONS = {"intersight/domains/uploads": "UCS Domains",
                "intersight/servers/x-series/uploads": "UCS Servers - X-Series",
                "intersight/servers/standalone/uploads": "UCS Servers - Standalone"}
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
    session: dict = {"importer": None, "orgs": {}, "rows": []}
    selectors: dict = {}

    def persist() -> None:
        handle.save_state({"api_uri": (url.value or "").strip().rstrip("/") or "https://intersight.com",
                           "organizations": list(organizations.value or []),
                           "types": {category: list(select.value or []) for category, select in selectors.items()},
                           "contains": (contains.value or "").strip(), "destination": destination.value})

    # ------------------------------------------------------------------ account
    with card("Intersight account", "Configuration is read from this account with the API key below; nothing is changed "
                                    "in Intersight.", icon="cloud"):
        url = ui.input("Intersight URL", value=state.get("api_uri") or registration_state(context).get(
            "api_uri", "https://intersight.com")).props("outlined dense").classes("w-full")
        CredentialsPanel(context, lambda: [INTERSIGHT_KEY_ID, INTERSIGHT_SECRET_KEY], title="API key", embedded=True,
                         on_change=handle.refresh_credentials)
        with ui.row().classes("items-center gap-3"):
            connect_button = ui.button("Connect and load organizations", icon="power", on_click=lambda: connect())
            connected = ui.label().classes("muted text-sm")

    # ------------------------------------------------------------------ selection
    with card("Choose what to import", "Select the organizations and the kinds of configuration to look for.",
              icon="filter_alt"):
        organizations = ui.select([], value=[], label="Organizations", multiple=True, with_input=True).props(
            "outlined dense use-chips").classes("w-full")
        for category, title in ii.CATEGORIES.items():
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
        with ui.row().classes("items-center gap-3"):
            find_button = ui.button("Find configuration", icon="search", on_click=lambda: find())
            found = ui.label().classes("muted text-sm")

    # ------------------------------------------------------------------ results
    with card("Import", "Everything found is selected. Uncheck what you do not want, then import. Values equal to the "
                        "schema default and attributes the schema does not define are left out.", icon="download"):
        table = ui.table(columns=COLUMNS, rows=[], row_key="moid", selection="multiple", pagination=15).classes("w-full")
        table.visible = False
        with ui.row().classes("w-full items-center gap-3"):
            destination = ui.select(DESTINATIONS, value=state.get("destination") if state.get(
                "destination") in DESTINATIONS else next(iter(DESTINATIONS)), label="Save files to").props(
                "outlined dense").classes("min-w-64")
            import_button = ui.button("Import selected", icon="file_download", on_click=lambda: import_selected())
            import_button.disable()
        ui.label("One file per organization and category (import-<organization>-<category>.ezai.yaml) is written to the "
                 "page's uploads folder and deployed with that page's files. Importing again replaces the same files."
                 ).classes("muted text-xs")
        results = ui.column().classes("w-full gap-2")

    for control in (url, organizations, contains, destination, *selectors.values()):
        control.on_value_change(persist)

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
            importer = ii.Importer(api, model)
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
            row["category_title"] = ii.CATEGORIES[row["category"]]
        session["rows"] = rows
        table.rows = rows
        table.selected = list(rows)
        table.visible = bool(rows)
        table.update()
        results.clear()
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
        results.clear()
        try:
            outcome = await run.io_bound(importer.run, chosen)
        except ii.ImportProblem as error:
            message(str(error))
            return
        finally:
            import_button.enable()
        files = ii.documents(outcome, url.value)
        target = context.host_vars_dir / destination.value
        written = []
        for name, text in files.items():
            write_text(target / name, text)
            written.append(name)
        with results:
            if not files:
                ui.label("Nothing was written: no object produced configuration.").classes("muted")
            for name, text in files.items():
                with ui.expansion(f"{name} ({destination.value}/)", icon="description").classes("w-full env-card"):
                    problems = await run.io_bound(ii.validate, model, text)
                    if problems:
                        ui.label("Schema check found problems - review before deploying:").classes("text-sm")
                        for problem in problems:
                            ui.label(problem).classes("muted text-xs")
                    else:
                        ui.label("Schema check passed.").classes("text-sm")
                    ui.code(text, language="yaml").classes("w-full")
            for warning in outcome.warnings:
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon("warning").style("color:var(--muted)")
                    ui.label(warning).classes("muted text-sm")
        if written:
            ui.notify(f"Wrote {len(written)} file(s) to {destination.value}. Reload to see them on "
                      f"{DESTINATIONS[destination.value]}.", type="positive", multi_line=True)
