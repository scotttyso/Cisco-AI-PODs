# Update the LDAP CA Certificate in the OpenShift ldap-sync Secret

## Overview

The `openshift_ldap_sync_update_ca.py` script retrieves the certificate chain presented by the LDAP server over LDAPS (or reads it from a file) and replaces `ca.crt` in both places the `openshift_auth` role writes it:

| Resource | Used by |
|----------|---------|
| ConfigMap `ldap-ca-cert` in `openshift-config` | OpenShift OAuth server, for user logins (`x509: certificate signed by unknown authority` at login means this is stale) |
| Secret `ldap-sync` in `ldap-sync` | LDAP group sync job |

Updating only one of them leaves the other failing. The OAuth pods restart on their own after the ConfigMap changes; allow a few minutes (`oc get pods -n openshift-authentication`).

## Prerequisites

- Python 3.12+ (standard library only)
- `openssl` and `oc` CLIs in `PATH`
- Network access from the host to the LDAP server (LDAPS port)
- An authenticated `oc` session (`oc login ...` or `KUBECONFIG`) with permission to patch the ConfigMap in `openshift-config` and the secret in `ldap-sync`

## Usage

```bash
# Review what would be retrieved, without changing the cluster
python day2/scripts/openshift_ldap_sync_update_ca.py -s ldap-server.example.com --dry-run

# Update the ConfigMap and secret from the server's certificate
python day2/scripts/openshift_ldap_sync_update_ca.py -s ldap-server.example.com

# Update from an exported CA chain file instead
python day2/scripts/openshift_ldap_sync_update_ca.py -f ca-chain.pem
```

| Option | Environment Variable | Default | Description |
|--------|----------------------|---------|-------------|
| `-s`, `--server` | `LDAP_SERVER` | (required) | LDAP server hostname or IP |
| `-p`, `--port` | `LDAP_PORT` | `636` | LDAPS port |
| `-n`, `--namespace` | `LDAP_SYNC_NAMESPACE` | `ldap-sync` | OpenShift namespace |
| `-S`, `--secret` | `LDAP_SYNC_SECRET` | `ldap-sync` | ldap-sync secret name |
| `--oauth-namespace` | `LDAP_OAUTH_NAMESPACE` | `openshift-config` | OAuth CA ConfigMap namespace |
| `--oauth-configmap` | `LDAP_OAUTH_CONFIGMAP` | `ldap-ca-cert` | OAuth CA ConfigMap name |
| `-f`, `--ca-file` | | | PEM file to use instead of retrieving from the server |
| `--dry-run` | | | Show certificates, do not modify the cluster |
| `-d`, `--debug` | | | Enable debug logging |

The script exits non-zero on any failure.

## What It Does

1. Retrieves the certificate chain with `openssl s_client -showcerts` (or reads `--ca-file`).
2. Validates each certificate and logs its subject, issuer, and expiry.
3. Patches `data.ca.crt` in the OAuth ConfigMap, then in the ldap-sync secret (base64-encoded), reading each back to verify.

The server normally sends only its own certificate. Go (used by OpenShift) accepts that if the LDAP URL hostname matches the certificate, but it breaks whenever the server certificate is renewed. For a durable fix, export the issuing CA (for Active Directory Certificate Services, the root/intermediate CA certificate in PEM) and pass it with `--ca-file`.

## Troubleshooting

### No certificates retrieved
Check the server name, port, and network path: `openssl s_client -connect <server>:636 </dev/null`.

### Resource not found / Forbidden
Confirm the login with `oc whoami`, then check `oc get configmap ldap-ca-cert -n openshift-config` and `oc get secret ldap-sync -n ldap-sync`.

### Login still fails with "unknown authority"
Confirm the ConfigMap content matches the LDAP certificate or its issuing CA, wait for the `openshift-authentication` pods to restart, and ensure the LDAP URL hostname matches the certificate (`openssl s_client -connect <server>:636 </dev/null | openssl x509 -noout -ext subjectAltName`).
