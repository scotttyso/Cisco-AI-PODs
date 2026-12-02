"""Local UI accounts with roles, plus corporate OIDC sign-in settings.

``users.json`` keeps the original ``{username: password hash}`` layout readable: a bare hash is an administrator.
Accounts are written as ``{"password": hash, "role": role, "auth_version": n}``; ``auth_version`` changes whenever
a password or role changes so signed-in sessions of that account must authenticate again.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .oidc import validate_oidc_config

MIN_PASSWORD = 12
ROLES = ("admin", "operator")
USERNAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
ITERATIONS = 600000
FALLBACK_HASH = f"pbkdf2_sha256${ITERATIONS}${'00' * 16}${'00' * 32}"
DEFAULT_OIDC = {"enabled": False, "issuer": "", "client_id": "", "admin_groups": [], "operator_groups": []}


def password_hash(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest}"


def password_matches(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, AttributeError):
        return False


def _checked_hash(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"The password must contain at least {MIN_PASSWORD} characters")
    return password_hash(password)


def _write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class AccountStore:
    def __init__(self, users_file: Path, oidc_file: Path, key_file: Path):
        self.users_file, self.oidc_file, self.key_file = Path(users_file), Path(oidc_file), Path(key_file)
        self._lock = threading.RLock()

    @staticmethod
    def _read(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _record(raw) -> dict | None:
        if isinstance(raw, str):
            return {"password": raw, "role": "admin", "auth_version": 0}
        if isinstance(raw, dict) and isinstance(raw.get("password"), str):
            version = raw.get("auth_version", 0)
            return {**raw, "role": raw["role"] if raw.get("role") in ROLES else "operator",
                    "auth_version": version if isinstance(version, int) else 0}
        return None

    def _users(self) -> dict[str, dict]:
        records = ((name, self._record(raw)) for name, raw in self._read(self.users_file).items())
        return {name: record for name, record in records if record}

    def _save_users(self, users: dict[str, dict]) -> None:
        _write_private(self.users_file, json.dumps(users, indent=2))

    @staticmethod
    def _require_admin(users: dict[str, dict], actor: str) -> None:
        if users.get(actor, {}).get("role") != "admin":
            raise ValueError("Administrator access is required to manage users")

    def has_users(self) -> bool:
        return bool(self._users())

    def user(self, username: str) -> dict:
        record = self._users().get(username)
        return {"username": username, "role": record["role"], "auth_version": record["auth_version"]} if record else {}

    def users(self, actor: str) -> list[dict]:
        users = self._users()
        self._require_admin(users, actor)
        return [{"username": name, "role": record["role"], "sign_in": "Corporate" if record.get("oidc") else "Local"}
                for name, record in sorted(users.items())]

    def add_user(self, username: str, password: str, role: str | None = None) -> None:
        """Create or replace an account's password (used by --create-user); an existing account keeps its role."""
        username = username.strip()
        if not USERNAME.fullmatch(username) or role not in (None, *ROLES):
            raise ValueError("Username must contain only letters, numbers, underscores or hyphens")
        encoded = _checked_hash(password)
        with self._lock:
            users = self._users()
            previous = users.get(username)
            users[username] = {"password": encoded, "role": role or (previous["role"] if previous else "admin"),
                               "auth_version": previous["auth_version"] + 1 if previous else 0}
            self._save_users(users)

    def create_user(self, actor: str, username: str, password: str, role: str = "operator") -> None:
        username = username.strip()
        if not USERNAME.fullmatch(username) or role not in ROLES:
            raise ValueError("Use 1-64 letters, numbers, underscores or hyphens for the username and choose a role")
        encoded = _checked_hash(password)
        with self._lock:
            users = self._users()
            self._require_admin(users, actor)
            if username in users:
                raise ValueError("That username already exists")
            users[username] = {"password": encoded, "role": role, "auth_version": 0}
            self._save_users(users)

    def change_password(self, username: str, current: str, new: str, confirmation: str) -> int:
        if len(new) < MIN_PASSWORD:
            raise ValueError(f"The new password must contain at least {MIN_PASSWORD} characters")
        if new != confirmation:
            raise ValueError("New passwords do not match")
        with self._lock:
            users = self._users()
            record = users.get(username)
            if not record or not password_matches(current, record["password"]):
                raise ValueError("Current password is incorrect")
            if password_matches(new, record["password"]):
                raise ValueError("Choose a different password")
            record["password"] = password_hash(new)
            record["auth_version"] += 1
            self._save_users(users)
            return record["auth_version"]

    def reset_password(self, actor: str, username: str, new: str, confirmation: str) -> int:
        if len(new) < MIN_PASSWORD:
            raise ValueError(f"The new password must contain at least {MIN_PASSWORD} characters")
        with self._lock:
            users = self._users()
            self._require_admin(users, actor)
            if username == actor:
                raise ValueError("Use Change password to change your own password")
            record = users.get(username)
            if not record:
                raise ValueError("That user account does not exist")
            if record.get("oidc"):
                raise ValueError("Corporate passwords must be changed through the identity provider")
            if new != confirmation:
                raise ValueError("New passwords do not match")
            if password_matches(new, record["password"]):
                raise ValueError("Choose a different password")
            record["password"] = password_hash(new)
            record["auth_version"] += 1
            self._save_users(users)
            return record["auth_version"]

    def login_account(self, username: str, password: str) -> dict:
        record = self._users().get(username)
        matches = password_matches(password, record["password"] if record else FALLBACK_HASH)
        if not (record and matches) or record.get("oidc"):
            return {}
        return {"username": username, "role": record["role"], "auth_version": record["auth_version"]}

    def _cipher(self) -> Fernet:
        with self._lock:
            if not self.key_file.is_file():
                _write_private(self.key_file, Fernet.generate_key().decode("ascii"))
            return Fernet(self.key_file.read_text(encoding="ascii").strip().encode())

    def oidc_settings(self) -> dict:
        data = self._read(self.oidc_file)
        config = {**DEFAULT_OIDC, **(data.get("config") if isinstance(data.get("config"), dict) else {})}
        return {**config, "client_secret_saved": bool(data.get("secret"))}

    def save_oidc_settings(self, actor: str, issuer: str, client_id: str, client_secret: str,
                           admin_groups: str, operator_groups: str, enabled: bool) -> dict:
        config = validate_oidc_config(issuer, client_id, admin_groups, operator_groups, enabled)
        if len(client_secret) > 4096:
            raise ValueError("OIDC client secret is too long")
        with self._lock:
            self._require_admin(self._users(), actor)
            data = self._read(self.oidc_file)
            if config["enabled"] and not client_secret and not data.get("secret"):
                raise ValueError("Enter the OIDC client secret before enabling corporate sign-in")
            if client_secret:
                data["secret"] = self._cipher().encrypt(client_secret.encode()).decode("ascii")
            data["config"] = config
            _write_private(self.oidc_file, json.dumps(data, indent=2))
            return {**config, "client_secret_saved": bool(data.get("secret"))}

    def oidc_client_secret(self) -> str:
        token = self._read(self.oidc_file).get("secret")
        if not token:
            return ""
        try:
            return self._cipher().decrypt(token.encode()).decode()
        except InvalidToken as error:
            raise ValueError("Unable to decrypt the saved client secret; enter it again") from error

    def login_oidc(self, issuer: str, subject: str, preferred_username: str, display_name: str, role: str) -> dict:
        if not issuer or not subject or role not in ROLES:
            raise ValueError("OIDC identity is missing required claims")
        issuer = issuer.rstrip("/")
        preferred_username = preferred_username.strip()[:128]
        display_name = display_name.strip()[:128] or preferred_username
        identity_hash = hashlib.sha256(f"{issuer}\0{subject}".encode()).hexdigest()[:24]
        with self._lock:
            users = self._users()
            linked = next((name for name, record in users.items()
                           if record.get("oidc") == {"issuer": issuer, "subject": subject}), None)
            if linked:
                record = users[linked]
                if record["role"] != role:
                    record["role"] = role
                    record["auth_version"] += 1
                username = linked
            else:
                username = preferred_username
                if not username or username in users or any(ord(character) < 32 for character in username):
                    username = "oidc-" + identity_hash
                record = users[username] = {"password": password_hash(secrets.token_urlsafe(48)), "role": role,
                                            "auth_version": 0, "oidc": {"issuer": issuer, "subject": subject}}
            record["display_name"] = display_name
            self._save_users(users)
            return {"username": username, "role": record["role"], "auth_version": record["auth_version"],
                    "display_name": display_name}
