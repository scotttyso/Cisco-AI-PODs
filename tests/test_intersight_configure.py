import argparse
import importlib
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest
import yaml
from dotmap import DotMap
from jsonschema import Draft202012Validator


original_path = sys.path[:]
try:
    module = importlib.import_module(
        "roles.intersight_ucs_provision.library.src.intersight.configure"
    )
    sys.path.insert(0, str(Path(module.__file__).resolve().parents[2]))
    initialize = importlib.import_module(
        "roles.intersight_ucs_provision.library.src.initialize"
    )
    shared_functions = importlib.import_module(
        "roles.intersight_ucs_provision.library.src.shared_functions"
    )
finally:
    sys.path[:] = original_path


def configuration(check):
    return DotMap({
        "args": {"check": check},
        "org": "AIPOD-AB_ORG",
        "orgs": ["AIPOD-AB_ORG"],
        "org_moids": {"AIPOD-AB_ORG": {"moid": "org-moid"}},
        "imm_dict": {"orgs": {"AIPOD-AB_ORG": {"policies": {"imc_access": [{
            "name": "Access",
            "inband_ip_pool": "Inband",
            "out_of_band_ip_pool": "OoBand",
        }]}}}},
        "intersight_api": {},
        "ezdata": {
            "intersight.policies.imc_access": {
                "x-intersight-uri": "access/Policies",
            },
            "intersight.pools.ip": {
                "x-intersight-uri": "ippool/Pools",
            },
        },
    })


@pytest.mark.parametrize("existing", [(), ("Inband",), ("Inband", "OoBand")])
@pytest.mark.parametrize("check", [True, False])
def test_missing_pool_dependencies(monkeypatch, capsys, check, existing):
    kwargs = configuration(check)
    calls = []

    def api_calls(_self, state):
        calls.append((state.method, state.uri, list(state.names)))
        state.results = []
        if state.uri == "ippool/Pools":
            for name in existing:
                state.intersight_api[state.org].pools.ip[name] = DotMap(
                    moid=f"{name}-moid"
                )
                state.results.append({"Name": name, "Moid": f"{name}-moid"})
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(
        module.configure, "name_prefix_suffix", lambda *_args: ("", "")
    )
    render = Mock(return_value={"Name": "Access"})
    compare = Mock(side_effect=lambda _body, _title, state: state)
    monkeypatch.setattr(module.configure, "create_api_body", render)
    monkeypatch.setattr(module.configure, "compare_resources_to_api", compare)
    provision = module.configure(category="policies", type="imc_access")

    if not check and not existing:
        with pytest.raises(ValueError, match="Empty API query results for ippool/Pools"):
            provision.configure(kwargs)
        render.assert_not_called()
    else:
        result = provision.configure(kwargs)
        assert result.org == "AIPOD-AB_ORG"
        output = capsys.readouterr().out
        if check and len(existing) < 2:
            render.assert_not_called()
            assert "deferred payload validation" in output
            assert "pools/ip: AIPOD-AB_ORG/OoBand" in output
            assert "No payloads for this resource type were validated or submitted" in " ".join(output.split())
        else:
            render.assert_called_once()
            compare.assert_called_once()
            assert "deferred payload validation" not in output
    assert [uri for _unused_value, uri, _unused_value in calls] == ["access/Policies", "ippool/Pools"]
    assert all(method == "get" for method, _unused_value, _unused_value in calls)


def test_dependency_api_errors_propagate_in_check_mode(monkeypatch):
    kwargs = configuration(check=True)

    def api_calls(_self, state):
        if state.uri == "ippool/Pools":
            raise RuntimeError("API request failed")
        state.results = []
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(
        module.configure, "name_prefix_suffix", lambda *_args: ("", "")
    )
    with pytest.raises(RuntimeError, match="API request failed"):
        module.configure(category="policies", type="imc_access").configure(kwargs)


@pytest.mark.parametrize("resource_type,template_key", [
    ("domain", "ucs_domain_profile_template"),
    ("unified_edge", "unified_edge_profile_template"),
])
@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("exists", [False, True])
def test_domain_template_dependency_preflight(
        monkeypatch, capsys, resource_type, template_key, check, exists):
    kwargs = configuration(check)
    kwargs.imm_dict.orgs[kwargs.org].profiles[resource_type] = [
        DotMap({"name": "Domain", template_key: "XDirect", "attach_template": True}),
    ]
    kwargs.ezdata[f"intersight.profiles.{resource_type}"] = {
        "x-intersight-uri": "fabric/SwitchClusterProfiles",
    }
    kwargs.ezdata["intersight.templates.domain"] = {
        "x-intersight-uri": "fabric/SwitchClusterProfileTemplates",
    }
    calls = []

    def api_calls(api_self, state):
        calls.append((api_self.category, list(state.names), state.method))
        state.results = []
        if api_self.category == "templates" and exists:
            state.intersight_api[state.org].templates.domain.XDirect.moid = "template-moid"
            state.results = [{"Name": "XDirect", "Moid": "template-moid"}]
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    downstream = Mock(side_effect=lambda state: state)
    monkeypatch.setattr(module.configure, f"profiles_{resource_type}", downstream)
    provision = module.configure(category="profiles", type=resource_type)
    if not exists and not check:
        with pytest.raises(ValueError, match="Empty API query results"):
            provision.configure(kwargs)
        downstream.assert_not_called()
    else:
        provision.configure(kwargs)
        output = " ".join(capsys.readouterr().out.split())
        if exists:
            downstream.assert_called_once()
            assert "deferred payload validation" not in output
        else:
            downstream.assert_not_called()
            assert "deferred payload validation" in output
            assert "templates/domain: AIPOD-AB_ORG/XDirect" in output
            assert "No payloads for this resource type were validated or submitted" in output
    assert calls == [
        ("profiles", ["Domain"], "get"),
        ("templates", ["XDirect"], "get"),
    ]


@pytest.mark.parametrize("resource_type,template_key", [
    ("domain", "ucs_domain_profile_template"),
    ("unified_edge", "unified_edge_profile_template"),
])
def test_domain_template_copy_without_attachment_does_not_require_api_template(resource_type, template_key):
    kwargs = configuration(check=True)
    kwargs.cp = DotMap()
    item = DotMap(name="Domain", attach_template=False, **{template_key: "Local"})
    item, kwargs = module.configure(category="profiles", type=resource_type).existing_check(item, kwargs)
    assert item[template_key] == "Local"
    assert not kwargs.cp


def test_vlan_multicast_references_use_policy_name_decoration():
    kwargs = configuration(check=True)
    org = kwargs.org
    kwargs.imm_dict.orgs[org].policies.name_prefix.default = "AIPOD-AID-"
    kwargs.imm_dict.orgs[org].policies.name_suffix.default = "-Policy"
    kwargs.intersight_api[org].policies.multicast = DotMap()
    kwargs.cp = DotMap()
    item = DotMap({
        "name": "VLAN",
        "vlans": [
            {"name": "Management", "multicast_policy": "Multicast"},
            {"name": "Storage", "multicast_policy": "Multicast"},
        ],
    })

    item, state = module.configure(category="policies", type="vlan").existing_check(
        item, kwargs
    )

    assert [vlan.multicast_policy for vlan in item.vlans] == [
        f"{org}/AIPOD-AID-Multicast-Policy",
        f"{org}/AIPOD-AID-Multicast-Policy",
    ]
    assert state.cp.multicast.category == "policies"
    assert state.cp.multicast.names == [
        f"{org}/AIPOD-AID-Multicast-Policy",
    ]


def test_shared_vnic_references_are_decorated_once_across_vnics_and_rechecks():
    kwargs = configuration(check=True)
    org = kwargs.org
    kwargs.imm_dict.orgs[org].policies.name_prefix.default = "AIPOD-AID-"
    kwargs.imm_dict.orgs[org].policies.name_suffix.default = "-Policy"
    kwargs.imm_dict.orgs[org].pools.name_prefix.default = "AIPOD-AID-"
    kwargs.imm_dict.orgs[org].pools.name_suffix.default = "-Pool"
    item = DotMap(name="RoCEv2Optimized", vnics=[
        {"name": name, "ethernet_adapter_policy": adapter,
         "ethernet_network_control_policy": "Ethernet-Network-Control",
         "ethernet_network_group_policies": [group],
         "ethernet_qos_policy": qos, "mac_address_pools": [pool]}
        for name, adapter, group, qos, pool in [
            ("Management", "Linux-v2", "IB-MGMT-ENG", "BestEffort", "FI-A"),
            ("Storage", "Linux-NVMe-RoCE", "NFS-ENG", "Platinum", "FI-B"),
        ]
    ])
    provision = module.configure(category="policies", type="lan_connectivity")
    for _pass in range(2):
        kwargs.cp = DotMap()
        item, kwargs = provision.existing_check(item, kwargs)
        assert [vnic["ethernet_network_control_policy"] for vnic in item.vnics] == [
            f"{org}/AIPOD-AID-Ethernet-Network-Control-Policy",
            f"{org}/AIPOD-AID-Ethernet-Network-Control-Policy",
        ]
        assert [vnic["ethernet_network_group_policies"] for vnic in item.vnics] == [
            [f"{org}/AIPOD-AID-IB-MGMT-ENG-Policy"], [f"{org}/AIPOD-AID-NFS-ENG-Policy"],
        ]
        assert [vnic["mac_address_pools"] for vnic in item.vnics] == [
            [f"{org}/AIPOD-AID-FI-A-Pool"], [f"{org}/AIPOD-AID-FI-B-Pool"],
        ]
        assert set(kwargs.cp.ethernet_network_control.names) == {
            f"{org}/AIPOD-AID-Ethernet-Network-Control-Policy",
        }


@pytest.mark.parametrize("category", ["profiles", "templates"])
@pytest.mark.parametrize("reference_org", [None, "Shared"])
@pytest.mark.parametrize("decorated", [False, True])
def test_server_preflight_normalizes_policies_and_pools_alongside_reservations(
        category, reference_org, decorated):
    kwargs = configuration(check=True)
    org = reference_org or kwargs.org
    kwargs.imm_dict.orgs[org].policies.name_prefix.default = "AIPOD-AID-"
    kwargs.imm_dict.orgs[org].policies.name_suffix.default = "-Policy"
    kwargs.imm_dict.orgs[org].pools.name_prefix.default = "AIPOD-AID-"
    kwargs.imm_dict.orgs[org].pools.name_suffix.default = "-Pool"
    kwargs.cp = DotMap()
    prefix = f"{reference_org}/" if reference_org else ""
    bios_name = "AIPOD-AID-HPC-M7-Intel-Tpm-Policy" if decorated else "HPC-M7-Intel-Tpm"
    item = DotMap(name="Server", bios_policy=f"{prefix}{bios_name}",
                  boot_order_policy=f"{prefix}Boot-Order", uuid_pool=f"{prefix}UUID")
    if category == "profiles":
        item.reservations = [DotMap(identity_type="mac", pool_name=f"{prefix}MAC")]
    item, state = module.configure(category=category, type="server").existing_check(item, kwargs)
    expected_bios = f"{org}/AIPOD-AID-HPC-M7-Intel-Tpm-Policy"
    assert item.bios_policy == (f"{prefix}{bios_name}" if decorated else expected_bios)
    assert item.boot_order_policy == f"{org}/AIPOD-AID-Boot-Order-Policy"
    assert item.uuid_pool == f"{org}/AIPOD-AID-UUID-Pool"
    assert state.cp.bios.names == [expected_bios]
    assert state.cp.boot_order.names == [item.boot_order_policy]
    assert state.cp.uuid.names == [item.uuid_pool]
    if category == "profiles":
        assert item.reservations[0].pool_name == f"{org}/AIPOD-AID-MAC-Pool"
        assert state.cp.mac.names == [item.reservations[0].pool_name]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("exists", [False, True])
