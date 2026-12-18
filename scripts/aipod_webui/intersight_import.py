"""Import Intersight pools, policies, profiles, and templates as YAML that follows the Cisco AI PODs schema.

The schema (``schema/cisco-ai-pods.json``) is the only description of what is imported: every ``intersight.*`` type
names its API endpoint (``x-intersight-uri``) and each attribute names the API property it maps to
(``x-intersight-api``). Attributes the schema does not define are never written, and values equal to the schema default
are left out.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CATEGORIES = {"pools": "Pools", "policies": "Policies", "profiles": "Profiles", "templates": "Templates"}
# Organizations and resource groups (intersight.system) are imported alongside the configure categories.
SYSTEM_TYPES = {"organizations": ("Organizations", "organization/Organizations"),
                "resource_groups": ("Resource Groups", "resource/Groups")}
UI_CATEGORIES = {"system": "System", **CATEGORIES}
API_ROOT = "/api/v1/"
API = "x-intersight-api"
STUB_KEYS = {"ClassId", "ObjectType", "Moid", "link", "Selector"}
ORG_KEY = re.compile(r"^[a-zA-Z0-9_.:-]{1,64}$")
CHUNK = 20
PAGE = 1000
MAX_SHAPES = 24

# The schema names these endpoints and filters loosely; the Intersight API needs these.
URI_FIXES = {("templates", "chassis"): "chassis/ProfileTemplates",
             ("templates", "domain"): "fabric/SwitchClusterProfileTemplates",
             ("policies", "fibre_channel_network"): "vnic/FcNetworkPolicies",
             ("policies", "netflow_configuration"): "fabric/NetFlowPolicies"}
EXTRA_FILTERS = {("pools", "wwnn"): "PoolPurpose eq 'WWNN'", ("pools", "wwpn"): "PoolPurpose eq 'WWPN'"}
# Types the API cannot tell apart from another type, or that have no endpoint.
EXCLUDED = {("profiles", "unified_edge"), ("templates", "unified_edge")}
# Never imported: an imported action would re-run (for example Deploy) the next time the file is deployed.
SKIPPED_ATTRIBUTES = {"profiles": {"action"}, "templates": {"action"}}
# (schema attribute, child endpoint, property of the child that points at the parent, values added to each child).
CHILDREN: dict[tuple[str, str], list[tuple[str, str, str, dict]]] = {
    ("policies", "vlan"): [("vlans", "fabric/Vlans", "EthNetworkPolicy", {"name_prefix": False})],
    ("policies", "vsan"): [("vsans", "fabric/Vsans", "FcNetworkPolicy", {})],
    ("policies", "ldap"): [("ldap_servers", "iam/LdapProviders", "LdapPolicy", {}),
                           ("ldap_groups", "iam/LdapGroups", "LdapPolicy", {})],
    ("policies", "lan_connectivity"): [("vnics", "vnic/EthIfs", "LanConnectivityPolicy", {})],
    ("policies", "san_connectivity"): [("vhbas", "vnic/FcIfs", "SanConnectivityPolicy", {})],
}
# Nested lists the schema names differently from the API property that holds them.
ALIASES = {"uuid_blocks": "UuidSuffixBlocks", "iqn_blocks": "IqnSuffixBlocks", "model_bundle_version": "ModelBundleCombo"}
# Lists the schema keeps in order where the API has one property per position:
# schema attribute -> (API properties in list order, the value that means "not set").
ORDERED_LISTS = {("policies", "network_connectivity"): {
    "dns_servers_v4": (("PreferredIpv4dnsServer", "AlternateIpv4dnsServer"), "0.0.0.0"),
    "dns_servers_v6": (("PreferredIpv6dnsServer", "AlternateIpv6dnsServer"), "::")}}
# Attributes written even when they equal the schema default, because the deployment treats a missing one differently
# (system QoS: jumbo_mtu is false unless it is set, although the schema documents true as its default).
KEEP_DEFAULT = {("policies", "system_qos"): {"jumbo_mtu"}}
TEMPLATE_KEYS = ("ucs_chassis_profile_template", "ucs_domain_profile_template", "ucs_server_profile_template",
                 "ucs_server_template")


class ImportProblem(RuntimeError):
    """A problem the user can act on (credentials, connectivity, API errors)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def is_stub(value) -> bool:
    return isinstance(value, dict) and bool(value.get("Moid")) and set(value) <= STUB_KEYS


# ------------------------------------------------------------------------------------------------------------ API

class IntersightApi:
    """Signed read-only access to the Intersight API."""

    def __init__(self, base_url: str, key_id: str, secret_key: str):
        import requests
        from intersight_auth import IntersightAuth, repair_pem

        self.base_url = (base_url or "https://intersight.com").strip().rstrip("/")
        if not self.base_url.startswith(("https://", "http://")):
            self.base_url = "https://" + self.base_url
        pem = secret_key.strip()
        if "BEGIN" in pem and "\n" not in pem:
            pem = repair_pem(pem)
        try:
            self.auth = IntersightAuth(api_key_id=key_id.strip(), secret_key_string=pem)
        except Exception as error:  # the library raises several types for a malformed key
            raise ImportProblem(f"The Intersight API secret key could not be read: {error}") from error
        self.session = requests.Session()
        self.requests = requests

    def get(self, path: str, params: dict | None = None) -> dict:
        url = path if path.startswith("http") else self.base_url + API_ROOT + path.removeprefix(API_ROOT).lstrip("/")
        if url.startswith("http") and not url.startswith(self.base_url):
            url = self.base_url + re.sub(r"^https?://[^/]+", "", url)
        try:
            response = self.session.get(url, params=params, auth=self.auth, timeout=60)
        except self.requests.RequestException as error:
            raise ImportProblem(f"Cannot reach {self.base_url}: {error}") from error
        if response.status_code == 401:
            raise ImportProblem("Intersight rejected the API key (401). Check the key ID and the secret key.", 401)
        if response.status_code >= 400:
            detail = ""
            try:
                detail = response.json().get("message", "")
            except ValueError:
                detail = response.text[:200]
            raise ImportProblem(f"Intersight returned {response.status_code} for {path}: {detail}", response.status_code)
        return response.json()

    def list(self, uri: str, filter: str = "", select: str = "", expand: str = "") -> list[dict]:
        results: list[dict] = []
        while True:
            params = {"$top": PAGE, "$skip": len(results)}
            if filter:
                params["$filter"] = filter
            if select:
                params["$select"] = select
            if expand:
                params["$expand"] = expand
            page = self.get(uri, params).get("Results") or []
            results += page
            if len(page) < PAGE:
                return results

    def organizations(self) -> list[dict]:
        return sorted(self.list("organization/Organizations", select="Name,Moid"), key=lambda item: item["Name"].lower())


