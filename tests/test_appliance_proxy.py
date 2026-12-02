import importlib.util
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from aipod_webui import appliance_proxy

loader = SourceFileLoader("aipod_config", str(ROOT / "automation-appliance" / "files" / "aipod-config"))
aipod_config = importlib.util.module_from_spec(importlib.util.spec_from_loader("aipod_config", loader))
loader.exec_module(aipod_config)


class ApplianceProxyTests(unittest.TestCase):
    def test_ui_proxy_text_is_read_back_by_aipod_config(self):
        text = appliance_proxy.proxy_input("http://user:p%40ss@proxy.example.com:3128", "",
                                           ["10.220.10.14", ".example.com"])
        values = aipod_config.parse_env(text.splitlines())
        proxy = aipod_config.validate_proxy(values)
        self.assertEqual(proxy, {"http": "http://user:p%40ss@proxy.example.com:3128",
                                 "https": "http://user:p%40ss@proxy.example.com:3128",
                                 "no": ["10.220.10.14", ".example.com"]})

    def test_aipod_config_proxy_mode_adds_the_local_addresses_and_removes_with_none(self):
        applied = []
        with patch.object(aipod_config, "configure_proxy", applied.append), \
                patch.object(aipod_config, "current_addresses", lambda: ["10.1.1.5"]), \
                patch.object(aipod_config.socket, "getfqdn", lambda: "aipod.example.com"):
            aipod_config.apply_proxy_only({"HTTP_PROXY": "http://proxy.example.com:3128", "NO_PROXY": "10.220.10.14"})
            aipod_config.apply_proxy_only({"HTTP_PROXY": "none", "HTTPS_PROXY": "none"})
            with self.assertRaises(ValueError):
                aipod_config.apply_proxy_only({})
        self.assertEqual(applied[0]["proxy"]["no"], ["10.220.10.14", "10.1.1.5"])
        self.assertEqual(applied[0]["fqdn"], "aipod.example.com")
        self.assertEqual(applied[1]["proxy"], {})

    def test_validation_matches_the_appliance_rules(self):
        self.assertEqual(appliance_proxy.validate("http://proxy.example.com:3128", "", ["a.example.com"]),
                         ("http://proxy.example.com:3128", "", ["a.example.com"]))
        self.assertEqual(appliance_proxy.validate("none", "", []), ("none", "none", []))
        for http, https, bypass in (("", "", []), ("proxy.example.com:3128", "", []),
                                    ("http://proxy example.com", "", []),
                                    ("http://proxy.example.com", "", ["a;b"]),
                                    ("none", "http://proxy.example.com", [])):
            with self.subTest(http=http, https=https, bypass=bypass), self.assertRaises(ValueError):
                appliance_proxy.validate(http, https, bypass)

    def test_current_proxy_is_read_from_the_appliance_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "proxy.env"
            self.assertEqual(appliance_proxy.read_proxy(path), {"http": "", "https": "", "no": []})
            path.write_text("HTTP_PROXY=http://proxy.example.com:3128\nhttp_proxy=http://ignored\n"
                            "HTTPS_PROXY=http://proxy.example.com:3128\nNO_PROXY=localhost,10.1.1.5\n")
            self.assertEqual(appliance_proxy.read_proxy(path),
                             {"http": "http://proxy.example.com:3128", "https": "http://proxy.example.com:3128",
                              "no": ["localhost", "10.1.1.5"]})

    def test_apply_runs_in_a_transient_unit_with_the_proxy_on_stdin(self):
        command = appliance_proxy.apply_command("aipod-proxy-20261202")
        self.assertEqual(command[:3], ["sudo", "-A", "-p"])
        self.assertEqual(command[-3:], [str(appliance_proxy.CONFIG_TOOL), "--proxy", "-"])
        self.assertNotIn("http://", " ".join(command))
        with self.assertRaises(ValueError):
            appliance_proxy.apply_command("not-a-unit; rm")

    def test_device_addresses_come_from_the_inventory_and_host_vars(self):
        with tempfile.TemporaryDirectory() as folder:
            host_vars = Path(folder) / "host_vars"
            host_vars.mkdir()
            (host_vars / "server.yml").write_text("ucs:\n  cimc:\n    ip: 10.220.10.14\n    dhcp_ip: 10.220.10.14\n"
                                                  "    user: admin\n")
            (host_vars / "nd.yml").write_text("nd_node:\n  mgmt:\n    ip: 10.220.9.2\n  cimc: {ip: not-an-address}\n")
            (host_vars / "broken.yml").write_text("key: [unclosed\n")
            addresses = appliance_proxy.management_addresses(Path(folder), [{"ip": "198.18.0.7"}, {"ip": ""}])
            self.assertEqual(addresses, ["10.220.9.2", "10.220.10.14", "198.18.0.7"])


if __name__ == "__main__":
    unittest.main()