def test_server_template_bios_preflight_resolves_or_defers_decorated_policy(
        monkeypatch, capsys, intersight_schema, check, exists):
    kwargs = configuration(check)
    org = kwargs.org
    kwargs.script_path = str(Path(module.__file__).resolve().parents[2])
    kwargs.ezdata = intersight_schema["definitions"]
    kwargs.intersight_object_map = {"bios": "bios.Policy"}
    kwargs.imm_dict.orgs[org].policies.name_prefix.default = "AIPOD-AID-"
    kwargs.imm_dict.orgs[org].policies.name_suffix.default = "-Policy"
    kwargs.imm_dict.orgs[org].templates.server = [DotMap(
        name="Server", create_template=True, bios_policy="HPC-M7-Intel-Tpm", target_platform="FIAttached")]
    kwargs.intersight_api[org].policies.bios["HighPerformanceComputing-M7-Intel"].moid = "builtin-moid"
    calls = []

    def api_calls(api_self, state):
        calls.append((api_self.category, api_self.type, list(state.names)))
        state.results = []
        assert state.method == "get"
        if exists and api_self.category == "policies" and "AIPOD-AID-HPC-M7-Intel-Tpm-Policy" in state.names:
            name = "AIPOD-AID-HPC-M7-Intel-Tpm-Policy"
            state.intersight_api[state.org].policies.bios[name].moid = "hpc-moid"
            state.results = [{"Name": name, "Moid": "hpc-moid"}]
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    compare = Mock(side_effect=lambda _body, _title, state: state)
    monkeypatch.setattr(module.configure, "compare_resources_to_api", compare)
    provision = module.configure(category="templates", type="server")
    if not exists and not check:
        with pytest.raises(ValueError, match="Empty API query results for bios/Policies"):
            provision.configure(kwargs)
        compare.assert_not_called()
    elif not exists:
        render = Mock(side_effect=AssertionError("Must not render missing BIOS dependencies in check mode"))
        monkeypatch.setattr(module.configure, "create_api_body", render)
        provision.configure(kwargs)
        render.assert_not_called()
        compare.assert_not_called()
        output = " ".join(capsys.readouterr().out.split())
        assert "deferred payload validation" in output
        assert f"policies/bios: {org}/AIPOD-AID-HPC-M7-Intel-Tpm-Policy" in output
        assert "No payloads for this resource type were validated or submitted" in output
    else:
        provision.configure(kwargs)
        assert compare.call_args.args[0]["PolicyBucket"] == [{"Moid": "hpc-moid", "ObjectType": "bios.Policy"}]
    assert calls == [
        ("templates", "server", ["Server"]),
        ("policies", "bios", ["AIPOD-AID-HPC-M7-Intel-Tpm-Policy"]),
    ]


@pytest.mark.parametrize("source", ["template", "pool"])
@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("missing", [False, True])
def test_server_profile_uuid_pool_is_a_valid_reference_before_creation(
        monkeypatch, intersight_schema, source, shared, missing):
    kwargs = configuration(check=False)
    kwargs.script_path = str(Path(module.__file__).resolve().parents[2])
    kwargs.ezdata = intersight_schema["definitions"]
    org = "Shared" if shared else kwargs.org
    prefix = f"{org}/" if shared else ""
    pool_reference = {"Moid": "uuid-moid", "ObjectType": "uuidpool.Pool"}
    item = DotMap({"name": "Server", "attach_template": source == "template",
                   "target_platform": "FIAttached", "resource_pool": "Server-Pool"})
    kwargs.intersight_api[kwargs.org].pools.resource["Server-Pool"].moid = "resource-moid"
    if source == "template":
        item.ucs_server_profile_template = f"{prefix}Server-Template"
        kwargs.intersight_api[org].templates.server["Server-Template"] = DotMap({
            "moid": "template-moid",
            "result": {"UuidAddressType": "POOL", "UuidPool": None if missing else pool_reference},
        })
    else:
        item.uuid_pool = f"{prefix}UUID"
        if not missing:
            kwargs.intersight_api[org].pools.uuid["UUID"] = DotMap({
                "moid": "uuid-moid", "result": {"Moid": "uuid-moid"},
            })
    kwargs.resources = [item]
    requests = []
    rendered = []

    def api_calls(_self, state):
        assert state.method == "post"
        assert state.uri == "bulk/Requests"
        requests.extend(state.api_body["Requests"])
        return state

    def compare(_self, body, _title, state):
        rendered.append(body)
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(module.configure, "compare_resources_to_api", compare)
    monkeypatch.setattr(module.configure, "profiles_bulk_merge_template", lambda _self, state: state)
    provision = module.configure(category="profiles", type="server")

    if missing:
        with pytest.raises(ValueError, match="Unable to resolve UUID pool"):
            provision.profiles_chassis_server(kwargs)
        assert requests == []
        assert rendered == []
    else:
        provision.profiles_chassis_server(kwargs)
        assert len(requests) == 1
        assert requests[0]["Body"]["UuidAddressType"] == "POOL"
        assert requests[0]["Body"]["UuidPool"] == pool_reference
        assert len(rendered) == 1
        if source == "pool":
            assert rendered[0]["UuidAddressType"] == "POOL"
            assert rendered[0]["UuidPool"] == pool_reference
            assert rendered[0]["ServerPool"]["Moid"] == "resource-moid"
        else:
            assert rendered[0]["SrcTemplate"]["Moid"] == "template-moid"
            assert "UuidPool" not in rendered[0]


def test_empty_pool_lookup_plans_creation_in_check_mode(monkeypatch, capsys):
    kwargs = configuration(check=True)
    kwargs.imm_dict.orgs[kwargs.org].pools.ip = [
        DotMap(name="Inband"), DotMap(name="OoBand")
    ]

    def api_calls(_self, state):
        assert state.method == "get"
        assert state.uri == "ippool/Pools"
        state.results = []
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(
        module.configure, "name_prefix_suffix", lambda *_args: ("", "")
    )
    monkeypatch.setattr(
        module.configure, "create_api_body",
        lambda _self, item, _np, _ns, _state: {"Name": item.name},
    )
    result = module.configure(category="pools", type="ip").configure(kwargs)
    output = " ".join(capsys.readouterr().out.split())
    assert "would create new Pools -> IP: `Inband`" in output
    assert "would create new Pools -> IP: `OoBand`" in output
    assert result.bulk_list == []


def test_cross_org_dependency_is_deferred_without_changing_active_org(monkeypatch, capsys):
    kwargs = configuration(check=True)
    item = kwargs.imm_dict.orgs[kwargs.org].policies.imc_access[0]
    item.inband_ip_pool = "Shared/Inband"
    item.out_of_band_ip_pool = "Shared/OoBand"
    kwargs.org_moids.Shared.moid = "shared-org-moid"

    def api_calls(_self, state):
        state.results = []
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(
        module.configure, "name_prefix_suffix", lambda *_args: ("", "")
    )
    render = Mock()
    monkeypatch.setattr(module.configure, "create_api_body", render)
    result = module.configure(category="policies", type="imc_access").configure(kwargs)
    assert result.org == "AIPOD-AB_ORG"
    assert "pools/ip: Shared/OoBand" in " ".join(capsys.readouterr().out.split())
    render.assert_not_called()


@pytest.mark.parametrize("platform", ["UCS Domain", "Unified Edge"])
@pytest.mark.parametrize("tags", [
    [],
    [{"key": "Environment", "value": "Test"}],
    [{"key": "Location/Lab", "tag_type": "PathTag"}],
])
@pytest.mark.parametrize("watchdog", [
    {},
    {"watchdog_enabled": False, "shutdown_multiplier": 3, "watchdog_interval": 1000},
])
def test_system_qos_payload(platform, tags, watchdog):
    kwargs = configuration(check=True)
    kwargs.script_path = str(
        Path(module.__file__).resolve().parents[2]
    )
    item = DotMap({
        "name": "QoS",
        "target_platform": platform,
        "classes": [{"priority": "Gold", "state": "Enabled", "weight": 10}],
        "tags": tags,
        "priority_flow_control_watchdog_configuration": watchdog,
    })
    payload = module.configure(category="policies", type="system_qos").create_api_body(
        item, "", "", kwargs
    )

    assert payload["Name"] == "QoS"
    assert payload["TargetPlatform"] == platform
    assert payload["Organization"]["Moid"] == "org-moid"
    assert payload["Classes"][0]["Name"] == "Gold"
    assert payload["Classes"][0]["Mtu"] == 1500
    assert payload["Tags"] == [
        {"Key": tag["key"], "Type": tag.get("tag_type", "KeyValue"),
         **({"Value": tag["value"]} if "value" in tag else {})}
        for tag in tags
    ]
    expected = {
        "IsWatchdogEnabled": True,
        "ObjectType": "fabric.PfcWatchDog",
        "ShutdownMultiplier": 1,
        "WatchdogInterval": 500,
    }
    if platform == "Unified Edge":
        expected["IsWatchdogEnabled"] = False
    elif watchdog:
        expected.update(
            IsWatchdogEnabled=False, ShutdownMultiplier=3, WatchdogInterval=1000
        )
    assert payload["PfcWatchdog"] == expected


@pytest.mark.parametrize("expression,expected", [
    ("101,102", [101, 102]),
    ("101-102", [101, 102]),
    ("101,4043-4047,4094,102", [101, 102]),
    ("4043-4047,4094", []),
])
def test_vlan_children_skip_reserved_ids_without_parsing_internal_list(
        monkeypatch, capsys, expression, expected):
    kwargs = configuration(check=True)
    kwargs.resources = [DotMap({
        "name": "Vlans",
        "vlans": [{"name": "vlan_", "vlan_list": expression}],
    })]
    kwargs.intersight_api[kwargs.org].policies.vlan.Vlans.moid = "vlan-policy-moid"
    monkeypatch.setattr(
        module.configure, "children_check_parent",
        lambda _self, _child_type, state: (1, state),
    )
    monkeypatch.setattr(
        module.configure, "name_prefix_suffix", lambda *_args: ("", "")
    )
    bodies = []

    def render(_self, item, _np, _ns, _state):
        body = {"Name": item.name, "VlanId": item.vlan_id, "Parent": item.parent}
        bodies.append(body)
        return body

    monkeypatch.setattr(module.configure, "create_api_body", render)
    monkeypatch.setattr(
        module.configure, "children_compare_api_body",
        lambda _self, _body, state: state,
    )
    module.configure(category="policies", type="vlan").policies_vlan_vlans(kwargs)
    assert [body["VlanId"] for body in bodies] == expected
    assert all(body["Parent"] == "vlan-policy-moid" for body in bodies)
    assert all(body["Name"] == f"vlan_{body['VlanId']}" for body in bodies)
    if "4043" in expression:
        assert "reserved VLAN" in capsys.readouterr().out