# ---------------------------------------------------------------------------------------------------------- schema

@dataclass(frozen=True)
class ImportType:
    category: str
    key: str
    label: str
    uri: str
    filter: str
    definition: str


class SchemaModel:
    """Resolves ``$ref`` / ``allOf`` / ``oneOf`` so each type's attributes and defaults can be read directly."""

    def __init__(self, schema: dict):
        self.root = schema
        self.defs = schema["definitions"]
        self.attributes: dict[int, dict] = {}
        self.shape_cache: dict[int, list] = {}

    @classmethod
    def load(cls, path: Path) -> "SchemaModel":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def ref(self, pointer: str) -> dict:
        node = self.root
        for part in pointer.removeprefix("#/").split("/"):
            node = node.get(part) if isinstance(node, dict) else None
            if node is None:
                return {}
        return node if isinstance(node, dict) else {}

    def describe(self, node: dict) -> dict:
        """The node with its ``$ref`` target merged underneath the node's own keys."""
        chain = []
        while isinstance(node, dict) and "$ref" in node and len(chain) < 20:
            chain.append(node)
            node = self.ref(node["$ref"])
        merged = dict(node) if isinstance(node, dict) else {}
        for link in reversed(chain):
            merged.update({key: value for key, value in link.items() if key != "$ref"})
        return merged

    @staticmethod
    def merge(first: dict, second: dict) -> dict:
        """Two definitions of one attribute from different variants: keep both sets of allowed values."""
        merged = {**first, **second}
        options = [*(first.get("enum") or []), *(second.get("enum") or [])]
        options += [value for value in (first.get("const"), second.get("const")) if value is not None]
        if options:
            merged["enum"] = list(dict.fromkeys(options))
            merged.pop("const", None)
        return merged

    def shapes(self, node: dict, depth: int = 0) -> list[list[dict]]:
        """Every combination of the shared parts of a definition with one alternative of each oneOf / anyOf."""
        if depth == 0:
            if id(node) not in self.shape_cache:
                self.shape_cache[id(node)] = (node, self.shapes(node, 1))
            return list(self.shape_cache[id(node)][1])
        if not isinstance(node, dict) or depth > 12:
            return [[]]
        own = {key: value for key, value in node.items() if key not in ("allOf", "oneOf", "anyOf", "$ref")}
        variants: list[list[dict]] = [[own]]

        def combine(options: list[list[dict]]) -> None:
            nonlocal variants
            variants = [shape + option for shape in variants for option in options][:MAX_SHAPES]

        if "$ref" in node:
            combine(self.shapes(self.ref(node["$ref"]), depth + 1))
        for child in node.get("allOf") or []:
            combine(self.shapes(child, depth + 1))
        for part in ("oneOf", "anyOf"):
            if node.get(part):
                combine([shape for child in node[part] for shape in self.shapes(child, depth + 1)])
        return variants

    def properties(self, node: dict | list) -> dict[str, dict]:
        """Attributes of a definition (all variants merged) or of one shape (a list of leaf definitions)."""
        found: dict[str, dict] = {}
        for leaf in node if isinstance(node, list) else [part for shape in self.shapes(node) for part in shape]:
            for name, prop in (leaf.get("properties") or {}).items():
                found[name] = self.merge(found.get(name, {}), prop) if prop else found.get(name, {})
        return found

    def dependencies(self, node: dict | list) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for leaf in node if isinstance(node, list) else [part for shape in self.shapes(node) for part in shape]:
            for name, others in (leaf.get("dependentRequired") or {}).items():
                found.setdefault(name, []).extend(others)
        return found

    def required(self, node: dict | list) -> set[str]:
        names: set[str] = set()
        for leaf in node if isinstance(node, list) else [part for shape in self.shapes(node) for part in shape]:
            names.update(leaf.get("required") or [])
        return names

    def attribute(self, prop: dict) -> dict:
        """A property as the converter sees it: ``kind`` is scalar, scalar_list, object, or object_list."""
        if id(prop) not in self.attributes:
            self.attributes[id(prop)] = (prop, self.build_attribute(prop))
        return self.attributes[id(prop)][1]

    def build_attribute(self, prop: dict) -> dict:
        described = self.describe(prop)
        items = described.get("items")
        if items is not None:
            item = self.describe(items)
            described["item"] = item
            described["kind"] = "object_list" if self.properties(item) else "scalar_list"
        elif self.properties(described):
            described["kind"] = "object"
        else:
            described["kind"] = "scalar"
        return described

    def catalog(self) -> list[ImportType]:
        result = []
        for category in CATEGORIES:
            for key, prop in self.defs[f"intersight.{category}"]["properties"].items():
                uri = URI_FIXES.get((category, key), prop.get("x-intersight-uri"))
                definition = (prop.get("items") or {}).get("$ref", "")
                if not uri or not definition or (category, key) in EXCLUDED:
                    continue
                label = (prop.get("title") or key).split(" - ")
                result.append(ImportType(category, key, label[1] if len(label) > 1 else key.replace("_", " ").title(),
                                         uri, EXTRA_FILTERS.get((category, key), ""), definition.split("/")[-1]))
        for key, (label, uri) in SYSTEM_TYPES.items():
            prop = self.defs["intersight.system"]["properties"][key]
            result.append(ImportType("system", key, label, uri, "",
                                     prop["items"]["$ref"].split("/")[-1]))
        return result


# ------------------------------------------------------------------------------------------------------ conversion

