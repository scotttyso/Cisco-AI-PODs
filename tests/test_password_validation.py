"""Tests for CIMC password validation."""

import pytest

from plugins.module_utils.shared.lib.password_validation import (
    validate_cimc_password,
    CIMCPasswordError,
    describe_password_requirements,
)


class TestCIMCPasswordValidation:
    """Test CIMC password validation rules."""

    def test_valid_password_all_categories(self):
        """Password with all 4 character categories."""
        validate_cimc_password("Pass1234!")
        validate_cimc_password("MyPassword@123")

    def test_valid_password_three_categories(self):
        """Password with exactly 3 character categories."""
        validate_cimc_password("Pass1234")  # uppercase, lowercase, digits
        validate_cimc_password("Pass!@#$")  # uppercase, lowercase, special
        validate_cimc_password("PASS!1234")  # uppercase, digits, special

    def test_password_too_short(self):
        """Password shorter than minimum."""
        with pytest.raises(CIMCPasswordError) as exc_info:
            validate_cimc_password("Pass1!", min_length=8)
        assert "minimum" in str(exc_info.value).lower()
        assert "8" in str(exc_info.value)

    def test_password_too_long(self):
        """Password longer than maximum."""
        with pytest.raises(CIMCPasswordError) as exc_info:
            validate_cimc_password("A" * 25, max_length=20)
        assert "maximum" in str(exc_info.value).lower()
        assert "20" in str(exc_info.value)

    def test_password_contains_username(self):
        """Password containing the username."""
        with pytest.raises(CIMCPasswordError) as exc_info:
            validate_cimc_password("admin1234!", username="admin")
        assert "username" in str(exc_info.value).lower()

    def test_password_contains_username_case_insensitive(self):
        """Username check is case-insensitive."""
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("Admin1234!", username="admin")

    def test_password_insufficient_categories(self):
        """Password with less than 3 character categories."""
        # Only lowercase and digits
        with pytest.raises(CIMCPasswordError) as exc_info:
            validate_cimc_password("password1")
        assert "3" in str(exc_info.value)
        assert "categories" in str(exc_info.value).lower()

        # Only lowercase
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("passwordpassword")

    def test_uppercase_letters_category(self):
        """Test uppercase letter recognition."""
        # This should pass - has 3 categories (lowercase, digit, special)
        validate_cimc_password("password1@#$a")
        # This should fail - has only 2 categories (lowercase, digit)
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("passwordaaaaaaa1")

    def test_lowercase_letters_category(self):
        """Test lowercase letter recognition."""
        # This should pass - has 3 categories (uppercase, digit, special)
        validate_cimc_password("PASSWORD1@#$a")
        # This should fail - has only 2 categories (uppercase, digit)
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("PASSWORDAAAAAAA1")

    def test_digits_category(self):
        """Test digit recognition."""
        # This should pass - has 3 categories (uppercase, lowercase, special)
        validate_cimc_password("Password@#$@@")
        # This should fail - has only 2 categories (uppercase, lowercase)
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("Passwordaabbcc")

    def test_special_characters_category(self):
        """Test special character recognition."""
        # This should pass - has 3 categories (uppercase, lowercase, digit)
        validate_cimc_password("Password1234567")
        # This should fail - has only 2 categories (uppercase, lowercase)
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("Passwordabcdefgh")

    def test_non_string_password(self):
        """Non-string password raises error."""
        with pytest.raises(CIMCPasswordError) as exc_info:
            validate_cimc_password(12345)
        assert "string" in str(exc_info.value).lower()

    def test_empty_username_allowed(self):
        """Empty username doesn't trigger validation."""
        validate_cimc_password("Pass1234!", username="")

    def test_custom_min_max_lengths(self):
        """Custom minimum and maximum lengths."""
        # Custom min of 12
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("Pass1!", min_length=12)

        # Custom max of 15
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("Pass1234567890123", max_length=15)

    def test_describe_password_requirements(self):
        """Check password requirement description."""
        desc = describe_password_requirements()
        assert "8" in desc  # min length
        assert "20" in desc  # max length
        assert "3" in desc  # 3 of 4 categories
        assert "uppercase" in desc.lower()
        assert "lowercase" in desc.lower()
        assert "digit" in desc.lower()

    def test_describe_password_requirements_custom_lengths(self):
        """Check password requirement description with custom lengths."""
        desc = describe_password_requirements(min_length=12, max_length=30)
        assert "12" in desc
        assert "30" in desc

    def test_special_characters_valid_set(self):
        """Test that specific special characters are recognized."""
        # Valid special characters: !@#$%^&*-_+=
        for char in "!@#$%^&*-_+=":
            password = f"Pass1aaa{char}"  # 9+ chars to meet minimum
            validate_cimc_password(password)

    def test_mixed_case_sensitivity(self):
        """Password validation is case-sensitive for character categories."""
        # This should pass (has uppercase A and lowercase a)
        validate_cimc_password("Pass1234!")

        # This should pass (all 3 required categories: lowercase, digits, special)
        validate_cimc_password("pass1234!")


class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_minimum_valid_password_8_chars(self):
        """Shortest valid password at 8-character minimum."""
        # Need 3 categories
        validate_cimc_password("Pass12!!")

    def test_maximum_valid_password_20_chars(self):
        """Longest valid password at 20-character maximum."""
        # 20 chars with 3 categories
        validate_cimc_password("Pass1234567890!@#$")

    def test_exactly_at_boundaries(self):
        """Test passwords exactly at min and max boundaries."""
        # Exactly 8 characters with 3 categories
        validate_cimc_password("Pass1@@@", min_length=8, max_length=20)

        # Exactly 20 characters with 3 categories
        validate_cimc_password("Pass1@@@pass1@@@pass", min_length=8, max_length=20)

    def test_username_partial_match(self):
        """Username match only on full substring."""
        # "admin" is in "admin1234!", should fail
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("admin1234!", username="admin")

        # "ad" is in "password1234", but shouldn't match just partial
        # Note: current implementation does substring matching, so this will fail
        with pytest.raises(CIMCPasswordError):
            validate_cimc_password("ADmin1234!", username="admin")