@pytest.mark.parametrize("expression", ["0", "4095", "4096", "102-101", "invalid"])
def test_invalid_user_vlan_ids_remain_rejected(expression):
    with pytest.raises(ValueError):
        module.shared_functions.vlan_list_full(expression)


@pytest.mark.parametrize("category", ["templates", "profiles"])
@pytest.mark.parametrize("attached", [False, True])
@pytest.mark.parametrize("resource_type,platform", [
    ("domain", "UCS Domain"), ("unified_edge", "Unified Edge"),
])
@pytest.mark.parametrize("decoration", [("", ""), ("AIPOD-AID-", "-Template")])
def test_domain_orchestration_renders_valid_target_platform(
        monkeypatch, category, attached, resource_type, platform, decoration):
    kwargs = configuration(check=False)
    kwargs.script_path = str(Path(module.__file__).resolve().parents[2])
    kwargs.resources = [DotMap({"name": "XDirect", "target_platform": "Domain"})]
    parent_name = f"{decoration[0]}XDirect{decoration[1]}"
    if attached and category == "profiles":
        template_key = platform.lower().replace(" ", "_") + "_profile_template"
        kwargs.resources[0][template_key] = "Shared/Source"
        kwargs.resources[0].attach_template = True
        kwargs.intersight_api.Shared.templates.domain.Source = DotMap({
            "moid": "cluster-template-moid",
            "switch": {
                "Source-A": {"moid": "switch-template-a"},
                "Source-B": {"moid": "switch-template-b"},
            },
        })
        resolver = module.configure.resolve_domain_template

        def resolve_with_copied_state(self, reference, state):
            from copy import deepcopy
            cluster, switches, result = resolver(self, reference, state)
            return cluster, switches, deepcopy(result)

        monkeypatch.setattr(module.configure, "resolve_domain_template", resolve_with_copied_state)
    for kind, uri in (
        ("domain", "fabric/SwitchClusterProfile" + ("Templates" if category == "templates" else "s")),
        ("domain.switch", "fabric/SwitchProfile" + ("Templates" if category == "templates" else "s")),
    ):
        kwargs.ezdata[f"intersight.{category}.{kind}"] = {"x-intersight-uri": uri}
    monkeypatch.setattr(
        module.configure, "name_prefix_suffix", lambda *_args: decoration
    )
    monkeypatch.setattr(
        module.configure, "api_get",
        lambda _self, _empty, _names, _otype, state: state,
    )
    parents = []
    children = []
    requests = []

    def compare(_self, body, _title, state):
        parents.append(body)
        state.bulk_list.append(body)
        return state

    def submit(_self, state):
        requests.extend(state.bulk_list)
        state.intersight_api[state.org][category].domain[parent_name].moid = "parent-moid"
        return state

    def compare_child(_self, body, state):
        children.append(body)
        state.bulk_list.append(body)
        return state

    monkeypatch.setattr(module.configure, "compare_resources_to_api", compare)
    monkeypatch.setattr(module.configure, "create_bulk_request", submit)
    monkeypatch.setattr(module.configure, "children_compare_api_body", compare_child)

    def attach(state):
        assert len(requests) == 3
        return state

    attachment = Mock(side_effect=attach)
    monkeypatch.setattr(module.configure, "profiles_domain_attach_templates", attachment)

    def deploy(_profiles, state):
        assert attachment.call_count == 1
        assert len(requests) == 3
        return state

    deployment = Mock(side_effect=deploy)
    monkeypatch.setattr(module.configure, "profiles_domain_deploy", deployment)
    provision = module.configure(category=category, type=resource_type)
    result = getattr(provision, f"{category}_{resource_type}")(kwargs)

    assert len(parents) == 1
    assert parents[0]["Name"] == parent_name
    assert parents[0]["TargetPlatform"] == platform
    assert parents[0]["ObjectType"] == (
        "fabric.SwitchClusterProfileTemplate" if category == "templates" else "fabric.SwitchClusterProfile"
    )
    assert len(children) == 2
    assert [body["SwitchId"] for body in children] == ["A", "B"]
    assert [body["Name"] for body in children] == [f"{parent_name}-{side}" for side in ["A", "B"]]
    assert all(body["Parent"]["Moid"] == "parent-moid" for body in children)
    assert len(requests) == 3
    assert result.resources[0].target_platform == platform
    assert attachment.call_count == (1 if category == "profiles" else 0)
    assert deployment.call_count == (1 if category == "profiles" else 0)
    if attached and category == "profiles":
        assert parents[0]["SrcTemplate"]["Moid"] == "cluster-template-moid"
        assert [body["SrcTemplate"]["Moid"] for body in children] == [
            "switch-template-a", "switch-template-b",
        ]
        assert "DotMap()" not in str(requests)


@pytest.mark.parametrize("resource_type", ["domain", "chassis", "server", "unified_edge"])
@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("found", [[], ["FDO29100001"], ["FDO29100001", "FDO29100002"]])
def test_profile_serial_lookups_require_every_requested_serial(
        monkeypatch, resource_type, check, found, capsys):
    kwargs = configuration(check=check)
    serials = ["FDO29100001", "FDO29100002"]
    if resource_type == "domain":
        kwargs.resources = [DotMap({"name": "Domain", "serial_numbers": serials})]
    else:
        kwargs.resources = [DotMap({"name": f"Profile-{index}", "serial_number": serial})
                            for index, serial in enumerate(serials)]
    kwargs.ezdata[f"intersight.profiles.{resource_type}"] = {
        "x-intersight-uri-serial": "test/Hardware",
        "x-intersight-object-type": "test.Profile",
    }
    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))

    def lookup(state):
        state.results = [DotMap({"Serial": serial, "Moid": f"moid-{serial}"}) for serial in found]
        state.uri = "test/Hardware"
        return state

    def api_calls(_self, state):
        assert list(state.names) == serials
        return lookup(state)

    def system_lookup(_empty, names, state):
        assert names == serials
        state.org = "default"
        return lookup(state)

    monkeypatch.setattr(module.api, "calls", api_calls)
    monkeypatch.setattr(module, "system", lambda **_kwargs: Mock(api_get=system_lookup))
    provision = module.configure(category="profiles", type=resource_type)
    downstream = Mock(side_effect=RuntimeError("downstream reached"))
    monkeypatch.setattr(module.configure, "api_get", downstream)
    monkeypatch.setattr(module.configure, "profiles_org_map", downstream)
    action = (provision.profiles_templates_domain_unified_edge
              if resource_type in ("domain", "unified_edge") else provision.profiles_chassis_server)

    if len(found) == 2:
        with pytest.raises(RuntimeError, match="downstream reached"):
            action(kwargs)
    else:
        with pytest.raises(ValueError, match="serial number\\(s\\) not found in Intersight") as error:
            action(kwargs)
        assert "FDO29100002" in str(error.value)
        assert ("FDO29100001" in str(error.value)) == (not found)
        assert "AIPOD-AB_ORG" in str(error.value)
        assert "test/Hardware" in str(error.value)
        assert "!!! ERROR !!!" in " ".join(capsys.readouterr().out.split())
        downstream.assert_not_called()
    assert kwargs.org == "AIPOD-AB_ORG"


def test_serial_validation_does_not_accept_stale_cache_or_missing_moid():
    kwargs = configuration(check=True)
    serial = "FDO29100001"
    kwargs.intersight_api.system.serial_number[serial].moid = "cached-moid"
    kwargs.results = [DotMap({"Serial": serial})]
    kwargs.uri = "compute/PhysicalSummaries"
    with pytest.raises(ValueError, match=serial):
        module.configure(category="profiles", type="server").validate_serial_results([serial], kwargs)


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("profile_types", [
    ["server", "chassis", "domain"],
    ["chassis", "domain", "server"],
    ["server", "chassis", "unified_edge", "domain"],
    ["server", "chassis"],
    ["domain"],
])
def test_profile_deployment_dependency_order(monkeypatch, check, profile_types):
    kwargs = DotMap({
        "args": {"check": check},
        "imm_dict": {"orgs": {
            org: {
                "profiles": {ptype: [] for ptype in profile_types},
                "pools": {"ip": []},
                "policies": {"ntp": []},
                "templates": {"server": []},
            } for org in ["Org-A", "Org-B"]
        }},
        "ezdata": {
            **{f"intersight.profiles.{ptype}": {"x-intersight-object-type": "test.Profile"}
               for ptype in [*profile_types, "switch"]},
            "intersight.pools.ip": {"x-intersight-object-type": "ippool.Pool"},
            "intersight.policies.ntp": {"x-intersight-object-type": "ntp.Policy"},
            "intersight.templates.server": {"x-intersight-object-type": "server.ProfileTemplate"},
        },
    })
    monkeypatch.setattr(initialize.api, "all_organizations", lambda _self, state: state)
    calls = []

    def configure_resource(category, type):
        def run(state):
            calls.append((category, type, state.org))
            return state
        return Mock(configure=run)

    monkeypatch.setattr(initialize, "configure", configure_resource)
    result = initialize.begin(type="deployment").functions_to_run(kwargs)
    expected_order = [ptype for ptype in ["domain", "unified_edge", "chassis", "server"]
                      if ptype in profile_types]
    assert result.profiles_list == expected_order
    assert calls == [
        (category, ptype, org)
        for category, ptype in [
            ("pools", "ip"), ("policies", "ntp"), ("templates", "server"),
            *(("profiles", ptype) for ptype in expected_order),
        ]
        for org in ["Org-A", "Org-B"]
    ]


@pytest.mark.parametrize("category,resource_type", [
    ("templates", "server"), ("profiles", "server"),
])
@pytest.mark.parametrize("check", [False, True])
def test_naming_metadata_is_not_dispatched_as_a_resource(monkeypatch, category, resource_type, check):
    schema = Path(initialize.__file__).resolve().parents[4] / "schema/cisco-ai-pods.json"
    kwargs = DotMap({
        "args": {"check": check},
        "imm_dict": {"orgs": {"Org": {category: {
            "name_prefix": {"default": "pre-"},
            "name_suffix": {"default": "-post"},
            resource_type: [],
        }}}},
        "ezdata": json.loads(schema.read_text(encoding="utf-8"))["definitions"],
    })
    monkeypatch.setattr(initialize.api, "all_organizations", lambda _self, state: state)
    calls = []

    def configure_resource(category, type):
        def run(state):
            calls.append((category, type))
            return state
        return Mock(configure=run)

    monkeypatch.setattr(initialize, "configure", configure_resource)
    initialize.begin(type="deployment").functions_to_run(kwargs)
    assert calls == [(category, resource_type)]


