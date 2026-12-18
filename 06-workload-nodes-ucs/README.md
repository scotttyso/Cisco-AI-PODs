# Subsystem 06 - UCS workload nodes

Provisions UCS systems assigned to the OpenShift worker role. Workload nodes can use either the `domain` or `standalone` UCS platform and can serve `general` or `gpu` workloads. GPU workloads include AI Defense, GPU-equipped UCS X-Series and general-purpose C-Series systems, and dedicated rack AI servers.

Scope is hardware-level only: UCS domain Device Console, CIMC, or Cisco BMC 4.0 access; Intersight claim on supported platforms; server profiles; firmware policies; BIOS and boot configuration; GPU-specific tuning when applicable; and fabric attachment. UCS C880 does not support Intersight claim. Its deployment follows Procedures 1–6 in MOP-06 using Cisco BMC, Redfish, and HUU. The OpenShift install and role assignment live in Subsystem 07.

Schema: [`schemas/workload-nodes-ucs.schema.json`](../schemas/workload-nodes-ucs.schema.json).

## Recommended server firmware

On **Intersight > UCS Servers**, use **Automation > Tools > Get recommended
firmware**, then **Refresh results** in **Recommended server firmware**.
The read-only lookup uses the saved Intersight API credentials and server PIDs
from Initial Inventory: UCS X-Series compute nodes use FI-attached recommendations;
UCS C-Series standalone servers use standalone recommendations. HGX nodes are
managed separately over Redfish and are not included.

The Python lookup queries `firmware/Distributables` for `RecommendedBuild eq 'Y'`
and the applicable server `ImageType`, matching `SupportedModels` to inventory
PIDs (including hardware variant suffixes). It displays all recommended versions,
reports missing recommendations explicitly, and stores the last successful
result with its UTC timestamp in the environment output directory. New inventory
models show **Not fetched** until another lookup. A failed lookup leaves the
previous timestamped result intact; see the Automation log for the failure.
Nothing is installed, and firmware policies are not changed automatically.

## Server pool and key tools

The UCS Servers page includes **Server pool and key generators**:

- MAC starting addresses use `00:25:B5` followed by three random bytes.
- WWNs use `20:00:00:25:B5` followed by three random bytes.
- A random UUID is split into the hexadecimal **UUID prefix** (`8-4-4`) and
  **UUID block From** (`4-12`) fields.
- IPMI encryption keys use 40 hexadecimal characters from a cryptographically
  secure generator. The key is transient, masked until revealed, and never
  written to page state, the vault, or automation logs by this tool. Copy it
  to secure storage before leaving the page, or use **Clear key** to remove it.
  `00` disables encryption; shorter, even-length hexadecimal keys require
  right-padding with zeroes to 40 characters when used by IPMI clients.

Generated values are not automatically inserted into YAML or reserved in
Intersight. Check existing pool ranges for overlaps before using them.

Inside **X-Series variables**, **Use Fibre Channel policies** controls whether the
dropdown lists `fibre_channel_pools.ezai.yaml`, `fibre_channel.ezai.yaml`, and
`san_connectivity.ezai.yaml`. This preference is saved per environment. It
only changes dropdown visibility: saved FC files remain available to
Validate and Deploy, and are not deleted. Select a non-FC file before
unchecking the option if an FC file is open, so unsaved edits are preserved.

X-Series power and thermal policies now live in `policies/compute.ezai.yaml`;
the removed X-Series `policies/environment.ezai.yaml` is no longer listed.
The separate standalone environment file is unchanged.

## HGX server BMC settings

C880A and C885A BMCs are configured over Redfish by
[`automation/scripts/configure_hgx_bmc.py`](automation/scripts/configure_hgx_bmc.py)
from an `hgx_servers` variables file (schema: `hgx` namespace in
[`schema/cisco-ai-pods.json`](../schema/cisco-ai-pods.json); example:
[`examples/hgx/hgx.ezai.yaml`](../examples/hgx/hgx.ezai.yaml)). It sets the BMC
host name / FQDN, static DNS servers, NTP servers (with NTP enabled), and the
time-zone offset, each switchable under `bmc_settings.configure`.

```bash
python3 automation/scripts/configure_hgx_bmc.py --vars hgx.ezai.yaml            # report differences only
python3 automation/scripts/configure_hgx_bmc.py --vars hgx.ezai.yaml --apply    # patch, then verify
```

Passwords are read from the environment variable named by `password_ref`
(default `HGX_BMC_PASSWORD`). In the web UI (**Compute > Redfish Managed > HGX/MGX Servers**) the
file is pre-filled from Initial Inventory shared services and the HGX rows on
Claim Targets, and the HGX BMC password is entered on the HGX/MGX Servers page
(the C880A cannot be claimed, so it does not depend on Claim Targets). The same
password is used to claim C845A nodes and to collect MACs over Redfish.

## Intersight-claim prerequisites

- Both CIMC/Device Console endpoints of a `domain` target must be reachable.
- Device Connector must be enabled. The role reconciles the UCS-X Direct
  connector DNS and NTP lists to the canonical site values, waits through the
  connector restart, and requires `Connected` before claim. Proxy settings
  (when required) and outbound access remain site prerequisites.
- Canonical UCS DNS/NTP values live once in
  `inventories/<environment>/group_vars/all.yml` under
  `aipod`. For UCS-X Direct, every canonical server must be
  present and the connector must report `Connected`; additional
  platform-provided entries can remain because the Device Connector API does
  not consistently remove them. The claim role only validates those values
  read-only on supported standalone Redfish controllers. It does not change
  CIMC, Cisco BMC 4.0, or Device Console IP addressing, subnet masks, gateways,
  VLANs, or proxy settings.
- The Intersight account/resource group must already exist; the API key pair
  and every endpoint password belong only in the gitignored vault.
- Device ID and Claim Code are discovered at run time and are never inventory
  inputs.
- UCS-X Direct and C845 use their embedded Device Connector claim paths.
  UCS C880 does not support Intersight claim or reclaim. Every C880 host must
  set `ucs.intersight_claim_supported: false` and omit `ucs.claim_target` in
  host_vars. C880 nodes remain in the workload ownership group. The normal
  and explicit reclaim paths exclude these hosts before credential validation
  or connector access and report
  `outcome: not_supported` in `ucs_intersight_skipped_targets` and the operator
  console. These results can be displayed by the frontend; they do not imply
  a successful claim. C880 BMC and firmware operations remain available.

For an excluded node, `ucs_intersight_target_filter` uses the inventory host
handle; supported nodes continue to use `ucs.claim_target`. For example,
selecting a C880 host reports `Not supported on UCS C880.` without needing an
Intersight API key or a BMC password. The shared `intersight_*` site settings
remain required for supported claim targets.

Normal claim/verify: `automation/playbooks/06_workload_nodes_ucs.yml`.
Explicit test/recovery reclaim requires the separate
`automation/playbooks/reclaim_workload_nodes_intersight.yml` entrypoint and
`-e ucs_intersight_allow_reclaim=true`.
