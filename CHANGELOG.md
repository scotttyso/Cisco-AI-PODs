# Changelog

All notable changes to this project will be documented in this file.

The format is based on Keep a Changelog.

## [Unreleased]

## [0.1.75] - 2026-12-18

### Changed
- The Compute sidebar is reorganized: **Intersight** has a **System** sub-section (Claim Targets and **Organizations**, the former System page) and a **Configure** sub-section (UCS Domains and UCS Servers); a new **Redfish Managed** section holds **HGX/MGX Servers** (formerly HGX Servers). Page keys and saved files are unchanged.

## [0.1.74] - 2026-12-17

### Changed
- Import Configuration moved to a new **Additional Tasks** group at the end of the Compute section, together with the new Optics Update and OS Installation pages, and **System (Orgs)** is now called **System**.

### Added
- **Compute > Additional Tasks > OS Installation** page: registers an ISO from the File Server as an Intersight OS image link, lists the Intersight templates and your own installation files for the chosen operating system (copy a template into an editor, upload a file, or save it to Intersight), and starts and follows the Intersight OS installation on servers the selected organization can use (filter by model, management mode, or power). You can also register a Server Configuration Utility image from the File Server (for servers Intersight's own images do not cover, such as M5 blades): only files with scu in the name are offered, the version is read from the file name, and the File Server lists refresh each time they are opened. The answers for the installation file can be entered in input fields or as YAML. The network interfaces (MAC addresses) of the selected servers are read from Intersight and listed so you can select the one to configure, and a starting IP address or MAC address can be counted up over the selected servers. Each installation row has **KVM** links (out-of-band and in-band, from Intersight) to watch the installer, and **Supported operating systems** reads the utility ISO to list what it installs for a server model; the install warns when the utility image does not list the chosen OS (for example Rocky Linux on a B200 M5 with ucs-scu-7.1.7). Linux, VMware ESXi, and Windows are supported.
- **Compute > Additional Tasks > Optics Update** page for Cisco Field Notice FN74435 (800G OSFP optics firmware). It explains the notice, lets you pick the firmware ISO from the File Server and the standalone servers to mitigate (unselect the ones already done), and runs **Check servers**, **Mount ISO and boot** (CIMC Redfish virtual media over HTTPS, a one-time boot, and a restart) and **Eject ISO and clear boot override**. Each server has an **Open CIMC** link to watch the vKVM, and finished servers are marked complete on the page.

### Fixed
- **OS Installation** progress no longer stays at the last percentage after a failure: the status follows the Intersight workflow (the install object itself shows CompletedOk as soon as the request is accepted), stops polling when the workflow finishes, and shows the reason of the failed task.
- The template synchronization after a server (or other) profile deployment waits for the profile to finish validating (ConfigState `Validating`, ControlAction `ConfigDrift`, up to 15 minutes) instead of stopping with "deployment is not complete". A profile that really failed still stops the run immediately.
- Server profile activation reads each server's activation workflow again before reporting on it. It used the list read before the first server's wait, so every later server reported the old "In Progress" status and slept 120 seconds even though its activation had already finished.
- The server profile deployment log no longer prints `Server Profile `DotMap()``: the completion message of a profile response that carries a parent-like key is now written with the profile's own name, and the deploy and activation lines name the profile (`Deploy Profile `name``, `Activating Profile `name``).

## [0.1.73] - 2026-12-17

### Changed
- The automation log window is now as tall as the YAML editors (about 23 lines, 420px) on every page, so more of the run output is visible. All YAML editors share the same height (the workbench editors were 520px).

## [0.1.72] - 2026-12-16

### Added
- Every pool, policy, profile and template in the schema now has a sample configuration (`examples`) with its required attributes, shown by the editors' hover help like the IP pool one.
- SD Card policies have an `enable_user_partition` flag (the `UserPartition` drive of the Utility partition), deployed and imported like the other `enable_*` flags.

### Fixed
- Import Configuration no longer turns an unset relation (for example the template of a server profile that has none) into the text `None`.
- Switch Control policies: the Unified Edge `enable_jumbo_frames` attribute is deployed (the template read `enable_jumbo_frame`), `disabled_mac_address_learning_vlans` is applied when `switching_mode_ethernet` is left at its `end-host` default, and Import Configuration reads the LLDP and STP settings (`enable_lldp`, `enable_stp`). Unified Edge policies never carry `switching_mode_ethernet`.
- Ethernet Adapter policies with RoCE enabled use the schema defaults for `memory_regions`, `queue_pairs` and `resource_groups` instead of 0.
- The `smtp` `server_family` schema default is now `UCSC2XX/4XX` (it was `All`, which the enum does not allow). The C885 only BIOS tokens (Redfish, not in the Intersight API) are marked `not_applicable` for the import.
- VSAN policies: `fcoe_vlan` and `vsan_id` both fall back to 3096 when `vsan_id` is not set (the `fcoe_vlan` default failed without a `vsan_id`).
- Policy template and schema defaults were aligned (firmware exclude flags, iSCSI boot authentication and DHCP vendor ID, iSCSI static target IQN examples, appliance port mode and FC port speed, Ethernet QoS priority, LDAP bind DN, IMC access inband VLAN).
- The Fibre Channel Adapter `scsi_io.ring_size` schema default is 512, matching the template (it was 1).
- The Persistent Memory schema no longer requires `memory_mode_percentage` and `persistent_memory_type` at the top level (they are `goal` attributes, so no valid configuration could be written).
- The `ethernet_network_control` template defaults `lldp_enable_transmit` to false, matching the schema.
- Import Configuration mapping fixes found by auditing every type against live Intersight data:
  - IP pools: gateway, netmask, prefix and DNS are read from the block's (or the pool's) `IpV4Config` / `IpV6Config`, so pools with the gateway inside or outside the block import correctly.
  - Syslog `local_logging` / `remote_logging`, SNMP traps and users, virtual media mappings and storage `drive_groups` (virtual drives, spans, hot spares) now use the API property names of their lists.
  - LAN connectivity vNICs are split into `vnics` and `vnics_from_template` (only vNICs created from a template go to the latter), and `pci_order` and the Ethernet adapter's `enable_receive_side_scaling` come from the parent object.
  - Server profiles import `domain_name` and `pre_assign` (only when a chassis or slot is assigned, with the initial auto deploy flag); Local User policies import their users (passwords are not returned: `password: 1` and a warning), lockout threshold, duration and unlock method; SD Card policies import the `enable_os/diagnostics/drivers/huu/scu` flags.
  - An attribute is written even when equal to the schema default if the deployment template's own default differs (for example `enable_secure_boot`, `lldp_enable_transmit`, `power_restore`), so redeploying the YAML keeps the configuration from Intersight.
  - The Unified Edge QoS `priority` API name is `Name`.
