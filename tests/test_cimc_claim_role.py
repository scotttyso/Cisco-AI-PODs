"""Run the cimc_claim login and discovery tasks against a fake CIMC.

The fake server behaves like a C-Series CIMC: /data/login accepts the encrypted web GUI password and sets a
sessionCookie, and /connector/* answers only to that cookie (basic authentication and Redfish tokens get 401).
"""

import base64
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins.module_utils.shared.lib import imc_login  # noqa: E402

ROLE = ROOT / "05-mgmt-nodes-ucs/automation/roles/cimc_claim"
STUB_INTERSIGHT = '''#!/usr/bin/python
from ansible.module_utils.basic import AnsibleModule
import json, os

def main():
    module = AnsibleModule(argument_spec=dict(
        api_uri=dict(), api_key_id=dict(no_log=True), api_private_key=dict(no_log=True), validate_certs=dict(type="bool"),
        resource_path=dict(), query_params=dict(type="dict"), api_body=dict(type="dict"), state=dict(default="present")))
    path, body = module.params["resource_path"], module.params["api_body"]
    with open(os.environ["STUB_INTERSIGHT_LOG"], "a") as log:
        log.write(json.dumps({"path": path, "body": body, "state": module.params["state"]}) + "\\n")
    if path == "/asset/DeviceClaims":
        open(os.environ["STUB_INTERSIGHT_CLAIMED"], "w").write("1")
    response = {"/iam/Accounts": {"Name": "acct"},
                "/resource/Groups": {"Moid": "grp1", "Qualifier": "Allow-Selectors", "Selectors": []},
                "/organization/Organizations": {"Moid": "org1"}}.get(path, {})
    module.exit_json(changed=body is not None, api_response=response)

main()
'''
PASSWORD = "Sup3r-Secret!#"
COOKIE = "cookie-value-123"
SID = "sid-456"
UNCLAIMED = [{"AdminState": True, "ConnectionState": "Connected", "AccountOwnershipState": "Not Claimed",
              "AccountOwnershipName": "", "DeviceRegistrationMoid": "reg1"}]
TOOLS = shutil.which("ansible-playbook") and shutil.which("openssl")


def decrypt(user: str, encoded: str) -> str:
    raw = base64.b64decode(encoded)
    salt, body = raw[8:16], raw[16:]
    secret, material, block = imc_login.passphrase(user), b"", b""
    while len(material) < 48:
        block = hashlib.md5(block + secret + salt).digest()
        material += block
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    decryptor = Cipher(algorithms.AES(material[:32]), modes.CBC(material[32:48])).decryptor()
    padded = decryptor.update(body) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return (unpadder.update(padded) + unpadder.finalize()).decode("latin-1")


