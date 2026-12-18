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
2. Select the organizations, then the system objects (organizations and resource groups), pools, policies, profiles,
   and templates to look for. **All** and **None** change a whole category. Optionally enter text the name must
   contain. **Import tags** is off by default: the automation adds its own tags, so they do not need to be defined.
3. Select **Find configuration**. Every object found is listed and selected.
4. Uncheck what you do not want and select **Import selected**.
5. Under **Save to the Intersight pages**, choose the page for the pools, policies, profiles, and templates (UCS
   Domains, UCS Servers - X-Series, or UCS Servers - Standalone) and how to save them. Organizations and resource
   groups always go to Organizations.
   - **Replace the page's default files** puts everything in the page's own files, for example `policies.ezai.yaml`,
     `pools.ezai.yaml`, `templates.ezai.yaml` and `profiles.ezai.yaml` on UCS Domains, and overwrites them. A type
     that the default example does not list still goes to the page's file for its category (on UCS Servers, policies
     without a file of their own go to `management.ezai.yaml`). Only a category the page has no file for, such as
     pools on UCS Servers - Standalone, goes to the uploads folder. Files an earlier import left in the uploads
     folder (`import-*.ezai.yaml` with the import header) are deleted when you save, so nothing is defined twice.
   - **Add as uploaded files** keeps the default files and writes one `import-<organization>-<category>.ezai.yaml`
     per organization and category to the uploads folder.
6. Review each generated file in its editor. It has the same schema help as the other Intersight pages (hover for
   descriptions, Ctrl+Space for completion), a schema check result, and can be edited before saving.
7. Select **Save files**, then **Reload** so Organizations, UCS Domains, and UCS Servers show the saved files in their
   Variables lists. They are validated and deployed with that page.

### Guidelines

- Choose the page that matches what you imported: domain and chassis objects belong on UCS Domains; server objects
  belong on UCS Servers (X-Series or Standalone).
- Replacing overwrites the saved file. Use the restore button in the page's Variables toolbar to bring back the
  repository example.
- Resource groups are imported with their targets (and blade or rack-mount serial numbers) when Intersight lists
  them by id. Groups that hold everything (the default group) or use other rules, such as license tiers, are
  written without a list and the rule is reported.
- Policies from a shared organization are not copied; import the shared organization too, or keep them in Intersight
  and reference them as `organization/name`.
- Review the result before deploying. Settings that the schema cannot express are reported as warnings.