- The SD Card policy template creates the OS and utility partitions instead of a placeholder.
- Local User policies deploy `account_lockout_threshold`, `account_timeout_duration` and `account_unlock_method`.
- Import Configuration of System QoS policies: each class keeps its name as `priority` (Platinum, Gold, Silver, Bronze, FC, Best Effort; they were all imported as Best Effort), Fibre Channel and `packet_drop` are kept, and `jumbo_mtu` is set when the classes use a 9216 MTU. `jumbo_mtu` is written even though the schema lists true as its default, because the deployment treats a missing value as false.
- Import Configuration now imports the DNS servers of a Network Connectivity policy as `dns_servers_v4` / `dns_servers_v6` (the preferred server first, then the alternate; unset ones are left out). They were skipped because the schema has no API mapping for them.

## [0.1.71] - 2026-12-15

### Changed
- Import Configuration with **Replace the page's default files** now puts every imported object in the page's own files (a type the default example does not list goes to the page's file for its category) instead of splitting them between the page files and the uploads folder, and deletes files an earlier import left in the uploads folder.

## [0.1.70] - 2026-12-15

### Changed
- A required file on a Variables list (for example profiles.ezai.yaml) can now be deleted and taken off the list once another file is saved (for example an imported one). The page then no longer requires it, and the restore button brings it back.

## [0.1.69] - 2026-12-15

### Changed
- On the Intersight pages (and every page whose Variables list has optional files) the delete button now deletes the file and takes it off the file list instead of leaving it listed as "optional, not deployed". A new restore button next to it brings removed files back, and a removed file reappears by itself when it is saved again (for example by Import Configuration).

## [0.1.68] - 2026-12-15

### Added
- Import Configuration can import Intersight organizations and resource groups (with their targets) for System (Orgs), and saves the result as the page's own files: **Replace the page's default files** puts each type in the file its default example uses on System (Orgs), UCS Domains, UCS Servers - X-Series, or UCS Servers - Standalone, and **Add as uploaded files** keeps the defaults. The generated files are reviewed in schema-aware editors (hover help and completion) and saved with **Save files**.
- Import Configuration has an **Import tags** switch, off by default, because the automation adds its own tags.

### Changed
- Import Configuration now generates and previews the files first and writes them only when you select **Save files**.

### Fixed
- The collection certification checks (`ansible-test sanity` on ansible-core 2.16 and 2.20) pass again: the CIMC login, user-management, and OIDC helper modules import `cryptography` and `requests` optionally so `ansible-doc` can load the plugins, the Python 2 boilerplate ansible-core 2.16 requires was added, lint findings were fixed, and `automation-appliance/openshift/clone-rbac.yaml` is now a single `List` document (apply it with `oc apply -f` as before).

## [0.1.67] - 2026-12-11

### Added
- `day2/scripts/openshift_ldap_sync_update_ca.py`: replaces the LDAP CA certificate (`ca.crt`) in both the `ldap-ca-cert` ConfigMap in `openshift-config` and the `ldap-sync` Secret, from the LDAP server's certificate chain or a file; documented in `day2/docs/openshift_ldap_sync_update_ca.md`.
- Compute > Intersight > **Import Configuration**: reads pools, policies, profiles, and templates from Intersight (choose organizations, types, and an optional name filter) and writes schema-conforming YAML files to the UCS Domains or UCS Servers uploads folder. Only attributes defined in `schema/cisco-ai-pods.json` are imported, values equal to the schema default are left out, relationships are written as policy names (`organization/name` for shared organizations), child objects such as VLANs, port channels, and vNICs are included, and every file is checked against the schema.
- **Security** tab with an **AI Defense** page (placeholder for the AI Defense configuration).
- A progress timeline across the top of every page (Environment Preparation through the last tab); each step is a link to that tab.
- Page-specific **Documentation** guides in `docs/ui/<page key>.md`; Environment Preparation (Initial Inventory, DHCP Bootstrap, DNS Manager, File Server) now describes what its own page does and the steps to follow.

### Changed
- The **Stage README** panel is now **Documentation** and shows the page's own guide, falling back to the stage README for pages without one. The stage name badge in the upper right of each page was removed.

## [0.1.66] - 2026-12-02

### Changed
- Claim Targets buttons: the checks come first (**Device reachability**, **Factory default password plan**, **Static address plan**), then the deploy steps (**Change factory default passwords**, **Convert to static addresses**, **Claim into Intersight**). **Register all targets** was removed because it only repeated the convert and claim steps, and some servers must not be converted.

### Fixed
- `cimc_claim` now uses one Redfish session per server for its NTP and DNS checks instead of authenticating every Redfish request separately, and always deletes it, including when a check fails. A CIMC that does not offer Redfish sessions falls back to basic authentication.
- The CIMC web GUI logout is now verified: after logging out, the session cookie is tried once more and a warning naming the server, the logout HTTP status and whether the session still answers is printed when it was not released. A login response without a session id is reported too. These warnings never fail the run.
- `mgmt_nodes_ucs` deletes its standalone Redfish sessions in an `always` section, so a failed read or poll no longer leaves a session open on the server.

## [0.1.65] - 2026-12-02

### Changed
- `cimc_claim` now always checks the CIMC's NTP and DNS servers against the shared services before it looks at the Device Connector, instead of only reacting to the connector's state, and sets only what is missing: NTP when it is disabled or a wanted server is absent, DNS when a wanted server is neither static nor DHCP-provided. Servers that already match are not modified. Services the shared services do not define are not checked, and a CIMC with Redfish disabled is skipped unless the connector itself reports NTP or DNS as the problem.
- After NTP, DNS or the proxy was changed, and while the connector reports a failure, the role asks the connector to retry its connection (the Retry Connection request, `POST /connector/Connect`) and then waits for `Connected`. A refused request is reported and does not stop the run. The method is `cimc_connector_retry_method`; it has not been confirmed against a real CIMC.

### Added
- Claim Targets: **Set the shared-services proxy on each server's Device Connector**, off by default. When on and the shared services define a proxy, each claim compares the Device Connector proxy with it and corrects it (`/connector/HttpProxies`). It is off by default because the shared-services proxy is normally this server's own proxy, and a customer whose servers reach Intersight directly must not get it.

### Fixed
- `cimc_claim` failed a server that reported `Establishing Connection` with "not ready to be claimed". It now waits (up to `cimc_connector_connect_retries` x `cimc_connector_connect_delay_seconds`, 18 x 10 seconds by default) for every server that is not yet `Connected`, without interrupting a connector that is still establishing, and the failure message says how many times it checked and what state the server still reported.

## [0.1.64] - 2026-12-02

### Added
- `cimc_claim` prepares the Device Connector before claiming, as the reference claim tools do. A disabled connector is enabled. When the connector reports `NTP Not Configured`, the NTP servers from Initial Inventory > Shared services are set on the CIMC (Redfish `NetworkProtocol`), and when it reports a DNS problem the DNS servers are set (Redfish `StaticNameServers`); the role then waits for `Connected`. A server that already reports `Connected` is not changed, other states are reported without being modified, and a refused change reports its HTTP status and the reason the CIMC gave. Set `cimc_connector_prepare: false` to turn it off. The Redfish payloads follow the standard schema and the reference tools but have not been run against a C2xx CIMC.

## [0.1.63] - 2026-12-02

### Fixed
- After updating to 0.1.60 through 0.1.62, `ansible-galaxy collection install` had to be run by hand: `couldn't resolve module/action 'cisco.intersight.intersight_rest_api'`. `ansible-galaxy` installs third-party collections (including `cisco.intersight`) into `build/collection`, the first `collections_path` entry, and the collection rebuild that 0.1.60 added to `setup.sh` started with `rm -rf build/collection`, deleting them. `scripts/build_collection.sh` now replaces only `cisco/aipod`. Updating to this release reinstalls the collections once (`setup.sh` runs the install before the rebuild) and they then survive later updates.

## [0.1.62] - 2026-12-02

### Fixed
- The `mgmt_nodes_ucs` and `workload_nodes_ucs` roles (UCS domains and BMC-style servers) sent their calls to Fabric Interconnect, CIMC and BMC addresses through the HTTP proxy when one is configured, the same way `cimc_claim` did. All 56 device `uri` tasks now set `use_proxy: false`; a test fails if a device call is added without it. The BMC library used by the C880/C885 provisioning also ignores proxy settings. The Intersight API calls still use the proxy.

## [0.1.61] - 2026-12-02

### Fixed
- Claiming a C2xx server failed with `Tunnel connection failed: 403 Forbidden` when the appliance uses an HTTP proxy: Ansible sent the call to the CIMC management address through the proxy, which refused it. Every CIMC call in the `cimc_claim` role now sets `use_proxy: false`, and the shared Redfish client (password change, static address, MAC collection, HGX BMC) ignores proxy environment variables, so management addresses never need to be in the bypass list. The proxy is still used for the Intersight API.
- The web GUI login failure message blamed the password when the CIMC could not be reached. It now says the server could not be reached and shows why; a rejected login still points at the password.

## [0.1.60] - 2026-12-02

### Fixed
- After an update, a new role was reported as "not found" (for example `the role 'cisco.aipod.cimc_claim' was not found`) until `scripts/build_collection.sh` was run by hand. The playbooks resolve `cisco.aipod` roles, filters, shared Python and playbooks from `build/collection`, which is built by that script, and neither `setup.sh` nor `aipod-update` ran it. `setup.sh`, which every update runs, now rebuilds the tree. If you are updating from an earlier release and hit this once, run `bash scripts/build_collection.sh` in the repository.

## [0.1.59] - 2026-12-02

### Fixed
- Register all targets / Claim into Intersight failed on C220 / C240 / C225 / C245 servers with `401` when reading `/connector/Systems`. The Device Connector API of these servers accepts neither basic authentication nor a Redfish session token; it needs the `sessionCookie` of the CIMC web GUI login. New role `cimc_claim` and playbook `05_cimc_claim.yml` log in the way the web GUI does (`POST /data/login` with the encrypted password), read `Systems`, `DeviceIdentifiers` and `SecurityTokens` with that cookie, claim into Intersight, poll until claimed, assign the resource group and organization, and always log out. The inventory puts C2xx / C4xx servers in the new group `ucs_cimc_registration` by product ID, and the Claim Targets actions run the matching playbook per group. UCS domains and the other servers still use `mgmt_nodes_ucs`.
- Claim failures were hidden by `no_log`. The new role reports the HTTP status of a failed login or connector read and the reason a claim was refused, without printing passwords or Claim Codes.

### Changed
- The role choice **UCS HGX node (C880A / C885A)** is now **HGX/MGX (C845A / C880A / C885A)**. A C845A is still detected as a standalone server managed through Intersight (with its `UCSC845A` profile family); choose HGX/MGX for its row to configure it through the BMC Redfish workflow instead, which excludes it from Intersight claiming and profiles and shows it on the HGX Servers page with model C845A.

## [0.1.58] - 2026-12-02

### Fixed
- Proxy settings: Apply failed with "Failed to start transient service unit: Connection reset by peer". Applying a changed proxy reloads systemd and restarts the UI, which reset the connection of the waiting `systemd-run`. The unit is now started without waiting, with the settings in a private file that `aipod-config --proxy` deletes after reading, and the dialog confirms the result from `/etc/aipod/proxy.env`.

## [0.1.57] - 2026-12-02

### Added
- Automation UI: the header now has a single **Account settings** menu (Change password, User accounts, Corporate sign-in (OIDC), Proxy settings, Check for software updates) instead of separate buttons. The administrator-only items are hidden from operators.
- Automation UI: multiple local accounts with **Administrator** and **Operator** roles. Administrators create users and reset other local users' passwords; changing or resetting a password signs that account out of its other sessions. Existing `users.json` accounts keep working and become administrators. Ported from Cisco-DC-Operations.
- Automation UI: **Corporate sign-in (OIDC)** with Microsoft Entra ID. Entra group object IDs map to the Administrator and Operator roles, the client secret is stored encrypted, and local sign-in stays available for recovery. Requires `Authlib` (added to `scripts/requirements-webui.txt`; `aipod-update` installs it).
- Automation UI: **Proxy settings** edits the appliance proxy and bypass list (`/etc/aipod/proxy.env`) and can add the inventory's device addresses to the bypass list, so CIMC and switch management addresses are reached directly instead of through the proxy. Applying runs the new `aipod-config --proxy -` through sudo in its own systemd unit and restarts the UI; it changes nothing but the proxy.
- Sign-in attempts are limited to five per minute per client address.

### Fixed
- Change factory default passwords: Cisco C-Series servers answer `PasswordChangeRequired` (HTTP 403) to every request until the factory password is changed, so the script could not list accounts. It now changes the password of account 1 directly. Hosts it finishes are reported to the Claim Targets page, which clears their Factory default flag (the flag is stored with the Targets list, so editing the generated inventory was not enough).
- The HGX BMC password field required 12 characters; it now follows the CIMC rule (8 to 20 characters).
- The bundled schema was stamped with an older version than `VERSION`.

### Changed
- `aipod-config` seeds the first UI account through the new account store (the role of an existing account is kept).

## [0.1.55] - 2026-11-21

### Fixed
- Intersight: the vHBA-from-template template (`san_connectivity.vhbas_from_template`) had a stray `{% endif %}` and failed to compile, so SAN connectivity policies using `vhbas_from_template` could not be deployed. The local user role template (`local_user.users_roles`) had invalid Jinja (`iisight.[organization]...`); it now looks up the role and the user from the cached Intersight data. Every Intersight template now compiles in the test suite, with no exceptions.

## [0.1.54] - 2026-11-21

### Fixed
- Intersight: the Switch Control policy template had an unclosed `{% if %}` (the `MacLearningSettings` block) and failed with "Unexpected end of template" for every Switch Control policy. The Unified Edge STP setting also always rendered as enabled and used the wrong property name; it now sets `StpMode` from `enable_stp`. `tests/test_intersight_templates.py` compiles every Intersight template.

## [0.1.53] - 2026-11-21

### Fixed
- DNS Manager (Active Directory): a PTR lookup for an address whose reverse zone does not exist yet timed out and aborted the run. The query is now skipped (the record is reported as missing and its zone is created), and a lookup that fails while verifying is retried instead of aborting.

## [0.1.52] - 2026-11-21

### Added
- DNS Manager (Active Directory): Synchronize now creates the pointer (PTR) records, which were not written before, and creates a missing forward zone or reverse zone (`c.b.a.in-addr.arpa`) as an AD-integrated primary zone with secure dynamic updates. Zones are created through WinRM (`Add-DnsServerPrimaryZone`); if WinRM is not reachable the job fails with the command to run on the domain controller. Validate lists the zones to create and the PTR records as matching, missing, or changed. New provider options `create_ptr_records`, `create_zones`, `reverse_zone_prefix` and `zone_replication_scope` (all optional). One PTR per address (shortest name when several share it), wildcard names get none, and nothing is deleted. Not yet verified against a live domain controller.

## [0.1.51] - 2026-11-20

### Added
- The private key for the node SSH key is installed in `~/.ssh` (mode 0600), where iServer looks for it. **Generate key pair** now does this, **Upload private key** accepts your own key (OpenSSH or PEM, no passphrase; the public key is derived and stored with it), and **Install stored key in ~/.ssh** repeats it. Install cluster also installs the vault's key before starting iServer and warns when it is missing or does not match. An existing different key of the same name is kept as `<name>.bak-<timestamp>`.
- **Preview clean-up** and **Clean up install files** on Cluster Deployment (`scripts/cleanup_install_artifacts.py`): removes `assisted-installer/` (it holds FI and BMC passwords in clear text), iServer's run logs in `/tmp/iserver`, scratch files, and the OpenShift ISO and test images from the public web directory, and makes `~/.itool` owner-only. Nothing is removed unless you run it. `docs/openshift.md` lists what is sensitive and further recommendations.

## [0.1.50] - 2026-11-20

### Added
- Install cluster captures the cluster access details iServer prints (console URL, kubeadmin password and the whole kubeconfig). The password and kubeconfig are hidden in the job log and saved: the kubeconfig as `<environment>/auth/kubeconfig` (0600), and the password and kubeconfig in the vault (`openshift.kubeadmin_password`, `openshift.ocp_kubeconfig`). Capture happens even if a later iServer step fails.
- Cluster Deployment > Cluster access shows the captured cluster, lets you show or copy the kubeadmin password, copy the kubeconfig, and download it. The kubeconfig path no longer has to be entered: later OpenShift, GitOps and Splunk pages use the captured file (restored from the vault if removed). Entering a path remains available as an override.

## [0.1.49] - 2026-11-20

### Fixed
- The nightly **Run collection certification checks** workflow failed every day since Nov 11. `changelogs/config.yaml` lacked `changes_format: combined`, which made the `changelog` sanity test crash and hid every other result; the old DNS Manager changelog fragment used invalid sections. With that fixed, the real findings were cleaned up: trailing whitespace and indentation (pycodestyle), unused imports, f-strings without placeholders, a missing `check=` on `subprocess.run`, the disallowed `_` name, and interpreter lines on five scripts. A copy-pasted duplicate of the tests at the end of `roles/intersight_ucs_provision/tests/test_feature2_standalone.py` was removed.
- Eighty-odd legacy f-string log calls in three Intersight/DNS files are listed in `tests/sanity/ignore-*.txt` (new code should use lazy `%` logging).

### Added
- `scripts/run_sanity.sh` runs the same ansible-test sanity checks locally against the committed files (any ansible-core ref and Python), and `tests/test_sanity_hygiene.py` catches the common causes in seconds. The release workflow runs the hygiene test, the certification workflow also runs on pushes to `main`, and `docs/releasing.md` has a pre-tag checklist.

## [0.1.48] - 2026-11-20

### Fixed
- `test_vnic_api_results_report_unresolved_parent_explicitly[None]` failed since 0.1.x: a child resource such as a vNIC whose parent relationship was null was filed as a top-level object instead of raising "Unable to resolve ... parent". Null parent relationships on child resources are reported again; the organization Parent that every object carries is still ignored.

### Changed
- Install cluster answers every iServer prompt with N, so a failed virtual media mount ends with iServer's own message instead of an `EOFError` traceback, and prints a pointer to `scripts/vmedia_diagnose.py`.

## [0.1.47] - 2026-11-20

### Fixed
- `vmedia_diagnose.py mount` recognises Nginx log lines for image URLs that carry a query string such as `?noauto`.

## [0.1.46] - 2026-11-20

### Changed
- `vmedia_diagnose.py mount` prints the exact InsertMedia request body and the state and messages of the Redfish task the insert starts.

## [0.1.45] - 2026-11-20

### Changed
- `vmedia_diagnose.py mount --capture` accepts `--cimc-ip` and, when no CIMC address is known, records connection setup (SYN/RST) from every client on the web server port instead of skipping the capture.

## [0.1.44] - 2026-11-20

### Added
- `vmedia_diagnose.py mount --capture` records the CIMC's TCP traffic to the web server with tcpdump (root) and reports where the connection fails.

## [0.1.43] - 2026-11-20

### Added
- `scripts/vmedia_diagnose.py` (`inspect`, `mount`) diagnoses virtual media mount failures on FI attached blades by talking Redfish to the Fabric Interconnect directly: CIMC firmware, clock and network, every virtual media slot with the CIMC's own message, the web server certificate, a timestamped mount timeline, and the requests the CIMC makes to Nginx. See docs/openshift.md.

## [0.1.42] - 2026-11-19

### Fixed
- The bundled schema's `x-schema-version` was left at v0.1.36, so the `Publish release` workflow rejected every tag after it. The schema is regenerated for this release, and a test now fails when `VERSION` and the bundled schema stamp differ.

## [0.1.41] - 2026-11-19

### Fixed
- Intersight bulk updates (PATCH) failed with `The property 'macpool.Pool:pmoid' does not exist`: the internal `pmoid` key was removed from the working copy but still sent in the request body. It is now removed from the body.

## [0.1.40] - 2026-11-19

### Fixed
- Intersight Validate/Deploy stopped with `Vault file not found: ~/.config/cisco-ai-pods/vault.yaml` on appliances without that legacy per-user file. The environment check now uses the Intersight credentials the job exports from the selected environment's vault (`intersight_api_key_id`, `intersight_secret_key`) and reports a clear message when they are missing. The legacy vault is still used when the file exists.

## [0.1.39] - 2026-11-19

### Fixed
- `iso_web_server.image_base_url` and `image_upload_directory` are written without a trailing `/` (the trailing slash added in 0.1.38 broke the install script). The `/os-images` Nginx redirect is unchanged.

### Changed
- Prepare install no longer generates `manifests/ciliumconfig.yaml` (the current iserver version fails with it). The task is commented out in `roles/openshift_install/tasks/main.yaml` and `cilium-config.yaml.j2` is kept. `enable_hubble_metrics` and `enable_kube_proxy_replacement` are accepted but have no effect until it is re-enabled.

## [0.1.38] - 2026-11-17

### Fixed
- The OpenShift install seed writes `iso_web_server.image_base_url` and `image_upload_directory` with a trailing `/`, and the default media URL is `https://<appliance>/os-images` (Nginx only serves HTTPS).
- Nginx redirects `/os-images` to `/os-images/`; without the slash the request fell through to the UI and returned 404. Existing appliances need the one-time Nginx change in docs/rocky_linux_vm.md (the appliance file is `/etc/nginx/conf.d/automation-ui.conf`).

## [0.1.37] - 2026-11-17

### Changed
- Cilium settings are a `cilium` block under `openshift.install.bare_metal.cluster_networking`: `version` (required, replaces `container_network_version`), `enable_hubble_metrics` and `enable_kube_proxy_replacement` (both default `false`). An existing `container_network_version` must be replaced; Apply to YAML on Cluster Deployment does it.
- When the CNI is Cilium, Prepare install renders `cilium-config.yaml.j2` to `assisted-installer/manifests/ciliumconfig.yaml` (the CiliumConfig name iserver uses), including Hubble metrics, kube-proxy replacement and a single operator replica on single-node clusters.
- Cluster Deployment has Enable Hubble metrics and Replace kube-proxy checkboxes next to the Cilium version.

## [0.1.36] - 2026-11-17

### Fixed
- Install cluster (iserver) failed with `Key dns_search missing`. `cluster.json` now has `dns_search`, built from `cluster_networking.dns_search_domains` (comma-separated like `dns_ip`), or from `base_dns_domain` when no search domains are set.

## [0.1.35] - 2026-11-17

### Fixed
- Install cluster (iserver) failed with `'str' object does not support item assignment`: on Ansible 2.19 and newer `cluster.json` was written as a quoted JSON string instead of an object. `cluster.json` and `web.json` are now parsed and written as JSON objects on every Ansible version.
- The web server payload is written to `web.json`, the name iserver reads (it was `web_server.json`), and the template no longer emits a trailing comma for plain `http` image URLs.

## [0.1.34] - 2026-11-17

### Changed
- The OpenShift list on Cluster Deployment offers only the latest production release (default) and the latest stable release of each supported channel. A saved `cluster_version` that is not in the list (such as 4.20.16) is no longer added to it; the form shows the latest production release instead.
- The offline fallback release for 4.20 is 4.20.46.

## [0.1.33] - 2026-11-17

### Changed
- OpenShift 4.19, 4.20, 4.21, 4.22 and 5.0 are all supported, and `cluster_version` accepts 5.x releases.
- The OpenShift list on Cluster Deployment defaults to **Latest production release** (`the-latest-production-version`) and then offers the latest stable release of each supported channel, newest first. An earlier patch release in a supported channel is marked "older patch" instead of "pinned".
- The channel table has an **Assisted Installer** column (when the Console Registration login is available), and Apply warns when the chosen release is not offered by the installer.

## [0.1.32] - 2026-11-17

### Changed
- **Versions and container network** shows the latest stable release of each active OpenShift channel with Red Hat's support phase and its end date, and whether Cisco AI PODs supports the channel (like console.redhat.com/openshift/releases). It loads when the page opens. The OpenShift list offers only the latest stable release of a supported channel instead of every patch release. Releases come from iserver (Assisted Installer) or Red Hat's public update graph, support phases from Red Hat's public product life cycle API; no token is needed for the public sources.
- The drift check (`version_support_matrix.py check`) now reports policy drift: a supported OpenShift channel reaching end of life, and newer channels that are generally available. OpenShift no longer has a pinned "recommended" patch; it is always the latest stable release of a supported channel.
- New `version_support_matrix.py channels` command prints the channel table.

## [0.1.31] - 2026-11-17

### Changed
- Cluster Deployment cards are in alphabetical order: Cluster access, Node MAC addresses, Node SSH key, Versions and container network.

## [0.1.30] - 2026-11-17

### Added
- **Supported OpenShift and Cilium versions** (`scripts/version_support_matrix.py`): a maintained matrix of supported minor releases and the recommended patch, live version lists, and a drift check (`check`) for cron or CI. OpenShift versions come from iserver (the versions the Assisted Installer accepts), falling back to Red Hat's public update graph; Cilium versions come from your registry's Helm index (optional **Version catalog URL** on the Cilium Registry page), falling back to the tested versions in the matrix.
- Cluster Deployment **Versions and container network** card with restricted pick-lists and a Refresh button for each live list.
- Prepare install validates the OpenShift and Cilium versions against the matrix and stops with the reason.
- A weekly GitHub Actions job (`version-check.yml`) runs the drift check against the public sources.

### Changed
- `cluster_version` is optional and defaults to `the-latest-production-version`, so iserver installs the latest production OpenShift release unless you pin a supported version. The default is checked against what it resolves to; if that release is not supported yet, Prepare install asks you to pin one.

## [0.1.29] - 2026-11-17

### Changed
- **Cilium uses iserver's automated fixups; Prepare install (phase 1) no longer generates Cilium manifests.** The Cilium version is now set with the install settings (`cluster_networking.container_network_version`, next to `container_network_interface: Cilium`) and shown on the Cluster Deployment page (Container network (CNI) > Apply to YAML). Phase 1 writes the version into `cluster.json`, and iserver downloads the Isovalent manifests and fixes up the cluster pool CIDR and mask and the operator replicas. Prepare install fails with a clear message when Cilium is selected without a version.
- Cilium is no longer an operator setting: `openshift.operators.cilium` is removed from the schema, the OpenShift GitOps page, and the examples. Delete the block from an existing `operators.ezai.yaml` (or run Build from inputs on the OpenShift GitOps page, which removes it).
- **Install cluster** checks the Cilium registry when the install file selects Cilium (it previously looked at the operators file).

### Removed
- The Cilium manifest templates and tasks, and the settings only they used: `download_url`, `cluster_network`, `enable_kube_proxy_replacement`, and `enable_hubble_metrics`. iserver's fixups do not apply kube-proxy replacement or Hubble metrics; apply them after the install if needed.

## [0.1.28] - 2026-11-17

### Added
- **Cilium Registry** page (OpenShift > Cilium Registry): registers the registry host and identity token with iServer (`iserver set ocp cilium registry`) and verifies them. Choose the Isovalent registry for customers, or enter any other registry host name. The identity token is stored in the vault and masked in job logs.
- **Install cluster** checks the Cilium registry first when `openshift.operators.cilium` is configured, so an expired token stops the job before any node is touched.

### Changed
- The Isovalent registry registration moved from the OpenShift GitOps page to the Cilium Registry page (the read-only check stays on the GitOps page).

## [0.1.27] - 2026-11-17

### Fixed
- OpenShift install prep (`openshift_install` role) could not run, in check mode or for real. Four separate problems, found by running the phase 1 playbook end to end:
  - The temporary directory, saved variables, and manifest generator tasks were skipped in check mode, so Validate (check mode) failed with `object of type 'dict' has no attribute 'path'`. They now run in check mode; the generator writes to the temporary directory there, so Validate never writes install files.
  - `generate_server_and_nmstate_templates.py` was moved into the role without updating its paths and failed with "templates directory not found". It now takes `--templates-dir` and `--output-dir`, defaulting to the role's `templates/` and `<repository>/assisted-installer`, which is where the iserver step reads.
  - The role saved the OpenShift variables without their top-level `openshift:` key, so the generator found "No servers". 
  - A `set_fact` used a fact it defined in the same task; it is now two tasks.

## [0.1.26] - 2026-11-17

### Fixed
- Validate (check mode) on OpenShift Cluster Deployment failed with `object of type 'dict' has no attribute 'path'`: in check mode Ansible skipped the temporary model file that the sensitive-variable validation needs. The temporary-file, write, validate, and cleanup tasks now always run (`check_mode: false`) in the OpenShift, OpenShift phase 1/2, storage, and observability playbooks. They only write and remove a temporary file and run the read-only validator.

## [0.1.25] - 2026-11-17

### Fixed
- OpenShift Cluster Deployment no longer blocks Validate, Prepare install, or Install cluster on the Intersight API key, Fabric Interconnect, CIMC, or HGX BMC passwords. The install does not use them; they are still listed for reference from the Compute pages, and Collect MACs from Intersight and from BMC Redfish still check the credentials they need.

## [0.1.24] - 2026-11-17

### Fixed
- OpenShift Cluster Deployment no longer asks for the HGX BMC password when the Initial Inventory has no HGX nodes. The default HGX password is listed there only when an HGX node uses it; the HGX Servers page still offers it.

## [0.1.23] - 2026-11-17

### Changed
- Synchronize now confirms its work for Active Directory writes made over LDAP: it checks DNS up to 4 times, 60 seconds apart, stops as soon as every written record resolves, and fails with a clear message if some still do not resolve after about 4 minutes. The DNS service loads AD changes about every 3 minutes by default, not every minute as the previous messages said.

## [0.1.22] - 2026-11-17

### Added
- **WinRM fallback for Active Directory Synchronize.** When no LDAP bind works (for example the domain controller requires signing or TLS and has no LDAPS certificate), Synchronize connects to the domain controller over WinRM (NTLM, port 5985 then 5986) and uses the Windows DNS Server cmdlets to create or replace the A records. Validate is unchanged. Adds the `pywinrm` requirement.
- **Check DNS records** pre-check on the OpenShift Cluster Deployment page: fails unless every node, `api`, and `*.apps` name in the saved DNS Manager configuration resolves to its address (`dns_updater.py --check`).
- An optional Active Directory username in Passwords and secrets for accounts whose common name is not their logon name (`user@domain`).

### Changed
- A failed LDAP bind prints one clear error (including the signing/TLS explanation) instead of a traceback.

### Removed
- The unused `scripts/dns_validator.py` and the old file-based `inventory:` parsing in `dns_updater.py` and the DNS schema.

## [0.1.21] - 2026-11-17

### Changed
- DNS Manager no longer imports `everpure/everpure.ezai.yaml`; its format has no addresses for the arrays. Add Everpure, NetApp, VAST, or other storage arrays to Initial Inventory with the Storage array role and they are included with the Initial Inventory devices.
- Validate lists records that exist with a different address in their own "changed" section instead of as both missing and stale.

### Fixed
- Updated the DNS updater unit tests that still used made-up OpenShift and comparator behaviour; the DNS updater test suite passes.

## [0.1.20] - 2026-11-17

### Added
- **Synchronize writes A records to Active Directory DNS** over LDAP (AD-integrated zones). It finds the real zones from AD, creates missing records, and replaces the address of a record that exists with a different one. Other record types on the same name are kept, nothing is deleted, and a record outside any AD-integrated zone is reported as failed. If the domain controller refuses cleartext LDAP binds, it retries over LDAPS/StartTLS without verifying the certificate. The DNS service reads AD changes within about a minute.
- Validate assigns each record to its real AD zone instead of guessing it from the hostname.

### Changed
- Synchronize still reports "not implemented" and changes nothing for Infoblox, BlueCat, Efficient IP, and BIND.

## [0.1.19] - 2026-11-17

### Fixed
- DNS Manager: with "Use LDAP settings from Shared Services" the Passwords and secrets panel shows the Shared Services bind password as stored (entered on Initial Inventory) instead of asking for a separate Active Directory password; separate AD username/password fields appear only when shared LDAP is not used.

### Changed
- The Initial Inventory save message lists DNS Manager among the pages that pre-fill from it.

## [0.1.18] - 2026-11-17

### Fixed
- DNS Manager now reads the OpenShift install file, Everpure file, and Initial Inventory from the active environment (any environment name) instead of paths that only existed in a development checkout, so Generate Configuration finds the records on an installed appliance.
- Hostnames without a domain use the OpenShift base domain, then the Active Directory domain from Shared Services; hostnames that are already FQDNs are kept.
- Generate Configuration no longer inserts `example.com` placeholder records when nothing is found; it warns instead.
- The Shared Services LDAP bind password is no longer reported as missing: the DNS Manager page shows whether it is stored, and the Active Directory username and password fields are optional and default to the Shared Services bind account.
- Passwords and secrets lists only the credentials for the provider in the saved DNS configuration.

## [0.1.17] - 2026-11-17

### Fixed
- v0.1.16 could not be installed: `requirements.txt` pinned `ldap3>=4.1.0`, which does not exist (latest is 2.9.1), so `setup.sh` failed and the UI stayed down. It now requires `ldap3>=2.9.1`.
- Removed `pyad` from `requirements.txt`; it is Windows-only and unused.
- v0.1.16 shipped UI runtime data under `scripts/deployments/` (an example environment's DHCP, Initial Inventory, and site settings). It is no longer tracked and `scripts/deployments/` and `scripts/jobs/` are ignored.

## [0.1.16] - 2026-11-17

### Added
- **DNS Manager**: Web UI page and `scripts/dns_updater.py` to compare DNS records built from the OpenShift install, Initial Inventory, and Everpure inventories with Active Directory, Infoblox, BlueCat, Efficient IP, or BIND DNS. The schema (`dns_manager.json`) documents Required and Optional attributes for every provider.
- Pre-installation DNS validation (`scripts/dns_validator.py`) of node, API, and wildcard names before an OpenShift install.
- Active Directory validation queries the AD DNS server for each expected record and reports matching and missing records. Credentials come from the web UI vault; the Shared Services LDAP bind password is reused with shared LDAP settings.

### Fixed
- DNS Manager Validate and Synchronize buttons did nothing because the saved configuration was looked up in the wrong folder; they now run, and the updater reads the `dns.providers` / `dns.records` structure the UI writes.
- Generated DNS provider YAML no longer contains an unresolved `password` placeholder.
- Read activation workflow lookup and polling responses without configuration-object caching, avoiding an unhashable DotMap error while preserving workflow failure checks.

### Changed
- Synchronize stops with a "not implemented" error and makes no DNS changes: writing records is not implemented for any provider yet. Use Validate to see missing records.
- Move Intersight troubleshooting controls into a collapsed panel inside Automation on System (Orgs), UCS Domains, and UCS Servers; preserve per-page debug settings.

## [0.1.15] - 2026-11-16

### Added
- **Corrected BIOS and Adapter Template Checker**: Rewritten with correct Intersight API endpoints (bios/Policies, vnic/EthAdapterPolicies, vnic/FcAdapterPolicies).
  - Templates identified via organization filter (Moid: 5ddfd9ff6972652d31ee6582), not separate endpoints.
  - Discovers 49 BIOS templates (475 attributes), 23 Ethernet Adapter templates (18 attributes), 9 FC Adapter templates (13 attributes).
  - Generates JSON and Markdown reports for schema validation and compliance checking.
- **Platform-Specific Policy Attributes** for UCS Domain vs Unified Edge distinction:
  - Switch Control: LldpSettings, MacLearningSettings (UCS Domain + End Host mode), StpSettings.
  - VLAN Policy: AutoAllowOnInterSwitchPorts, AutoAllowOnSecureRouterRoles.
  - Pattern documented in POLICY_TEMPLATE_PATTERN.md for future policy enhancements.
- **Enhanced Attribute Filtering** in template difference checker:
  - Policy-specific exclusions (IsAesPrimaryKeySet for switch_control, etc.).
  - Proper handling of reference objects and read-only attributes.
  - Improved accuracy for compliance gap reporting.

### Fixed
- API endpoint mappings in template checker (critical):
  - BIOS: use bios/Policies (not compute/BiosProfileTemplates).
  - Ethernet Adapter: use vnic/EthAdapterPolicies (not ether/AdapterProfileTemplates).
  - FC Adapter: use vnic/FcAdapterPolicies (not fc/AdapterProfileTemplates).
  - Eliminated 403 errors and invalid compliance reports.
- JSON attribute extraction depth handling to capture only top-level attributes.
- Reference object filtering to exclude Profiles, Groups, Providers from compliance gaps.

### Changed
- Removed incorrect template objects checker (check_template_objects.py).
- Separated concerns: check_bios_adapter_templates.py handles template discovery and reporting.

## [0.1.14] - 2026-11-14

### Added
- **Template Difference Checker**: Standalone maintenance tool to analyze and report differences between local Jinja2 templates and Intersight API schemas.
  - Automatic template discovery across policies, pools, profiles, templates, and system configurations.
  - Multi-format report generation: JSON (machine-parseable), CSV (spreadsheet), Markdown (human-readable).
  - Bidirectional analysis identifying attributes missing in API or templates.
  - Console summary with sorted issue priority.
  - Verbose logging for detailed execution tracking.
- Framework for future Feature 2 (Dynamic Payload Adapter) integration with live API schema queries.
- 37 comprehensive unit tests covering template analysis, API schema handling, comparisons, and all report formats.
- Complete documentation for template difference checker tool (TEMPLATE_DIFFERENCE_CHECKER.md).

### Features
- **Template Analysis**: Extracts Jinja2 variables and JSON attributes from 100+ templates using AST and regex.
- **Category-Based Scanning**: Analyzes policies (78), pools (9), profiles (4), templates (8), and system (5) configurations.
- **Match Ratio Calculation**: Computes alignment percentage between template and API attributes.
- **Batch Processing**: Analyzes all 104 templates in <1 second with <50 MB memory.
- **Extensible Design**: Ready for live API integration and dynamic filtering in future releases.

## [0.1.13] - 2026-11-14

### Added
- PCIe Connectivity Policy firmware validation: check mode now validates that server firmware meets minimum requirement (6.0(1.252039)) before deploying PCIe connectivity policies.
- Firmware version comparison and validation module for semantic version checking.
- Comprehensive unit tests for firmware validation (20 test cases covering edge cases and error conditions).
- Clear warning documentation in X-Series compute policy examples highlighting PCIe firmware requirements.
- Formatted compatibility reports displayed at end of check mode logs for high visibility.

### Fixed
- Server firmware incompatibility detection during check mode prevents failed deployments due to PCIe policy firmware conflicts.

## [0.1.12] - 2026-11-12

### Added
- Per-page Intersight API debug level controls for GUI validation and deployment, including full level 7 output in job logs.
- Deployment wrapper `-dl` / `--debug-level` forwarding for scoped and complete Intersight runs.

### Fixed
- Associated server profiles inconsistent only because of `Not-activated` proceed to activation instead of failing deployment.
- Check for pending server activation after deployment, including changes introduced by deployment; activation failures still stop template synchronization.

## [0.1.7] - 2026-11-11

### Added
- PCIe connectivity policies: configurable CPU-to-GPU mappings and optional SmartNICs, with schema validation and server profile/template references.
- Post-deployment template synchronization for attached server and domain profiles, including A/B switch profiles.
- Chassis template-policy inheritance verification and reconciliation.

### Changed
- Redeploy synchronized profile changes once, activate pending server changes, and verify synchronization afterward.
- Deployment, activation, and synchronization failures or timeouts stop the run instead of reporting success.
- Check mode and detached profiles remain non-mutating; template-driven redeployment can require a server reboot.

## [0.1.6] - 2026-11-11

### Changed
- Intersight automatic tags use `managed-by: cisco-ai-pods` and `release: <VERSION>` instead of script-name/version keys.
- Runtime tags and bundled schema release metadata read VERSION rather than a duplicated schema version.
- Release validation rejects bundled `x-schema-version` values that do not match VERSION.

## [0.1.5] - 2026-11-11

### Fixed
- System (Orgs): deploy standalone organizations and resource groups without requiring organization-scoped policies or profiles.
- UI updates: create the log directory before starting the updater and wait for successful process execution.
- UI updates: report launcher failures with a journal command for diagnosis.

## [0.1.4] - 2026-11-11

### Added
- Initial Inventory: duplicate selected rows with fresh row IDs while preserving field values.
- Appliance builds: load build credentials from Ansible Vault and hash the temporary OS password via stdin.
- Appliance image: include tmux and configure sudo to find appliance tools in `/usr/local/sbin`.

### Fixed
- Claim Targets: accept FI and CIMC passwords of at least 8 characters, including target overrides, and display Cisco password guidelines.
- Credential validation errors report the actual minimum length.
- Normalize nested VLAN multicast policy references using the referenced organization's name prefix and suffix.
- Correct Intersight profile/template prefix and suffix schema references and name patterns; refresh the bundled schema.
- Remove the unused Ethernet Network Control policy from the domain example.

## [0.1.3] - 2026-10-24

### Added
- WebUI: select individual saved Intersight YAML files for domain/server validation and deployment.
- UCS Domains: read-only uplink connectivity validation with CDP/LLDP neighbors when available.
- WebUI: bulk download retained page or environment logs as ZIP archives.
- Domain switch-profile deployment progress logs, including PATCH submission and polling waits.
- Regression coverage for Intersight provisioning, domain connectivity, file selection, and log downloads.

### Changed
- Domain/server page deployments exclude System organization files; organization deployment remains on System (Orgs).
- Profile processing follows domain, chassis, then server dependency order.
- Domain and Unified Edge profiles honor `action: Deploy` on A/B switch profiles and wait for completion.
- Domain template attachment verifies template relationships and inherited policies before deployment.
- Documented retention of the latest 25 completed automation runs per page.

### Fixed
- Check mode tolerates missing dependencies on new deployments and reports deferred payload validation.
- Corrected System QoS JSON rendering, internal reserved VLAN handling, and example thermal policy references.
- Corrected domain template platform values, parent/child template ID resolution, and copied-state handling.
- Hardware serial lookups filter by Serial rather than Name and explicitly reject missing domain, chassis, or server hardware.

## [0.1.2] - 2026-10-19

### Added
- Initial Inventory: drag-and-drop ordering for imported and manually added nodes.
- Initial Inventory: bulk assignment of incrementing hostnames/IP addresses and roles to checked rows in displayed order.
- Initial Inventory: per-row and bulk Pool IP settings, persisted with blank addresses and excluded from DHCP reservations; imported X-Series compute nodes default to Pool IP.

### Changed
- Shared Services displays LDAP / Active Directory before Proxy settings.
- Bulk inventory edits allow temporary duplicate addresses while editing; Validate and Save identify conflicts before persisting.
- C845A nodes use the standalone UCS C-Series workflow with `target_platform: Standalone` and `server_family: UCSC845A`.
- C880A and C885A use the separate HGX Servers workflow and are excluded from generated Intersight claim inventory and profiles.
- Updated HGX examples, source and bundled schemas, help text, and inventory regression tests.

## [0.1.1] - 2026-10-19

### Added
- WebUI: Intersight pages reworked (System organizations, UCS Domains and UCS Servers with pools and policies, collapsed X-Series and Standalone variables).
- WebUI: Nexus Dashboard fabric POAP script and fabric seeding.
- WebUI: certificate management uploads (servers and domains), and multi-value policy secrets (local user, SNMP auth/priv, LDAP binding, MACsec).
- WebUI: YAML upload buttons for Network fabrics, Everpure, Intersight, System, HGX, OpenShift install/certificates/LDAP and Splunk Observability.
- WebUI: Everpure certificate uploads with passphrases, SNMP community strings and users, and per-appliance key/CSR generation.
- WebUI: OpenShift certificate CSRs include subject alternative names; ingress CN is `apps.<cluster>.<domain>`.
- WebUI: certificate private keys are committed to the deployments repository only inside the encrypted `certificate-keys.vault.yaml`.
- WebUI: push rendered OpenShift GitOps content to an external repository (`scripts/gitops_push.py`) and "Build from inputs".
- Ubuntu 26.04 support for the automation appliance.

### Changed
- Python 3.12 or later is required (Python 3.9 support dropped).
- Release workflow pinned to `ubuntu-24.04`.
- Stage 01 documentation no longer links to lab logs and lab inventories.

## [0.1.0] - 2026-05-21

### Added
- Initial public collection metadata and role-based deployment workflows for Cisco AI PODs.
- Documentation consolidation for OpenShift and Everpure guides.
- Role-level README files for OpenShift, Everpure, Portworx Enterprise, and Splunk Observability.

### Changed
- Updated lint-related role references and legacy module defaults for Kubernetes module groups.
