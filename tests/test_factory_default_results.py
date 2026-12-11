import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from aipod_webui import stage_inventory as si

SCRIPT = ROOT / "05-mgmt-nodes-ucs/automation/scripts/set_initial_password.py"
spec = importlib.util.spec_from_file_location("set_initial_password", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

UCS = {"device_role": "ucs-server", "factory_default": True,
       "cimc": {"ip": "10.220.10.14", "dhcp_ip": "10.220.10.14", "user": "admin", "pass_ref": "UCS_CIMC_PASSWORD"}}
NEW_PASSWORD = "Valid-Passw0rd!"


class FakeRedfish:
    """A C-Series server that still has the factory password: every GET is 403 until account 1 is patched."""

    patched = []

    def __init__(self, address, user, secret, timeout=20.0):
        self.secret = secret

    def get(self, path):
        if self.secret != NEW_PASSWORD:
            raise script.RedfishError(f"GET {path}: HTTP 403")
        return {}

    def members(self, path):
        return self.get(path)

    def patch(self, path, body):
        FakeRedfish.patched.append((path, body))
        return type("Response", (), {"status_code": 200, "text": ""})()


class FactoryPasswordScriptTests(unittest.TestCase):
    def setUp(self):
        FakeRedfish.patched = []
        for name, value in (("Redfish", FakeRedfish), ("password", lambda ucs: NEW_PASSWORD)):
            patcher = patch.object(script, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # The new password is accepted only after the PATCH.
        original = script.accepts
        patcher = patch.object(script, "accepts", lambda address, user, secret: bool(FakeRedfish.patched) and original(
            address, user, secret))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_password_change_required_servers_are_patched_through_account_one(self):
        with patch.object(FakeRedfish, "get", lambda self, path: (item for item in ()).throw(
                script.RedfishError(f"GET {path}: HTTP 403")) if not FakeRedfish.patched else {}):
            self.assertEqual(script.change("dcwitrmhpc062", UCS, True), "ok: password changed")
        self.assertEqual(FakeRedfish.patched, [("/redfish/v1/AccountService/Accounts/1", {"Password": NEW_PASSWORD})])

    def test_other_http_errors_are_not_treated_as_password_change_required(self):
        with patch.object(FakeRedfish, "get", lambda self, path: (item for item in ()).throw(
                script.RedfishError(f"GET {path}: HTTP 401"))):
            with self.assertRaises(script.RedfishError):
                script.change("dcwitrmhpc062", UCS, True)
        self.assertEqual(FakeRedfish.patched, [])

    def test_finished_hosts_are_recorded_for_the_ui(self):
        with tempfile.TemporaryDirectory() as folder:
            inventory = Path(folder) / "inventory"
            (inventory / "host_vars").mkdir(parents=True)
            script.record_done(inventory, ["b-host"])
            script.record_done(inventory, ["a-host", "b-host"])
            self.assertEqual(json.loads((inventory / script.RESULTS_FILE).read_text()), {"hosts": ["a-host", "b-host"]})
            self.assertEqual(si.consume_factory_results(folder), {"a-host", "b-host"})
            self.assertFalse((inventory / script.RESULTS_FILE).exists())
            self.assertEqual(si.consume_factory_results(folder), set())


class FactoryDefaultFlagTests(unittest.TestCase):
    def test_results_clear_only_the_finished_targets(self):
        targets = [{"hostname": "DCWITRMHPC062", "factory_default": True},
                   {"hostname": "dcwitrmhpc063", "factory_default": True},
                   {"hostname": "dcwitrmhpc064", "factory_default": False}]
        self.assertEqual(si.clear_factory_default(targets, {"dcwitrmhpc062", "dcwitrmhpc064"}), 1)
        self.assertEqual([item["factory_default"] for item in targets], [False, True, False])
        self.assertEqual(si.clear_factory_default(targets, set()), 0)

    def test_unreadable_results_are_kept_for_the_next_check(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "inventory" / si.FACTORY_RESULTS
            path.parent.mkdir()
            path.write_text("{not json")
            self.assertEqual(si.consume_factory_results(folder), set())
            self.assertTrue(path.exists())
            path.write_text('["unexpected"]')
            self.assertEqual(si.consume_factory_results(folder), set())

    def test_hgx_password_minimum_follows_the_cimc_rule(self):
        self.assertEqual(si.FACTORY_PASSWORD_MIN, si.CIMC_PASSWORD_MIN)


if __name__ == "__main__":
    unittest.main()