@pytest.mark.parametrize("check", [False, True])
def test_system_only_yaml_deploys_without_org_scoped_configuration(monkeypatch, tmp_path, check):
    payload = {"intersight": {"system": {
        "organizations": [{"name": "AIPOD-AB_RG", "resource_groups": ["AIPOD-AB_RG"]}],
        "resource_groups": [{"name": "AIPOD-AB_RG", "description": "AI POD in RTP B4 - Row AB",
                             "resources": {"targets": ["AB07-UCSX-AID-1"]}}],
    }}}
    (tmp_path / "system.ezai.yaml").write_text(yaml.safe_dump(payload))
    library = Path(initialize.__file__).resolve().parents[1]
    kwargs = DotMap({
        "args": {"dir": str(tmp_path), "check": check},
        "script_path": str(library),
        "schema_path": str(library.parents[2] / "schema"),
        "imm_dict": {"orgs": {}},
        "ezdata": {
            "intersight.system.organizations": {"x-intersight-object-type": "organization.Organization"},
            "intersight.system.resource_groups": {"x-intersight-object-type": "resource.Group"},
        },
    })
    kwargs = shared_functions.load_configurations(kwargs)
    calls = []

    def discover(_self, state):
        calls.append("discover")
        return state

    def system_resource(category, type):
        def run(state):
            calls.append((category, type))
            return state
        return Mock(system=run)

    monkeypatch.setattr(initialize.api, "all_organizations", discover)
    monkeypatch.setattr(initialize, "system", system_resource)
    configure_resource = Mock()
    monkeypatch.setattr(initialize, "configure", configure_resource)
    result = initialize.begin(type="deployment").functions_to_run(kwargs)
    assert result.orgs == []
    assert result.imm_dict.system.toDict() == payload["intersight"]["system"]
    assert calls == ["discover", ("system", "resource_groups"), ("system", "organizations")]
    configure_resource.assert_not_called()


def test_empty_configuration_is_rejected_before_api_calls(monkeypatch):
    discover = Mock()
    monkeypatch.setattr(initialize.api, "all_organizations", discover)
    with pytest.raises(ValueError, match="No organizations"):
        initialize.begin(type="deployment").functions_to_run(DotMap(imm_dict={"orgs": {}}))
    discover.assert_not_called()