class FakeCIMC(BaseHTTPRequestHandler):
    log: list = []
    redfish: list = []
    systems_status = 200
    system_payload = UNCLAIMED
    claimed_marker: Path | None = None
    needs: str | None = None  # "ntp" or "dns": the connector reports it until Redfish fixes it
    fixed: set = set()
    admin_state = True
    ntp_status = 204
    ntp_servers: list = []
    dns_servers: list = []

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json_reply(self, payload, status=200, headers=()):
        self.reply(status, json.dumps(payload).encode(), [("Content-Type", "application/json"), *headers])

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()

    def basic_ok(self):
        token = base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
        return self.headers.get("Authorization") == f"Basic {token}"

    def connection_state(self, payload):
        if FakeCIMC.needs == "ntp" and "ntp" not in FakeCIMC.fixed:
            return "NTP Not Configured"
        if FakeCIMC.needs == "dns" and "dns" not in FakeCIMC.fixed:
            return "DNS Misconfigured"
        return payload["ConnectionState"]

    def do_POST(self):
        form = {key: values[0] for key, values in parse_qs(self.body()).items()}
        if self.path == "/data/login":
            ok = (self.headers.get("Referer", "").endswith("/uiconnector/index.html")
                  and form.get("user") == "admin" and form.get("password")
                  and decrypt("admin", form["password"]) == PASSWORD)
            FakeCIMC.log.append(("login", bool(ok)))
            if ok:
                return self.reply(200, f"<loginRes><sidValue>{SID}</sidValue></loginRes>".encode(),
                                  [("Set-Cookie", f"sessionCookie={COOKIE}; Path=/")])
            return self.reply(200, b"<loginRes errorCode='1'/>")
        if self.path == "/data/logout":
            FakeCIMC.log.append(("logout", form.get("sessionID") == SID and COOKIE in self.headers.get("Cookie", "")))
            return self.reply(200, b"<logoutRes/>")
        self.reply(404)

    def do_PUT(self):
        data = json.loads(self.body() or "{}")
        if self.path == "/connector/Systems" and COOKIE in self.headers.get("Cookie", ""):
            FakeCIMC.log.append(("put", self.path, data))
            FakeCIMC.admin_state = bool(data.get("AdminState"))
            return self.reply(200, b"{}")
        self.reply(401)

    def do_PATCH(self):
        data = json.loads(self.body() or "{}")
        if not self.basic_ok():
            return self.reply(401)
        if not self.headers.get("If-Match"):
            return self.json_reply({"error": {"message": "If-Match is required"}}, 412)
        FakeCIMC.redfish.append(("patch", self.path, data))
        if self.path == "/redfish/v1/Managers/CIMC/NetworkProtocol":
            if FakeCIMC.ntp_status >= 400:
                return self.json_reply({"error": {"message": "NTP server list is invalid"}}, FakeCIMC.ntp_status)
            FakeCIMC.fixed.add("ntp")
            return self.reply(204)
        if self.path == "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0":
            FakeCIMC.fixed.add("dns")
            return self.reply(204)
        self.reply(404)

    def do_GET(self):
        if self.path.startswith("/redfish/"):
            if not self.basic_ok():
                return self.reply(401)
            FakeCIMC.redfish.append(("get", self.path))
            etag = [("ETag", 'W/"1"')]
            resources = {
                "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/CIMC"}]},
                "/redfish/v1/Managers/CIMC": {"NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/CIMC/NetworkProtocol"},
                                              "EthernetInterfaces": {"@odata.id": "/redfish/v1/Managers/CIMC/EthernetInterfaces"}},
                "/redfish/v1/Managers/CIMC/NetworkProtocol": {"NTP": {"ProtocolEnabled": False, "NTPServers": []}},
                "/redfish/v1/Managers/CIMC/EthernetInterfaces": {"Members": [
                    {"@odata.id": "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0"}]},
                "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0": {"StaticNameServers": []},
            }
            if self.path in resources:
                return self.json_reply(resources[self.path], headers=etag)
            return self.reply(404)
        if COOKIE not in self.headers.get("Cookie", ""):
            return self.reply(401)
        FakeCIMC.log.append(("get", self.path))
        if self.path == "/connector/Systems":
            payload = dict((FakeCIMC.system_payload or UNCLAIMED)[0])
            if FakeCIMC.claimed_marker and FakeCIMC.claimed_marker.exists():
                payload.update(AccountOwnershipState="Claimed", AccountOwnershipName="acct",
                               DeviceRegistrationMoid="reg-claimed")
            payload["ConnectionState"] = self.connection_state(payload)
            payload["AdminState"] = FakeCIMC.admin_state
            return self.reply(FakeCIMC.systems_status, json.dumps([payload]).encode())
        if self.path == "/connector/DeviceIdentifiers":
            return self.reply(200, json.dumps([{"Id": "FCH1234ABCD"}]).encode())
        if self.path == "/connector/SecurityTokens":
            return self.reply(200, json.dumps([{"Token": "CLAIM-CODE-1", "Duration": 600}]).encode())
        self.reply(404)


