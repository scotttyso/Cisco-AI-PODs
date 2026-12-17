import base64
import sys
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY / "scripts"))
from aipod_webui import os_install as oi  # noqa: E402

CATALOG = {"os": "os-cat", "repository": "repo-cat", "shared": "shared-cat"}


class FakeApi:
    def __init__(self, data=None):
        self.data, self.sent, self.filters = data or {}, [], []

    def list(self, uri, filter="", select="", expand=""):  # noqa: A002
        self.filters.append(filter)
        return self.data.get(uri, [])

    def get(self, path, params=None):
        return self.data[path]

    def send(self, method, path, body=None):
        self.sent.append((method, path, body))
        return {"Moid": "new-moid"}


ENTRY = {"hostname": "node1", "ip_config": "static", "ip": "10.0.0.5", "netmask": "255.255.255.0", "gateway": "10.0.0.1",
         "dns": "10.0.0.53, 10.0.0.54"}


class OsInstallTest(unittest.TestCase):
    def test_versions_are_listed_newest_first_by_number_not_by_text(self):
        api = FakeApi({"hcl/OperatingSystems": [{"Moid": "a", "Version": "Rocky Linux 9.9"},
                                                {"Moid": "b", "Version": "Rocky Linux 10.1"},
                                                {"Moid": "c", "Version": "Rocky Linux 9.10"}]})
        self.assertEqual([item["version"] for item in oi.versions(api, "vendor")],
                         ["Rocky Linux 10.1", "Rocky Linux 9.10", "Rocky Linux 9.9"])

    def test_registering_an_image_creates_a_link_or_updates_the_one_with_the_same_name(self):
        api = FakeApi()
        result = oi.register_image(api, "repo-cat", "rocky.iso", "Rocky Linux", "Rocky Linux 10.2",
                                   "https://10.0.0.1/os-images/rocky.iso")
        method, path, body = api.sent[0]
        self.assertEqual((method, path, result["created"]), ("POST", "softwarerepository/OperatingSystemFiles", True))
        self.assertEqual(body["Source"], {"LocationLink": "https://10.0.0.1/os-images/rocky.iso",
                                          "ObjectType": "softwarerepository.HttpServer"})
        self.assertEqual(body["Catalog"], {"Moid": "repo-cat", "ObjectType": "softwarerepository.Catalog"})
        api = FakeApi({"softwarerepository/OperatingSystemFiles": [{"Moid": "old", "Name": "rocky.iso"}]})
        result = oi.register_image(api, "repo-cat", "rocky.iso", "Rocky Linux", "Rocky Linux 10.2", "https://x/rocky.iso")
        self.assertEqual((api.sent[0][0], api.sent[0][1], result["created"]),
                         ("PATCH", "softwarerepository/OperatingSystemFiles/old", False))
        with self.assertRaises(oi.OsInstallProblem):
            oi.register_image(FakeApi(), "repo-cat", "x.iso", "Ubuntu", "Ubuntu Server 24.04 LTS", "ftp://x/x.iso")

    def test_saving_an_installation_file_creates_updates_and_never_touches_shared_templates(self):
        files = {"os/ConfigurationFiles": [
            {"Moid": "s1", "Name": "Ubuntu2404AutoInstall", "Catalog": {"Moid": "shared-cat"}, "Distributions": []},
            {"Moid": "o1", "Name": "mine", "Catalog": {"Moid": "os-cat"}, "Distributions": []}]}
        api = FakeApi(files)
        self.assertTrue(oi.save_config_file(api, CATALOG, "new", "#cloud-config", ["d1"])["created"])
        body = api.sent[0][2]
        self.assertEqual((api.sent[0][:2], body["Catalog"], body["Distributions"]),
                         (("POST", "os/ConfigurationFiles"), {"Moid": "os-cat", "ObjectType": "os.Catalog"},
                          [{"Moid": "d1", "ObjectType": "hcl.OperatingSystem"}]))
        api = FakeApi(files)
        self.assertFalse(oi.save_config_file(api, CATALOG, "mine", "text", ["d1"])["created"])
        self.assertEqual(api.sent[0][:2], ("PATCH", "os/ConfigurationFiles/o1"))
        with self.assertRaisesRegex(oi.OsInstallProblem, "Intersight template"):
            oi.save_config_file(FakeApi(files), CATALOG, "Ubuntu2404AutoInstall", "text", ["d1"])
        for name, content, distributions in (("", "x", ["d"]), ("n", " ", ["d"]), ("n", "x", [])):
            with self.assertRaises(oi.OsInstallProblem):
                oi.config_file_body("os-cat", name, content, distributions)

    def test_linux_answers_use_a_hashed_password_and_the_static_address(self):
        answers, extra = oi.answers_for("Rocky Linux", ENTRY, "S3cret-pass")
        self.assertEqual(extra, {})
        self.assertTrue(answers["RootPassword"].startswith("$6$"))
        self.assertIs(answers["IsRootPasswordCrypted"], True)
        self.assertEqual(answers["IpConfiguration"], {"IpV4Config": {
            "Gateway": "10.0.0.1", "IpAddress": "10.0.0.5", "Netmask": "255.255.255.0",
            "ObjectType": "comm.IpV4Interface"}, "ObjectType": "os.Ipv4Configuration"})
        self.assertEqual((answers["Nameserver"], answers["AlternateNameServers"]), ("10.0.0.53", ["10.0.0.54"]))
        self.assertEqual((answers["IpConfigType"], answers["Source"]), ("static", "Template"))

    def test_dhcp_needs_no_address_and_static_needs_all_three_values(self):
        answers, _extra = oi.answers_for("Ubuntu", {"hostname": "n", "ip_config": "DHCP"}, "pw")
        self.assertEqual((answers["IpConfigType"], answers["IpConfiguration"]),
                         ("DHCP", {"ObjectType": "os.Ipv4Configuration"}))
        with self.assertRaisesRegex(oi.OsInstallProblem, "gateway"):
            oi.answers_for("Ubuntu", {**ENTRY, "gateway": ""}, "pw")
        with self.assertRaisesRegex(oi.OsInstallProblem, "host name"):
            oi.answers_for("Ubuntu", {**ENTRY, "hostname": " "}, "pw")

    def test_windows_answers_encode_the_passwords_and_set_the_edition(self):
        answers, extra = oi.answers_for("Microsoft", {**ENTRY, "edition": "DatacenterCore"}, "Pw1")
        decoded = base64.b64decode(answers["RootPassword"]).decode("utf-16-le")
        self.assertEqual(decoded, "Pw1AdministratorPassword")
        self.assertEqual(base64.b64decode(answers["LogonPassword"]).decode("utf-16-le"), "Pw1Password")
        self.assertIs(answers["IsRootPasswordCrypted"], False)
        self.assertEqual(extra["OperatingSystemParameters"], {"Edition": "DatacenterCore",
                                                              "ObjectType": "os.WindowsParameters"})

    def test_the_install_request_names_the_image_file_server_utility_and_target(self):
        server = {"id": "srv", "type": "compute.Blade"}
        drive = {"id": "0", "name": "MStorBootVd", "slot": "MSTOR-RAID"}
        body = oi.install_body("org", server, "img", "cfg", "scu", "Ubuntu", ENTRY, "pw", oi.drive_target(drive))
        self.assertEqual(body["Server"], {"Moid": "srv", "ObjectType": "compute.Blade"})
        self.assertEqual(body["Image"], {"Moid": "img", "ObjectType": "softwarerepository.OperatingSystemFile"})
        self.assertEqual(body["ConfigurationFile"], {"Moid": "cfg", "ObjectType": "os.ConfigurationFile"})
        self.assertEqual(body["OsduImage"]["ObjectType"], "firmware.ServerConfigurationUtilityDistributable")
        self.assertEqual(body["InstallTarget"], {"Id": "0", "Name": "MStorBootVd", "ObjectType": "os.VirtualDrive",
                                                 "StorageControllerSlotId": "MSTOR-RAID"})
        self.assertEqual((body["InstallMethod"], body["ObjectType"], body["OverrideSecureBoot"]),
                         ("vMedia", "os.Install", False))
        self.assertNotIn("OperatingSystemParameters", body)

    def test_a_template_copy_uses_placeholders_a_saved_file_may_contain(self):
        template = ('hostname: {{ .answers.Hostname }}\npw: "{{ .answers.RootPassword }}"\n'
                    '{{if (eq .answers.IpConfigType "static")}}ip: {{IpToCidr .answers.IpV4Config.IpAddress '
                    '.answers.IpV4Config.Netmask}} gw {{ .answers.IpV4Config.Gateway }}{{end}}'
                    '{{if (eq .internal.ServerManagementMode "Intersight")}}x{{end}}')
        copy = oi.custom_copy(template)
        self.assertNotIn(".answers", copy)
        self.assertNotIn(".internal", copy)
        self.assertEqual(oi.placeholders(copy), ["Hostname", "secure.RootPassword", "IpConfigType", "IpAddress", "Netmask",
                                                 "Gateway", "ServerManagementMode"])

    def test_a_saved_file_gets_its_values_as_additional_parameters(self):
        server = {"id": "srv", "type": "compute.Blade"}
        names = ["Hostname", "secure.RootPassword", "IpAddress", "IpVersion", "Custom"]
        entry = {"hostname": "node1", "IpAddress": "10.0.0.5", "Custom": "value"}
        body = oi.install_body("org", server, "img", "cfg", "scu", "Rocky Linux", entry, "pw",
                               {"ObjectType": "os.VirtualDrive"}, file_placeholders=names)
        self.assertEqual(body["Answers"], {"Source": "Template"})
        values = {item["Type"]["Name"]: item for item in body["AdditionalParameters"]}
        self.assertEqual(values[".Hostname"]["Value"], "node1")
        self.assertEqual(values[".IpVersion"]["Value"], "V4")
        self.assertEqual(values[".Custom"]["Value"], "value")
        self.assertTrue(values[".secure.RootPassword"]["Value"].startswith("$6$"))
        self.assertIs(values[".secure.RootPassword"]["Type"]["Properties"]["Secure"], True)
        self.assertIs(values[".Hostname"]["Type"]["Properties"]["Secure"], False)

    def test_servers_are_limited_to_the_organization_that_can_use_them(self):
        api = FakeApi({"compute/PhysicalSummaries": [
            {"Moid": "b", "Name": "beta", "Model": "M5", "SourceObjectType": "compute.Blade"},
            {"Moid": "a", "Name": "Alpha", "Model": "M6", "RegisteredDevice": {"Moid": "dev"}}]})
        found = oi.servers(api, "org-1")
        self.assertEqual(api.filters[-1], "PermissionResources/any(r:r/Moid eq 'org-1')")
        self.assertEqual([item["name"] for item in found], ["Alpha", "beta"])
        self.assertEqual((found[0]["type"], found[0]["device"], found[1]["type"]),
                         ("compute.RackUnit", "dev", "compute.Blade"))
        oi.servers(api)
        self.assertEqual(api.filters[-1], "")

    def test_utility_images_are_matched_by_model_or_by_platform_family_for_m6_and_newer(self):
        self.assertTrue(oi.supports_model("UCSB-B200-M5", ["UCSB-B200-M5", "UCSX-210C-M6"]))
        self.assertFalse(oi.supports_model("UCSB-B200-M5", ["ucs", "ucsxe"]))  # M5 needs the model named
        self.assertTrue(oi.supports_model("UCSX-210C-M6", ["ucsxe"]))
        self.assertFalse(oi.supports_model("UCSX-210C-M6", ["ucs"]))
        self.assertTrue(oi.supports_model("UCSC-C240-M7SN", ["ucs"]))

    def test_utility_images_are_read_from_the_organization_and_the_shared_catalogs(self):
        catalog = {**CATALOG, "repository_shared": ["shared-repo"]}
        api = FakeApi({"firmware/ServerConfigurationUtilityDistributables": [
            {"Moid": "a", "Name": "old.iso", "Version": "6.3(2c)", "SupportedModels": ["UCSB-B200-M5"],
             "Catalog": {"Moid": "repo-cat"}},
            {"Moid": "b", "Name": "x.bin", "Version": "7.1(8)", "SupportedModels": ["ucsxe"],
             "Catalog": {"Moid": "shared-repo"}}]})
        found = oi.utility_images(api, catalog, "UCSB-B200-M5")
        self.assertEqual([(item["name"], item["own"]) for item in found], [("old.iso", True)])
        self.assertEqual(api.filters[-1], "Catalog/Moid in ('repo-cat','shared-repo')")
        self.assertEqual([item["name"] for item in oi.utility_images(api, catalog, "UCSX-210C-M6")], ["x.bin"])

    def test_the_utility_version_and_models_come_from_the_file_name(self):
        for name, version in (("ucs-scu-6.3.2c.iso", "6.3(2c)"), ("ucs-scu-7.1.7.260200.iso", "7.1(7.260200)"),
                              ("intersight-ucsxe-scu-7.1.8.260100.bin", "7.1(8.260100)"),
                              ("Rocky-10.2-x86_64-dvd1.iso", "")):
            self.assertEqual(oi.utility_version(name), version)
        self.assertTrue(oi.is_utility_image("ucs-scu-6.3.2c.iso"))
        self.assertFalse(oi.is_utility_image("Rocky-10.2-x86_64-dvd1.iso"))
        known = ["UCSB-B200-M5", "UCSX-210C-M6", "UCSC-C240-M7SN"]
        self.assertEqual(oi.default_models("intersight-ucsxe-scu-7.1.8.260100.bin", known), ["UCSX-210C-M6"])
        self.assertEqual(oi.default_models("intersight-ucs-scu-7.1.8.260100.bin", known), ["UCSC-C240-M7SN"])
        self.assertEqual(oi.default_models("ucs-scu-6.3.2c.iso", known), [])

    def test_servers_are_numbered_from_a_starting_address(self):
        self.assertEqual(oi.sequence_ips("10.0.0.254", 3), ["10.0.0.254", "10.0.0.255", "10.0.1.0"])
        self.assertEqual(oi.sequence_ips(" 10.1.1.5 ", 1), ["10.1.1.5"])
        for bad, count in (("10.0.0", 2), ("", 1), ("abc", 1), ("255.255.255.255", 2)):
            with self.assertRaises(oi.OsInstallProblem):
                oi.sequence_ips(bad, count)

    def test_network_devices_are_numbered_as_mac_addresses_or_names(self):
        self.assertEqual(oi.sequence_devices("00:25:B5:A5:00:FE", 3), ["00:25:B5:A5:00:FE", "00:25:B5:A5:00:FF", "00:25:B5:A5:01:00"])
        self.assertEqual(oi.sequence_devices("aa-bb-cc-dd-ee-0f", 2), ["aa-bb-cc-dd-ee-0f", "aa-bb-cc-dd-ee-10"])
        self.assertEqual(oi.sequence_devices("0025b5a50001", 2), ["0025b5a50001", "0025b5a50002"])
        self.assertEqual(oi.sequence_devices("eno5", 3), ["eno5", "eno6", "eno7"])
        self.assertEqual(oi.sequence_devices("nic09", 2), ["nic09", "nic10"])
        for bad in ("", "eth", "ff:ff:ff:ff:ff:ff"):
            with self.assertRaises(oi.OsInstallProblem):
                oi.sequence_devices(bad, 2)

    def test_server_interfaces_combine_host_interfaces_and_profile_vnics_without_duplicates(self):
        hosts = [{"Name": "eno5", "MacAddress": "00:25:b5:f1:00:16"}, {"Name": "eno6", "MacAddress": "00:25:B5:F1:00:17"}]
        vnics = [{"Name": "eno5", "MacAddress": "00:25:B5:F1:00:16"}, {"Name": "eno7", "MacAddress": "00:25:B5:F1:00:18"},
                 {"Name": "none", "MacAddress": ""}]
        api = FakeApi({"adapter/HostEthInterfaces": hosts, "server/Profiles": [{"Name": "p", "Moid": "prof"}],
                       "vnic/EthIfs": vnics})
        found = oi.interfaces(api, {"id": "srv", "name": "r142c-2-1"})
        self.assertEqual([(row["name"], row["mac"], row["source"]) for row in found], [
            ("eno5", "00:25:B5:F1:00:16", "Host interface"), ("eno6", "00:25:B5:F1:00:17", "Host interface"),
            ("eno7", "00:25:B5:F1:00:18", "Profile vNIC")])
        self.assertIn("Ancestors/any(t:t/Moid eq 'srv')", api.filters[0])
        self.assertEqual({row["server"] for row in found}, {"r142c-2-1"})

    def test_the_answers_round_trip_through_yaml_and_bad_yaml_is_reported(self):
        text = oi.answers_yaml({"Netmask": "255.255.255.0", "Gateway": "", "IpConfigType": "static"},
                               {"r142c-1-3": {"Hostname": "r142c-1-3", "IpAddress": "10.0.0.5", "BootDrive": "0"}})
        self.assertIn("never saved", text)
        self.assertNotIn("Gateway", text)
        shown = oi.answers_yaml({}, {"n": {"Hostname": "n"}}, ("Netmask",), ("Hostname", "IpAddress"))
        self.assertIn("Netmask: ''", shown)
        self.assertIn("IpAddress: ''", shown)
        self.assertEqual(oi.parse_answers(shown), ({}, {"n": {"Hostname": "n"}}))
        common, servers = oi.parse_answers(text)
        self.assertEqual(common, {"Netmask": "255.255.255.0", "IpConfigType": "static"})
        self.assertEqual(servers["r142c-1-3"], {"Hostname": "r142c-1-3", "IpAddress": "10.0.0.5", "BootDrive": "0"})
        self.assertEqual(oi.parse_answers(""), ({}, {}))
        for bad in ("common: [", "- a", "other: 1", "servers: {a: 1}"):
            with self.assertRaises(oi.OsInstallProblem):
                oi.parse_answers(bad)

    def test_registering_a_utility_image_needs_a_version_and_models_and_updates_by_name(self):
        api = FakeApi()
        oi.register_utility(api, "repo-cat", "scu.iso", "6.3(2c)", ["UCSB-B200-M5"], "https://10.0.0.1/os-images/scu.iso")
        method, path, body = api.sent[0]
        self.assertEqual((method, path), ("POST", "firmware/ServerConfigurationUtilityDistributables"))
        self.assertEqual((body["Vendor"], body["SupportedModels"], body["Version"]), ("Cisco", ["UCSB-B200-M5"], "6.3(2c)"))
        self.assertEqual(body["Source"]["ObjectType"], "softwarerepository.HttpServer")
        api = FakeApi({"firmware/ServerConfigurationUtilityDistributables": [{"Moid": "old", "Name": "scu.iso"}]})
        oi.register_utility(api, "repo-cat", "scu.iso", "6.3(2d)", ["UCSB-B200-M5"], "https://x/scu.iso")
        self.assertEqual(api.sent[0][:2], ("PATCH", "firmware/ServerConfigurationUtilityDistributables/old"))
        for version, models in (("", ["m"]), ("1", [])):
            with self.assertRaises(oi.OsInstallProblem):
                oi.utility_body("repo-cat", "n", version, models, "https://x/n.iso")

    def test_install_status_follows_the_workflow_not_the_install_object_that_is_accepted_at_once(self):
        api = FakeApi({"os/Installs/i1": {"OperState": "CompletedOk", "ErrorMsg": "",
                                          "WorkflowInfo": {"Status": "RUNNING", "Progress": 40.0}}})
        self.assertEqual(oi.install_status(api, "i1"), {"moid": "i1", "state": "CompletedOk", "error": "",
                                                        "workflow": "RUNNING", "progress": 40.0, "done": False})

    def test_a_failed_install_reports_the_reason_of_the_failed_task(self):
        workflow = {"Status": "FAILED", "Progress": 22.2, "Moid": "wf"}
        api = FakeApi({"os/Installs/i1": {"OperState": "CompletedOk", "ErrorMsg": "", "WorkflowInfo": workflow},
                       "workflow/TaskInfos": [{"Name": "ok", "FailureReason": ""},
                                              {"Name": "InstallOSIMM", "FailureReason": " SCU compatibility error. "}]})
        status = oi.install_status(api, "i1")
        self.assertEqual((status["done"], status["workflow"], status["error"]), (True, "FAILED", "SCU compatibility error."))
        self.assertIn("WorkflowInfo/Moid eq 'wf'", api.filters[-1])

    def test_servers_carry_the_kvm_addresses_intersight_reports(self):
        api = FakeApi({"compute/PhysicalSummaries": [
            {"Moid": "b", "Name": "blade", "KvmServerStateEnabled": True,
             "KvmIpAddresses": [{"Name": "Outband", "Address": "10.0.0.5"}, {"Name": "Inband", "Address": "10.1.0.5"}]},
            {"Moid": "r", "Name": "rack", "KvmServerStateEnabled": False, "KvmIpAddresses": [{"Address": "10.0.0.9"}]}]})
        found = {item["name"]: item["kvm"] for item in oi.servers(api)}
        self.assertEqual(found["blade"], [{"name": "Outband", "url": "https://10.0.0.5/"},
                                          {"name": "Inband", "url": "https://10.1.0.5/"}])
        self.assertEqual(found["rack"], [])


if __name__ == "__main__":
    unittest.main()