@pytest.mark.parametrize("release", ["v0.1.5", "v9.8.7"])
def test_automatic_tags_use_running_release_not_schema_version(monkeypatch, tmp_path, release):
    (tmp_path / "VERSION").write_text(release + "\n")
    schema_dir = tmp_path / "schema"
    schema_dir.mkdir()
    (schema_dir / "cisco-ai-pods.json").write_text(json.dumps({
        "$ref": "#/definitions/intersight",
        "definitions": {"intersight": {"type": "object"}},
        "x-schema-version": "0.1.0",
    }))
    monkeypatch.setattr(shared_functions, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(shared_functions.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(shared_functions.pcolor, "init_log", lambda _path: None)
    monkeypatch.setattr(shared_functions.logging, "basicConfig", lambda **_kwargs: None)
    monkeypatch.setattr(sys, "argv", ["/test/deploy_intersight_ucs.py"])
    args = argparse.Namespace(dir=str(tmp_path), intersight_secret_key=None, intersight_fqdn=None)
    result = shared_functions.base_script_settings(DotMap(args=args))
    assert result.ez_tags == [
        {"key": "managed-by", "value": "cisco-ai-pods"},
        {"key": "release", "value": release},
    ]
    for enabled in [True, False]:
        result.intersight.global_settings.include_script_tags = enabled
        item = module.configure(type="ntp").merge_tags(
            DotMap(tags=[{"key": "site", "value": "RTP"}]), result)
        assert item.tags == [{"key": "site", "value": "RTP"}] + (result.ez_tags if enabled else [])


@pytest.mark.parametrize("release", ["v0.1.5", "v9.8.7"])
def test_bundled_schema_version_follows_version_file(monkeypatch, tmp_path, release):
    monkeypatch.syspath_prepend(str(Path(module.__file__).resolve().parents[5] / "scripts"))
    bundler = importlib.import_module("merge_schemas")
    version = tmp_path / "VERSION"
    version.write_text(release + "\n")
    monkeypatch.setattr(bundler, "VERSION_FILE", version)
    documents = bundler.load_sources(Path(module.__file__).resolve().parents[5] / "schemas" / "source")
    documents[bundler.ROOT_FILE]["x-schema-version"] = "stale"
    bundle = bundler.build_bundle(documents)
    assert bundle["x-schema-version"] == release


@pytest.fixture(scope="module")
def intersight_schema():
    root = Path(module.__file__).resolve().parents[5]
    return json.loads((root / "schema" / "cisco-ai-pods.json").read_text())


@pytest.mark.parametrize("policy,zones", [
    ({"name": "GPU", "gpu_model": "UCSC-GPU-L40S", "mappings": [{"cpu_id": 1}, {"cpu_id": 2}]},
     [("1", "UCSC-GPU-L40S", 1, None), ("2", "UCSC-GPU-L40S", 1, None)]),
    ({"name": "GPU-NIC", "gpu_model": "UCSC-GPU-L40S", "mappings": [
        {"cpu_id": 1, "gpu_quantity": 1, "smart_nic": "UCSC-P-N7S400GF"},
        {"cpu_id": 2, "gpu_quantity": 1, "smart_nic": "UCSC-P-N7D200GF"}]},
     [("1", "UCSC-GPU-L40S", 1, "UCSC-P-N7S400GF"), ("2", "UCSC-GPU-L40S", 1, "UCSC-P-N7D200GF")]),
    ({"name": "Any", "mappings": [{"cpu_id": "any"}]},
     [("Any", "Any", 1, None)]),
    ({"name": "Two", "description": 'Two "GPUs"', "gpu_model": "UCSC-GPU-H200-NVL",
      "mappings": [{"cpu_id": 2, "gpu_quantity": 2, "smart_nic": "Any"}],
      "tags": [{"key": "Location", "value": 'Lab "A"'}, {"key": "GPU/Two", "type": "PathTag"}]},
     [("2", "UCSC-GPU-H200-NVL", 2, "Any")]),
])
def test_pcie_connectivity_payload_matches_api_examples(intersight_schema, policy, zones):
    schema = intersight_schema["definitions"]["intersight.policies"]
    assert not list(Draft202012Validator(intersight_schema).descend({"pcie_connectivity": [policy]}, schema))
    kwargs = configuration(check=True)
    kwargs.script_path = str(Path(module.__file__).resolve().parents[2])
    payload = module.configure(category="policies", type="pcie_connectivity").create_api_body(
        DotMap(policy), "pre-", "-post", kwargs)
    expected_zones = []
    for cpu, gpu, count, nic in zones:
        endpoints = [{
            "GpuPropFilters": [{"Count": count, "Model": gpu, "ObjectType": "compute.GpuPropFilter"}],
            "ObjectType": "compute.GpuConfig", "PcieEndpointType": "GPU",
        }]
        if nic is not None:
            endpoints.append({
                "AdapterUnitPropFilters": [
                    {"Count": 1, "Model": nic, "ObjectType": "compute.AdapterUnitPropFilter"}],
                "ObjectType": "compute.AdapterUnitConfig", "PcieEndpointType": "Adapter",
            })
        expected_zones.append({
            "ObjectType": "compute.PcieZone", "PcieEndpoints": endpoints,
            "RootPcieEndpoint": {"CpuId": cpu, "ObjectType": "compute.CpuConfig", "RootPcieEndpointType": "CPU"},
        })
    expected_tags = ([] if policy["name"] != "Two" else [
        {"Key": "Location", "Type": "KeyValue", "Value": 'Lab "A"'},
        {"Key": "GPU/Two", "Type": "PathTag"},
    ])
    assert payload == {
        "Name": f"pre-{policy['name']}-post", "Description": policy.get("description", ""),
        "ObjectType": "compute.PcieConnectivityPolicy",
        "Organization": {"Moid": "org-moid", "ObjectType": "organization.Organization"},
        "PcieZones": expected_zones, "Tags": expected_tags,
    }


@pytest.mark.parametrize("policy", [
    {"mappings": [{"cpu_id": 1}]},
    {"name": "PCIe"},
    {"name": "PCIe", "mappings": []},
    {"name": "PCIe", "mappings": [{"cpu_id": "any"}, {"cpu_id": 1}, {"cpu_id": 2}]},
    {"name": "PCIe", "mappings": [{}]},
    {"name": "PCIe", "mappings": [{"cpu_id": 3}]},
    {"name": "PCIe", "mappings": [{"cpu_id": 1, "gpu_quantity": 0}]},
    {"name": "PCIe", "mappings": [{"cpu_id": 1, "gpu_quantity": 3}]},
    {"name": "PCIe", "mappings": [{"cpu_id": 1, "smart_nic": "Invalid"}]},
    {"name": "PCIe", "gpu_model": "Invalid", "mappings": [{"cpu_id": 1}]},
    {"name": "PCIe", "mappings": [{"cpus": 1}]},
    {"name": "PCIe", "mappings": [{"cpu_id": 1, "cpus": 1}]},
])
def test_pcie_connectivity_schema_rejects_invalid_mappings(intersight_schema, policy):
    schema = intersight_schema["definitions"]["intersight.policies.pcie_connectivity"]
    assert list(Draft202012Validator(intersight_schema).descend(policy, schema))


@pytest.mark.parametrize("category", ["profiles", "templates"])
def test_server_pcie_policy_reference_renders_policy_bucket(intersight_schema, category):
    schema = intersight_schema["definitions"][f"intersight.{category}.server"]
    policy = {"target_platform": "FIAttached", "pcie_connectivity_policy": "PCIe"}
    if category == "profiles":
        policy["action"] = "No-op"
        policy["attach_template"] = False
        policy["targets"] = [{"name": "Server", "serial_number": "FOX2651P1WQ"}]
    else:
        policy.update(name="Server", create_template=True, server_family="All")
    assert not list(Draft202012Validator(intersight_schema).descend(policy, schema))
    kwargs = configuration(check=True)
    kwargs.script_path = str(Path(module.__file__).resolve().parents[2])
    kwargs.intersight_api[kwargs.org].policies.pcie_connectivity["PCIe"].moid = "pcie-moid"
    kwargs.intersight_object_map = {
        "pcie_connectivity": intersight_schema["definitions"]["intersight.policies.pcie_connectivity"][
            "x-intersight-object-type"]}
    payload = module.configure(category=category, type="server").create_api_body(
        DotMap(policy | {"name": "Server"}), "", "", kwargs)
    assert payload["PolicyBucket"] == [{"Moid": "pcie-moid", "ObjectType": "compute.PcieConnectivityPolicy"}]


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("network_policy", [None, {}, {"Moid": "network-moid"}])
def test_vnic_api_results_use_connectivity_parent_not_optional_relationships(bulk, network_policy):
    kwargs = configuration(check=False)
    kwargs.build_skip = False
    kwargs.intersight_object_map = {"vnic.EthIf": "lan_connectivity.vnics"}
    parents = kwargs.intersight_api[kwargs.org].policies.lan_connectivity
    parents["RoCE"].moid = "lan-moid"
    parents["lan-moid"] = "RoCE"
    children = [
        {"ObjectType": "vnic.EthIf", "Name": name, "Moid": f"{name}-moid",
         "EthNetworkPolicy": network_policy, "Parent": None,
         "LanConnectivityPolicy": {"Moid": "lan-moid"}}
        for name in ["Management-A", "Management-B"]
    ]
    results = [{"Body": child, "StatusCode": 201} for child in children] if bulk else children

    client = module.api(
        category="policies", type="bulk_request" if bulk else "lan_connectivity.vnics")
    client.build_intersight_api_dict(DotMap({"Results": results}), kwargs)

    for child in children:
        cached = parents["RoCE"].vnics[child["Name"]]
        assert cached.moid == child["Moid"]
        assert cached.result.toDict() == child
    assert set(parents) == {"RoCE", "lan-moid"}


def test_bulk_patch_requests_do_not_send_pmoid_in_the_body(monkeypatch):
    sent = []

    class Api:
        def __init__(self, **_):
            pass

        def calls(self, state):
            sent.append(state.api_body["Requests"])
            return state

    monkeypatch.setattr(module, "api", Api)
    kwargs = configuration(check=False)
    kwargs.uri = "macpool/Pools"
    kwargs.bulk_list = [{"Name": "existing", "pmoid": "moid-1"}, {"Name": "new"}]

    module.configure(category="pools", type="mac").create_bulk_request(kwargs)

    patch, post = sent
    assert patch[0]["Verb"] == "PATCH" and patch[0]["TargetMoid"] == "moid-1"
    assert "pmoid" not in patch[0]["Body"]
    assert post[0]["Verb"] == "POST" and "pmoid" not in post[0]["Body"]


@pytest.mark.parametrize("parent", [None, {}, {"Moid": "unknown-moid"}])
def test_vnic_api_results_report_unresolved_parent_explicitly(parent):
    kwargs = configuration(check=False)
    kwargs.build_skip = False
    kwargs.intersight_object_map = {"vnic.EthIf": "lan_connectivity.vnics"}
    child = {"ObjectType": "vnic.EthIf", "Name": "Management-A", "Moid": "vnic-moid",
             "EthNetworkPolicy": None, "Parent": None, "LanConnectivityPolicy": parent}

    with pytest.raises(ValueError, match="Unable to resolve lan_connectivity parent for vnic.EthIf"):
        module.api(category="policies", type="bulk_request").build_intersight_api_dict(
            DotMap({"Results": [{"Body": child, "StatusCode": 201}]}), kwargs)


@pytest.mark.parametrize("reference", ["XDirect", "Shared/XDirect"])
@pytest.mark.parametrize("missing", [None, "cluster", "A", "B"])
@pytest.mark.parametrize("legacy_names", [False, True])
def test_domain_template_resolution_queries_real_cache_shape(
        monkeypatch, reference, missing, legacy_names):
    kwargs = configuration(check=False)
    org = "Shared" if "/" in reference else kwargs.org
    kwargs.org_moids[org].moid = "template-org-moid"
    kwargs.ezdata["intersight.templates.domain"] = {
        "x-intersight-uri": "fabric/SwitchClusterProfileTemplates",
    }
    kwargs.ezdata["intersight.templates.domain.switch"] = {
        "x-intersight-uri": "fabric/SwitchProfileTemplates",
    }
    kwargs.intersight_object_map = {
        "fabric.SwitchClusterProfileTemplate": "domain",
        "fabric.SwitchProfileTemplate": "domain.switch",
    }
    # DotMap placeholders must not count as resolved templates.
    kwargs.intersight_api[org].templates.domain.XDirect.moid = DotMap()
    calls = []

    def api_calls(api_self, state):
        calls.append((api_self.type, state.org, list(state.names)))
        if api_self.type == "domain":
            results = [] if missing == "cluster" else [
                {"Name": "XDirect", "Moid": "cluster-id",
                 "ObjectType": "fabric.SwitchClusterProfileTemplate", "Tags": []},
            ]
        else:
            assert list(state.names) == ["cluster-id"]
            results = [
                {"Name": f"pre-XDirect-post-{side}" if legacy_names else f"XDirect-{side}",
                 "Moid": f"switch-{side}", "SwitchId": side,
                 "ObjectType": "fabric.SwitchProfileTemplate",
                 "SwitchClusterProfileTemplate": {"Moid": "cluster-id"}}
                for side in ["A", "B"] if side != missing
            ]
        state.build_skip = False
        state = api_self.build_intersight_api_dict(DotMap({"Results": results}), state)
        state.results = [DotMap(result) for result in results]
        return state

    monkeypatch.setattr(module.api, "calls", api_calls)
    provision = module.configure(category="profiles", type="domain")
    if missing:
        with pytest.raises(ValueError, match="Unable to resolve domain profile template") as error:
            provision.resolve_domain_template(reference, kwargs)
        assert f"{org}/XDirect" in str(error.value)
        if missing != "cluster":
            assert f"XDirect-{missing}" in str(error.value)
    else:
        cluster, switches, state = provision.resolve_domain_template(reference, kwargs)
        assert cluster == "cluster-id"
        assert switches == {"A": "switch-A", "B": "switch-B"}
        assert state.org == "AIPOD-AB_ORG"
        assert calls == [("domain", org, ["XDirect"]), ("domain.switch", org, ["cluster-id"])]
        provision.resolve_domain_template(reference, state)
        assert len(calls) == 2


@pytest.mark.parametrize("category", ["templates", "profiles"])
@pytest.mark.parametrize("check", [False, True])
def test_misnamed_domain_switch_is_renamed_without_recreation(monkeypatch, capsys, category, check):
    kwargs = configuration(check)
    parent_name = "AIPOD-AID-Domain-Profile-Template"
    expected_name = f"{parent_name}-A"
    parent_moid = "parent-moid"
    object_type = "fabric.SwitchProfileTemplate" if category == "templates" else "fabric.SwitchProfile"
    parent_type = ("fabric.SwitchClusterProfileTemplate" if category == "templates"
                   else "fabric.SwitchClusterProfile")
    body = {
        "Name": expected_name, "SwitchId": "A", "ObjectType": object_type,
        "Parent": {"Moid": parent_moid, "ObjectType": parent_type},
    }
    children = {}
    for side in ["A", "B"]:
        old_name = f"AIPOD-AID-{parent_name}-Template-{side}"
        children[old_name] = {
            "moid": f"switch-{side}",
            "result": dict(body, Name=old_name, SwitchId=side),
        }
    kwargs.intersight_api[kwargs.org][category].domain[parent_name] = DotMap(
        moid=parent_moid, switch=children)
    kwargs.intersight_api[kwargs.org][category].domain[parent_moid] = parent_name
    kwargs.ezdata[f"intersight.{category}.domain.switch"] = {
        "x-intersight-uri": "fabric/SwitchProfileTemplates" if category == "templates"
        else "fabric/SwitchProfiles",
    }
    kwargs.bulk_list = []
    api_calls = Mock(side_effect=AssertionError("comparison must not submit API requests"))
    monkeypatch.setattr(module.api, "calls", api_calls)
    result = module.configure(category=category, type="domain.switch").children_compare_api_body(body, kwargs)
    if check:
        assert result.bulk_list == []
        output = " ".join(capsys.readouterr().out.split())
        assert "would update" in output
        assert "would create" not in output
    else:
        assert len(result.bulk_list) == 1
        assert result.bulk_list[0]["pmoid"] == "switch-A"
        assert result.bulk_list[0]["Name"] == expected_name
    api_calls.assert_not_called()


def test_ambiguous_domain_switch_identity_is_rejected(monkeypatch):
    kwargs = configuration(check=False)
    kwargs.intersight_api[kwargs.org].templates.domain.XDirect = DotMap({
        "moid": "cluster-id",
        "switch": {
            "XDirect-A": {"moid": "switch-A", "result": {"SwitchId": "A"}},
            "Other-A": {"moid": "other-A", "result": {"SwitchId": "A"}},
            "XDirect-B": {"moid": "switch-B", "result": {"SwitchId": "B"}},
        },
    })
    api_calls = Mock()
    monkeypatch.setattr(module.api, "calls", api_calls)
    with pytest.raises(ValueError, match="Ambiguous.*switch"):
        module.configure(category="profiles", type="domain").resolve_domain_template("XDirect", kwargs)
    api_calls.assert_not_called()


def test_template_query_errors_restore_organization(monkeypatch):
    kwargs = configuration(check=False)
    kwargs.intersight_api.Shared.templates.domain.XDirect.moid = "cluster-id"

    def fail(*_args):
        raise RuntimeError("API unavailable")

    monkeypatch.setattr(module.configure, "api_get", fail)
    with pytest.raises(RuntimeError, match="API unavailable"):
        module.configure(category="profiles", type="domain").resolve_domain_template(
            "Shared/XDirect", kwargs)
    assert kwargs.org == "AIPOD-AB_ORG"


@pytest.mark.parametrize("resource_type", ["domain", "unified_edge"])
@pytest.mark.parametrize("case", [
    "new", "reference-only", "attached", "delayed", "timeout",
    "check", "detached", "api-error", "missing-child",
])
def test_domain_template_binding_and_policy_inheritance(monkeypatch, resource_type, case, capsys):
    from copy import deepcopy

    kwargs = configuration(check=case == "check")
    key = ("ucs_domain_profile_template" if resource_type == "domain"
           else "unified_edge_profile_template")
    kwargs.resources = [DotMap({
        "name": "pre-Domain-post", key: "Shared/Source",
        "attach_template": case != "detached",
        "cluster_template_moid": "source-parent",
        "switch_template_moids": {"A": "source-A", "B": "source-B"},
    })]
    kwargs.intersight_api[kwargs.org].profiles.domain["pre-Domain-post"] = DotMap({
        "moid": "target-parent",
        "switch": {
            f"pre-Domain-post-{side}": {"moid": f"target-{side}"} for side in ["A", "B"]
        },
    })
    if case == "missing-child":
        del kwargs.intersight_api[kwargs.org].profiles.domain["pre-Domain-post"].switch["pre-Domain-post-B"]
    for category, suffix in [("templates", "Template"), ("profiles", "")]:
        for kind, object_type in [
            ("domain", f"fabric.SwitchClusterProfile{suffix}"),
            ("domain.switch", f"fabric.SwitchProfile{suffix}"),
        ]:
            kwargs.ezdata[f"intersight.{category}.{kind}"] = {
                "x-intersight-object-type": object_type,
                "x-intersight-uri": object_type.replace(".", "/") + "s",
            }
    qos = {"Moid": "qos-id", "ObjectType": "fabric.SystemQosPolicy"}
    merged = set()
    polls = {}
    requests = []

    def api_calls(self, state):
        requests.append((state.method, state.uri, deepcopy(state.get("api_body"))))
        if self.type == "bulk_merger":
            body = state.api_body
            target = body["Targets"][0]["Moid"]
            assert body["Sources"][0]["Moid"] == target.replace("target", "source")
            assert body["MergeAction"] == "Merge"
            assert body["Sources"][0]["ObjectType"].endswith("Template")
            assert not body["Targets"][0]["ObjectType"].endswith("Template")
            if case == "api-error":
                raise RuntimeError("merge API failed")
            merged.add(target)
        elif self.category == "templates":
            state.results = DotMap({"PolicyBucket": [qos] if self.type == "domain.switch" else []})
        else:
            target = state.pmoid
            policies = []
            bound = case in ("attached", "reference-only") or target in merged
            if target in merged:
                polls[target] = polls.get(target, 0) + 1
            ready = (case == "attached" or
                     (target in merged and case != "timeout"
                      and (case != "delayed" or polls[target] > 1)))
            if ready and self.type == "domain.switch":
                policies = [qos]
            state.results = DotMap({
                "SrcTemplate": {"Moid": target.replace("target", "source")} if bound else None,
                "PolicyBucket": policies,
            })
        # Real API helpers can replace the entire state.
        return deepcopy(state)

    monkeypatch.setattr(module.api, "calls", api_calls)
    sleeps = Mock()
    monkeypatch.setattr(module.time, "sleep", sleeps)
    provision = module.configure(category="profiles", type=resource_type)
    if case in ("timeout", "api-error", "missing-child"):
        error_type, message = {
            "timeout": (RuntimeError, "Deployment has not been submitted"),
            "api-error": (RuntimeError, "merge API failed"),
            "missing-child": (ValueError, "profile has no Moid"),
        }[case]
        with pytest.raises(error_type, match=message):
            provision.profiles_domain_attach_templates(kwargs)
    else:
        result = provision.profiles_domain_attach_templates(kwargs)
        assert result.org == kwargs.org
    if case in ("check", "detached"):
        assert requests == []
        if case == "check":
            assert "verify A/B policy inheritance" in " ".join(capsys.readouterr().out.split())
    elif case == "attached":
        assert merged == {"target-parent"}
        assert len([uri for method, uri, _body in requests
                    if method == "post" and uri == "bulk/MoMergers"]) == 1
    elif case == "reference-only":
        assert merged == {"target-parent", "target-A", "target-B"}
    elif case in ("new", "delayed"):
        assert merged == {"target-parent", "target-A", "target-B"}
    if case == "delayed":
        assert sleeps.call_count == 2
    assert not any(body and body.get("Action") == "Deploy" for _unused_value, _unused_value, body in requests)


@pytest.mark.parametrize("resource_type", ["domain", "unified_edge"])
@pytest.mark.parametrize("action", ["Deploy", "No-op"])
def test_domain_wrapper_runs_deployment_after_reconciliation(monkeypatch, resource_type, action):
    kwargs = configuration(check=False)
    kwargs.resources = [DotMap({"name": "Domain", "action": action})]
    events = []

    def reconcile(_self, state):
        events.append("reconcile")
        state.resources[0].name = "prefix-Domain"
        return state

    def deploy(_self, profiles, state):
        events.append("deploy")
        assert profiles[0].name == "Domain"
        assert profiles[0].action == action
        return state

    monkeypatch.setattr(module.configure, "profiles_templates_domain_unified_edge", reconcile)
    monkeypatch.setattr(module.configure, "profiles_domain_deploy", deploy)
    provision = module.configure(category="profiles", type=resource_type)
    getattr(provision, f"profiles_{resource_type}")(kwargs)
    assert events == ["reconcile", "deploy"]


@pytest.mark.parametrize("case", [
    "deploy", "check", "noop", "already", "force", "missing-b", "unassigned", "failed", "timeout",
])
def test_domain_switch_deployment_requests_and_waiting(monkeypatch, case, capsys):
    kwargs = configuration(check=case == "check")
    kwargs.ezdata["intersight.profiles.domain.switch"] = {"x-intersight-uri": "fabric/SwitchProfiles"}
    kwargs.intersight_api[kwargs.org].profiles.domain["pre-Domain-post"].moid = "cluster-id"
    profiles = [DotMap({"name": "Domain", "action": "No-op" if case == "noop" else "Deploy"})]
    children = [
        DotMap({"Name": f"pre-Domain-post-{side}", "Moid": f"switch-{side}", "SwitchId": side,
                "AssignedSwitch": {"Moid": f"hardware-{side}"},
                "SwitchClusterProfile": {"Moid": "cluster-id"},
                "ConfigContext": {"ConfigState": "Assigned", "ControlAction": "No-op"},
                "ConfigChanges": {"Changes": []}})
        for side in ["A", "B"]
    ]
    if case == "missing-b":
        children.pop()
    if case == "unassigned":
        children[1].AssignedSwitch = None
    if case in ("already", "force"):
        for child in children:
            child.ConfigContext.ConfigState = "Associated"
    lookups, payloads, polls = [], [], []

    def lookup(self, _empty, names, _otype, state):
        lookups.append((self.type, names))
        state.results = children if self.type == "domain.switch" else []
        return state

    def api_calls(self, state):
        if self.type == "bulk_request":
            payloads.extend(state.api_body["Requests"])
        else:
            polls.append(state.pmoid)
            state.results = DotMap({"ConfigContext": {
                "ControlAction": "No-op" if case != "timeout" else "Deploy",
                "ConfigState": "Failed" if case == "failed" else "Assigned" if case == "timeout" else "Associated",
            }})
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("pre-", "-post"))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(module.api, "calls", api_calls)
    finish_sync = Mock(side_effect=lambda _profiles, state: state)
    monkeypatch.setattr(module.configure, "profiles_finish_template_sync", finish_sync)

    def sleep(seconds):
        assert seconds == 60
        output = " ".join(capsys.readouterr().out.split())
        assert "Deploying Changes for" in output
        assert "Sleeping for 60 Seconds" in output
        assert "deployment check" in output
        if not polls:
            assert "Beginning Profile Deployment for `pre-Domain-post-A`" in output
            assert "Beginning Profile Deployment for `pre-Domain-post-B`" in output
            assert "Completed deployment PATCH for Organization: `AIPOD-AB_ORG`" in output
            assert "Name: pre-Domain-post-A - Moid: switch-A" in output
            assert "Name: pre-Domain-post-B - Moid: switch-B" in output
            assert len(payloads) == 2

    monkeypatch.setattr(module.time, "sleep", sleep)
    provision = module.configure(category="profiles", type="domain")
    expected_error = {
        "missing-b": (ValueError, "fabric B"),
        "unassigned": (ValueError, "no assigned switch"),
        "failed": (RuntimeError, "deployment failed"),
        "timeout": (TimeoutError, "timed out"),
    }.get(case)
    if expected_error:
        with pytest.raises(expected_error[0], match=expected_error[1]):
            provision.profiles_domain_deploy(profiles, kwargs)
    else:
        provision.profiles_domain_deploy(profiles, kwargs, force=case == "force")
    if case in ("deploy", "force", "failed", "timeout"):
        assert len(payloads) == 2
        assert [payload["TargetMoid"] for payload in payloads] == ["switch-A", "switch-B"]
        assert all(payload["Verb"] == "PATCH" for payload in payloads)
        assert all(payload["Uri"] == "/v1/fabric/SwitchProfiles" for payload in payloads)
        assert all(payload["Body"]["Action"] == "Deploy" for payload in payloads)
        assert polls
        if case in ("deploy", "force"):
            assert polls == ["switch-A", "switch-B"]
            assert "Completed Switch Profile Deployment for `pre-Domain-post-B`" in capsys.readouterr().out
        elif case == "timeout":
            assert len(polls) == 30
    else:
        assert payloads == []
        assert polls == []
        output = capsys.readouterr().out
        assert "Beginning Profile Deployment" not in output
        assert "Completed deployment PATCH" not in output
        assert "Sleeping for 60 Seconds" not in output
    if case in ("check", "noop"):
        assert lookups == []
    assert finish_sync.call_count == (1 if case in ("deploy", "force", "already", "check") else 0)


@pytest.mark.parametrize("kind", ["server", "domain", "unified_edge"])
@pytest.mark.parametrize("status", ["None", "OutOfSync", "OK", "Scheduled"])
@pytest.mark.parametrize("idle_action", ["No-op", "No_op"])
def test_profile_template_sync_actions_and_domain_children(monkeypatch, kind, status, idle_action):
    kwargs = configuration(check=False)
    native_kind = "domain" if kind == "unified_edge" else kind
    template_key = {"server": "ucs_server_profile_template", "domain": "ucs_domain_profile_template",
                    "unified_edge": "unified_edge_profile_template"}[kind]
    profiles = [DotMap(name="Profile", action="Deploy", **{template_key: "Template"})]
    kwargs.ezdata[f"intersight.profiles.{native_kind}"] = {"x-intersight-uri": f"{native_kind}/Profiles"}
    kwargs.ezdata["intersight.profiles.domain.switch"] = {"x-intersight-uri": "fabric/SwitchProfiles"}
    kwargs.intersight_api[kwargs.org].profiles[native_kind]["pre-Profile-post"].moid = "parent"
    ids = ["parent"] + (["A", "B"] if native_kind == "domain" else [])
    results = {moid: DotMap({
        "SrcTemplate": {"Moid": f"template-{moid}"}, "TemplateSyncStatus": status,
        "ConfigContext": {"ControlAction": idle_action, "ConfigState": "Associated", "ErrorState": None},
    }) for moid in ids}
    children = [DotMap(Name=side, Moid=side, SwitchId=side, SwitchClusterProfile={"Moid": "parent"})
                for side in ["A", "B"]]
    requests = []

    def lookup(self, _empty, _names, _otype, state):
        state.results = children if self.type == "domain.switch" else []
        return state

    def calls(self, state):
        requests.append((self.type, state.method, state.pmoid, state.get("api_body")))
        if state.method == "patch":
            body = state.api_body
            assert body == {"TemplateActions": [{
                "ObjectType": "motemplate.ActionEntry", "Type": "Sync",
                "Params": [{"ObjectType": "motemplate.ActionParam", "Name": "SyncType", "Value": "SyncOne"}],
            }]}
            results[state.pmoid].TemplateSyncStatus = "OK"
        elif results[state.pmoid].TemplateSyncStatus == "Scheduled":
            results[state.pmoid].TemplateSyncStatus = "InProgress"
        elif results[state.pmoid].TemplateSyncStatus == "InProgress":
            results[state.pmoid].TemplateSyncStatus = "OK"
        state.results = results[state.pmoid]
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("pre-", "-post"))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(module.api, "calls", calls)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    provision = module.configure(category="profiles", type=kind)
    _unused_value, changed = provision.profiles_sync_templates(profiles, kwargs)
    assert changed == ([] if status == "OK" else profiles)
    patches = [request for request in requests if request[1] == "patch"]
    assert [request[2] for request in patches] == (ids if status in ["None", "OutOfSync"] else [])
    assert all(results[moid].TemplateSyncStatus == "OK" for moid in ids)


