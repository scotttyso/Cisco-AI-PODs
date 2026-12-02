import json
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from aipod_webui.accounts import AccountStore, password_hash, password_matches
from aipod_webui.oidc import OIDCLoginError, role_from_claims, validate_oidc_config

SECRET = "oidc-client-secret-value"


class AccountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = AccountStore(self.root / "users.json", self.root / "oidc.json", self.root / ".oidc-key")

    def legacy_file(self):
        users = {"admin": password_hash("admin-password-123"), "other": password_hash("other-password-123")}
        self.store.users_file.write_text(json.dumps(users))
        return users

    def test_legacy_users_file_accounts_are_administrators(self):
        self.legacy_file()
        self.assertEqual(self.store.user("admin"), {"username": "admin", "role": "admin", "auth_version": 0})
        self.assertTrue(self.store.login_account("admin", "admin-password-123"))
        self.assertFalse(self.store.login_account("admin", "wrong"))
        self.assertFalse(self.store.login_account("missing", "admin-password-123"))

    def test_password_change_validates_and_invalidates_sessions(self):
        users = self.legacy_file()
        for current, new, confirmation in (("wrong", "replacement-password-123", "replacement-password-123"),
                                           ("admin-password-123", "short", "short"),
                                           ("admin-password-123", "replacement-password-123", "mismatch"),
                                           ("admin-password-123", "admin-password-123", "admin-password-123")):
            with self.assertRaises(ValueError):
                self.store.change_password("admin", current, new, confirmation)
            self.assertEqual(json.loads(self.store.users_file.read_text()), users)
        version = self.store.change_password("admin", "admin-password-123", "replacement-password-123",
                                             "replacement-password-123")
        self.assertEqual(version, self.store.user("admin")["auth_version"])
        self.assertEqual(version, 1)
        self.assertFalse(self.store.login_account("admin", "admin-password-123"))
        self.assertTrue(self.store.login_account("admin", "replacement-password-123"))
        self.assertTrue(self.store.login_account("other", "other-password-123"))
        self.assertEqual(self.store.users_file.stat().st_mode & 0o777, 0o600)

    def test_only_administrators_manage_users(self):
        self.legacy_file()
        self.store.create_user("admin", "operator1", "operator-password-123", "operator")
        self.assertEqual({row["username"]: row["role"] for row in self.store.users("admin")},
                         {"admin": "admin", "operator1": "operator", "other": "admin"})
        for call in (lambda: self.store.users("operator1"),
                     lambda: self.store.create_user("operator1", "third", "third-password-1234", "operator"),
                     lambda: self.store.reset_password("operator1", "admin", "replacement-password-123",
                                                       "replacement-password-123")):
            with self.assertRaises(ValueError):
                call()
        for username, password, role in (("operator1", "another-password-123", "operator"),
                                         ("bad name", "another-password-123", "operator"),
                                         ("fresh", "short", "operator"), ("fresh", "another-password-123", "root")):
            with self.assertRaises(ValueError):
                self.store.create_user("admin", username, password, role)

    def test_admin_reset_ends_the_target_sessions(self):
        self.legacy_file()
        before = self.store.user("other")["auth_version"]
        with self.assertRaises(ValueError):
            self.store.reset_password("admin", "admin", "replacement-password-123", "replacement-password-123")
        with self.assertRaises(ValueError):
            self.store.reset_password("admin", "other", "replacement-password-123", "mismatch")
        self.store.reset_password("admin", "other", "replacement-password-123", "replacement-password-123")
        self.assertEqual(self.store.user("other")["auth_version"], before + 1)
        self.assertTrue(self.store.login_account("other", "replacement-password-123"))

    def test_add_user_keeps_an_existing_role(self):
        self.store.add_user("first", "first-password-1234")
        self.store.create_user("first", "operator1", "operator-password-123", "operator")
        self.store.add_user("operator1", "reset-password-1234")
        self.assertEqual(self.store.user("operator1")["role"], "operator")
        self.assertEqual(self.store.user("operator1")["auth_version"], 1)
        with self.assertRaises(ValueError):
            self.store.add_user("first", "short")

    def test_oidc_settings_encrypt_the_client_secret(self):
        self.legacy_file()
        issuer = "https://login.example.com/tenant/v2.0"
        with self.assertRaises(ValueError):
            self.store.save_oidc_settings("admin", issuer, "client", "", "group-a", "", True)
        with self.assertRaises(ValueError):
            self.store.save_oidc_settings("other-user", issuer, "client", SECRET, "group-a", "", True)
        saved = self.store.save_oidc_settings("admin", issuer + "/", "client", SECRET, "group-a, group-b", "group-c", True)
        self.assertEqual(saved["admin_groups"], ["group-a", "group-b"])
        self.assertNotIn(SECRET, self.store.oidc_file.read_text())
        self.assertEqual(self.store.oidc_client_secret(), SECRET)
        self.store.save_oidc_settings("admin", issuer, "client", "", "group-a", "", False)
        self.assertEqual(self.store.oidc_client_secret(), SECRET)
        self.assertFalse(self.store.oidc_settings()["enabled"])
        self.assertTrue(self.store.oidc_settings()["client_secret_saved"])
        self.assertEqual(self.store.key_file.stat().st_mode & 0o777, 0o600)

    def test_oidc_login_links_identities_and_tracks_role_changes(self):
        self.legacy_file()
        issuer, subject = "https://login.example.com/tenant/v2.0", "subject-1"
        account = self.store.login_oidc(issuer, subject, "admin", "Corporate Admin", "operator")
        self.assertTrue(account["username"].startswith("oidc-"))
        self.assertEqual(self.store.user("admin")["role"], "admin")
        self.assertFalse(self.store.login_account(account["username"], "anything-goes-123"))
        again = self.store.login_oidc(issuer, subject, "renamed", "Corporate Admin", "admin")
        self.assertEqual(again["username"], account["username"])
        self.assertEqual(again["role"], "admin")
        self.assertEqual(again["auth_version"], account["auth_version"] + 1)
        self.assertEqual(self.store.login_oidc(issuer, "subject-2", "alice", "Alice", "operator")["username"], "alice")
        with self.assertRaises(ValueError):
            self.store.reset_password("admin", "alice", "replacement-password-123", "replacement-password-123")

    def test_oidc_group_mapping(self):
        config = validate_oidc_config("https://login.example.com/t/v2.0", "client", "admin-group", "operator-group")
        self.assertEqual(role_from_claims({"groups": ["operator-group"]}, config), "operator")
        self.assertEqual(role_from_claims({"groups": ["operator-group", "admin-group"]}, config), "admin")
        for claims in ({"groups": ["other"]}, {}, {"groups": "admin-group"}, {"hasgroups": True, "groups": ["admin-group"]}):
            with self.assertRaises(OIDCLoginError):
                role_from_claims(claims, config)
        for issuer in ("http://login.example.com", "https://user:pw@login.example.com", "https://login.example.com?x=1"):
            with self.assertRaises(ValueError):
                validate_oidc_config(issuer, "client", "admin-group", "")
        self.assertTrue(password_matches("x" * 12, password_hash("x" * 12)))


if __name__ == "__main__":
    unittest.main()
