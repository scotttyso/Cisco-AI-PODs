# Subsystem 05 - UCS management nodes

Provisions UCS systems assigned to the OpenShift management tier. Management nodes can use either the `domain` or `standalone` UCS platform. Subsystem 07 assigns the OpenShift `control` or `compact` role.

Scope is hardware-level only: UCS domain Device Console or CIMC access, Intersight claim, server profiles, firmware policies, BIOS and boot configuration, and fabric attachment. The OpenShift install itself lives in Subsystem 07.

Provisioning interface (IMM / Redfish / Intersight-claimed) lives inside the schema as a discriminated field, not as a separate subsystem (D13/N2).

Schema: [`schemas/mgmt-nodes-ucs.schema.json`](../schemas/mgmt-nodes-ucs.schema.json).

## Intersight-claim prerequisites

- Both CIMC/Device Console endpoints of a `domain` target must be reachable.
- Device Connector must be enabled on every endpoint. The role reconciles the
  UCS-X Direct connector DNS and NTP lists to the canonical site values, waits
  through the connector restart, and requires `Connected` before claim. Proxy
  settings (when required) and outbound access to Intersight remain site
  prerequisites.
- Canonical UCS DNS/NTP values live once in
  `inventories/<environment>/group_vars/all.yml` under
  `aipod`. For UCS-X Direct, every canonical server must be
  present and the connector must report `Connected`; additional
  platform-provided entries can remain because the Device Connector API does
  not consistently remove them. The claim role only validates those values
  read-only on supported standalone Redfish controllers. It does not change
  CIMC or Device Console IP addressing, subnet masks, gateways, VLANs, or proxy
  settings.
- The Intersight account and resource group named in canonical site inventory
  must already exist. The API key pair belongs only in the gitignored vault.
- Per-endpoint credentials belong in the vault keys referenced by `cimc.pass_ref`.
- Device ID, Claim Code, serials, model, and registration identity are
  discovered at run time and must not be copied into inventory.
- A target already claimed by another account is rejected. Moving it requires
  explicit ownership resolution; the normal play never transfers ownership.

Normal claim/verify: `automation/playbooks/05_mgmt_nodes_ucs.yml` for UCS domains and BMC-style
servers, and `automation/playbooks/05_cimc_claim.yml` (role `cimc_claim`) for C220 / C240 / C225 / C245
(C2xx / C4xx) servers. The Claim Targets page runs the right playbook for each target from its
product ID.

The Device Connector API of a C2xx server (`/connector/Systems`, `/connector/DeviceIdentifiers`,
`/connector/SecurityTokens`) rejects basic authentication and Redfish session tokens with 401. It accepts
only the `sessionCookie` that the CIMC web GUI login (`POST /data/login`, with the password encrypted as the
web GUI does) returns, so `cimc_claim` logs in that way, reads the connector, and always logs out again
(the CIMC limits its sessions). A failed login or connector read reports the HTTP status; the password and the
Claim Code are never printed.
Every session is released in an `always` section, so a failed step does not leave one open, and the logout is
verified: a session that was not released is reported as a warning naming the server and the logout status.

Before it looks at the Device Connector, `cimc_claim` always checks the CIMC's NTP and DNS servers (over one Redfish
session that is deleted afterwards, or basic authentication if the CIMC offers no Redfish sessions) against Initial Inventory > Shared services and sets only what is missing: NTP when it is
disabled or a wanted server is absent, DNS when a wanted server is neither static nor DHCP-provided. A service the
shared services do not define is not checked, and a CIMC whose Redfish is disabled is skipped unless the connector
itself then reports NTP or DNS as the problem. It then enables a disabled Device Connector and, if the connector
still reports NTP or DNS, applies it regardless.

When **Set the shared-services proxy on each server's Device Connector** is on (Claim Targets, Intersight account)
and the shared services define a proxy, each run also compares the connector's proxy with it and rewrites it when
the host, port, type or user differs (the connector never returns its password, so a password alone is not
compared). It is off by default because the shared-services proxy is normally this server's own proxy; a customer
whose servers reach Intersight directly must not get it. Credentials embedded in the proxy URL are not used; set the
user and password reference in Shared services.

After any change, or while the connector reports a failure other than `Establishing Connection`, the role sends the
request behind **Retry Connection** (`POST /connector/Connect`, `cimc_connector_retry_method`) and waits for
`Connected`. A refused request is reported in the failure message and does not stop the run. A server that already
matches and reports `Connected` is not modified. Set `cimc_connector_prepare: false` to turn all of this off.
Explicit test/recovery reclaim requires the separate
`automation/playbooks/reclaim_mgmt_nodes_intersight.yml` entrypoint and
`-e ucs_intersight_allow_reclaim=true`.