@pytest.mark.parametrize("case", [
    "error", "timeout", "unsupported", "detached", "deploying", "deployment-error", "verify-drift",
])
def test_template_sync_failure_is_not_reported_as_success(monkeypatch, case):
    kwargs = configuration(check=False)
    kwargs.ezdata["intersight.profiles.server"] = {"x-intersight-uri": "server/Profiles"}
    kwargs.intersight_api[kwargs.org].profiles.server["Profile"].moid = "profile"
    profile = DotMap(name="Profile", action="Deploy", ucs_server_profile_template="Template")
    result = DotMap({
        "SrcTemplate": None if case == "detached" else {"Moid": "template"},
        "ConfigContext": {"ControlAction": "Deploy" if case == "deploying" else "No-op",
                          "ErrorState": "Config-error" if case == "deployment-error" else None},
        "TemplateSyncStatus": "Unavailable" if case == "unsupported" else "OutOfSync",
    })
    requests = []

    def calls(_self, state):
        requests.append(state.method)
        if case == "error" and "patch" in requests:
            result.TemplateSyncErrors = [{"Message": "Sync failed"}]
        state.results = result
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    monkeypatch.setattr(module.configure, "api_get", lambda _self, _empty, _names, _kind, state: state)
    monkeypatch.setattr(module.api, "calls", calls)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    error = ValueError if case == "detached" else TimeoutError if case == "timeout" else RuntimeError
    with pytest.raises(error):
        module.configure(category="profiles", type="server").profiles_sync_templates(
            [profile], kwargs, verify_only=case == "verify-drift")
    assert ("patch" in requests) == (case in ("error", "timeout"))


