import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.module_utils.shared.lib.redfish import Redfish


class RedfishProxyTests(unittest.TestCase):
    def test_device_calls_ignore_proxy_environment_variables(self):
        with patch.dict(os.environ, {"https_proxy": "http://proxy.example.com:3128", "HTTPS_PROXY": "http://proxy.example.com:3128"}):
            client = Redfish("10.220.10.14", "admin", "secret")
            self.assertFalse(client.session.trust_env)
            self.assertEqual(client.session.get_adapter("https://10.220.10.14/").__class__.__name__, "HTTPAdapter")
            self.assertEqual(client.session.merge_environment_settings("https://10.220.10.14/", {}, None, False, None)["proxies"], {})


if __name__ == "__main__":
    unittest.main()
