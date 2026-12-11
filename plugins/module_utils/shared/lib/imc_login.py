"""Login to the web GUI of a Cisco C-Series standalone server (CIMC).

The CIMC Device Connector API (/connector/Systems, /connector/DeviceIdentifiers, /connector/SecurityTokens) of a
C-Series server does not accept basic authentication or a Redfish session token. It accepts the ``sessionCookie`` that
the web GUI receives from ``POST /data/login``, where the password is sent encrypted (AES-256-CBC in the OpenSSL
``Salted__`` format) with a passphrase derived from the user name. This module builds that login request and reads
its response; it performs no network access.
"""

from __future__ import annotations
from __future__ import (absolute_import, division, print_function)

__metaclass__ = type

import base64
import hashlib
import os
import re
from urllib.parse import quote_plus

try:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:  # imported by the filter plugin loader, which runs without the Python requirements
    padding = Cipher = algorithms = modes = None

HASH_SEED = 0x9DC5
MAX_USERNAME_BYTES = 16
LOGIN_PATH = "/data/login"
LOGOUT_PATH = "/data/logout"
UI_PATH = "/uiconnector/index.html"
SID_PATTERN = re.compile(r"<sidValue>\s*([^<\s]+)\s*</sidValue>")


class IMCLoginError(ValueError):
    pass


def _signed64(value: int) -> int:
    value &= 0xFFFFFFFFFFFFFFFF
    return value - (1 << 64) if value >= 1 << 63 else value


def passphrase(username: str) -> bytes:
    """The key material the web GUI derives from the user name.

    The hash covers only the first quarter of the name (rounded down), as the CIMC web GUI does: each byte, as a signed
    value, is XORed in and the running value is multiplied by three, in 64-bit signed arithmetic.
    """
    name = username.encode("utf-8")
    if not name or len(name) > MAX_USERNAME_BYTES:
        raise IMCLoginError(f"The user name must be 1 to {MAX_USERNAME_BYTES} bytes long")
    value = HASH_SEED
    for byte in name[: len(name) >> 2]:
        value = _signed64((value ^ (byte - 256 if byte > 127 else byte)) * 3)
    return str(value).encode("ascii")


def _key_and_iv(secret: bytes, salt: bytes) -> tuple[bytes, bytes]:
    """OpenSSL EVP_BytesToKey with MD5 and one iteration: a 32 byte key and a 16 byte IV."""
    material = block = b""
    while len(material) < 48:
        block = hashlib.md5(block + secret + salt).digest()  # nosec B324 - required by the CIMC login protocol
        material += block
    return material[:32], material[32:48]


def encrypt_password(username: str, password: str, salt: bytes | None = None) -> str:
    """The password field of the web GUI login form."""
    salt = os.urandom(8) if salt is None else salt
    if len(salt) != 8:
        raise IMCLoginError("The salt must be 8 bytes")
    if Cipher is None:
        raise IMCLoginError("Encrypting the CIMC login password requires the Python cryptography package")
    key, iv = _key_and_iv(passphrase(username), salt)
    padder = padding.PKCS7(128).padder()
    plain = padder.update(password.encode("latin-1", errors="strict")) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return base64.b64encode(b"Salted__" + salt + encryptor.update(plain) + encryptor.finalize()).decode("ascii")


def login_body(username: str, password: str) -> str:
    """The form-encoded body for ``POST /data/login``."""
    return f"user={quote_plus(username)}&password={quote_plus(encrypt_password(username, password))}"


def logout_body(session_id: str) -> str:
    return f"sessionID={quote_plus(session_id)}"


def session_id(login_response: str) -> str:
    """The ``sidValue`` of the login response, needed to log out."""
    match = SID_PATTERN.search(login_response or "")
    return match.group(1) if match else ""


def session_cookie(cookies: dict) -> str:
    """The value of the first cookie the login response set (the web GUI session)."""
    for value in (cookies or {}).values():
        return str(value)
    return ""
