## DHCP Bootstrap

New CIMC, Fabric Interconnect, and Nexus management interfaces come up with DHCP before they can be claimed
or configured. This page builds a Kea DHCPv4 configuration from the Initial Inventory and installs it on this
deployment server so every device receives its planned address.

### What is performed

1. **Generate** the `dhcp` data model (`dhcp.yaml`) from the inventory: one reservation for each device that has
   a hostname, MAC address, and IP address, plus the subnet, DNS, NTP, and domain options from the shared
   services.
2. **Render and validate** writes the Kea configuration files only; the server is not touched.
3. **Install and start Kea** installs the service, writes the files, and starts it. It needs the local `sudo`
   password only when `sudo` asks for one; the password is used for that job and never stored.

### Steps

1. Complete **Initial Inventory** (MAC addresses, IP addresses, DNS, NTP, domain).
2. Choose the **bootstrap network** and the **listen interface(s)** facing it. With a DHCP relay, select the
   interface facing the relay. `*` is refused; Kea is never installed to listen on every interface.
   **Fill from inventory** resets these to the values suggested from the inventory addresses.
3. Set the optional gateway/router and the lease options. For Nexus switch POAP, set the **POAP / TFTP server**
   (option 66) to the Nexus Dashboard address and the **Boot file** (option 67) to `poap_dcnm.py`.
4. Choose whether to **serve only inventory devices**. When on, a device without a MAC address in the
   inventory is not answered.
5. Select **Generate from inventory**, review `dhcp.yaml`, then **Validate** and **Save**. Generating again
   replaces manual edits.
6. Run **Render and validate**, then **Install and start Kea**. Watch the run log for the final service check.

### Guidelines

- Use a dedicated bootstrap network or a relay; running a second DHCP server on the same segment causes
  address conflicts.
- Edit the YAML for anything beyond the inventory (extra subnets, per-host options). Hover a key for help.
- After devices are claimed in Intersight and moved to static addresses (Compute > Claim Targets), Kea is no
  longer needed for those devices.
- The playbook can also be run from a shell: `ansible-playbook 00-environment-prep/automation/playbooks/deploy_dhcp_server.yml -i <inventory> -e dhcp_hosts=localhost -e dhcp_vars_file=/path/to/dhcp.yaml -K`.
