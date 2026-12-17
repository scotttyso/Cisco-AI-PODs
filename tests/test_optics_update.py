import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(REPOSITORY / "scripts"))
from aipod_webui import optics_page  # noqa: E402

SCRIPT = REPOSITORY / "06-workload-nodes-ucs/automation/scripts/optics_update.py"
spec = importlib.util.spec_from_file_location("optics_update", SCRIPT)
optics_update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(optics_update)

IMAGE = "https://10.222.1.11/os-images/optics.iso"


class FakeResponse:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self.body, self.text = status, body or {}, text

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, client):
        self.client = client

    def post(self, url, json=None, timeout=None):  # noqa: A002
        path = url.removeprefix(self.client.base)
        self.client.posts.append((path, json))
        if path.endswith("InsertMedia"):
            self.client.slot.update(Inserted=True, Image=(json or {}).get("Image", ""))
        if path.endswith("EjectMedia"):
            self.client.slot.update(Inserted=False, Image="")
        return FakeResponse()


class FakeRedfish:
    """The CIMC resources the update touches: one system, one manager with a CD slot."""

    base = "https://cimc"
    timeout = 5

    def __init__(self, power="On", inserted=False):
        self.power, self.posts, self.patches = power, [], []
        self.slot = {"MediaTypes": ["CD", "DVD"], "Inserted": inserted, "Image": IMAGE if inserted else "",
                     "Status": {"Health": "OK"},
                     "Actions": {"#VirtualMedia.InsertMedia": {"target": "/slot/InsertMedia"},
                                 "#VirtualMedia.EjectMedia": {"target": "/slot/EjectMedia"}}}
        self.session = FakeSession(self)

    def manager(self):
        return "/redfish/v1/Managers/CIMC"

    def members(self, path):
        return {"/redfish/v1/Systems": ["/redfish/v1/Systems/1"],
                "/redfish/v1/Managers/CIMC/VirtualMedia": ["/slot"]}[path]

    def get(self, path):
        if path == "/slot":
            return dict(self.slot)
        return {"Model": "UCSC-C885A", "SerialNumber": "FCH1", "PowerState": self.power}

    def patch(self, path, body):
        self.patches.append((path, body))
        return FakeResponse()


class OpticsUpdateTest(unittest.TestCase):
    def test_mount_ejects_old_media_then_inserts_over_https_and_boots_once_from_it(self):
        client = FakeRedfish(inserted=True)
        status, _message = optics_update.run("mount", client, IMAGE)
        self.assertEqual(status, "mounted")
        paths = [path for path, _body in client.posts]
        self.assertEqual(paths, ["/slot/EjectMedia", "/slot/InsertMedia", "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset"])
        insert = client.posts[1][1]
        self.assertEqual((insert["Image"], insert["TransferProtocolType"], insert["TransferMethod"]),
                         (IMAGE, "HTTPS", "Stream"))
        self.assertEqual(client.patches[0][1]["Boot"]["BootSourceOverrideTarget"], "Cd")
        self.assertEqual(client.posts[-1][1], {"ResetType": "ForceRestart"})

    def test_a_powered_off_server_is_powered_on_instead_of_restarted(self):
        client = FakeRedfish(power="Off")
        optics_update.run("mount", client, IMAGE)
        self.assertEqual(client.posts[-1][1], {"ResetType": "On"})

    def test_a_cimc_that_cannot_mount_the_image_is_reported(self):
        client = FakeRedfish()
        client.session.post = lambda url, json=None, timeout=None: (
            client.slot.update(Inserted=False, Status={"Health": "Critical"}) or FakeResponse())
        with self.assertRaisesRegex(optics_update.RedfishError, "could not mount"):
            optics_update.insert_media(client, IMAGE, sleep=lambda _seconds: None)

    def test_eject_removes_the_media_and_clears_the_boot_override(self):
        client = FakeRedfish(inserted=True)
        status, _message = optics_update.run("eject", client, "")
        self.assertEqual(status, "ejected")
        self.assertEqual([path for path, _body in client.posts], ["/slot/EjectMedia"])
        self.assertEqual(client.patches[0][1], {"Boot": {"BootSourceOverrideEnabled": "Disabled"}})

    def test_status_file_keeps_the_result_of_every_server(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "optics" / "status.json"
            optics_update.record(path, "one", "mounted", "booting")
            optics_update.record(path, "two", "failed", "login")
            self.assertEqual(set(json.loads(path.read_text())["hosts"]), {"one", "two"})
            optics_page.mark(path, ["one"], "complete")
            self.assertEqual(optics_page.load_status(path)["one"]["status"], "complete")
            self.assertEqual(optics_page.load_status(path)["two"]["status"], "failed")


class OpticsPageTest(unittest.TestCase):
    ROWS = [{"hostname": "C240-1", "ip": "10.0.0.11", "role": "ucs-server"},
            {"hostname": "C240-2", "ip": "10.0.0.12", "role": "ucs-server"},
            {"hostname": "FI-A", "ip": "10.0.0.2", "role": "fabric-interconnect"}]

    def test_only_standalone_servers_are_listed(self):
        found = optics_page.servers(self.ROWS)
        self.assertEqual([server["id"] for server in found], ["c240-1", "c240-2"])
        self.assertEqual(found[0]["kvm"], "https://10.0.0.11/")

    def test_a_new_page_selects_every_server_and_a_saved_selection_is_kept(self):
        found = optics_page.servers(self.ROWS)
        self.assertEqual(optics_page.selected_servers({}, found), ["c240-1", "c240-2"])
        self.assertEqual(optics_page.selected_servers({"servers": ["c240-2", "gone"]}, found), ["c240-2"])
        self.assertEqual(optics_page.selected_servers({"servers": []}, found), [])

    def test_image_url_is_built_from_the_base_and_the_file_name(self):
        self.assertEqual(optics_page.image_url("https://10.222.1.11/os-images/", "ubuntu 24.04.iso"),
                         "https://10.222.1.11/os-images/ubuntu%2024.04.iso")
        self.assertEqual(optics_page.image_url("", "optics.iso"), "")

    def test_only_iso_files_of_the_file_server_are_offered(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("b.iso", "A.ISO", "notes.txt", ".hidden.iso"):
                (Path(directory) / name).write_text("x")
            self.assertEqual(optics_page.image_files(Path(directory)), ["A.ISO", "b.iso"])


if __name__ == "__main__":
    unittest.main()