@unittest.skipUnless(TOOLS, "ansible-playbook and openssl are required")
class CimcClaimRoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        base = Path(cls.folder.name)
        collection = base / "collections/ansible_collections/cisco/aipod"
        (collection / "roles").mkdir(parents=True)
        (collection / "galaxy.yml").write_text("namespace: cisco\nname: aipod\nversion: 0.0.1\n")
        (collection / "plugins").symlink_to(ROOT / "plugins")
        (collection / "roles/cimc_claim").symlink_to(ROLE)
        stub = base / "collections/ansible_collections/cisco/intersight"
        (stub / "plugins/modules").mkdir(parents=True)
        (stub / "galaxy.yml").write_text("namespace: cisco\nname: intersight\nversion: 0.0.1\n")
        (stub / "plugins/modules/intersight_rest_api.py").write_text(STUB_INTERSIGHT)
        cls.collections = base / "collections"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                        "-keyout", str(base / "key.pem"), "-out", str(base / "cert.pem")], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(base / "cert.pem", base / "key.pem")
        cls.server = HTTPServer(("127.0.0.1", 0), FakeCIMC)
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        cls.address = f"127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = base

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.folder.cleanup()

    def setUp(self):
        FakeCIMC.log = []
        FakeCIMC.redfish = []
        FakeCIMC.systems_status = 200
        FakeCIMC.system_payload = UNCLAIMED
        FakeCIMC.needs = None
        FakeCIMC.fixed = set()
        FakeCIMC.admin_state = True
        FakeCIMC.ntp_status = 204

    def run_play(self, password=PASSWORD, tasks=("web_login", "discover", "web_logout"), extra_environment=None):
        steps = "\n".join(f"""
    - ansible.builtin.include_role:
        name: cisco.aipod.cimc_claim
        tasks_from: {name}""" for name in tasks)
        playbook = self.base / "play.yml"
        playbook.write_text(f"""---
- hosts: localhost
  gather_facts: false
  vars:
    vault_cimc_password: "{password}"
    cimc_target: {{name: c245-1, ip: "{self.address}", user: admin, password_var: vault_cimc_password}}
  tasks:{steps}
    - ansible.builtin.copy:
        content: "{{{{ cimc_state | to_json }}}}"
        dest: "{self.base / 'state.json'}"
      when: cimc_state is defined
""")
        (self.base / "state.json").unlink(missing_ok=True)
        environment = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(self.collections), "ANSIBLE_NOCOLOR": "1",
                       "ANSIBLE_HOST_KEY_CHECKING": "False", "ANSIBLE_LOCALHOST_WARNING": "False",
                       "ANSIBLE_INVENTORY_UNPARSED_WARNING": "False"}
        environment.update(extra_environment or {})
        return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(playbook)],
                              capture_output=True, text=True, env=environment, cwd=self.base)

    def test_logs_in_reads_the_connector_with_the_session_cookie_and_logs_out(self):
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-1000:])
        state = json.loads((self.base / "state.json").read_text())
        self.assertEqual(state["device_id"], "FCH1234ABCD")
        self.assertEqual(state["ownership_state"], "not claimed")
        self.assertEqual((state["claim_code"], int(state["claim_code_duration"])), ("CLAIM-CODE-1", 600))
        self.assertEqual(FakeCIMC.log[0], ("login", True))
        self.assertEqual([item[1] for item in FakeCIMC.log if item[0] == "get"],
                         ["/connector/Systems", "/connector/DeviceIdentifiers", "/connector/SecurityTokens"])
        self.assertEqual(FakeCIMC.log[-1], ("logout", True))
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)

    def test_the_cimc_is_never_contacted_through_a_proxy(self):
        # A closed port stands in for a proxy that refuses the tunnel; the role must not use it.
        proxy = {name: "http://127.0.0.1:9" for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}
        result = self.run_play(extra_environment=proxy)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual(FakeCIMC.log[0], ("login", True))
        self.assertEqual(FakeCIMC.log[-1], ("logout", True))

    def test_an_unreachable_cimc_is_reported_as_unreachable_not_as_a_bad_password(self):
        self.address = "127.0.0.1:9"
        result = self.run_play()
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not be reached", output)
        self.assertNotIn("current password", output)
        self.assertNotIn(PASSWORD, output)

    def test_a_claimed_server_is_not_asked_for_a_claim_code(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], AccountOwnershipState="Claimed", AccountOwnershipName="acct")]
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertNotIn("/connector/SecurityTokens", [item[1] for item in FakeCIMC.log if item[0] == "get"])
        state = json.loads((self.base / "state.json").read_text())
        self.assertEqual((state["ownership_state"], state["ownership_account"]), ("claimed", "acct"))

    def test_a_rejected_login_reports_the_status_without_the_password(self):
        result = self.run_play(password="Wrong-Password-1")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not return a web GUI session", output)
        self.assertIn("HTTP 200", output)
        self.assertNotIn("Wrong-Password-1", output)
        self.assertEqual(FakeCIMC.log, [("login", False)])

    def test_the_session_is_released_when_discovery_fails(self):
        FakeCIMC.systems_status = 403
        result = self.run_play(tasks=("read_connector",))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HTTP 403", result.stdout)
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        self.assertEqual(FakeCIMC.log[0], ("login", True))
        self.assertEqual(FakeCIMC.log[-1], ("logout", True))

    def test_read_connector_returns_the_state_and_logs_out(self):
        result = self.run_play(tasks=("read_connector",))
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertEqual([item[0] for item in FakeCIMC.log][0::len(FakeCIMC.log) - 1], ["login", "logout"])
        self.assertEqual(json.loads((self.base / "state.json").read_text())["device_id"], "FCH1234ABCD")


    def run_role(self, extra=(), aipod=None):
        (self.base / "intersight.log").unlink(missing_ok=True)
        marker = self.base / "claimed"
        marker.unlink(missing_ok=True)
        FakeCIMC.claimed_marker = marker
        inventory = self.base / "inventory.yml"
        inventory.write_text(f"""---
all:
  hosts:
    localhost: {{ansible_connection: local}}
  vars:
    aipod: {json.dumps(aipod if aipod is not None else {"ntp_servers": ["10.1.1.1", "10.1.1.2"], "dns_servers": ["10.2.2.1", "10.2.2.2", "10.2.2.3"]})}
    intersight_api_uri: https://intersight.example.com
    vault_intersight_api_key_id: key-id
    vault_intersight_api_private_key: private-key
    vault_ucs_cimc_password: "{PASSWORD}"
  children:
    ucs_cimc_registration:
      hosts:
        c245-1:
          ansible_connection: local
          ucs:
            device_role: ucs-server
            cimc: {{ip: "{self.address}", user: admin, pass_ref: UCS_CIMC_PASSWORD}}
""")
        playbook = self.base / "role.yml"
        playbook.write_text("---\n- hosts: localhost\n  gather_facts: false\n  roles:\n    - role: cisco.aipod.cimc_claim\n")
        environment = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(self.collections), "ANSIBLE_NOCOLOR": "1",
                       "ANSIBLE_LOCALHOST_WARNING": "False", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "False",
                       "STUB_INTERSIGHT_LOG": str(self.base / "intersight.log"), "STUB_INTERSIGHT_CLAIMED": str(marker)}
        return subprocess.run(["ansible-playbook", "-i", str(inventory), str(playbook),
                               "-e", "cimc_connector_poll_delay_seconds=0",
                               "-e", "cimc_connector_connect_delay_seconds=0", *extra],
                              capture_output=True, text=True, env=environment, cwd=self.base)

    def intersight_calls(self):
        return [json.loads(line) for line in (self.base / "intersight.log").read_text().splitlines()]

    def test_the_whole_role_claims_an_unclaimed_server_and_assigns_its_resource_group(self):
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-1000:])
        calls = self.intersight_calls()
        claim = next(call for call in calls if call["path"] == "/asset/DeviceClaims")
        self.assertEqual(claim["body"], {"SecurityToken": "CLAIM-CODE-1", "SerialNumber": "FCH1234ABCD"})
        selectors = [call["body"]["Selectors"] for call in calls if call["path"] == "/resource/Groups" and call["body"]]
        self.assertIn("reg-claimed", json.dumps(selectors))
        logins = [item for item in FakeCIMC.log if item[0] == "login"]
        logouts = [item for item in FakeCIMC.log if item[0] == "logout"]
        self.assertEqual(len(logins), len(logouts))
        self.assertGreaterEqual(len(logins), 2)
        self.assertTrue(all(item[1] for item in logins + logouts))
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        self.assertNotIn("CLAIM-CODE-1", result.stdout + result.stderr)

    def test_the_whole_role_does_not_claim_a_server_that_is_already_claimed_by_the_account(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], AccountOwnershipState="Claimed", AccountOwnershipName="acct",
                                        DeviceRegistrationMoid="reg-existing")]
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertNotIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])
        self.assertIn("reg-existing", json.dumps(self.intersight_calls()))

    def test_a_server_that_reports_ntp_not_configured_gets_ntp_and_is_then_claimed(self):
        FakeCIMC.needs = "ntp"
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-1000:])
        patches = [item for item in FakeCIMC.redfish if item[0] == "patch"]
        self.assertEqual(patches, [("patch", "/redfish/v1/Managers/CIMC/NetworkProtocol",
                                    {"NTP": {"ProtocolEnabled": True, "NTPServers": ["10.1.1.1", "10.1.1.2"]}})])
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        logins = [item for item in FakeCIMC.log if item[0] == "login"]
        self.assertEqual(len(logins), len([item for item in FakeCIMC.log if item[0] == "logout"]))

    def test_a_server_that_reports_a_dns_problem_gets_dns_and_is_then_claimed(self):
        FakeCIMC.needs = "dns"
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        patches = [item for item in FakeCIMC.redfish if item[0] == "patch"]
        self.assertEqual(patches, [("patch", "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0",
                                    {"StaticNameServers": ["10.2.2.1", "10.2.2.2"]})])
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_a_connected_server_is_left_exactly_as_it_is(self):
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual(FakeCIMC.redfish, [])
        self.assertNotIn("put", [item[0] for item in FakeCIMC.log])

    def test_a_disabled_device_connector_is_enabled_first(self):
        FakeCIMC.admin_state = False
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn(("put", "/connector/Systems", {"AdminState": True}), FakeCIMC.log)
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_a_refused_ntp_change_is_reported_with_the_reason_and_nothing_is_claimed(self):
        FakeCIMC.needs = "ntp"
        FakeCIMC.ntp_status = 400
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rejected the NTP change with HTTP 400", result.stdout)
        self.assertIn("NTP server list is invalid", result.stdout)
        self.assertNotIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])
        self.assertEqual(FakeCIMC.log[-1], ("logout", True))

    def test_missing_ntp_servers_are_reported_instead_of_guessing(self):
        FakeCIMC.needs = "ntp"
        result = self.run_role(aipod={"dns_servers": ["10.2.2.1"]})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no NTP servers are set in", result.stdout)
        self.assertEqual([item for item in FakeCIMC.redfish if item[0] == "patch"], [])

    def test_a_state_the_controller_cannot_fix_is_not_touched(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], ConnectionState="Intersight Unreachable")]
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not ready to be claimed", result.stdout)
        self.assertIn("Intersight Unreachable", result.stdout)
        self.assertEqual(FakeCIMC.redfish, [])

    def test_the_whole_role_refuses_a_server_claimed_by_another_account(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], AccountOwnershipState="Claimed", AccountOwnershipName="someone-else",
                                        DeviceRegistrationMoid="reg-other")]
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already claimed by a different Intersight account", result.stdout)
        self.assertNotIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_the_whole_role_stops_before_claiming_when_the_connector_is_not_connected(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], ConnectionState="Not Connected")]
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not ready to be claimed", result.stdout)
        self.assertNotIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])


if __name__ == "__main__":
    unittest.main()
