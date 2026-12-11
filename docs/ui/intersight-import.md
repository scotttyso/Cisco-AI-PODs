## Import Configuration

Reads existing pools, policies, profiles, and templates from Intersight and writes them as YAML files that follow
the Cisco AI PODs schema (`schema/cisco-ai-pods.json`). Use it to bring a configuration that was built in the
Intersight GUI under this automation. Nothing is changed in Intersight.

### What is imported

- Only attributes the schema defines are written. The schema maps every attribute to the Intersight API property it
  comes from, so anything else Intersight returns is ignored.
- Values equal to the schema default are left out, which keeps the files short. Required attributes (such as `name`)
  are always written.
- Relationships between objects are written as names: a profile lists the names of its policies, and a policy or
  profile that belongs to another (shared) organization is written as `organization/name`.
- Child objects the schema keeps inside a policy (VLANs, VSANs, LDAP servers and groups, vNICs, vHBAs, IP pool
  blocks, tags) are included.
- Profiles are imported with the default action (`No-op`) so deploying the file never re-runs an action.
- Secrets such as passwords and keys are never returned by Intersight. Set them in the vault and reference them
  from the YAML as usual.

### Steps

1. Enter the Intersight API key ID and secret key (they are stored in the vault) and select
   **Connect and load organizations**. The Intersight URL defaults to the one used on Claim Targets.
2. Select the organizations, then the pool, policy, profile, and template types to look for. **All** and **None**
   change a whole category. Optionally enter text the name must contain.
3. Select **Find configuration**. Every object found is listed and selected.
4. Uncheck what you do not want, choose where to save the files, and select **Import selected**.
5. Review each generated file. A schema check runs on every file and reports anything the schema rejects.
6. Reload the page and open the destination page (UCS Domains or UCS Servers). The files appear in its Variables
   list as `uploads/import-<organization>-<category>.ezai.yaml` and are validated and deployed with that page.

### Guidelines

- Choose the destination that matches what you imported: domain and chassis objects belong on UCS Domains; server
  objects belong on UCS Servers (X-Series or Standalone).
- One file is written for each organization and category. Importing again replaces the same file names.
- Policies from a shared organization are not copied; import the shared organization too, or keep them in Intersight
  and reference them as `organization/name`.
- Review the result before deploying. Settings that the schema cannot express are reported as warnings.
