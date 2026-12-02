"""Calls to CIMC, BMC and fabric interconnect addresses must never go through the appliance proxy.

Management addresses are on a network the proxy cannot reach, and Python's NO_PROXY handling cannot match network
ranges, so every ``uri`` task in the device-facing roles sets ``use_proxy: false``. The Intersight API tasks use the
``cisco.intersight`` modules instead and keep the proxy.
"""

import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
ROLES = (
    "05-mgmt-nodes-ucs/automation/roles/mgmt_nodes_ucs/tasks",
    "05-mgmt-nodes-ucs/automation/roles/cimc_claim/tasks",
    "06-workload-nodes-ucs/automation/roles/workload_nodes_ucs/tasks",
)


def uri_tasks(node):
    if isinstance(node, list):
        for item in node:
            yield from uri_tasks(item)
    elif isinstance(node, dict):
        if "ansible.builtin.uri" in node:
            yield node
        for key in ("block", "rescue", "always"):
            yield from uri_tasks(node.get(key) or [])


class DeviceCallsBypassProxyTests(unittest.TestCase):
    def test_every_device_uri_task_disables_the_proxy(self):
        missing, total = [], 0
        for role in ROLES:
            for path in sorted((REPO / role).glob("*.yml")):
                for task in uri_tasks(yaml.safe_load(path.read_text(encoding="utf-8"))):
                    total += 1
                    if task["ansible.builtin.uri"].get("use_proxy") is not False:
                        missing.append(f"{path.relative_to(REPO)}: {task.get('name')}")
        self.assertGreater(total, 50)
        self.assertEqual(missing, [], "uri tasks that would use the proxy for a device address")


if __name__ == "__main__":
    unittest.main()