def test_template_sync_waits_while_the_profile_is_validating_after_deployment(monkeypatch):
    kwargs = configuration(check=False)
    kwargs.ezdata["intersight.profiles.server"] = {"x-intersight-uri": "server/Profiles"}
    kwargs.intersight_api[kwargs.org].profiles.server["Profile"].moid = "profile"
    profile = DotMap(name="Profile", action="Deploy", ucs_server_profile_template="Template")
    validating = {"ConfigState": "Validating", "ConfigStateSummary": "Validating", "OperState": "Validating",
                  "ControlAction": "ConfigDrift", "ErrorState": ""}
    reads = []
    sleeps = []

    def calls(_self, state):
        if state.method == "get_by_moid":
            reads.append(1)
            context = validating if len(reads) < 3 else {"ControlAction": "No-op", "ConfigState": "Associated"}
            state.results = DotMap(SrcTemplate={"Moid": "template"}, ConfigContext=context, TemplateSyncStatus="OK")
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    monkeypatch.setattr(module.configure, "api_get", lambda _self, _empty, _names, _kind, state: state)
    monkeypatch.setattr(module.api, "calls", calls)
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    module.configure(category="profiles", type="server").profiles_sync_templates([profile], kwargs)
    assert len(reads) == 3 and sleeps == [30, 30]


@pytest.mark.parametrize("check,attach,action", [(True, True, "Deploy"), (False, False, "Deploy"),
                                                 (False, True, "No-op")])
def test_template_sync_preserves_check_and_detached_profiles(monkeypatch, check, attach, action):
    kwargs = configuration(check=check)
    profile = DotMap(name="Profile", action=action, attach_template=attach,
                     ucs_server_profile_template="Template")
    calls = Mock()
    monkeypatch.setattr(module.api, "calls", calls)
    _unused_value, changed = module.configure(category="profiles", type="server").profiles_sync_templates([profile], kwargs)
    assert changed == []
    calls.assert_not_called()


@pytest.mark.parametrize("case", ["inherited", "merge", "verify-drift"])
def test_chassis_template_inheritance_is_verified_and_reconciled(monkeypatch, case):
    kwargs = configuration(check=False)
    kwargs.ezdata["intersight.profiles.chassis"] = {
        "x-intersight-uri": "chassis/Profiles", "x-intersight-object-type": "chassis.Profile"}
    kwargs.ezdata["intersight.templates.chassis"] = {
        "x-intersight-uri": "chassis/ProfileTemplates", "x-intersight-object-type": "chassis.ProfileTemplate"}
    kwargs.intersight_api[kwargs.org].profiles.chassis["Profile"].moid = "profile"
    policies = [{"ObjectType": "power.Policy", "Moid": "power"}]
    profile = DotMap(name="Profile", action="Deploy", ucs_chassis_profile_template="Template")
    result = DotMap(SrcTemplate={"Moid": "template"}, ConfigContext={"ControlAction": "No-op"},
                    PolicyBucket=policies if case == "inherited" else [])
    merged = []

    def calls(self, state):
        if state.method == "post":
            merged.append(state.api_body)
            result.PolicyBucket = policies
        state.results = DotMap(PolicyBucket=policies) if self.category == "templates" else result
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    monkeypatch.setattr(module.configure, "api_get", lambda _self, _empty, _names, _kind, state: state)
    monkeypatch.setattr(module.api, "calls", calls)
    provision = module.configure(category="profiles", type="chassis")
    if case == "verify-drift":
        with pytest.raises(RuntimeError, match="inheritance"):
            provision.profiles_sync_templates([profile], kwargs, verify_only=True)
    else:
        _unused_value, changed = provision.profiles_sync_templates([profile], kwargs)
        assert changed == ([profile] if case == "merge" else [])
    assert len(merged) == (1 if case == "merge" else 0)
    if merged:
        assert merged[0]["MergeAction"] == "Merge"
        assert merged[0]["Targets"] == [{"Moid": "profile", "ObjectType": "chassis.Profile"}]
        assert merged[0]["Sources"] == [{"Moid": "template", "ObjectType": "chassis.ProfileTemplate"}]


@pytest.mark.parametrize("kind", ["server", "chassis", "domain", "unified_edge"])
def test_sync_redeploys_once_then_verifies_without_another_sync(monkeypatch, kind):
    kwargs = configuration(check=False)
    profiles = [DotMap(name="Profile", action="Deploy")]
    events = []

    def sync(_self, selected, state, verify_only=False):
        assert selected == profiles
        events.append("verify" if verify_only else "sync")
        return state, [] if verify_only else profiles

    def deploy(_self, selected, state, sync_templates=True, force=False):
        assert selected == profiles
        assert sync_templates is False
        assert force is True
        events.append("redeploy")
        return state

    monkeypatch.setattr(module.configure, "profiles_sync_templates", sync)
    monkeypatch.setattr(module.configure, "profiles_domain_deploy", deploy)
    monkeypatch.setattr(module.configure, "profiles_chassis_server_deploy", deploy)
    module.configure(category="profiles", type=kind).profiles_finish_template_sync(profiles, kwargs)
    assert events == ["sync", "redeploy", "verify"]


@pytest.mark.parametrize("kind", ["chassis", "server"])
@pytest.mark.parametrize("case", ["deploy", "force", "failed", "timeout", "check"])
def test_chassis_server_sync_runs_only_after_successful_deployment(monkeypatch, kind, case):
    kwargs = configuration(check=case == "check")
    kwargs.ezdata[f"intersight.profiles.{kind}"] = {"x-intersight-uri": f"{kind}/Profiles"}
    profile = DotMap(name="Profile", action="Deploy", serial_number="FOX2651P1WQ")
    kwargs.intersight_api[kwargs.org].profiles[kind]["Profile"] = DotMap(
        moid="profile", result={"ConfigContext": {
            "ControlAction": "No-op", "ConfigState": "Associated" if case == "force" else "Assigned"}})
    events = []

    def calls(_self, state):
        events.append(state.method)
        state.results = DotMap(ConfigContext={
            "ControlAction": "Deploy" if case == "timeout" else "No-op",
            "ConfigState": "Failed" if case == "failed" else "Associated",
            "ErrorState": None,
        })
        return state

    def sync(_self, _profiles, state):
        events.append("sync")
        return state

    def lookup(_self, _empty, _names, _kind, state):
        state.results = [DotMap(Name="Profile", ConfigChanges={"PolicyDisruptions": []})]
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(module.configure, "profiles_finish_template_sync", sync)
    monkeypatch.setattr(module.api, "calls", calls)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    provision = module.configure(category="profiles", type=kind)
    if case in ["failed", "timeout"]:
        with pytest.raises(RuntimeError if case == "failed" else TimeoutError):
            provision.profiles_chassis_server_deploy([profile], kwargs)
        assert "sync" not in events
    else:
        provision.profiles_chassis_server_deploy([profile], kwargs, force=case == "force")
        assert events == (["sync"] if case == "check" else ["patch", "get_by_moid", "sync"])


@pytest.mark.parametrize("case", ["failed", "force-failed", "timeout", "missing-profile"])
def test_server_activation_failure_stops_template_sync(monkeypatch, case):
    kwargs = configuration(check=False)
    kwargs.ezdata["intersight.profiles.server"] = {"x-intersight-uri": "server/Profiles"}
    kwargs.intersight_api[kwargs.org].profiles.server["Profile"] = DotMap(
        moid="profile", result=({"ConfigContext": {"ConfigState": "Associated", "ControlAction": "No-op"}}
                                if case == "force-failed" else
                                {"ConfigChanges": {"PolicyDisruptions": ["reboot"]}}))
    profile = DotMap(name="Profile", action="Deploy", serial_number="FOX2651P1WQ")
    workflow = DotMap(Moid="workflow", CreateTime="2026-11-11T00:00:00Z",
                      AssociatedObject={"Moid": "profile"},
                      WorkflowStatus="Failed" if case in ("failed", "force-failed") else "Running")
    payloads = []

    def lookup(_self, _empty, _names, _kind, state):
        state.results = ([] if case == "missing-profile" else
                         [DotMap(Name="Profile", ConfigChanges={"PolicyDisruptions": ["reboot"]})])
        return state

    def calls(_self, state):
        if state.method == "patch":
            payloads.append(state.api_body)
        if state.method == "get_by_moid" and state.pmoid == "profile":
            state.results = DotMap(ConfigContext={"ControlAction": "No-op"})
        else:
            state.results = [workflow] if state.method == "get" else workflow
        return state

    finish_sync = Mock()
    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(module.configure, "profiles_finish_template_sync", finish_sync)
    monkeypatch.setattr(module.api, "calls", calls)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    provision = module.configure(category="profiles", type="server")
    with pytest.raises(ValueError if case == "missing-profile" else RuntimeError):
        provision.profiles_chassis_server_deploy([profile], kwargs, force=case == "force-failed")
    expected = [] if case == "missing-profile" else [
        {"ScheduledActions": [{"Action": "Activate", "ProceedOnReboot": True}]}]
    if case == "force-failed":
        expected.insert(0, {"Action": "Deploy", "Name": "Profile"})
    assert payloads == expected
    finish_sync.assert_not_called()