@dataclass
class Result:
    documents: dict[str, dict] = field(default_factory=dict)
    system: dict[str, list] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class Importer:
    def __init__(self, api, model: SchemaModel, templates: Path | None = None):
        self.api = api
        self.model = model
        self.types = {(item.category, item.key): item for item in model.catalog()}
        self.name_cache: dict[str, dict] = {}
        self.full_objects: dict[str, dict] = {}
        self.validators: dict = {}
        self.org_names: dict[str, str] = {}
        self.warnings: list[str] = []
        self.include_tags = True
        self.keep: set[str] = set()
        self.template_keep = template_mismatches(templates, model) if templates else {}
        self.stack: list[dict] = []  # the objects being converted, outermost first (for ../ references)

    # ------------------------------------------------------------------------------------------------ discovery
    def organizations(self) -> list[dict]:
        orgs = self.api.organizations()
        self.org_names = {item["Moid"]: item["Name"] for item in orgs}
        return orgs

    def discover(self, org: dict, selected: list[tuple[str, str]], contains: str = "") -> list[dict]:
        """Names of the matching objects: [{org, category, type, name, moid}]."""
        self.warnings = []
        rows = []
        for category, key in selected:
            kind = self.types[(category, key)]
            if category == "system":
                rows += self.discover_system(org, kind, contains)
                continue
            filters = [f"Organization/Moid eq '{org['Moid']}'"]
            if kind.filter:
                filters.append(kind.filter)
            if contains:
                filters.append("contains(Name,'%s')" % contains.replace("'", "''"))
            try:
                found = self.api.list(kind.uri, " and ".join(filters), select="Name,Moid")
            except ImportProblem as error:
                if error.status in (0, 401):
                    raise
                self.warnings.append(f"{kind.label}: cannot be read ({error})")
                continue
            for item in found:
                rows.append({"org": org["Name"], "org_moid": org["Moid"], "category": category, "type": key,
                             "label": kind.label, "name": item.get("Name", ""), "moid": item["Moid"]})
        return sorted(rows, key=lambda row: (row["org"].lower(), row["category"], row["label"], row["name"].lower()))

    def discover_system(self, org: dict, kind: ImportType, contains: str) -> list[dict]:
        """The organization itself, or the resource groups assigned to it."""
        try:
            if kind.key == "organizations":
                found = self.api.list(kind.uri, f"Moid eq '{org['Moid']}'", select="Name,Moid")
            else:
                found = [item for item in self.api.list(kind.uri, select="Name,Moid,Organizations")
                         if org["Moid"] in {entry.get("Moid") for entry in item.get("Organizations") or []}]
        except ImportProblem as error:
            if error.status in (0, 401):
                raise
            self.warnings.append(f"{kind.label}: cannot be read ({error})")
            return []
        if contains:
            found = [item for item in found if contains.lower() in item.get("Name", "").lower()]
        return [{"org": org["Name"], "org_moid": org["Moid"], "category": "system", "type": kind.key,
                 "label": kind.label, "name": item.get("Name", ""), "moid": item["Moid"]} for item in found]

    # ------------------------------------------------------------------------------------------------ import
    def run(self, rows: list[dict], include_tags: bool = True) -> Result:
        """Fetch and convert the chosen objects; one document per organization."""
        self.warnings = []
        self.include_tags = include_tags
        result = Result()
        groups: dict[tuple[str, str, str], list[dict]] = {}
        for row in rows:
            groups.setdefault((row["org"], row["org_moid"], row["category"], row["type"]), []).append(row)
        for (org, org_moid, category, key), chosen in groups.items():
            kind = self.types[(category, key)]
            objects = self.fetch(kind, [row["moid"] for row in chosen])
            self.attach_children(kind, objects)
            items = []
            for obj in objects:
                try:
                    item = self.convert_object(kind, obj, org_moid)
                except ImportProblem:
                    raise
                except Exception as error:  # one unusual object must not stop the others
                    self.warnings.append(f"{category}/{key}/{obj.get('Name')}: skipped ({error})")
                    continue
                if item:
                    items.append(order(item))
            if not items:
                continue
            items.sort(key=lambda item: str(item.get("name") or json.dumps(item, sort_keys=True)))
            if category == "system":
                known = result.system.setdefault(key, [])
                known += [item for item in items if item.get("name") not in {entry.get("name") for entry in known}]
                result.counts[f"system/{key}"] = len(known)
                continue
            if not ORG_KEY.match(org):
                self.warnings.append(f"Organization name {org!r} is not valid in the schema; its objects were skipped")
                continue
            section = result.documents.setdefault(org, {}).setdefault(category, {})
            section[key] = items
            result.counts[f"{org}/{category}/{key}"] = len(items)
        result.warnings = list(dict.fromkeys(self.warnings))
        return result

    def fetch(self, kind: ImportType, moids: list[str]) -> list[dict]:
        found = []
        for start in range(0, len(moids), CHUNK):
            part = moids[start:start + CHUNK]
            query = "Moid in (%s)" % ",".join(f"'{moid}'" for moid in part)
            found += self.api.list(kind.uri, query, expand=self.expansions(kind))
        return found

    @staticmethod
    def expansions(kind: ImportType) -> str:
        """Relationships whose data the schema stores inline are returned in the same call."""
        return {("profiles", "chassis"): "AssignedChassis", ("profiles", "server"): "AssignedServer"}.get(
            (kind.category, kind.key), "")

    def child_specs(self, kind: ImportType, objects: list[dict]) -> list[tuple[str, str, str, dict]]:
        """Nested lists the schema keeps in the object but the API keeps in separate objects that point at it: the
        explicit CHILDREN entries plus every list the schema gives an endpoint (port roles, vNICs, ...)."""
        node = self.model.defs[kind.definition]
        specs = {name: (name, uri, parent, extra) for name, uri, parent, extra in CHILDREN.get((kind.category, kind.key), [])}
        parent = re.split(r"[.,]", node.get("x-intersight-object-type", ""))[-1]
        for name, raw in self.model.properties(node).items():
            uri = (raw or {}).get("x-intersight-uri")
            if (name not in specs and name != "tags" and uri and parent and self.model.attribute(raw)["kind"] == "object_list"
                    and not any(self.find_key(name, "", obj) for obj in objects)):
                specs[name] = (name, uri, parent, {})
        return list(specs.values())

    def attach_children(self, kind: ImportType, objects: list[dict]) -> None:
        specs = self.child_specs(kind, objects)
        names = {spec[0] for spec in specs}
        for name, uri, parent, extra in specs:
            by_parent: dict[str, list[dict]] = {}
            moids = [obj["Moid"] for obj in objects]
            try:
                for start in range(0, len(moids), CHUNK):
                    query = "%s/Moid in (%s)" % (parent, ",".join(f"'{moid}'" for moid in moids[start:start + CHUNK]))
                    for child in self.api.list(uri, query):
                        owner = (child.get(parent) or {}).get("Moid")
                        if kind.key == "port" and name == "port_modes" and "PortIdStart" in child:
                            child["port_list"] = list(range(child["PortIdStart"], child.get("PortIdEnd", child["PortIdStart"]) + 1))
                        # vnics and vnics_from_template come from the same endpoint: a vNIC that follows a template
                        # belongs in the second list only
                        if name.endswith("_from_template") != bool(child.get("SrcTemplate")) \
                                and (name.endswith("_from_template") or f"{name}_from_template" in names):
                            continue
                        by_parent.setdefault(owner, []).append({**child, **extra})
            except ImportProblem as error:
                if error.status == 401:
                    raise
                self.warnings.append(f"{kind.label}: {name.replace('_', ' ')} not imported ({error})")
                continue
            for obj in objects:
                if by_parent.get(obj["Moid"]):
                    obj[name] = sorted(by_parent[obj["Moid"]],
                                       key=lambda child: (child.get("Order") or 0, str(child.get("Name") or "")))

    # ------------------------------------------------------------------------------------------------ names
    def full(self, stub: dict) -> dict:
        moid = stub["Moid"]
        if moid not in self.full_objects:
            link = stub.get("link")
            if not link:
                raise ImportProblem(f"Cannot follow the relationship to {stub.get('ObjectType')} {moid}")
            self.full_objects[moid] = self.api.get(link)
        return self.full_objects[moid]

    def name_of(self, stub, current_org: str) -> str | None:
        """Name of a related object; ``org/name`` when it belongs to another organization (a shared object)."""
        if isinstance(stub, dict) and not is_stub(stub) and stub.get("Name"):
            related = stub
        elif is_stub(stub):
            related = self.names_cached(stub)
        else:
            return None
        name, org = related.get("Name"), (related.get("Organization") or {}).get("Moid", "")
        if not name:
            return None
        if org and org != current_org:
            if org not in self.org_names:
                self.org_names = {item["Moid"]: item["Name"] for item in self.api.organizations()}
            return f"{self.org_names.get(org, org)}/{name}"
        return name

    def names_cached(self, stub: dict, select: str = "Name,Organization") -> dict:
        if stub.get("ObjectType", "").split(".")[0] in ("organization", "resource"):
            select = "Name"  # these have no Organization property
        key = (stub["Moid"], select)
        if key not in self.name_cache:
            self.name_cache[key] = (self.api.get(stub["link"], {"$select": f"{select},Moid"})
                                    if stub.get("link") else {})
        return self.name_cache[key]

    # ------------------------------------------------------------------------------------------------ convert
    def convert_object(self, kind: ImportType, obj: dict, org_moid: str) -> dict:
        """Converts with each variant of the schema definition (for example UCS Domain or Unified Edge) and keeps the
        first result the schema accepts."""
        obj = self.prepare(kind, obj, org_moid)
        path = f"{kind.category}/{kind.key}/{obj.get('Name')}"
        skipped = SKIPPED_ATTRIBUTES.get(kind.category, set())
        hint = self.platform_hint(obj)
        shapes = self.model.shapes(self.model.defs[kind.definition])
        shapes.sort(key=lambda shape: hint not in self.platforms(shape))
        self.keep = KEEP_DEFAULT.get((kind.category, kind.key), set()) | self.template_keep.get(
            (kind.category, kind.key), set())
        best, problems, noted = None, [], []
        for shape in shapes:
            before = len(self.warnings)
            item = self.convert(obj, shape, org_moid, path, skipped, True, hint)
            notes = self.warnings[before:]
            del self.warnings[before:]
            found = self.problems(kind.definition, item)
            if not found:
                self.warnings += notes
                return item
            if best is None or len(found) < len(problems):
                best, problems, noted = item, found, notes
        self.warnings += noted
        self.warnings.append(f"{path}: not fully valid for the schema ({problems[0]})")
        return best or {}

    @staticmethod
    def platforms(shape: list) -> list:
        """The target platform(s) a variant of a definition is for: its fixed value when it has one."""
        for leaf in shape:
            prop = (leaf.get("properties") or {}).get("target_platform") or {}
            if "const" in prop:
                return [prop["const"]]
        for leaf in shape:
            options = ((leaf.get("properties") or {}).get("target_platform") or {}).get("enum")
            if options:
                return list(options)
        return []

    def platform_hint(self, obj: dict) -> str | None:
        """The platform a policy is used on, read from the profiles that use it when the object does not say."""
        if obj.get("TargetPlatform"):
            return obj["TargetPlatform"]
        for stub in obj.get("Profiles") or []:
            object_type = str(stub.get("ObjectType", ""))
            if object_type.startswith("chassis."):
                return "chassis"
            if object_type.startswith("fabric."):
                return "UCS Domain"
            if object_type.startswith("server.") and is_stub(stub):
                platform = self.names_cached(stub, "TargetPlatform").get("TargetPlatform")
                if platform:
                    return platform
        return None

    def problems(self, definition, item: dict) -> list[str]:
        """Schema errors of an item against a definition name or an inline definition."""
        from jsonschema import Draft202012Validator

        key = definition if isinstance(definition, str) else id(definition)
        if key not in self.validators:
            schema = ({"$ref": f"#/definitions/{definition}"} if isinstance(definition, str) else dict(definition))
            self.validators[key] = (definition, Draft202012Validator({**schema, "definitions": self.model.defs}))
        validator = self.validators[key][1]
        return [f"{'.'.join(str(part) for part in error.absolute_path) or 'item'}: {error.message[:160]}"
                for error in validator.iter_errors(item)]

    def convert_item(self, obj: dict, node: dict, org_moid: str, path: str) -> dict:
        """A nested object converted with the first variant of its definition that the schema accepts."""
        shapes = self.model.shapes(node)
        if len(shapes) == 1:
            return self.convert(obj, shapes[0], org_moid, path, set())
        best, fewest, noted = {}, None, []
        for shape in shapes:
            before = len(self.warnings)
            item = self.convert(obj, shape, org_moid, path, set())
            notes = self.warnings[before:]
            del self.warnings[before:]
            found = len(self.problems(node, item))
            if not found:
                self.warnings += notes
                return item
            if fewest is None or found < fewest:
                best, fewest, noted = item, found, notes
        self.warnings += noted
        return best

    def prepare(self, kind: ImportType, obj: dict, org_moid: str) -> dict:
        """Adds the values the schema derives from other objects (policy buckets of the two switch profiles, the
        template a profile follows, the claimed device's serial number)."""
        obj = dict(obj)
        if kind.category == "system":
            if kind.key == "organizations":
                obj["organizations_to_share_with"] = obj.get("SharedWithResources") or []
            else:
                obj["resources"] = self.group_members(obj)
            return obj
        key = (kind.category, kind.key)
        for attribute, (properties, unset) in ORDERED_LISTS.get(key, {}).items():
            values = [obj.get(name) for name in properties]
            if values[0] in (None, "", unset) and values[1] not in (None, "", unset):
                self.warnings.append(f"{kind.category}/{kind.key}/{obj.get('Name')}: only the alternate {attribute} is "
                                     "set; in the list it becomes the preferred one")
            obj[attribute] = [value for value in values if value not in (None, "", unset)]
        if key == ("policies", "system_qos"):
            # Jumbo MTU is one flag for the policy; Fibre Channel always uses 2240, so it does not count
            obj["jumbo_mtu"] = any(item.get("Mtu", 0) > 1500 for item in obj.get("Classes") or []
                                   if item.get("Name") != "FC")
        if key == ("policies", "switch_control"):
            obj["enable_stp"] = (obj.get("StpSettings") or {}).get("StpMode") not in (None, "", "Disabled")
        obj["names"] = [obj.get("Name")]  # port policies list their names
        if kind.category == "templates":
            obj["create_template"] = True
        if kind.category == "profiles":
            source = obj.get("SrcTemplate")
            if source:
                template = self.name_of(source, org_moid)
                obj["attach_template"] = True
                for name in TEMPLATE_KEYS:
                    obj[name] = template
        if key in {("profiles", "domain"), ("templates", "domain")}:
            uri, parent = (("fabric/SwitchProfiles", "SwitchClusterProfile") if kind.category == "profiles" else
                           ("fabric/SwitchProfileTemplates", "SwitchClusterProfileTemplate"))
            switches = sorted(self.api.list(uri, f"{parent}/Moid eq '{obj['Moid']}'",
                                            expand="AssignedSwitch" if kind.category == "profiles" else ""),
                              key=lambda item: item.get("Name", ""))
            bucket, serials = list(obj.get("PolicyBucket") or []), []
            for switch in switches:
                bucket += [item for item in switch.get("PolicyBucket") or []
                           if item.get("Moid") not in {entry.get("Moid") for entry in bucket}]
                assigned = switch.get("AssignedSwitch")
                if isinstance(assigned, dict) and assigned.get("Serial"):
                    serials.append(assigned["Serial"])
            obj["PolicyBucket"], obj["serial_numbers"] = bucket, serials
        if key in {("profiles", "chassis"), ("profiles", "server")}:
            assigned = obj.get("AssignedChassis" if kind.key == "chassis" else "AssignedServer")
            target = {name: obj.get(name) for name in ("Name", "Description", "UserLabel", "Tags") if obj.get(name)}
            if isinstance(assigned, dict) and assigned.get("Serial"):
                target["serial_number"] = assigned["Serial"]
            if key == ("profiles", "server"):
                slot = obj.get("ServerPreAssignBySlot") or {}
                obj["domain_name"] = slot.get("DomainName") or ""
                if slot.get("ChassisId") or slot.get("SlotId"):  # 0 and 0 mean the profile is not pre-assigned
                    target["ServerPreAssignBySlot"] = {**slot, "InitialAutoDeployMode": obj.get("InitialAutoDeployMode")}
            obj["targets"] = [target]
        if key == ("policies", "local_user"):
            obj["users"] = self.local_users(obj)
        if key == ("policies", "sd_card"):
            obj.update(self.sd_card_flags(obj))
        return obj

    def local_users(self, policy: dict) -> list[dict]:
        """The users of a local user policy. The API keeps each as a user object plus a role object that ties the user,
        its role and the policy together; passwords are never returned."""
        users = []
        for link in self.api.list("iam/EndPointUserRoles", f"EndPointUserPolicy/Moid eq '{policy['Moid']}'"):
            user = link.get("EndPointUser") or {}
            roles = [self.names_cached(role, "Name").get("Name") for role in link.get("EndPointRole") or []]
            name = self.names_cached(user, "Name").get("Name") if user else None
            if name:
                users.append({"Name": name, "Enabled": link.get("Enabled"), "Role": next(iter(roles), None), "Password": 1})
                self.warnings.append(f"Local user policy {policy.get('Name')}: the password of {name} is not returned by "
                                     "Intersight; password 1 is referenced, set local_user_password_1 in the vault")
        return sorted(users, key=lambda item: item["Name"])

    @staticmethod
    def sd_card_flags(policy: dict) -> dict:
        """The enable_* flags of an SD card policy, from the virtual drives of its partitions."""
        enabled = {drive.get("ObjectType"): bool(drive.get("Enable"))
                   for partition in policy.get("Partitions") or [] for drive in partition.get("VirtualDrives") or []}
        return {"enable_os": enabled.get("sdcard.OperatingSystem", False),
                "enable_diagnostics": enabled.get("sdcard.Diagnostics", False),
                "enable_drivers": enabled.get("sdcard.Drivers", False),
                "enable_huu": enabled.get("sdcard.HostUpgradeUtility", False),
                "enable_scu": enabled.get("sdcard.ServerConfigurationUtility", False),
                "enable_user_partition": enabled.get("sdcard.UserPartition", False)}

    def group_members(self, group: dict) -> dict:
        """Targets and sub-targets a resource group lists by id. Groups that hold everything (Allow-All) have no list,
        and rules the schema cannot express (license tiers, other filters) are reported."""
        if group.get("Qualifier") == "Allow-All":
            return {}
        # path of the selector -> (endpoint listing the members, their name, the member id property, schema location)
        sources = {"asset/DeviceRegistrations": ("asset/Targets", "Name", "RegisteredDevice/Moid", ("targets",)),
                   "compute/Blades": ("compute/Blades", "Serial", "Moid", ("sub_targets", "blades")),
                   "compute/RackUnits": ("compute/RackUnits", "Serial", "Moid", ("sub_targets", "rackmounts"))}
        members: dict = {}
        for selector in group.get("Selectors") or []:
            text = selector.get("Selector", "")
            found = re.match(r"/api/v1/([\w/]+)\?\$filter=\(?Moid in \(([^)]*)\)", text)
            source = sources.get(found.group(1)) if found else None
            if not source:
                self.warnings.append(f"Resource group {group.get('Name')}: a membership rule the schema cannot "
                                     f"express was not imported ({text[:90]})")
                continue
            uri, select, id_property, destination = source
            moids = re.findall(r"'([^']+)'", found.group(2))
            names = []
            for start in range(0, len(moids), CHUNK):
                query = f"{id_property} in (%s)" % ",".join(f"'{moid}'" for moid in moids[start:start + CHUNK])
                names += [item[select] for item in self.api.list(uri, query, select=select) if item.get(select)]
            if names:
                holder = members.setdefault(destination[0], {}) if len(destination) > 1 else members
                key = destination[-1]
                holder[key] = sorted({*holder.get(key, []), *names})
        return members

    def convert(self, obj: dict, node, org_moid: str, path: str, skipped: set, top: bool = False,
                hint: str | None = None) -> dict:
        self.stack.append(obj)
        try:
            return self.convert_level(obj, node, org_moid, path, skipped, top, hint)
        finally:
            self.stack.pop()

    def convert_level(self, obj: dict, node, org_moid: str, path: str, skipped: set, top: bool = False,
                      hint: str | None = None) -> dict:
        """The schema attributes of one API object. A nested object none of whose values came from the API is empty."""
        model = self.model
        required, props = model.required(node), model.properties(node)
        closed = [set(leaf.get("properties") or {}) for leaf in node if leaf.get("additionalProperties") is False] \
            if isinstance(node, list) else []
        if not top and obj.get("Enabled") is False and not any(
                str((raw or {}).get(API, "")).endswith("Enabled") for raw in props.values()):
            return {}  # a disabled feature (SR-IOV, VMQ, ...): the schema configures it by listing it
        item: dict = {}
        real = 0
        for name, raw in props.items():
            if any(name not in allowed for allowed in closed):  # the variant does not accept this attribute
                continue
            prop = model.attribute(raw) if raw else {"kind": "scalar", "type": "string"}
            if not raw and name == "name":
                prop = {"kind": "scalar", "type": "string", API: "Name"}
            if top and name in skipped:
                if name in required and "default" in prop:
                    item[name] = prop["default"]
                continue
            value = self.extract(name, raw or {}, prop, obj, org_moid, path)
            if value in (None, "", [], {}):
                options = prop.get("enum") or []
                if name == "target_platform" and top and options:
                    value = hint if hint in options else options[0]
                elif name in required and prop["kind"] in ("scalar", "scalar_list") \
                        and prop.get("default") not in (None, "", [], {}):
                    value = prop["default"]
                else:
                    continue
            else:
                real += 1
                if name not in required and name != "name" and name not in self.keep \
                        and prop["kind"] in ("scalar", "scalar_list") \
                        and "default" in prop and value == prop["default"]:
                    continue
            item[name] = value
        if not top and not real:
            return {}
        for name, others in model.dependencies(node).items():
            if name in item:
                for other in others:
                    default = (model.attribute(props[other]) if props.get(other) else {}).get("default")
                    if other not in item and default not in (None, "", [], {}):
                        item[other] = default
        if "size" in item and "to" in item:  # a block is described by its size or its last address, never both
            del item["to"]
        return item

    def extract(self, name: str, raw: dict, prop: dict, obj: dict, org_moid: str, path: str):
        api = raw.get(API) or prop.get(API) or ""
        kind = prop["kind"]
        if name == "tags" and not self.include_tags:
            return None
        if api.startswith("$pbucket:"):
            wanted = squash(api.split(":")[1])
            names = [self.name_of(stub, org_moid) for stub in obj.get("PolicyBucket") or []
                     if squash(stub.get("ObjectType", "")) == wanted]
            names = [value for value in names if value]
            return (names if kind == "scalar_list" else (names[0] if names else None)) if names else None
        if api.startswith("$ref:"):
            return self.extract_reference(api, kind, obj, org_moid, prop)
        if "." in api:  # IpV4Config.Gateway is inside a nested object, ../Order is a property of the parent object
            value = self.lookup(api, obj)
            if value is None:
                return None
        else:
            key = self.find_key(name, "" if api == "not_applicable" else api, obj)
            if key is None:
                return None
            value = obj[key]
            if value is None:  # the API sends null for a relation that is not set
                return None
        if kind == "object":
            if isinstance(value, list):  # the API lists what the schema has once (syslog LocalClients)
                value = value[0] if value else None
            if is_stub(value):
                value = self.full(value)
            return self.convert_item(value, prop, org_moid, f"{path}.{name}") if isinstance(value, dict) else None
        if kind == "object_list":
            values = value if isinstance(value, list) else [value]
            children = []
            if name == "tags":
                values = [tag for tag in values if not str(tag.get("Key", "")).startswith("Intersight.")]
            for child in values:
                if is_stub(child):
                    child = self.full(child)
                if isinstance(child, dict):
                    converted = self.convert_item(child, prop["item"], org_moid, f"{path}.{name}")
                    if converted:
                        children.append(order(converted))
            return merge_lists(children) if name == "model_bundle_version" else children
        if kind == "scalar_list":
            entry = {**(prop.get("item") or {}), "kind": "scalar"}
            values = [self.coerce(item, entry, org_moid, path, name) for item in (value if isinstance(value, list) else [value])]
            return [item for item in values if item not in (None, "")]
        result = self.coerce(value, prop, org_moid, path, name)
        return None if api == "Count" and result == 0 else result  # a zero count means none are configured

    def lookup(self, api: str, obj: dict):
        """The value an ``x-intersight-api`` path names: ``A.B`` descends into nested objects and each leading ``../``
        starts from the object one level further out."""
        holder, depth = obj, 0
        while api.startswith("../"):
            api, depth = api[3:], depth + 1
        if depth:
            index = len(self.stack) - 1 - depth
            holder = self.stack[index] if index >= 0 else {}
        for part in api.split("."):
            holder = holder.get(part) if isinstance(holder, dict) else None
        return holder

    def extract_reference(self, api: str, kind: str, obj: dict, org_moid: str, prop: dict):
        parts = api.split(":", 3) + [""] * 4
        key, attribute = parts[1], parts[3]
        container = obj.get(key)
        if container in (None, {}, []) or attribute == "<value>":
            return None
        if attribute == "Moid":
            related = container if isinstance(container, list) else [container]
            names = [self.name_of(item, org_moid) for item in related]
            names = [value for value in names if value]
            return names if kind == "scalar_list" else (names[0] if names else None)
        if is_stub(container):
            container = self.full(container)
        return self.coerce(container.get(attribute), prop, org_moid, key, attribute) if isinstance(container, dict) else None

    def find_key(self, name: str, api: str, obj: dict) -> str | None:
        for candidate in (api, name, ALIASES.get(name)):
            if candidate and candidate in obj:
                return candidate
        squashed = {squash(key): key for key in obj}
        for candidate in (api, name, ALIASES.get(name)):
            if candidate and squash(candidate) in squashed:
                return squashed[squash(candidate)]
        return None

    def coerce(self, value, prop: dict, org_moid: str, path: str, name: str):
        if is_stub(value):
            return self.name_of(value, org_moid)
        if isinstance(value, list):
            return None
        kind = prop.get("type")
        if isinstance(value, dict):
            return None
        if kind in ("integer", "number"):
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                return None
            try:
                number = int(value) if kind == "integer" else float(value)
            except (TypeError, ValueError):
                return None
            # Intersight reports 0 for a setting that is not configured; the schema's minimum rules those out.
            return None if "minimum" in prop and number < prop["minimum"] else number
        if kind == "boolean":
            return value if isinstance(value, bool) else None
        text = str(value)
        options = prop.get("enum")
        if options and text not in options:
            match = match_option(text, options)
            if match is None:
                self.warnings.append(f"{path}: {name} value {text!r} is not allowed by the schema; left out")
                return None
            text = match
        return text


