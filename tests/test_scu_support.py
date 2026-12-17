import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY / "scripts"))
from aipod_webui import scu_support as scu  # noqa: E402

CATALOGS = {"B200": {"platform": {"platform_supported_pids": ["UCSB-B200-M5"]},
                     "components": {"operating_system": [{"os_flavour": "Ubuntu", "os_version": "24.04.4"},
                                                         {"os_flavour": "ESXi", "os_version": "7.0 U3"},
                                                         {"os_flavour": "RHEL", "os_version": "9.6"}]}},
            "X210": {"platform": {"platform_supported_pids": ["UCSX-210C-M6"]},
                     "components": {"operating_system": [{"os_flavour": "Rocky", "os_version": "10.2"}]}}}


class ScuSupportTest(unittest.TestCase):
    def check(self, model, vendor, version):
        with mock.patch.object(scu, "load", return_value={"models": {
                pid: {item["os_flavour"]: [row["os_version"] for row in catalog["components"]["operating_system"]
                                           if row["os_flavour"] == item["os_flavour"]]
                      for item in catalog["components"]["operating_system"]}
                for catalog in CATALOGS.values() for pid in catalog["platform"]["platform_supported_pids"]}}):
            return scu.check(Path("ucs-scu.iso"), model, vendor, version)

    def test_an_os_the_utility_lists_for_the_model_is_supported(self):
        self.assertEqual(self.check("UCSB-B200-M5", "Ubuntu", "Ubuntu Server 24.04.4 LTS")["state"], "supported")
        self.assertEqual(self.check("UCSB-B200-M5", "VMware", "ESXi 7.0 U3")["state"], "supported")
        self.assertEqual(self.check("ucsx-210c-m6", "Rocky Linux", "Rocky Linux 10.2")["state"], "supported")

    def test_an_os_missing_for_the_model_is_unsupported_and_names_what_is_listed(self):
        result = self.check("UCSB-B200-M5", "Rocky Linux", "Rocky Linux 10.2")
        self.assertEqual(result["state"], "unsupported")
        self.assertIn("no Rocky Linux support", result["message"])
        result = self.check("UCSB-B200-M5", "Ubuntu", "Ubuntu Server 24.04.5 LTS")
        self.assertEqual(result["state"], "unsupported")
        self.assertIn("24.04.4", result["message"])

    def test_what_cannot_be_matched_is_left_alone(self):
        self.assertEqual(self.check("UCSB-B480-M5", "Ubuntu", "Ubuntu Server 24.04.4 LTS")["state"], "unknown")
        self.assertEqual(self.check("UCSB-B200-M5", "Nutanix", "AOS 7.0")["state"], "unknown")
        self.assertEqual(self.check("UCSB-B200-M5", "Red Hat", "Red Hat Enterprise Linux CoreOS 4.16")["state"], "unknown")

    def test_version_numbers_ignore_trailing_zeros_and_text(self):
        self.assertEqual(scu.numbers("7.0 U3"), (7, 0, 3))
        self.assertEqual(scu.numbers("ESXi 8.0"), (8,))
        self.assertEqual(scu.numbers("15SP4"), (15, 4))

    @unittest.skipUnless(shutil.which("xorriso"), "xorriso is needed to build a test image")
    def test_the_catalogs_are_read_from_the_joliet_tree_of_an_iso(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder, "tree", "drivers")
            root.mkdir(parents=True)
            for name, catalog in CATALOGS.items():
                (root / f"{name.lower()}_catalog.json").write_text(json.dumps(catalog))
            (root / "rhel9u6").mkdir()
            iso = Path(folder, "scu.iso")
            subprocess.run(["xorriso", "-as", "mkisofs", "-J", "-R", "-o", str(iso), str(Path(folder, "tree"))],
                           check=True, capture_output=True)
            self.assertEqual(scu.systems(iso, "UCSB-B200-M5")["Ubuntu"], ["24.04.4"])
            self.assertEqual(scu.systems(iso, "UCSX-210C-M6"), {"Rocky": ["10.2"]})
            self.assertIsNone(scu.systems(iso, "UCSC-C220-M7"))


if __name__ == "__main__":
    unittest.main()