@pytest.mark.parametrize("initially_pending", [False, True])
@pytest.mark.parametrize("activation_status", ["Completed", "Failed"])
@pytest.mark.parametrize("pending_source", ["context", "disruptions"])
def test_server_not_activated_runs_activation_before_sync(
        monkeypatch, initially_pending, activation_status, pending_source):
    kwargs = configuration(check=False)
    kwargs.ezdata["intersight.profiles.server"] = {"x-intersight-uri": "server/Profiles"}
    context = {
        "ConfigState": "Associated", "ConfigStateSummary": "Inconsistent",
        "InconsistencyReason": ["Not-activated"], "ControlAction": "No-op",
        "ErrorState": "", "OperState": "Ok",
    }
    if pending_source == "disruptions":
        context.update(ConfigStateSummary="OK", InconsistencyReason=[])
    pending = {"ConfigContext": context}
    if pending_source == "disruptions":
        pending["ConfigChanges"] = {"PolicyDisruptions": ["reboot"]}
    kwargs.intersight_api[kwargs.org].profiles.server["Profile"] = DotMap(
        moid="profile", result=pending if initially_pending else {"ConfigContext": {"ConfigState": "Assigned"}})
    profile = DotMap(name="Profile", action="Deploy", serial_number="FOX2651P1WQ")
    payloads = []
    events = []

    def lookup(_self, _empty, _names, _kind, state):
        state.results = [DotMap(Name="Profile", **pending)]
        return state

    def calls(_self, state):
        if state.method == "patch":
            payloads.append(state.api_body)
        workflow = DotMap(
            Moid="workflow", CreateTime="2026-11-12T00:00:00Z",
            AssociatedObject={"Moid": "profile"}, WorkflowStatus=activation_status)
        if state.method == "get":
            state.results = [workflow]
        elif state.method == "get_by_moid" and state.uri == "workflow/WorkflowInfos":
            state.results = workflow
        else:
            state.results = DotMap(ConfigContext=context)
        return state

    def sync(_self, _profiles, state):
        events.append("sync")
        return state

    monkeypatch.setattr(module.configure, "name_prefix_suffix", lambda *_args: ("", ""))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(module.configure, "profiles_finish_template_sync", sync)
    monkeypatch.setattr(module.api, "calls", calls)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    provision = module.configure(category="profiles", type="server")
    if activation_status == "Failed":
        with pytest.raises(RuntimeError, match="activation failed"):
            provision.profiles_chassis_server_deploy([profile], kwargs)
        assert events == []
    else:
        provision.profiles_chassis_server_deploy([profile], kwargs)
        assert events == ["sync"]
    expected = [{"ScheduledActions": [{"Action": "Activate", "ProceedOnReboot": True}]}]
    if not initially_pending:
        expected.insert(0, {"Action": "Deploy", "Name": "Profile"})
    assert payloads == expected


@pytest.mark.parametrize("terminal_status", ["Completed", "Failed"])
def test_activation_workflow_lookup_and_polling_use_raw_api_results(monkeypatch, terminal_status):
    from urllib.parse import parse_qs, urlparse

    api_module = importlib.import_module(module.api.__module__)
    kwargs = configuration(check=False)
    kwargs.args.debug_level = 0
    kwargs.args.url = "https://intersight.example.test"
    kwargs.api_auth = Mock()
    kwargs.type_dotmap = DotMap
    kwargs.names = ["Profile"]
    kwargs.uri = "server/Profiles"
    kwargs.profile_update.Profile.pending_changes = "Activate"
    kwargs.intersight_api[kwargs.org].profiles.server.Profile = DotMap(moid="profile")
    cache_before = kwargs.intersight_api.toDict()
    workflow = {
        "ObjectType": "workflow.WorkflowInfo", "Name": "Activate Profile", "Moid": "workflow",
        "CreateTime": "2026-11-12T00:00:00Z", "AssociatedObject": {"Moid": "profile"},
        "WorkflowStatus": "Running", "Progress": 10,
    }
    requests = []

    def lookup(_self, _empty, _names, _kind, state):
        state.results = [DotMap(Name="Profile", ConfigChanges={"PolicyDisruptions": ["reboot"]})]
        return state

    def get(url, **_options):
        parsed = urlparse(url)
        requests.append(parsed.path)
        params = parse_qs(parsed.query)
        if "$count" in params:
            assert "WorkflowCtx.WorkflowType eq 'Activate'" in params["$filter"][0]
            return Mock(status_code=200, json=lambda: {"Count": 1})
        if parsed.path.endswith("/workflow"):
            return Mock(status_code=200, json=lambda: {**workflow, "WorkflowStatus": terminal_status})
        return Mock(status_code=200, json=lambda: {"Count": 1, "Results": [workflow]})

    patch = Mock(return_value=Mock(status_code=200, json=lambda: {
        "ObjectType": "server.Profile", "Name": "Profile", "Moid": "profile",
    }))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(api_module.requests, "get", get)
    monkeypatch.setattr(api_module.requests, "patch", patch)
    monkeypatch.setattr(api_module.notifications, "completed_item", Mock())
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    provision = module.configure(category="profiles", type="server")
    if terminal_status == "Failed":
        with pytest.raises(RuntimeError, match="activation failed"):
            provision.profiles_server_activate(kwargs)
    else:
        provision.profiles_server_activate(kwargs)
    assert requests == ["/api/v1/workflow/WorkflowInfos"] * 2 + ["/api/v1/workflow/WorkflowInfos/workflow"]
    assert patch.call_count == 1
    assert kwargs.intersight_api.toDict() == cache_before
    assert not kwargs.get("build_skip")


def test_activation_rereads_each_server_workflow_instead_of_sleeping_on_a_stale_snapshot(monkeypatch):
    api_module = importlib.import_module(module.api.__module__)
    kwargs = configuration(check=False)
    kwargs.args.debug_level = 0
    kwargs.args.url = "https://intersight.example.test"
    kwargs.api_auth = Mock()
    kwargs.type_dotmap = DotMap
    kwargs.names = ["One", "Two"]
    kwargs.uri = "server/Profiles"
    for name in kwargs.names:
        kwargs.profile_update[name].pending_changes = "Activate"
        kwargs.intersight_api[kwargs.org].profiles.server[name] = DotMap(moid=name.lower())
    stale = [{"ObjectType": "workflow.WorkflowInfo", "Name": "Activate", "Moid": f"wf-{name.lower()}",
              "CreateTime": "2026-11-12T00:00:00Z", "AssociatedObject": {"Moid": name.lower()},
              "WorkflowStatus": "InProgress", "Progress": 14.28} for name in kwargs.names]
    sleeps = []

    def lookup(_self, _empty, _names, _kind, state):
        state.results = [DotMap(Name=name, ConfigChanges={"PolicyDisruptions": ["reboot"]}) for name in kwargs.names]
        return state

    def get(url, **_options):
        if "$count" in url:
            return Mock(status_code=200, json=lambda: {"Count": 2})
        if url.endswith("/workflow/WorkflowInfos/wf-one") or url.endswith("/workflow/WorkflowInfos/wf-two"):
            return Mock(status_code=200, json=lambda: {**stale[0], "WorkflowStatus": "Completed"})
        return Mock(status_code=200, json=lambda: {"Count": 2, "Results": stale})

    patch = Mock(return_value=Mock(status_code=200, json=lambda: {
        "ObjectType": "server.Profile", "Name": "One", "Moid": "one"}))
    monkeypatch.setattr(module.configure, "api_get", lookup)
    monkeypatch.setattr(api_module.requests, "get", get)
    monkeypatch.setattr(api_module.requests, "patch", patch)
    monkeypatch.setattr(api_module.notifications, "completed_item", Mock())
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    module.configure(category="profiles", type="server").profiles_server_activate(kwargs)
    assert sleeps == [300]  # only the wait after starting the activations, none per server


@pytest.mark.parametrize("overrides", [
    {"InconsistencyReason": ["Not-activated", "Policy-error"]},
    {"InconsistencyReason": []},
    {"ConfigState": "Failed"},
    {"ErrorState": "Error"},
    {"OperState": "Failed"},
])
def test_pending_activation_does_not_hide_real_failure(overrides):
    context = {
        "ConfigState": "Associated", "ConfigStateSummary": "Inconsistent",
        "InconsistencyReason": ["Not-activated"], "ErrorState": "", "OperState": "Ok",
        **overrides,
    }
    assert not module.configure.profiles_pending_activation(context)
    assert module.configure.profiles_deployment_failed(context)


@pytest.mark.parametrize("resource_type,uri,object_type", [
    ("chassis", "equipment/Chasses", "equipment.Chassis"),
    ("server", "compute/PhysicalSummaries", "compute.PhysicalSummary"),
])
def test_hardware_serial_query_uses_serial_not_name(monkeypatch, resource_type, uri, object_type):
    from urllib.parse import parse_qs, urlparse

    api_module = importlib.import_module(module.api.__module__)
    kwargs = configuration(check=False)
    serial = "FOX2651P1WQ"
    assert module.serial_regex.fullmatch(serial)
    kwargs.args.debug_level = 0
    kwargs.args.url = "https://intersight.example.test"
    kwargs.api_auth = Mock()
    kwargs.type_dotmap = DotMap
    kwargs.api_body = {}
    kwargs.method = "get"
    kwargs.names = [serial]
    kwargs.uri = uri
    requests = []

    def get(url, **_options):
        requests.append(url)
        params = parse_qs(urlparse(url).query)
        assert params["$filter"] == [f"Serial in ('{serial}')"]
        assert "Name in" not in url
        if "$count" in params:
            return Mock(status_code=200, json=lambda: {"Count": 1})
        return Mock(status_code=200, json=lambda: {
            "Count": 1,
            "Results": [{"Serial": serial, "Name": "not-the-serial",
                         "Moid": "hardware-moid", "ObjectType": object_type}],
        })

    monkeypatch.setattr(api_module.requests, "get", get)
    result = module.api(category="system", type="serial_number").calls(kwargs)
    assert len(requests) == 2
    module.configure(category="profiles", type=resource_type).validate_serial_results([serial], result)
    assert result.intersight_api.system.serial_number[serial].moid == "hardware-moid"
    if resource_type == "chassis":
        result.script_path = str(Path(module.__file__).resolve().parents[2])
        payload = module.configure(category="profiles", type="chassis").create_api_body(
            DotMap({"name": "Chassis", "serial_number": serial}), "", "", result)
        assert payload["AssignedChassis"] == {"Moid": "hardware-moid", "ObjectType": "equipment.Chassis"}
