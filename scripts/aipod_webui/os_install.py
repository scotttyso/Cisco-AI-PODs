"""Intersight operating system installation: image links, installation (configuration) files, and the install request.

Everything here talks to the Intersight API through an object with ``list`` / ``get`` / ``send`` so the request bodies can
be tested without Intersight. The page in ``os_install_page`` calls these functions."""

from __future__ import annotations

import base64
import importlib
import re

from .intersight_import import ImportProblem, IntersightApi

CRYPT_METHOD = "METHOD_SHA512"
LINUX_VENDORS = ("Ubuntu", "Red Hat", "Rocky Linux", "CentOS", "SuSE", "Oracle")
# The language Monaco/CodeMirror should use for each vendor's installation file.
FILE_LANGUAGE = {"Ubuntu": "YAML", "Microsoft": "XML", "SuSE": "XML"}


class OsInstallProblem(ImportProblem):
    """Something the user can act on (a missing selection, a request Intersight rejected)."""


class WritableApi(IntersightApi):
    """The importer's signed client with write access, kept separate so the importer stays read-only."""

    def send(self, method: str, path: str, body: dict | None = None) -> dict:
        url = self.base_url + "/api/v1/" + path.lstrip("/")
        try:
            response = self.session.request(method, url, json=body, auth=self.auth, timeout=60)
        except self.requests.RequestException as error:
            raise OsInstallProblem(f"Cannot reach {self.base_url}: {error}") from error
        if response.status_code >= 400:
            try:
                detail = response.json().get("message", "")
            except ValueError:
                detail = response.text[:200]
            raise OsInstallProblem(f"Intersight returned {response.status_code} for {method} {path}: {detail}",
                                   response.status_code)
        return response.json() if response.content else {}


def ref(moid: str, object_type: str) -> dict:
    return {"Moid": moid, "ObjectType": object_type}


# ------------------------------------------------------------------------------------------------------ catalogs

def catalogs(api, organization: dict) -> dict:
    """The organization's operating system catalog (installation files) and software repository catalog (image links)."""
    found = {}
    for key, uri, query in (("os", "os/Catalogs", f"Name eq '{organization['Moid']}'"),
                            ("repository", "softwarerepository/Catalogs",
                             f"Organization/Moid eq '{organization['Moid']}' and Name eq 'user-catalog'")):
        rows = api.list(uri, query, select="Moid")
        if not rows:
            raise OsInstallProblem(f"The organization {organization['Name']} has no {uri.split('/', maxsplit=1)[0]} catalog")
        found[key] = rows[0]["Moid"]
    shared = api.list("os/Catalogs", "Name eq 'shared'", select="Moid")
    found["shared"] = shared[0]["Moid"] if shared else ""
    found["repository_shared"] = [row["Moid"] for row in api.list(
        "softwarerepository/Catalogs", "Name in ('shared-catalog','system-catalog')", select="Moid")]
    return found


# ------------------------------------------------------------------------------------------------- OS versions

