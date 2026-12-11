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
    establishing: int = 0  # Systems reads that report "Establishing Connection" before the connector is Connected
    ntp_configured = True
    ntp_current: list = ["10.1.1.1", "10.1.1.2"]
    dns_configured = True
    redfish_enabled = True
    proxy: dict = {"ProxyType": "Disabled", "ProxyHost": "", "ProxyPort": 0, "ProxyUsername": ""}
    proxy_puts: list = []
    needs_retry = True  # after a change the connector stays Not Connected until Retry Connection
    retried = False
    web_sessions = 0  # web GUI sessions that were opened and not logged out
    rf_sessions: set = set()  # Redfish session tokens that are open
    rf_session_support = True
    logout_works = True

    def ntp_state(self):
        broken = (FakeCIMC.needs == "ntp" or not FakeCIMC.ntp_configured) and "ntp" not in FakeCIMC.fixed
        return {"ProtocolEnabled": False, "NTPServers": []} if broken else {
            "ProtocolEnabled": True, "NTPServers": FakeCIMC.ntp_current}

    def dns_state(self):
        broken = (FakeCIMC.needs == "dns" or not FakeCIMC.dns_configured) and "dns" not in FakeCIMC.fixed
        return {"StaticNameServers": [], "NameServers": []} if broken else {
            "StaticNameServers": ["10.2.2.1"], "NameServers": ["10.2.2.2"]}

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
        if self.headers.get("Authorization") == f"Basic {token}":
            FakeCIMC.log.append(("redfish-basic",))
            return True
        return self.headers.get("X-Auth-Token") in FakeCIMC.rf_sessions

    def web_session_ok(self):
        return COOKIE in self.headers.get("Cookie", "") and FakeCIMC.web_sessions > 0

    def connection_state(self, payload):
        changed = FakeCIMC.fixed or FakeCIMC.proxy_puts
        if FakeCIMC.needs_retry and changed and not FakeCIMC.retried:
            return "Not Connected"
        if FakeCIMC.establishing > 0:
            FakeCIMC.establishing -= 1
            return "Establishing Connection"
        if FakeCIMC.needs == "ntp" and "ntp" not in FakeCIMC.fixed:
            return "NTP Not Configured"
        if FakeCIMC.needs == "dns" and "dns" not in FakeCIMC.fixed:
            return "DNS Misconfigured"
        return payload["ConnectionState"]

    def do_POST(self):
        raw = self.body()
        form = {key: values[0] for key, values in parse_qs(raw).items()}
        if self.path == "/data/login":
            ok = (self.headers.get("Referer", "").endswith("/uiconnector/index.html")
                  and form.get("user") == "admin" and form.get("password")
                  and decrypt("admin", form["password"]) == PASSWORD)
            FakeCIMC.log.append(("login", bool(ok)))
            if ok:
                FakeCIMC.web_sessions += 1
                return self.reply(200, f"<loginRes><sidValue>{SID}</sidValue></loginRes>".encode(),
                                  [("Set-Cookie", f"sessionCookie={COOKIE}; Path=/")])
            return self.reply(200, b"<loginRes errorCode='1'/>")
        if self.path == "/connector/Connect":
            return self.do_POST_connect()
        if self.path == "/data/logout":
            valid = form.get("sessionID") == SID and COOKIE in self.headers.get("Cookie", "")
            FakeCIMC.log.append(("logout", valid))
            if valid and FakeCIMC.logout_works:
                FakeCIMC.web_sessions = max(0, FakeCIMC.web_sessions - 1)
            return self.reply(200 if FakeCIMC.logout_works else 500, b"<logoutRes/>")
        if self.path == "/redfish/v1/SessionService/Sessions":
            if not FakeCIMC.rf_session_support:
                return self.reply(404)
            credentials = json.loads(raw or "{}")
            if (credentials.get("UserName"), credentials.get("Password")) != ("admin", PASSWORD):
                return self.reply(401)
            token = f"rf-token-{len(FakeCIMC.log)}"
            FakeCIMC.rf_sessions.add(token)
            FakeCIMC.log.append(("redfish-login",))
            return self.reply(201, b"{}", [("X-Auth-Token", token),
                                           ("Location", f"/redfish/v1/SessionService/Sessions/{token}")])
        self.reply(404)

    def do_POST_connect(self):
        if self.path == "/connector/Connect" and self.web_session_ok():
            FakeCIMC.log.append(("connect-retry",))
            FakeCIMC.retried = True
            return self.reply(204)
        return self.reply(401)

    def do_PUT(self):
        data = json.loads(self.body() or "{}")
        if self.path == "/connector/Systems" and self.web_session_ok():
            FakeCIMC.log.append(("put", self.path, data))
            FakeCIMC.admin_state = bool(data.get("AdminState"))
            return self.reply(200, b"{}")
        if self.path == "/connector/HttpProxies" and self.web_session_ok():
            FakeCIMC.log.append(("proxy-put",))
            FakeCIMC.proxy_puts.append(data)
            FakeCIMC.proxy = {key: data.get(key) for key in ("ProxyType", "ProxyHost", "ProxyPort", "ProxyUsername")}
            return self.reply(200, b"{}")
        self.reply(401)

    def do_DELETE(self):
        token = self.path.rsplit("/", 1)[-1]
        if self.path.startswith("/redfish/v1/SessionService/Sessions/") and token in FakeCIMC.rf_sessions \
                and self.headers.get("X-Auth-Token") == token:
            FakeCIMC.rf_sessions.discard(token)
            FakeCIMC.log.append(("redfish-logout",))
            return self.reply(204)
        self.reply(401)

    def do_PATCH(self):
        data = json.loads(self.body() or "{}")
        if not self.basic_ok():
            return self.reply(401)
        if not self.headers.get("If-Match"):
            return self.json_reply({"error": {"message": "If-Match is required"}}, 412)
        FakeCIMC.redfish.append(("patch", self.path, data))
        FakeCIMC.log.append(("redfish-patch", self.path))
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
            if not FakeCIMC.redfish_enabled:
                return self.reply(404)
            resources = {
                "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/CIMC"}]},
                "/redfish/v1/Managers/CIMC": {"NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/CIMC/NetworkProtocol"},
                                              "EthernetInterfaces": {"@odata.id": "/redfish/v1/Managers/CIMC/EthernetInterfaces"}},
                "/redfish/v1/Managers/CIMC/NetworkProtocol": {"NTP": self.ntp_state()},
                "/redfish/v1/Managers/CIMC/EthernetInterfaces": {"Members": [
                    {"@odata.id": "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0"}]},
                "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0": self.dns_state(),
            }
            if self.path in resources:
                return self.json_reply(resources[self.path], headers=etag)
            return self.reply(404)
        if not self.web_session_ok():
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
        if self.path == "/connector/HttpProxies":
            return self.reply(200, json.dumps([FakeCIMC.proxy]).encode())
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
        FakeCIMC.claimed_marker = None
        FakeCIMC.needs_retry = True
        FakeCIMC.retried = False
        FakeCIMC.establishing = 0
        FakeCIMC.ntp_configured = True
        FakeCIMC.ntp_current = ["10.1.1.1", "10.1.1.2"]
        FakeCIMC.dns_configured = True
        FakeCIMC.redfish_enabled = True
        FakeCIMC.proxy = {"ProxyType": "Disabled", "ProxyHost": "", "ProxyPort": 0, "ProxyUsername": ""}
        FakeCIMC.proxy_puts = []
        FakeCIMC.web_sessions = 0
        FakeCIMC.rf_sessions = set()
        FakeCIMC.rf_session_support = True
        FakeCIMC.logout_works = True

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
                              capture_output=True, text=True, env=environment, cwd=self.base, check=False)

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

    def run_role(self, extra=(), aipod=None, variables=None):
        (self.base / "intersight.log").unlink(missing_ok=True)
        marker = self.base / "claimed"
        marker.unlink(missing_ok=True)
        FakeCIMC.claimed_marker = marker
        inventory = self.base / "inventory.yml"
        extra_variables = "".join(f"    {name}: {json.dumps(value)}\n" for name, value in (variables or {}).items())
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
{extra_variables}  children:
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
                              capture_output=True, text=True, env=environment, cwd=self.base, check=False)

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
        self.assertIn(("connect-retry",), FakeCIMC.log)
        self.assertLess(FakeCIMC.log.index(("redfish-patch", "/redfish/v1/Managers/CIMC/NetworkProtocol")),
                        FakeCIMC.log.index(("connect-retry",)))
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

    def test_a_connected_server_that_already_matches_is_checked_but_left_exactly_as_it_is(self):
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        reads = [item[1] for item in FakeCIMC.redfish if item[0] == "get"]
        self.assertIn("/redfish/v1/Managers/CIMC/NetworkProtocol", reads)
        self.assertIn("/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0", reads)
        self.assertEqual([item for item in FakeCIMC.redfish if item[0] == "patch"], [])
        self.assertNotIn("put", [item[0] for item in FakeCIMC.log])
        self.assertNotIn("proxy-put", [item[0] for item in FakeCIMC.log])
        self.assertNotIn(("connect-retry",), FakeCIMC.log)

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
        self.assertEqual([item for item in FakeCIMC.log if item[0] == "redfish-patch"],
                         [("redfish-patch", "/redfish/v1/Managers/CIMC/NetworkProtocol")])
        self.assertEqual((FakeCIMC.web_sessions, FakeCIMC.rf_sessions), (0, set()))

    def test_missing_ntp_servers_are_reported_instead_of_guessing(self):
        FakeCIMC.needs = "ntp"
        result = self.run_role(aipod={"dns_servers": ["10.2.2.1"]})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no NTP servers are set in", result.stdout)
        self.assertEqual([item for item in FakeCIMC.redfish if item[0] == "patch"], [])

    def test_a_server_that_is_still_establishing_its_connection_is_waited_for_and_not_modified(self):
        FakeCIMC.establishing = 4
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual([item for item in FakeCIMC.redfish if item[0] == "patch"], [])
        self.assertNotIn("put", [item[0] for item in FakeCIMC.log])
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_a_connection_that_never_establishes_reports_how_long_it_was_waited_for(self):
        FakeCIMC.establishing = 1000
        result = self.run_role(extra=("-e", "cimc_connector_connect_retries=3"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not ready to be claimed", result.stdout)
        self.assertIn("After 3 checks", result.stdout)
        self.assertIn("still reported 'Establishing Connection'", result.stdout)
        self.assertNotIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_ntp_and_dns_are_corrected_before_the_device_connector_is_looked_at(self):
        # The connector reports Connected, so only the always-run check can notice that the CIMC differs.
        FakeCIMC.ntp_configured = False
        FakeCIMC.dns_configured = False
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        patches = [item for item in FakeCIMC.log if item[0] == "redfish-patch"]
        self.assertEqual([item[1] for item in patches], ["/redfish/v1/Managers/CIMC/NetworkProtocol",
                                                         "/redfish/v1/Managers/CIMC/EthernetInterfaces/eth0"])
        self.assertLess(FakeCIMC.log.index(patches[-1]), FakeCIMC.log.index(("login", True)))
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_extra_servers_already_on_the_cimc_do_not_cause_a_change(self):
        FakeCIMC.ntp_current = ["10.9.9.9", "10.1.1.2", "10.1.1.1"]
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual([item for item in FakeCIMC.log if item[0] == "redfish-patch"], [])

    def test_services_missing_from_the_shared_services_are_not_checked(self):
        result = self.run_role(aipod={"dns_servers": ["10.2.2.1"]})
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        reads = [item[1] for item in FakeCIMC.redfish if item[0] == "get"]
        self.assertNotIn("/redfish/v1/Managers/CIMC/NetworkProtocol", reads)

    def test_a_cimc_with_redfish_disabled_is_still_claimed_when_it_is_connected(self):
        FakeCIMC.redfish_enabled = False
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_a_cimc_with_redfish_disabled_that_needs_ntp_says_so(self):
        FakeCIMC.redfish_enabled = False
        FakeCIMC.needs = "ntp"
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("answered the Redfish managers request with HTTP 404", result.stdout)

    PROXY = {"host": "proxy.example.com", "port": 3128, "username": "svc", "password_ref": 1}

    def proxy_aipod(self):
        return {"ntp_servers": ["10.1.1.1", "10.1.1.2"], "dns_servers": ["10.2.2.1"], "proxy": self.PROXY}

    def test_the_connector_proxy_is_left_alone_unless_the_option_is_on(self):
        result = self.run_role(aipod=self.proxy_aipod())
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertNotIn("/connector/HttpProxies", [item[1] for item in FakeCIMC.log if item[0] == "get"])
        self.assertEqual(FakeCIMC.proxy_puts, [])

    def test_the_connector_proxy_is_set_from_the_shared_services_when_the_option_is_on(self):
        result = self.run_role(aipod=self.proxy_aipod(), variables={
            "cimc_connector_set_proxy": True, "openshift": {"proxy_password_1": "Proxy-Pass-Value"}})
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual(FakeCIMC.proxy_puts, [{"ProxyHost": "proxy.example.com", "ProxyPort": 3128, "ProxyType": "Manual",
                                                "ProxyUsername": "svc", "ProxyPassword": "Proxy-Pass-Value"}])
        self.assertNotIn("Proxy-Pass-Value", result.stdout + result.stderr)
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_a_retry_connection_request_that_is_refused_does_not_stop_the_claim_and_is_reported(self):
        FakeCIMC.needs = "ntp"
        FakeCIMC.needs_retry = False
        result = self.run_role(extra=("-e", "cimc_connector_retry_method=GET"))
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertNotIn(("connect-retry",), FakeCIMC.log)
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_the_connection_is_retried_after_the_connector_proxy_is_set(self):
        result = self.run_role(aipod=self.proxy_aipod(), variables={"cimc_connector_set_proxy": True})
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertLess(FakeCIMC.log.index(("proxy-put",)), FakeCIMC.log.index(("connect-retry",)))
        self.assertIn("/asset/DeviceClaims", [call["path"] for call in self.intersight_calls()])

    def test_a_connector_proxy_that_already_matches_is_not_rewritten(self):
        FakeCIMC.proxy = {"ProxyType": "Manual", "ProxyHost": "proxy.example.com", "ProxyPort": 3128, "ProxyUsername": "svc"}
        result = self.run_role(aipod=self.proxy_aipod(), variables={"cimc_connector_set_proxy": True})
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn("/connector/HttpProxies", [item[1] for item in FakeCIMC.log if item[0] == "get"])
        self.assertEqual(FakeCIMC.proxy_puts, [])

    def test_the_option_does_nothing_when_the_shared_services_have_no_proxy(self):
        result = self.run_role(variables={"cimc_connector_set_proxy": True})
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual(FakeCIMC.proxy_puts, [])

    def test_a_state_the_controller_cannot_fix_is_not_touched(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], ConnectionState="Intersight Unreachable")]
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not ready to be claimed", result.stdout)
        self.assertIn("Intersight Unreachable", result.stdout)
        self.assertEqual([item for item in FakeCIMC.redfish if item[0] == "patch"], [])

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

    def test_no_session_is_left_open_after_a_claim_that_changes_ntp_and_dns(self):
        FakeCIMC.ntp_configured = False
        FakeCIMC.dns_configured = False
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertEqual((FakeCIMC.web_sessions, FakeCIMC.rf_sessions), (0, set()))
        self.assertEqual(len([item for item in FakeCIMC.log if item[0] == "redfish-login"]),
                         len([item for item in FakeCIMC.log if item[0] == "redfish-logout"]))
        self.assertNotIn(("redfish-basic",), FakeCIMC.log)
        self.assertNotIn("WARNING", result.stdout)
        self.assertNotIn("rf-token", result.stdout + result.stderr)

    def test_no_session_is_left_open_when_the_claim_fails_after_login(self):
        FakeCIMC.system_payload = [dict(UNCLAIMED[0], ConnectionState="Not Connected")]
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((FakeCIMC.web_sessions, FakeCIMC.rf_sessions), (0, set()))

    def test_no_session_is_left_open_when_a_redfish_change_is_refused(self):
        FakeCIMC.needs = "ntp"
        FakeCIMC.ntp_status = 400
        result = self.run_role()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((FakeCIMC.web_sessions, FakeCIMC.rf_sessions), (0, set()))

    def test_redfish_falls_back_to_basic_authentication_when_sessions_are_not_offered(self):
        FakeCIMC.rf_session_support = False
        FakeCIMC.ntp_configured = False
        result = self.run_role()
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn(("redfish-basic",), FakeCIMC.log)
        self.assertEqual(FakeCIMC.web_sessions, 0)

    def test_a_logout_the_cimc_refuses_is_reported_by_name_and_does_not_fail_the_run(self):
        FakeCIMC.logout_works = False
        result = self.run_play(tasks=("read_connector",))
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("WARNING: the web GUI session of c245-1", result.stdout)
        self.assertIn("logout returned HTTP 500 and the session still answers", result.stdout)
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        self.assertNotIn(COOKIE, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
