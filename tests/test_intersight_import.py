import sys
import unittest
from pathlib import Path

import yaml

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY / "scripts"))
from aipod_webui import intersight_import as ii  # noqa: E402

SCHEMA = REPOSITORY / "schema" / "cisco-ai-pods.json"
ORG = {"Moid": "org-1", "Name": "default"}
SHARED = {"Moid": "org-2", "Name": "shared"}


def stub(moid, object_type, path):
    return {"ClassId": "mo.MoRef", "ObjectType": object_type, "Moid": moid,
            "link": f"https://intersight.com/api/v1/{path}/{moid}"}


class FakeApi:
    """Answers the few queries the importer makes from a dictionary of endpoint -> objects."""

    def __init__(self, data, singles=None):
        self.data, self.singles, self.calls = data, singles or {}, []

    def organizations(self):
        return [ORG, SHARED]

    def list(self, uri, filter="", select="", expand=""):
        self.calls.append((uri, filter))
        items = self.data.get(uri, [])
        import re
        moids = re.search(r"Moid in \(([^)]*)\)", filter)
        if moids and not re.search(r"/Moid in", filter):
            wanted = set(re.findall(r"'([^']+)'", moids.group(1)))
            return [item for item in items if item["Moid"] in wanted]
        parent = re.search(r"(\w+)/Moid in \(([^)]*)\)", filter)
        if parent:
            wanted = set(re.findall(r"'([^']+)'", parent.group(2)))
            return [item for item in items if (item.get(parent.group(1)) or {}).get("Moid") in wanted]
        org = re.search(r"Organization/Moid eq '([^']+)'", filter)
        if org:
            items = [item for item in items if item["Organization"]["Moid"] == org.group(1)]
        return items

    def get(self, path, params=None):
        return self.singles[path.rsplit("/", 1)[-1]]


class ImportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = ii.SchemaModel.load(SCHEMA)

    def importer(self, data, singles=None):
        importer = ii.Importer(FakeApi(data, singles), self.model)
        importer.organizations()
        return importer

    def run_import(self, importer, org, category, key):
        rows = importer.discover(org, [(category, key)])
        return importer.run(rows)

    def test_catalog_uses_the_schema_endpoints(self):
        catalog = {(item.category, item.key): item for item in self.model.catalog()}
        self.assertEqual(catalog[("pools", "ip")].uri, "ippool/Pools")
        self.assertEqual(catalog[("templates", "domain")].uri, "fabric/SwitchClusterProfileTemplates")
        self.assertEqual(catalog[("pools", "wwnn")].filter, "PoolPurpose eq 'WWNN'")
        self.assertNotIn(("profiles", "unified_edge"), catalog)

    def test_policy_keeps_only_schema_attributes_and_drops_defaults(self):
        policy = {"Moid": "p1", "Name": "NTP", "Description": "", "Enabled": True, "Timezone": "America/New_York",
                  "NtpServers": ["0.pool.ntp.org", "1.pool.ntp.org"], "AccountMoid": "x", "Organization": ORG,
                  "Tags": [{"Key": "site", "Value": "lab"}, {"Key": "Intersight.Internal", "Value": "1"}]}
        result = self.run_import(self.importer({"ntp/Policies": [policy]}), ORG, "policies", "ntp")
        item = result.documents["default"]["policies"]["ntp"][0]
        self.assertEqual(item["name"], "NTP")
        self.assertEqual(item["ntp_servers"], ["0.pool.ntp.org", "1.pool.ntp.org"])
        self.assertEqual(item["timezone"], "America/New_York")
        self.assertEqual(item["tags"], [{"key": "site", "value": "lab"}])
        self.assertNotIn("enabled", item)
        self.assertNotIn("AccountMoid", item)
        self.assertNotIn("description", item)

    def test_ip_pool_settings_come_from_the_block_or_from_the_pool(self):
        """The API nests a block's gateway, netmask and DNS in the block's IpV4Config; a pool without block level
        settings has them once, in the pool's IpV4Config."""
        config = {"Gateway": "10.1.0.1", "Netmask": "255.255.254.0", "PrimaryDns": "10.1.5.53"}
        block = {"Moid": "b1", "From": "10.1.0.128", "Size": 64, "IpV4Config": config}
        pool = {"Moid": "pool1", "Name": "BlockLevel", "AssignmentOrder": "sequential", "Organization": ORG,
                "IpV4Blocks": [stub("b1", "ippool.IpV4Block", "ippool/IpV4Blocks")],
                "IpV4Config": {"Gateway": "", "Netmask": "", "PrimaryDns": "", "SecondaryDns": ""}}
        shared = {"Moid": "pool2", "Name": "PoolLevel", "Organization": ORG, "EnableBlockLevelSubnetConfig": False,
                  "IpV4Blocks": [{"From": "10.2.0.10", "Size": 8, "IpV4Config": {}}],
                  "IpV4Config": {"Gateway": "10.2.0.1", "Netmask": "255.255.0.0", "PrimaryDns": "10.2.5.53"}}
        importer = self.importer({"ippool/Pools": [pool, shared]}, {"b1": block})
        items = {item["name"]: item for item in self.run_import(importer, ORG, "pools", "ip").documents["default"][
            "pools"]["ip"]}
        self.assertNotIn("assignment_order", items["BlockLevel"])
        self.assertNotIn("ipv4_configuration", items["BlockLevel"])
        self.assertEqual(items["BlockLevel"]["ipv4_blocks"][0]["gateway"], "10.1.0.1")
        self.assertEqual(items["BlockLevel"]["ipv4_blocks"][0]["primary_dns"], "10.1.5.53")
        self.assertEqual(items["PoolLevel"]["ipv4_configuration"]["gateway"], "10.2.0.1")
        self.assertNotIn("gateway", items["PoolLevel"]["ipv4_blocks"][0])

    def test_profile_references_use_names_and_shared_org_prefix(self):
        profile = {"Moid": "c1", "Name": "chassis-1", "Organization": ORG, "Action": "Deploy",
                   "AssignedChassis": {"Serial": "FOX1", "Moid": "dev", "ObjectType": "equipment.Chassis",
                                       "Name": "n"},
                   "PolicyBucket": [stub("pw", "power.Policy", "power/Policies"),
                                    stub("th", "thermal.Policy", "thermal/Policies")]}
        singles = {"pw": {"Moid": "pw", "Name": "X9508", "Organization": {"Moid": "org-1"}},
                   "th": {"Moid": "th", "Name": "Balanced", "Organization": {"Moid": "org-2"}}}
        result = self.run_import(self.importer({"chassis/Profiles": [profile]}, singles), ORG, "profiles", "chassis")
        item = result.documents["default"]["profiles"]["chassis"][0]
        self.assertEqual(item["power_policy"], "X9508")
        self.assertEqual(item["thermal_policy"], "shared/Balanced")
        self.assertEqual(item["targets"], [{"name": "chassis-1", "serial_number": "FOX1"}])
        self.assertEqual(item["action"], "No-op")  # the API said Deploy; an imported action is never re-run

    def test_vlan_children_become_vlan_entries(self):
        policy = {"Moid": "v1", "Name": "VLANs", "Organization": ORG, "TargetPlatform": "UCS Domain",
                  "Tags": [{"Key": "site", "Value": "lab"}]}
        vlans = [{"Moid": "a", "Name": "MachineNetwork", "VlanId": 100, "AutoAllowOnUplinks": True,
                  "SharingType": "None", "PrimaryVlanId": 0,
                  "EthNetworkPolicy": {"Moid": "v1"}, "IsNative": True,
                  "MulticastPolicy": stub("mc", "fabric.MulticastPolicy", "fabric/MulticastPolicies")}]
        singles = {"mc": {"Moid": "mc", "Name": "Multicast", "Organization": {"Moid": "org-1"}}}
        result = self.run_import(self.importer({"fabric/EthNetworkPolicies": [policy], "fabric/Vlans": vlans}, singles),
                                 ORG, "policies", "vlan")
        item = result.documents["default"]["policies"]["vlan"][0]
        entry = item["vlans"][0]
        self.assertEqual(entry["name"], "MachineNetwork")
        self.assertEqual(entry["vlan_list"], "100")
        self.assertEqual(entry["multicast_policy"], "Multicast")  # required, so kept although it equals the default
        self.assertIs(entry["native_vlan"], True)
        self.assertIs(entry["name_prefix"], False)
        self.assertNotIn("sharing_type", entry)  # the defaults of the two attributes that depend on each other
        self.assertNotIn("primary_vlan_id", entry)
        self.assertNotIn("tags", item)  # this variant of the schema does not accept tags
        self.assertEqual(result.warnings, [])
        self.assertEqual(ii.validate(self.model, ii.render({"default": {"policies": {"vlan": [item]}}}, None, "x")), [])

    def test_vnic_settings_that_are_disabled_are_not_imported(self):
        policy = {"Moid": "l1", "Name": "LCP", "Organization": ORG, "TargetPlatform": "FIAttached"}
        vnic = {"Moid": "n1", "Name": "eno5", "Order": 0, "LanConnectivityPolicy": {"Moid": "l1"},
                "SriovSettings": {"Enabled": False, "VfCount": 64}, "UsnicSettings": {"Count": 0},
                "FailoverEnabled": True,
                "Placement": {"SwitchId": "A", "PciLink": 0, "Uplink": 0},
                "EthQosPolicy": stub("q", "vnic.EthQosPolicy", "vnic/EthQosPolicies")}
        singles = {"q": {"Moid": "q", "Name": "BestEffort", "Organization": {"Moid": "org-2"}}}
        result = self.run_import(self.importer({"vnic/LanConnectivityPolicies": [policy], "vnic/EthIfs": [vnic]},
                                               singles), ORG, "policies", "lan_connectivity")
        entry = result.documents["default"]["policies"]["lan_connectivity"][0]["vnics"][0]
        self.assertEqual(entry["names"], ["eno5"])
        self.assertEqual(entry["ethernet_qos_policy"], "shared/BestEffort")
        self.assertEqual(entry["placement"]["switch_ids"], ["A"])
        self.assertNotIn("sriov", entry)
        self.assertNotIn("usnic", entry)

    def test_port_policy_roles_come_from_the_roles_that_point_at_it(self):
        policy = {"Moid": "pp", "Name": "XDirectA", "DeviceModel": "UCSX-S9108-100G", "Organization": ORG}
        channel = {"Moid": "pc", "PcId": 3, "AdminSpeed": "Auto", "PortPolicy": {"Moid": "pp"},
                   "Ports": [{"PortId": 3}, {"PortId": 4}]}
        result = self.run_import(self.importer({"fabric/PortPolicies": [policy], "fabric/UplinkPcRoles": [channel]}),
                                 ORG, "policies", "port")
        item = result.documents["default"]["policies"]["port"][0]
        self.assertEqual(item["names"], ["XDirectA"])
        self.assertEqual(item["port_channel_ethernet_uplinks"],
                         [{"interfaces": [{"port_id": 3}, {"port_id": 4}], "pc_ids": [3]}])
        self.assertEqual(result.warnings, [])

    def test_api_values_are_matched_to_schema_enum_values(self):
        options = ["pxe_boot", "uefi_shell", "san_boot", "local_disk"]
        self.assertEqual(ii.match_option("boot.Pxe", options), "pxe_boot")
        self.assertEqual(ii.match_option("boot.UefiShell", options), "uefi_shell")
        self.assertEqual(ii.match_option("LocalDisk", options), "local_disk")
        self.assertIsNone(ii.match_option("boot.Usb", options))

    def test_rendered_file_is_yaml_under_the_organization(self):
        text = ii.render({"default": {"policies": {"ntp": [{"name": "NTP", "ntp_servers": ["0.pool.ntp.org"]}]}}},
                         None, "intersight.com")
        data = yaml.safe_load(text)
        self.assertEqual(data["intersight"]["configure"]["default"]["policies"]["ntp"][0]["name"], "NTP")
        self.assertEqual(ii.file_name("my org.1", "pools"), "import-my_org_1-pools.ezai.yaml")
        self.assertEqual(ii.validate(self.model, text), [])

    def test_invalid_attribute_is_reported_by_validation(self):
        text = ii.render({"default": {"policies": {"ntp": [{"name": "NTP", "not_in_schema": 1}]}}}, None, "intersight.com")
        self.assertTrue(ii.validate(self.model, text))

    def test_dns_servers_are_listed_preferred_first_and_unset_ones_left_out(self):
        policy = {"Moid": "n1", "Name": "DNS", "Organization": ORG, "PreferredIpv4dnsServer": "10.0.0.1",
                  "AlternateIpv4dnsServer": "10.0.0.2", "PreferredIpv6dnsServer": "::", "AlternateIpv6dnsServer": "::"}
        result = self.run_import(self.importer({"networkconfig/Policies": [policy]}), ORG, "policies",
                                 "network_connectivity")
        item = result.documents["default"]["policies"]["network_connectivity"][0]
        self.assertEqual(item["dns_servers_v4"], ["10.0.0.1", "10.0.0.2"])
        self.assertNotIn("dns_servers_v6", item)

    def test_system_qos_classes_keep_their_names_and_set_jumbo_mtu(self):
        classes = [{"Name": "Best Effort", "AdminState": "Enabled", "Cos": 255, "Mtu": 9216, "Weight": 5,
                    "PacketDrop": True},
                   {"Name": "FC", "AdminState": "Enabled", "Cos": 3, "Mtu": 2240, "Weight": 10, "PacketDrop": False},
                   {"Name": "Platinum", "AdminState": "Enabled", "Cos": 5, "Mtu": 9216, "Weight": 10,
                    "PacketDrop": False}]
        policy = {"Moid": "q1", "Name": "QoS", "Organization": ORG, "TargetPlatform": "UCS Domain", "Classes": classes}
        result = self.run_import(self.importer({"fabric/SystemQosPolicies": [policy]}), ORG, "policies", "system_qos")
        item = result.documents["default"]["policies"]["system_qos"][0]
        self.assertEqual([entry["priority"] for entry in item["classes"]], ["Best Effort", "FC", "Platinum"])
        self.assertIs(item["jumbo_mtu"], True)  # written although true is the schema default
        self.assertEqual(result.warnings, [])
        classes[0]["Mtu"] = classes[2]["Mtu"] = 1500
        result = self.run_import(self.importer({"fabric/SystemQosPolicies": [policy]}), ORG, "policies", "system_qos")
        self.assertIs(result.documents["default"]["policies"]["system_qos"][0]["jumbo_mtu"], False)

    def test_server_profile_pre_assignment_and_domain_name_are_kept_only_when_assigned(self):
        slot = {"ChassisId": 2, "SlotId": 3, "DomainName": "fi-domain"}
        assigned = {"Serial": "FCH12345678", "Moid": "dev", "ObjectType": "compute.Blade", "Name": "n"}
        profile = {"Moid": "s1", "Name": "srv-1", "Organization": ORG, "ServerPreAssignBySlot": slot}
        profile.update(InitialAutoDeployMode=True, AssignedServer=assigned)
        idle = {"Moid": "s2", "Name": "srv-2", "Organization": ORG,
                "ServerPreAssignBySlot": {"ChassisId": 0, "SlotId": 0, "DomainName": ""}}
        result = self.run_import(self.importer({"server/Profiles": [profile, idle]}), ORG, "profiles", "server")
        items = {item["targets"][0]["name"]: item for item in result.documents["default"]["profiles"]["server"]}
        self.assertEqual(items["srv-1"]["domain_name"], "fi-domain")
        pre = items["srv-1"]["targets"][0]["pre_assign"]
        self.assertEqual((pre["chassis_id"], pre["slot_id"]), (2, 3))
        self.assertIs(pre["initial_auto_deploy_when_server_is_available"], True)
        self.assertNotIn("pre_assign", items["srv-2"]["targets"][0])
        self.assertNotIn("domain_name", items["srv-2"])

    def test_local_user_policy_gets_its_users_and_lockout_settings(self):
        policy = {"Moid": "lu", "Name": "users", "Organization": ORG, "AccountLockoutDuration": 300,
                  "AccountLockoutThreshold": 5, "AccountUnlockMode": "Automatic"}
        link = {"Moid": "r1", "Enabled": True, "EndPointUserPolicy": {"Moid": "lu"},
                "EndPointUser": stub("u1", "iam.EndPointUser", "iam/EndPointUsers"),
                "EndPointRole": [stub("ro", "iam.EndPointRole", "iam/EndPointRoles")]}
        singles = {"u1": {"Moid": "u1", "Name": "nwdemo"}, "ro": {"Moid": "ro", "Name": "admin"}}
        result = self.run_import(self.importer({"iam/EndPointUserPolicies": [policy], "iam/EndPointUserRoles": [link]},
                                               singles), ORG, "policies", "local_user")
        item = result.documents["default"]["policies"]["local_user"][0]
        self.assertEqual(item["users"], [{"password": 1, "role": "admin", "username": "nwdemo"}])
        self.assertEqual((item["account_lockout_threshold"], item["account_timeout_duration"]), (5, 300))
        self.assertNotIn("account_unlock_method", item)  # Automatic is the default
        self.assertTrue(any("password" in warning for warning in result.warnings))

    def test_sd_card_flags_come_from_the_partitions(self):
        policy = {"Moid": "sd", "Name": "sd", "Organization": ORG, "Partitions": [
            {"Type": "OS", "VirtualDrives": [{"ObjectType": "sdcard.OperatingSystem", "Enable": True}]},
            {"Type": "Utility", "VirtualDrives": [{"ObjectType": "sdcard.Drivers", "Enable": True},
                                                  {"ObjectType": "sdcard.Diagnostics", "Enable": False},
                                                  {"ObjectType": "sdcard.UserPartition", "Enable": True}]}]}
        result = self.run_import(self.importer({"sdcard/Policies": [policy]}), ORG, "policies", "sd_card")
        item = result.documents["default"]["policies"]["sd_card"][0]
        self.assertEqual((item["enable_os"], item["enable_drivers"]), (True, True))
        self.assertIs(item["enable_user_partition"], True)
        self.assertIs(item["enable_diagnostics"], False)  # required, so written

    def test_syslog_and_storage_lists_use_the_api_property_names(self):
        syslog = {"Moid": "sy", "Name": "syslog", "Organization": ORG,
                  "LocalClients": [{"MinSeverity": "error"}],
                  "RemoteClients": [{"Hostname": "10.0.0.5", "MinSeverity": "warning", "Port": 514, "Enabled": True}]}
        result = self.run_import(self.importer({"syslog/Policies": [syslog]}), ORG, "policies", "syslog")
        item = result.documents["default"]["policies"]["syslog"][0]
        self.assertEqual(item["local_logging"], {"minimum_severity": "error"})
        self.assertEqual(item["remote_logging"], [{"hostname": "10.0.0.5"}])
        manual = {"DedicatedHotSpares": "9", "SpanGroups": [{"Slots": "1-3"}]}
        drive = {"Name": "VD0", "BootDrive": False, "Size": 0, "ExpandToAvailable": True}
        group = {"Moid": "dg", "Name": "dg0", "RaidLevel": "Raid5", "ManualDriveGroup": manual}
        group["VirtualDrives"] = [drive]
        storage = {"Moid": "st", "Name": "st", "Organization": ORG, "DriveGroup": [
            stub("dg", "storage.DriveGroup", "storage/DriveGroups")]}
        result = self.run_import(self.importer({"storage/StoragePolicies": [storage]}, {"dg": group}), ORG, "policies",
                                 "storage")
        drive = result.documents["default"]["policies"]["storage"][0]["drive_groups"][0]
        self.assertEqual(drive["drive_array_spans"], [{"slots": "1-3"}])
        self.assertEqual(drive["dedicated_hot_spares"], "9")
        self.assertEqual(drive["virtual_drives"][0]["name"], "VD0")

    def test_vnics_and_vnics_from_template_are_split_and_placement_order_comes_from_the_vnic(self):
        policy = {"Moid": "l1", "Name": "LCP", "Organization": ORG, "TargetPlatform": "FIAttached"}
        plain = {"Moid": "n1", "Name": "eno5", "Order": 3, "LanConnectivityPolicy": {"Moid": "l1"},
                 "Placement": {"PciLink": 0, "SwitchId": "A"}}
        templated = {"Moid": "n2", "Name": "eno6", "Order": 4, "LanConnectivityPolicy": {"Moid": "l1"},
                     "SrcTemplate": stub("vt", "vnic.VnicTemplate", "vnic/VnicTemplates")}
        singles = {"vt": {"Moid": "vt", "Name": "tpl", "Organization": {"Moid": "org-1"}}}
        result = self.run_import(self.importer({"vnic/LanConnectivityPolicies": [policy],
                                                "vnic/EthIfs": [plain, templated]}, singles),
                                 ORG, "policies", "lan_connectivity")
        item = result.documents["default"]["policies"]["lan_connectivity"][0]
        self.assertEqual([vnic["names"] for vnic in item["vnics"]], [["eno5"]])
        self.assertEqual([vnic["name"] for vnic in item["vnics_from_template"]], ["eno6"])
        self.assertEqual(item["vnics_from_template"][0]["vnic_template"], "tpl")

    def test_rss_enable_flag_comes_from_the_policy_not_the_hash_settings(self):
        policy = {"Moid": "ea", "Name": "adapter", "Organization": ORG, "RssSettings": False,
                  "RssHashSettings": {"Ipv4Hash": True, "Ipv6Hash": True}}
        result = self.run_import(self.importer({"vnic/EthAdapterPolicies": [policy]}), ORG, "policies",
                                 "ethernet_adapter")
        item = result.documents["default"]["policies"]["ethernet_adapter"][0]
        self.assertIs(item["receive_side_scaling"]["enable_receive_side_scaling"], False)

    def test_attributes_with_a_different_template_default_are_written_even_at_the_schema_default(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "policies"
            folder.mkdir()
            (folder / "boot_order.json.j2").write_text('"Secure": {{ item.enable_secure_boot | default(true) | tojson }}')
            found = ii.template_mismatches(Path(directory), self.model)
            self.assertEqual(found, {("policies", "boot_order"): {"enable_secure_boot"}})
            policy = {"Moid": "b1", "Name": "PXE", "Organization": ORG, "EnableSecureBoot": False}
            importer = ii.Importer(FakeApi({"boot/PrecisionPolicies": [policy]}), self.model, Path(directory))
            importer.organizations()
            item = importer.run(importer.discover(ORG, [("policies", "boot_order")])).documents["default"]["policies"][
                "boot_order"][0]
            self.assertIs(item["enable_secure_boot"], False)  # the schema default, written because the template differs

    def test_a_null_relation_is_not_imported_as_the_text_none(self):
        profile = {"Moid": "s1", "Name": "srv-1", "Organization": ORG, "SrcTemplate": None}
        result = self.run_import(self.importer({"server/Profiles": [profile]}), ORG, "profiles", "server")
        item = result.documents["default"]["profiles"]["server"][0]
        self.assertIs(item["attach_template"], False)
        self.assertNotIn("None", {item.get("ucs_server_profile_template"), item.get("ucs_server_template")})

    def test_unified_edge_switch_control_has_only_the_attributes_of_its_variant(self):
        policy = {"Moid": "sw", "Name": "ue", "Organization": ORG, "TargetPlatform": "Unified Edge",
                  "EthernetSwitchingMode": "switch", "EnableJumboFrame": True,
                  "LldpSettings": {"Enabled": True}, "StpSettings": {"StpMode": "RPVST+"},
                  "MacAgingSettings": {"MacAgingOption": "Default", "MacAgingTime": 300}}
        result = self.run_import(self.importer({"fabric/SwitchControlPolicies": [policy]}), ORG, "policies",
                                 "switch_control")
        item = result.documents["default"]["policies"]["switch_control"][0]
        self.assertEqual(item, {"name": "ue", "enable_jumbo_frames": True, "enable_lldp": True, "enable_stp": True,
                                "target_platform": "Unified Edge"})

    def test_vhbas_and_vhbas_from_template_are_split_like_the_vnics(self):
        policy = {"Moid": "s1", "Name": "SCP", "Organization": ORG, "TargetPlatform": "FIAttached"}
        plain = {"Moid": "h1", "Name": "vhba-a", "Order": 1, "SanConnectivityPolicy": {"Moid": "s1"},
                 "Placement": {"PciLink": 0, "SwitchId": "A"}}
        templated = {"Moid": "h2", "Name": "vhba-b", "Order": 2, "SanConnectivityPolicy": {"Moid": "s1"},
                     "SrcTemplate": stub("vt", "vnic.VhbaTemplate", "vnic/VhbaTemplates")}
        singles = {"vt": {"Moid": "vt", "Name": "tpl", "Organization": {"Moid": "org-1"}}}
        result = self.run_import(self.importer({"vnic/SanConnectivityPolicies": [policy],
                                                "vnic/FcIfs": [plain, templated]}, singles),
                                 ORG, "policies", "san_connectivity")
        item = result.documents["default"]["policies"]["san_connectivity"][0]
        self.assertEqual([vhba["names"] for vhba in item["vhbas"]], [["vhba-a"]])
        self.assertEqual([vhba["name"] for vhba in item["vhbas_from_template"]], ["vhba-b"])

    def test_domain_profile_that_follows_a_template_keeps_the_template_attribute(self):
        profile = {"Moid": "d1", "Name": "dom", "Organization": ORG, "SrcTemplate": stub(
            "dt", "fabric.SwitchClusterProfileTemplate", "fabric/SwitchClusterProfileTemplates")}
        singles = {"dt": {"Moid": "dt", "Name": "dom-template", "Organization": {"Moid": "org-1"}}}
        result = self.run_import(self.importer({"fabric/SwitchClusterProfiles": [profile]}, singles), ORG, "profiles",
                                 "domain")
        item = result.documents["default"]["profiles"]["domain"][0]
        self.assertIs(item["attach_template"], True)
        self.assertEqual(item["ucs_domain_profile_template"], "dom-template")

    def test_tags_are_left_out_unless_requested(self):
        policy = {"Moid": "p1", "Name": "NTP", "NtpServers": ["0.pool.ntp.org"], "Organization": ORG,
                  "Tags": [{"Key": "Module", "Value": "easy-imm"}]}
        importer = self.importer({"ntp/Policies": [policy]})
        rows = importer.discover(ORG, [("policies", "ntp")])
        self.assertNotIn("tags", importer.run(rows, include_tags=False).documents["default"]["policies"]["ntp"][0])
        self.assertEqual(importer.run(rows).documents["default"]["policies"]["ntp"][0]["tags"],
                         [{"key": "Module", "value": "easy-imm"}])

    def test_organizations_and_resource_groups_are_imported_for_the_system_page(self):
        org = {"Moid": "org-1", "Name": "default", "Description": "Default org",
               "ResourceGroups": [stub("rg", "resource.Group", "resource/Groups")],
               "SharedWithResources": [stub("org-2", "organization.Organization", "organization/Organizations")]}
        group = {"Moid": "rg", "Name": "Prod", "Description": "", "Qualifier": "Allow-Selectors",
                 "Organizations": [{"Moid": "org-1"}],
                 "Selectors": [{"Selector": "/api/v1/asset/DeviceRegistrations?$filter=(Moid in ('t1', 't2'))"},
                               {"Selector": "/api/v1/compute/Blades?$filter=Tags/any(t:t/Key eq 'x')"}]}
        targets = [{"Moid": "x1", "Name": "fi-a", "RegisteredDevice": {"Moid": "t1"}},
                   {"Moid": "x2", "Name": "fi-b", "RegisteredDevice": {"Moid": "t2"}}]
        singles = {"rg": {"Moid": "rg", "Name": "Prod"}, "org-2": {"Moid": "org-2", "Name": "shared"}}
        importer = self.importer({"organization/Organizations": [org], "resource/Groups": [group],
                                  "asset/Targets": targets}, singles)
        rows = importer.discover(ORG, [("system", "organizations"), ("system", "resource_groups")])
        result = importer.run(rows)
        self.assertEqual(result.system["organizations"], [{"name": "default", "description": "Default org",
                                                           "organizations_to_share_with": ["shared"],
                                                           "resource_groups": ["Prod"]}])
        self.assertEqual(result.system["resource_groups"], [{"name": "Prod", "resources": {"targets": ["fi-a", "fi-b"]}}])
        self.assertTrue(any("membership rule" in warning for warning in result.warnings))
        text = ii.render({}, result.system, "x")
        self.assertEqual(ii.validate(self.model, text), [])

    def test_placement_replaces_the_page_files_or_adds_uploads(self):
        policies = {"ntp": [{"name": "NTP", "ntp_servers": ["a.example"]}], "snmp": [{"name": "SNMP"}]}
        result = ii.Result(documents={"default": {"policies": policies, "pools": {"mac": [{"name": "M"}]}}},
                           system={"organizations": [{"name": "default"}]})
        route = ii.route_table(REPOSITORY, "domains")
        self.assertEqual(route[("policies", "ntp")], "intersight/domains/policies.ezai.yaml")
        replaced = {item.path: item for item in ii.place(result, "domains", True, "x", route)}
        # snmp has no place in the example file but still goes to the page's policies file, not to uploads
        self.assertEqual(sorted(replaced), ["intersight/domains/policies.ezai.yaml",
                                            "intersight/domains/pools.ezai.yaml", "intersight/system.ezai.yaml"])
        self.assertIn("SNMP", replaced["intersight/domains/policies.ezai.yaml"].text)
        self.assertTrue(all(item.replaces for item in replaced.values()))
        added = {item.path for item in ii.place(result, "x-series", False, "x", ii.route_table(REPOSITORY, "x-series"))}
        self.assertEqual(added, {"intersight/servers/x-series/uploads/import-default-policies.ezai.yaml",
                                 "intersight/servers/x-series/uploads/import-default-pools.ezai.yaml",
                                 "intersight/system/uploads/import-system.ezai.yaml"})
        self.assertEqual(ii.route_table(REPOSITORY, "x-series")[("policies", "storage")],
                         "intersight/servers/x-series/policies/storage.ezai.yaml")
        standalone = ii.route_table(REPOSITORY, "standalone")
        placed = {item.path for item in ii.place(result, "standalone", True, "x", standalone)}
        self.assertIn("intersight/servers/standalone/policies/management.ezai.yaml", placed)
        self.assertIn("intersight/servers/standalone/uploads/import-default-pools.ezai.yaml", placed)  # no pools file

    def test_files_from_an_earlier_import_are_found(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / ii.UPLOADS["domains"]
            folder.mkdir(parents=True)
            (folder / "import-Common-policies.ezai.yaml").write_text("---\n# Imported from x on y.\n")
            (folder / "import-mine.ezai.yaml").write_text("---\n# written by hand\n")
            (folder / "import-new.ezai.yaml").write_text("---\n# Imported from x on y.\n")
            found = ii.previous_imports(Path(directory), ["domains"], {f"{ii.UPLOADS['domains']}/import-new.ezai.yaml"})
            self.assertEqual(found, [f"{ii.UPLOADS['domains']}/import-Common-policies.ezai.yaml"])


if __name__ == "__main__":
    unittest.main()