def version_key(text: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def vendors(api) -> dict[str, str]:
    """vendor name -> Moid of the operating system vendors Intersight supports."""
    return {item["Name"]: item["Moid"] for item in api.list("hcl/OperatingSystemVendors", select="Name,Moid")}


def versions(api, vendor_moid: str) -> list[dict]:
    """The supported versions of one vendor, newest first: [{moid, version}]."""
    rows = api.list("hcl/OperatingSystems", f"Vendor/Moid eq '{vendor_moid}'", select="Version,Moid")
    return [{"moid": row["Moid"], "version": row["Version"]}
            for row in sorted(rows, key=lambda row: version_key(row["Version"] or ""), reverse=True)]


# ------------------------------------------------------------------------------------------------------ images

def image_links(api, catalog_moid: str) -> list[dict]:
    rows = api.list("softwarerepository/OperatingSystemFiles", f"Catalog/Moid eq '{catalog_moid}'")
    return [{"moid": row["Moid"], "name": row["Name"], "vendor": row.get("Vendor"), "version": row.get("Version"),
             "link": (row.get("Source") or {}).get("LocationLink") or ""} for row in rows]


def image_body(catalog_moid: str, name: str, vendor: str, version: str, url: str) -> dict:
    if not url.startswith(("https://", "http://")):
        raise OsInstallProblem("The image address must start with https:// or http://")
    return {"Catalog": ref(catalog_moid, "softwarerepository.Catalog"), "Description": "", "Name": name,
            "ObjectType": "softwarerepository.OperatingSystemFile",
            "Source": {"LocationLink": url, "ObjectType": "softwarerepository.HttpServer"},
            "Vendor": vendor, "Version": version}


def register_image(api, catalog_moid: str, name: str, vendor: str, version: str, url: str) -> dict:
    """Create the OS image link, or update the one with the same name and catalog."""
    body = image_body(catalog_moid, name, vendor, version, url)
    for existing in image_links(api, catalog_moid):
        if existing["name"] == name:
            api.send("PATCH", f"softwarerepository/OperatingSystemFiles/{existing['moid']}",
                     {key: body[key] for key in ("Source", "Vendor", "Version")})
            return {"moid": existing["moid"], "created": False}
    return {"moid": api.send("POST", "softwarerepository/OperatingSystemFiles", body)["Moid"], "created": True}


def delete_image_link(api, moid: str) -> None:
    api.send("DELETE", f"softwarerepository/OperatingSystemFiles/{moid}")


# ------------------------------------------------------------------------------------------------- config files

def config_files(api, catalog: dict[str, str]) -> list[dict]:
    """Shared Intersight templates and the organization's own, without their content."""
    moids = [value for value in (catalog["os"], catalog.get("shared")) if value]
    rows = api.list("os/ConfigurationFiles", "Catalog/Moid in (%s)" % ",".join(f"'{moid}'" for moid in moids),
                    select="Name,Description,Distributions,Catalog")
    return sorted(({"moid": row["Moid"], "name": row["Name"], "description": row.get("Description") or "",
                    "shared": row["Catalog"]["Moid"] != catalog["os"],
                    "distributions": [item["Moid"] for item in row.get("Distributions") or []]} for row in rows),
                  key=lambda row: (row["shared"], row["name"].lower()))


def config_file_content(api, moid: str) -> str:
    return api.get(f"os/ConfigurationFiles/{moid}", {"$select": "FileContent"}).get("FileContent") or ""


def config_file_body(catalog_moid: str, name: str, content: str, distributions: list[str], description: str = "") -> dict:
    if not name.strip():
        raise OsInstallProblem("Enter a name for the installation file")
    if not content.strip():
        raise OsInstallProblem("The installation file is empty")
    if not distributions:
        raise OsInstallProblem("Select the operating system versions the installation file is for")
    return {"Catalog": ref(catalog_moid, "os.Catalog"), "Description": description,
            "Distributions": [ref(moid, "hcl.OperatingSystem") for moid in distributions], "FileContent": content,
            "Name": name.strip(), "ObjectType": "os.ConfigurationFile"}


def save_config_file(api, catalog: dict[str, str], name: str, content: str, distributions: list[str],
                     description: str = "") -> dict:
    """Create the organization's installation file, or update the one with the same name. Shared files are never changed."""
    body = config_file_body(catalog["os"], name, content, distributions, description)
    for existing in config_files(api, catalog):
        if existing["name"] == body["Name"]:
            if existing["shared"]:
                raise OsInstallProblem(f"{body['Name']} is an Intersight template and cannot be changed; save it under "
                                       "another name")
            api.send("PATCH", f"os/ConfigurationFiles/{existing['moid']}",
                     {key: body[key] for key in ("Description", "Distributions", "FileContent")})
            return {"moid": existing["moid"], "created": False}
    return {"moid": api.send("POST", "os/ConfigurationFiles", body)["Moid"], "created": True}


def delete_config_file(api, moid: str) -> None:
    api.send("DELETE", f"os/ConfigurationFiles/{moid}")


# Intersight accepts ``.answers.*`` placeholders only in its own templates. A file you save can use placeholders of its own
# (``{{ .HostName }}``, and ``{{ .secure.Password }}`` for secrets); these are the names a copy of a template gets.
ANSWER_NAMES = {
    "IpV4Config.IpAddress": "IpAddress", "IpV4Config.Netmask": "Netmask", "IpV4Config.Gateway": "Gateway",
    "IpV6Config.IpAddress": "IpV6Address", "IpV6Config.Prefix": "IpV6Prefix", "IpV6Config.Gateway": "IpV6Gateway",
    "RootPassword": "secure.RootPassword", "LogonPassword": "secure.LogonPassword",
}
ACTION = re.compile(r"\{\{(.*?)\}\}", re.S)
FIELD = re.compile(r"(?<![\w\"'])\.((?:secure\.)?[A-Za-z_]\w*)")
# The values a copy of a template can be given without asking.
PLACEHOLDER_DEFAULTS = {"IpVersion": "V4", "IpConfigType": "static", "ServerManagementMode": "Intersight",
                        "BootMode": "UEFI", "SecureBoot": "disabled",
                        "EditionString": "Windows Server 2022 SERVERSTANDARD"}
PER_SERVER = ("Hostname", "IpAddress", "IpV6Address", "NetworkDevice", "MACAddress")


def custom_copy(content: str) -> str:
    """The template with its ``.answers.*`` / ``.internal.*`` placeholders renamed to ones a saved file may use."""
    def rename(match: re.Match) -> str:
        return "." + ANSWER_NAMES.get(match.group(1), match.group(1))

    content = re.sub(r"\.internal\.(\w+)", r".\1", content)
    return re.sub(r"\.answers\.([A-Za-z]\w*(?:\.[A-Za-z]\w*)?)", rename, content)


def placeholders(content: str) -> list[str]:
    """The placeholder names a file uses, in order of appearance (``secure.`` names are the secret ones)."""
    names: list[str] = []
    for action in ACTION.findall(content):
        for name in FIELD.findall(action):
            if name != "secure" and name not in names:
                names.append(name)
    return names


# --------------------------------------------------------------------------------------------- servers and drives

def servers(api, organization_moid: str = "") -> list[dict]:
    """Servers claimed in the account; with an organization, only the ones that organization can use."""
    query = f"PermissionResources/any(r:r/Moid eq '{organization_moid}')" if organization_moid else ""
    rows = api.list("compute/PhysicalSummaries", query,
                    select="Name,Model,Serial,SourceObjectType,PlatformType,OperPowerState,ManagementMode,Moid,"
                           "RegisteredDevice")
    return sorted(({"id": row["Moid"], "name": row.get("Name") or row.get("Serial"), "model": row.get("Model"),
                    "serial": row.get("Serial"), "type": row.get("SourceObjectType") or "compute.RackUnit",
                    "power": row.get("OperPowerState"), "mode": row.get("ManagementMode"),
                    "device": (row.get("RegisteredDevice") or {}).get("Moid", "")} for row in rows),
                  key=lambda row: str(row["name"]).lower())


def boot_drives(api, device_moid: str) -> list[dict]:
    """Virtual drives of a server (the M.2 boot volume and RAID volumes) that an install can target."""
    controllers = {item["Moid"]: item for item in api.list(
        "storage/Controllers", f"RegisteredDevice/Moid eq '{device_moid}'", select="Moid,PciSlot,Name")}
    drives = []
    for drive in api.list("storage/VirtualDrives", f"RegisteredDevice/Moid eq '{device_moid}'"):
        controller = controllers.get((drive.get("StorageController") or {}).get("Moid"), {})
        drives.append({"id": str(drive.get("VirtualDriveId")), "name": drive.get("Name"),
                       "slot": controller.get("PciSlot") or "", "size": drive.get("Size"),
                       "label": f"{drive.get('Name')} (drive {drive.get('VirtualDriveId')}, {controller.get('PciSlot')}, "
                                f"{drive.get('Type')})"})
    return drives


def model_generation(model: str) -> int:
    match = re.search(r"-M(\d+)", model or "")
    return int(match.group(1)) if match else 0


def supports_model(model: str, supported: list[str]) -> bool:
    """Whether a utility image lists the server. Intersight's own images name a platform family (``ucs`` / ``ucsxe``)
    for the M6 and newer servers; images you register name the models."""
    family = "ucsxe" if (model or "").startswith("UCSX") else "ucs"
    return model in supported or (model_generation(model) >= 6 and family in supported)


def utility_images(api, catalog: dict[str, str], model: str) -> list[dict]:
    """Server Configuration Utility images in the organization's catalog or Intersight's own that support the model."""
    moids = [value for value in (catalog["repository"], *catalog.get("repository_shared", [])) if value]
    rows = api.list("firmware/ServerConfigurationUtilityDistributables",
                    "Catalog/Moid in (%s)" % ",".join(f"'{moid}'" for moid in moids),
                    select="Name,Version,Moid,SupportedModels,Catalog")
    return [{"moid": row["Moid"], "name": row["Name"], "version": row.get("Version"),
             "own": row["Catalog"]["Moid"] == catalog["repository"], "models": row.get("SupportedModels") or []}
            for row in sorted(rows, key=lambda row: version_key(row.get("Version") or ""), reverse=True)
            if supports_model(model, row.get("SupportedModels") or [])]


def utility_links(api, catalog_moid: str) -> list[dict]:
    """The utility images registered in the organization's own catalog."""
    rows = api.list("firmware/ServerConfigurationUtilityDistributables", f"Catalog/Moid eq '{catalog_moid}'")
    return [{"moid": row["Moid"], "name": row["Name"], "version": row.get("Version") or "",
             "models": ", ".join(row.get("SupportedModels") or []),
             "link": (row.get("Source") or {}).get("LocationLink") or ""} for row in rows]


def utility_body(catalog_moid: str, name: str, version: str, models: list[str], url: str) -> dict:
    if not url.startswith(("https://", "http://")):
        raise OsInstallProblem("The utility image address must start with https:// or http://")
    if not (version or "").strip():
        raise OsInstallProblem("Enter the version of the utility image")
    if not models:
        raise OsInstallProblem("Select the server models the utility image supports")
    return {"Catalog": ref(catalog_moid, "softwarerepository.Catalog"), "Description": "", "Name": name,
            "ObjectType": "firmware.ServerConfigurationUtilityDistributable",
            "Source": {"LocationLink": url, "ObjectType": "softwarerepository.HttpServer"},
            "SupportedModels": sorted(models), "Vendor": "Cisco", "Version": version.strip()}


def register_utility(api, catalog_moid: str, name: str, version: str, models: list[str], url: str) -> dict:
    """Create the utility image link, or update the one with the same name."""
    body = utility_body(catalog_moid, name, version, models, url)
    for existing in utility_links(api, catalog_moid):
        if existing["name"] == name:
            api.send("PATCH", f"firmware/ServerConfigurationUtilityDistributables/{existing['moid']}",
                     {key: body[key] for key in ("Source", "SupportedModels", "Version")})
            return {"moid": existing["moid"], "created": False}
    return {"moid": api.send("POST", "firmware/ServerConfigurationUtilityDistributables", body)["Moid"], "created": True}


def delete_utility(api, moid: str) -> None:
    api.send("DELETE", f"firmware/ServerConfigurationUtilityDistributables/{moid}")


# --------------------------------------------------------------------------------------------------------- install

def hash_password(password: str) -> str:
    try:
        crypt = importlib.import_module("crypt")
    except ImportError as error:
        raise OsInstallProblem("Hashing the password needs Python's crypt module (Python 3.12 or older)") from error
    return crypt.crypt(password, crypt.mksalt(getattr(crypt, CRYPT_METHOD)))


def windows_password(password: str, administrator: bool = True) -> str:
    """The unattended install file stores passwords as base64 UTF-16LE with a fixed suffix."""
    return base64.b64encode(f"{password}{'AdministratorPassword' if administrator else 'Password'}".encode(
        "utf-16-le")).decode()


def answers_for(vendor: str, entry: dict, password: str) -> tuple[dict, dict]:
    """(Answers, extra request properties) for one server of a standard Intersight template."""
    if not (entry.get("hostname") or "").strip():
        raise OsInstallProblem("Every server needs a host name")
    static = entry.get("ip_config", "static") != "DHCP"
    answers = {"Hostname": entry["hostname"].strip(), "IpConfigType": "static" if static else "DHCP",
               "Source": "Template"}
    config = {"ObjectType": "os.Ipv4Configuration"}
    if static:
        missing = [name for name in ("ip", "netmask", "gateway") if not (entry.get(name) or "").strip()]
        if missing:
            raise OsInstallProblem(f"{entry['hostname']}: enter the {', '.join(missing)} or choose DHCP")
        config["IpV4Config"] = {"Gateway": entry["gateway"].strip(), "IpAddress": entry["ip"].strip(),
                                "Netmask": entry["netmask"].strip(), "ObjectType": "comm.IpV4Interface"}
    answers["IpConfiguration"] = config
    dns = [item.strip() for item in re.split(r"[,\s]+", entry.get("dns") or "") if item.strip()]
    if dns:
        answers["Nameserver"] = dns[0]
        if dns[1:]:
            answers["AlternateNameServers"] = dns[1:2]
    if (entry.get("network_device") or "").strip():
        answers["NetworkDevice"] = entry["network_device"].strip()
    extra: dict = {}
    if vendor == "Microsoft":
        answers["RootPassword"] = windows_password(password)
        answers["LogonPassword"] = windows_password(password, False)
        answers["IsRootPasswordCrypted"] = False
        if entry.get("product_key"):
            answers["ProductKey"] = entry["product_key"].strip()
        extra["OperatingSystemParameters"] = {"Edition": entry.get("edition") or "Standard",
                                              "ObjectType": "os.WindowsParameters"}
    else:
        answers["RootPassword"] = hash_password(password)
        answers["IsRootPasswordCrypted"] = True
    return dict(sorted(answers.items())), extra


def parameter(name: str, value: str) -> dict:
    """One value for a placeholder of a saved installation file (``secure.`` ones are stored encrypted)."""
    return {"ClassId": "os.PlaceHolder", "IsValueSet": bool(value), "ObjectType": "os.PlaceHolder", "Value": value,
            "Type": {"ClassId": "workflow.PrimitiveDataType", "Description": "", "InputParameters": None,
                     "Label": "." + name, "Name": "." + name, "ObjectType": "workflow.PrimitiveDataType",
                     "Required": False,
                     "Default": {"ClassId": "workflow.DefaultValue", "IsValueSet": False, "Override": False, "Value": None,
                                 "ObjectType": "workflow.DefaultValue"},
                     "DisplayMeta": {"ClassId": "workflow.DisplayMeta", "InventorySelector": True,
                                     "ObjectType": "workflow.DisplayMeta", "WidgetType": "None"},
                     "Properties": {"ClassId": "workflow.PrimitiveDataProperty", "InventorySelector": [],
                                    "ObjectType": "workflow.PrimitiveDataProperty", "Secure": name.startswith("secure."),
                                    "Type": "string",
                                    "Constraints": {"ClassId": "workflow.Constraints", "EnumList": [], "Max": 0, "Min": 0,
                                                    "ObjectType": "workflow.Constraints", "Regex": ""}}}}


def parameters_for(vendor: str, names: list[str], entry: dict, password: str) -> list[dict]:
    """The values of every placeholder of a saved file for one server."""
    if not (entry.get("Hostname") or entry.get("hostname") or "").strip():
        raise OsInstallProblem("Every server needs a host name")
    values = {"Hostname": (entry.get("Hostname") or entry.get("hostname")).strip(), **PLACEHOLDER_DEFAULTS}
    values.update({key: str(value) for key, value in entry.items() if value not in (None, "")})
    result = []
    for name in names:
        if name.endswith("RootPassword"):
            value = windows_password(password) if vendor == "Microsoft" else hash_password(password)
        elif name.endswith("LogonPassword"):
            value = windows_password(password, False)
        else:
            value = values.get(name, "")
        result.append(parameter(name, value))
    return result


def install_body(organization_moid: str, server: dict, image_moid: str, file_moid: str, utility_moid: str, vendor: str,
                 entry: dict, password: str, target: dict, override_secure_boot: bool = False,
                 file_placeholders: list[str] | None = None) -> dict:
    """The request for one server. ``file_placeholders`` names the placeholders of a saved file; without it the file is an
    Intersight template that takes the standard answers."""
    if file_placeholders is None:
        answers, extra = answers_for(vendor, entry, password)
        additional = None
    else:
        answers, additional, extra = {"Source": "Template"}, parameters_for(vendor, file_placeholders, entry, password), {}
        if vendor == "Microsoft":
            extra["OperatingSystemParameters"] = {"Edition": entry.get("Edition") or "Standard",
                                                  "ObjectType": "os.WindowsParameters"}
    body = {"Answers": answers, "AdditionalParameters": additional, "ConfigurationFile": ref(file_moid, "os.ConfigurationFile"),
            "Description": "", "Image": ref(image_moid, "softwarerepository.OperatingSystemFile"),
            "InstallMethod": "vMedia", "InstallTarget": target, "ObjectType": "os.Install",
            "Organization": ref(organization_moid, "organization.Organization"),
            "OsduImage": ref(utility_moid, "firmware.ServerConfigurationUtilityDistributable"),
            "OverrideSecureBoot": override_secure_boot, "Server": ref(server["id"], server["type"])}
    body.update(extra)
    return dict(sorted(body.items()))


def drive_target(drive: dict) -> dict:
    return {"Id": str(drive["id"]), "Name": drive["name"], "ObjectType": "os.VirtualDrive",
            "StorageControllerSlotId": drive["slot"]}


def start_install(api, body: dict) -> str:
    return api.send("POST", "os/Installs", body)["Moid"]


def install_status(api, moid: str) -> dict:
    row = api.get(f"os/Installs/{moid}", {"$expand": "WorkflowInfo($select=Status,Progress,Name)"})
    workflow = row.get("WorkflowInfo") or {}
    return {"moid": moid, "state": row.get("OperState") or "", "error": row.get("ErrorMsg") or "",
            "workflow": workflow.get("Status") or "", "progress": workflow.get("Progress")}
