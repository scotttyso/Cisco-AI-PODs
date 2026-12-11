"""Password validation for CIMC/BMC systems.

CIMC Strong Password Policy requirements:
- Length: 8-20 characters (up to 127 for non-IPMI users)
- Character categories: at least 3 of 4 required:
  1. Uppercase letters (A-Z)
  2. Lowercase letters (a-z)
  3. Digits (0-9)
  4. Special characters (!@#$%^&*-_+=)
- Cannot contain the username
"""

from __future__ import annotations
from __future__ import (absolute_import, division, print_function)

__metaclass__ = type
import re


class CIMCPasswordError(ValueError):
    """Raised when password does not meet CIMC requirements."""

    pass


def validate_cimc_password(password: str, username: str = "", min_length: int = 8, max_length: int = 20) -> None:
    """Validate password against CIMC strong password policy.

    Args:
        password: The password to validate
        username: The username (password cannot contain this)
        min_length: Minimum password length (default: 8)
        max_length: Maximum password length (default: 20)

    Raises:
        CIMCPasswordError: If password does not meet requirements
    """
    if not isinstance(password, str):
        raise CIMCPasswordError("Password must be a string")

    if len(password) < min_length:
        raise CIMCPasswordError(
            f"Password is {len(password)} characters; minimum {min_length} required"
        )

    if len(password) > max_length:
        raise CIMCPasswordError(
            f"Password is {len(password)} characters; maximum {max_length} allowed"
        )

    if username and len(username) > 0:
        if username.lower() in password.lower():
            raise CIMCPasswordError(
                "Password cannot contain the username"
            )

    categories_found = 0

    if re.search(r"[A-Z]", password):
        categories_found += 1

    if re.search(r"[a-z]", password):
        categories_found += 1

    if re.search(r"[0-9]", password):
        categories_found += 1

    if re.search(r"[!@#$%^&*\-_+=]", password):
        categories_found += 1

    if categories_found < 3:
        raise CIMCPasswordError(
            f"Password must contain characters from at least 3 categories: "
            f"uppercase (A-Z), lowercase (a-z), digits (0-9), special (!@#$%^&*-_+=). "
            f"Found {categories_found} categories"
        )


def describe_password_requirements(min_length: int = 8, max_length: int = 20) -> str:
    """Return a human-readable description of CIMC password requirements."""
    return (
        f"Password must be {min_length}-{max_length} characters with characters from at least "
        "3 of these categories: uppercase letters (A-Z), lowercase letters (a-z), "
        "digits (0-9), special characters (!@#$%^&*-_+=). Cannot contain the username."
    )
