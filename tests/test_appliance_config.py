import importlib.util
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
loader = SourceFileLoader("aipod_config", str(ROOT / "automation-appliance" / "files" / "aipod-config"))
aipod_config = importlib.util.module_from_spec(importlib.util.spec_from_loader("aipod_config", loader))
loader.exec_module(aipod_config)

BASE = {"HOSTNAME": "aipod", "DOMAIN": "example.com", "IP_SOURCE": "STATIC",
        "IP_ADDRESS": "10.1.1.5", "PREFIX": "24", "GATEWAY": "10.1.1.1"}


class ProxyConfigTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "dnf.conf").write_text("[main]\ngpgcheck=1\nproxy=http://old.example.com:1\n")
        for name, path in {"PROXY_ENV": root / "proxy.env", "PROXY_PROFILE": root / "aipod-proxy.sh",
                           "PROXY_DROPIN": root / "dropin" / "proxy.conf", "DNF_CONF": root / "dnf.conf"}.items():
            patcher = patch.object(aipod_config, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.commands = []
        patcher = patch.object(aipod_config, "run", lambda *command, **kwargs: self.commands.append(command))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(aipod_config.subprocess, "run")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_proxy_is_applied_to_services_shells_and_dnf(self):
        config = aipod_config.validate({**BASE, "HTTP_PROXY": "http://user:p%40ss@proxy.example.com:3128/",
                                        "NO_PROXY": "10.0.0.0/8 .example.com"})
        aipod_config.configure_proxy(config)
        environment = aipod_config.PROXY_ENV.read_text()
        self.assertIn("HTTPS_PROXY=http://user:p%40ss@proxy.example.com:3128\n", environment)
        self.assertIn("no_proxy=10.0.0.0/8,.example.com,localhost,127.0.0.1,::1,aipod.example.com,aipod,10.1.1.5\n",
                      environment)
        self.assertIn("export https_proxy=http://user:p%40ss@proxy.example.com:3128\n",
                      aipod_config.PROXY_PROFILE.read_text())
        self.assertIn(f"EnvironmentFile=-{aipod_config.PROXY_ENV}", aipod_config.PROXY_DROPIN.read_text())
        self.assertEqual(aipod_config.DNF_CONF.read_text().count("proxy="), 1)
        self.assertTrue(aipod_config.DNF_CONF.read_text().startswith("[main]\nproxy=http://user:p%40ss@"))
        self.assertEqual(self.commands[-1], ("systemctl", "try-restart", "automation-ui.service"))

        self.commands.clear()
        aipod_config.configure_proxy(config)
        self.assertEqual(self.commands, [])

    def test_none_removes_the_proxy(self):
        aipod_config.configure_proxy(aipod_config.validate({**BASE, "HTTP_PROXY": "http://proxy.example.com:3128"}))
        aipod_config.configure_proxy(aipod_config.validate({**BASE, "HTTP_PROXY": "none"}))
        self.assertFalse(aipod_config.PROXY_ENV.exists())
        self.assertFalse(aipod_config.PROXY_PROFILE.exists())
        self.assertNotIn("proxy=", aipod_config.DNF_CONF.read_text())

    def test_missing_proxy_settings_leave_existing_configuration(self):
        config = aipod_config.validate(BASE)
        self.assertIsNone(config["proxy"])
        aipod_config.configure_proxy(config)
        self.assertEqual(self.commands, [])
        self.assertIn("proxy=http://old.example.com:1", aipod_config.DNF_CONF.read_text())

    def test_invalid_values_are_rejected(self):
        for values in ({"HTTP_PROXY": "proxy.example.com:3128"}, {"HTTP_PROXY": "http://proxy example.com"},
                       {"HTTP_PROXY": "http://proxy.example.com", "NO_PROXY": "a;b"},
                       {"HTTP_PROXY": "none", "HTTPS_PROXY": "http://proxy.example.com"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                aipod_config.validate({**BASE, **values})


if __name__ == "__main__":
    unittest.main()