def schema_defaults(model: "SchemaModel", category: str, key: str) -> dict[str, set[str]]:
    """attribute -> the defaults (as JSON) the schema gives it anywhere in the definitions of one type."""
    found: dict[str, set[str]] = {}
    prefix = f"intersight.{category}.{key}"

    def walk(node) -> None:
        if isinstance(node, dict):
            for name, prop in (node.get("properties") or {}).items():
                if isinstance(prop, dict) and "default" in prop:
                    found.setdefault(name, set()).add(json.dumps(prop["default"]))
            for name, value in node.items():
                if name != "properties":
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for name, definition in model.defs.items():
        if name == prefix or name.startswith(prefix + "."):
            walk(definition)
    return found


def template_literal(text: str) -> str | None:
    text = text.strip()
    if text[:1] in "'\"" and text[-1:] == text[:1] and len(text) >= 2:
        return json.dumps(text[1:-1])
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered
    return text if re.fullmatch(r"-?\d+(\.\d+)?", text) else None


TEMPLATE_DEFAULT = re.compile(r"item\.(\w+)\s*\|\s*default\(([^|)]*?)(?:,\s*(?:true|false))?\)|"
                              r"\.get\(\s*'(\w+)'\s*,\s*([^(),]*?)\s*\)")


def template_mismatches(templates: Path, model: "SchemaModel") -> dict[tuple[str, str], set[str]]:
    """(category, type) -> attributes whose default in the deployment templates differs from the schema's default.
    The deployment would apply the template's default to an attribute the YAML leaves out, so an import has to write
    the attribute even when Intersight's value equals the schema default."""
    result: dict[tuple[str, str], set[str]] = {}
    for category in CATEGORIES:
        folder = Path(templates) / category
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.j2")):
            key = path.name.split(".")[0]
            defaults = schema_defaults(model, category, key)
            for match in TEMPLATE_DEFAULT.finditer(path.read_text(encoding="utf-8")):
                name, value = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
                literal = template_literal(value)
                if literal is not None and name in defaults and literal not in defaults[name]:
                    result.setdefault((category, key), set()).add(name)
    return result


