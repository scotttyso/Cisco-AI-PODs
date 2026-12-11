## DNS Manager

The cluster, the infrastructure, and the storage arrays all need forward (and reverse) DNS records before
OpenShift is installed. This page builds the list of A records for the deployment and compares it with your DNS
server. **Validate** reports what is missing or different; **Synchronize** creates the missing records.

### What is performed

| Action | What it does |
|---|---|
| Generate Configuration | Builds `dns/dns_config.ezai.yaml` from the sources you tick (OpenShift install file, Initial Inventory). |
| Validate DNS records | Resolves every record against the DNS server and reports matching, missing, changed, and stale records. Nothing is changed. |
| Synchronize DNS records | Creates missing forward and reverse zones, A records, and PTR records in Active Directory DNS and replaces records that have a different value. Nothing is deleted and other record types are kept. |

Active Directory is the implemented provider. Infoblox, BlueCat, Efficient IP, and BIND can be configured, but
Validate and Synchronize for them are not implemented yet.

### Steps

1. Save the **Initial Inventory** (devices, storage arrays with the *Storage array* role, and the LDAP shared
   service with its bind password) and the OpenShift cluster install file.
2. Pick the **provider** and tick the **sources**, then select **Generate Configuration**.
3. Review the YAML. The `records` list is what the actions use; edit it by hand if needed, then **Save**.
4. Enter the credentials under *Passwords and secrets* if the provider does not use the shared LDAP settings.
   Passwords go to the vault, never to the YAML.
5. Run **Validate** and review the report.
6. Run **Synchronize** and confirm. The job waits up to about four minutes and stops as soon as every record
   resolves. A run that ends with *Verified: all N records resolve* needs no further check.

### Guidelines

- A hostname without a domain gets the OpenShift base domain (or the Active Directory domain when there is
  none). A fully qualified hostname is kept as it is.
- Validate only queries DNS (port 53). Synchronize writes over LDAP and needs a working bind with permission to
  create records in the AD-integrated zones.
- Run Validate before the OpenShift install; the OpenShift page's *Check DNS records* pre-check uses this
  page's saved file.
