"""Collection filters for the Cisco C-Series (CIMC) web GUI login."""
from __future__ import annotations

from ansible_collections.cisco.aipod.plugins.module_utils.shared.lib.imc_login import (
    login_body,
    logout_body,
    session_cookie,
    session_id,
)


class FilterModule:
    def filters(self):
        return {
            "aipod_imc_login_body": login_body,
            "aipod_imc_logout_body": logout_body,
            "aipod_imc_session_cookie": session_cookie,
            "aipod_imc_session_id": session_id,
        }