def match_option(text: str, options: list) -> str | None:
    """The schema value for an API value that differs only in case, separators, or a ``boot`` marker
    (``boot.Pxe`` is ``pxe_boot``)."""
    def plain(value) -> str:
        return squash(value).replace("boot", "")

    return next((option for option in options if plain(option) == plain(text) or squash(option) == squash(text)), None)


def merge_lists(items: list[dict]) -> list[dict]:
    """Items that differ only in a list attribute become one (the firmware versions of several server models)."""
    merged: dict[str, dict] = {}
    for item in items:
        scalars = json.dumps({key: value for key, value in item.items() if not isinstance(value, list)}, sort_keys=True)
        target = merged.setdefault(scalars, {})
        for key, value in item.items():
            target[key] = [*target.get(key, []), *[entry for entry in value if entry not in target.get(key, [])]] \
                if isinstance(value, list) else value
    return list(merged.values())


def order(item: dict) -> dict:
    """Name first, then the other attributes alphabetically (the layout of the example files)."""
    return {key: item[key] for key in sorted(item, key=lambda key: (key != "name", key))}


# --------------------------------------------------------------------------------------------------------- output

class Indented(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def render(configure: dict, system: dict | None, source: str, stamp: str = "") -> str:
    """One YAML file: ``configure`` is {organization: {category: {type: [items]}}}, ``system`` the organizations and
    resource groups."""
    stamp = stamp or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    body: dict = {}
    if configure:
        body["configure"] = {org: configure[org] for org in sorted(configure)}
    if system:
        body["system"] = system
    header = (f"---\n# Imported from {source} on {stamp}.\n# Attributes equal to the schema default are not listed.\n"
              "# Secrets (passwords, keys) are never returned by Intersight; set them in the vault.\n")
    return header + yaml.dump({"intersight": body}, Dumper=Indented, sort_keys=False, default_flow_style=False,
                              width=120, allow_unicode=True)


def file_name(org: str, category: str) -> str:
    return "import-%s-%s.ezai.yaml" % (re.sub(r"[^A-Za-z0-9_-]+", "_", org).strip("_") or "org", category)


# The Intersight pages an import can feed. Each has the example folder its default files come from and the uploads
# folder (below host_vars) for everything those files have no place for.
PAGES = {"system": "Organizations", "domains": "UCS Domains", "x-series": "UCS Servers - X-Series",
         "standalone": "UCS Servers - Standalone"}
PAGE_EXAMPLES = {"domains": "domains", "x-series": "servers/x-series", "standalone": "servers/standalone"}
UPLOADS = {"system": "intersight/system/uploads", "domains": "intersight/domains/uploads",
           "x-series": "intersight/servers/x-series/uploads", "standalone": "intersight/servers/standalone/uploads"}
SYSTEM_FILE = "intersight/system.ezai.yaml"
TEMPLATES = "roles/intersight_ucs_provision/templates/intersight"  # below the repository


def route_table(repository: Path, page: str) -> dict[tuple[str, str], str]:
    """(category, type) -> the saved file of ``page`` whose example file holds that type, for example
    ("policies", "ntp") -> intersight/domains/policies.ezai.yaml."""
    root = Path(repository) / "examples/intersight"
    table: dict[tuple[str, str], str] = {}
    for path in sorted((root / PAGE_EXAMPLES[page]).rglob("*.ezai.yaml")):
        target = "intersight/" + path.relative_to(root).as_posix()
        for document in yaml.safe_load_all(path.read_text(encoding="utf-8")):
            configure = ((document or {}).get("intersight") or {}).get("configure") or {}
            for categories in configure.values():
                for category, types in (categories or {}).items():
                    for key in types or {}:
                        table[(category, key)] = target
    return table


# Where a type with no file of its own goes when a page has several files for a category.
CATEGORY_HOME = {("x-series", "policies"): "management.ezai.yaml", ("standalone", "policies"): "management.ezai.yaml"}


def category_files(route: dict, page: str) -> dict[str, str]:
    """category -> the page file that takes types the page's examples have no file for (its only file for the
    category, or the preferred one)."""
    files: dict[str, list[str]] = {}
    for (category, _key), target in route.items():
        files.setdefault(category, [])
        if target not in files[category]:
            files[category].append(target)
    homes = {}
    for category, targets in files.items():
        preferred = [target for target in targets if target.endswith("/" + CATEGORY_HOME.get((page, category), "-"))]
        homes[category] = (preferred or targets)[0]
    return homes


def previous_imports(host_vars_dir: Path, pages: list[str], keep: set[str]) -> list[str]:
    """Files an earlier import left in the pages' uploads folders (recognised by their header), not in ``keep``."""
    found = []
    for page in pages:
        folder = Path(host_vars_dir) / UPLOADS[page]
        for path in sorted(folder.glob("import-*.ezai.yaml")) if folder.is_dir() else []:
            relative = f"{UPLOADS[page]}/{path.name}"
            try:
                head = path.read_text(encoding="utf-8")[:200]
            except OSError:
                continue
            if relative not in keep and "# Imported from" in head:
                found.append(relative)
    return found


@dataclass
class Placement:
    path: str
    text: str
    replaces: bool


def place(result: Result, page: str, replace: bool, source: str, route: dict | None = None,
          stamp: str = "") -> list[Placement]:
    """Where each imported object goes. With ``replace`` the page's own files (the ones its default examples fill)
    receive the objects of their types and are replaced (a type with no file of its own goes to the page's file for
    its category); every object goes to one file per organization and category in the page's uploads folder when
    ``replace`` is off or the page has no file for the category. Organizations and resource groups belong to the
    Organizations page."""
    route = route or {}
    homes = category_files(route, page)
    configure: dict[str, dict] = {}
    for org, categories in result.documents.items():
        for category, types in categories.items():
            for key, items in types.items():
                target = (route.get((category, key)) or homes.get(category)) if replace else None
                target = target or f"{UPLOADS[page]}/{file_name(org, category)}"
                configure.setdefault(target, {}).setdefault(org, {}).setdefault(category, {})[key] = items
    files = [(path, content, None, path in homes.values() or path in route.values())
             for path, content in configure.items()]
    if result.system:
        system_path = SYSTEM_FILE if replace else f"{UPLOADS['system']}/import-system.ezai.yaml"
        files.append((system_path, None, result.system, replace))
    return [Placement(path, render(content or {}, system, source, stamp), replaces)
            for path, content, system, replaces in sorted(files, key=lambda item: item[0])]


def validate(model: SchemaModel, text: str) -> list[str]:
    """Schema problems in one generated document (the schema is draft 2020-12)."""
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(model.root)
    data = yaml.safe_load(text)
    problems = []
    for error in sorted(validator.iter_errors(data), key=lambda item: list(item.absolute_path))[:20]:
        where = ".".join(str(part) for part in list(error.absolute_path)[3:]) or "(document)"
        problems.append(f"{where}: {error.message[:200]}")
    return problems
