## AI Defense

Cisco AI Defense protects AI models and the applications built on them. It covers two areas:

- **Validation:** scans models and runs automated red-team tests to find safety and security weaknesses before
  an application goes to production.
- **Runtime protection:** guardrails that inspect prompts and responses and block unsafe or non-compliant
  traffic.

This section of the Automation UI is where the AI Defense configuration for the POD will be managed, after the
Kubernetes cluster and its workloads are deployed. No automation runs from this page yet.

### Guidelines

- Deploy the OpenShift cluster (Kubernetes tab) first; AI Defense protects workloads that run there.
- Keep API keys and tenant credentials in the vault, not in the YAML files.
