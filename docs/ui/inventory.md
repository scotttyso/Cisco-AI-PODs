## Initial Inventory

The inventory is the starting point for every other page. It lists the devices in the POD (servers, fabric
interconnects, Nexus switches, storage arrays) with their hostnames, MAC addresses, and bootstrap IP
addresses, and it holds the **shared services** (DNS, NTP, timezone, domain, LDAP, proxy) that later pages reuse.
Nothing is deployed from this page; it only saves data for the environment shown in the header.

### What is saved

| Data | Used by |
|---|---|
| Devices (hostname, role, MAC, IP) | DHCP reservations, Nexus Dashboard nodes, Claim Targets, profile names, DNS records |
| Shared services | DHCP options, Nexus Dashboard, Intersight policies, OpenShift, DNS Manager |
| Proxy and LDAP settings | Every page that reaches the internet or a directory |

### Steps

1. **Check the environment.** The *Environment* banner names the active environment. Create or copy an
   environment in the *Environment* card; each environment keeps its own inventory, page files, and vault.
2. **Import the order spreadsheets** (`.xlsx`). Hostnames, serial numbers, models, and MAC addresses are read
   from each sheet. Re-importing a workbook adds or refreshes rows; it does not duplicate them.
3. **Review the device table.** Edit cells directly, add rows manually, or drag rows by the handle beside the
   hostname to change the order. The detected **Role** drives which pages use the device.
4. **Assign names and addresses in bulk.** Check the rows, enter a starting hostname (the last number is
   incremented, keeping zero padding) and/or a starting IP address, optionally choose a Role, and select
   **Apply to checked rows**. Blank inputs leave a field unchanged.
5. **Use Pool IP where an Intersight pool supplies the address.** Pool IP rows get no DHCP reservation and do
   not consume an IP in the sequence (for example UCS X-Series compute nodes).
6. **Complete the shared services.** Enter DNS servers, search domains, NTP servers, the domain name, and the
   timezone. Add the LDAP / Active Directory settings and proxy settings if the site uses them. **Add
   recommended bypass entries** fills the proxy bypass list for the cluster, service, and bootstrap domains.
7. **Validate, then Save.** Validation reports duplicate hostnames or IP addresses and invalid values. Save
   writes the inventory only when it is valid.

### Guidelines

- Only overrides are stored; defaults detected on this server (for example the DNS servers it uses) are not
  copied into the file.
- C880A and C885A servers (and any C845A you assign the HGX/MGX role) use the HGX workflow and are left out of
  Intersight claiming and generated profiles.
- Storage arrays that should get DNS records need the **Storage array** role.
- Run this page first. Changing the inventory later changes the values suggested on DHCP Bootstrap and the
  Compute pages; regenerate those pages' files afterward.
