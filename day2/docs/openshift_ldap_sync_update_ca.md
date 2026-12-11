# Update the LDAP CA Certificate in the OpenShift ldap-sync Secret

## Overview

The `openshift_ldap_sync_update_ca.py` script retrieves the certificate chain presented by the LDAP server over LDAPS and replaces `ca.crt` in the `ldap-sync` secret (namespace `ldap-sync`). Run it when the LDAP server certificate or its CA chain is renewed.

It is equivalent to:

```bash
openssl s_client -showcerts -connect ldap-server:636 </dev/null 2>/dev/null \
  | awk '/BEGIN CERTIFICATE/,/END CERTIFICATE/' > ca.crt
oc patch secret ldap-sync -n ldap-sync \
  -p="{\"data\":{\"ca.crt\":\"$(base64 -w 0 ca.crt)\"}}"
```

and adds validation of the retrieved certificates and verification of the updated secret.

## Prerequisites

- Python 3.12+ (standard library only)
- `openssl` and `oc` CLIs in `PATH`
- Network access from the host to the LDAP server (LDAPS port)
- An authenticated `oc` session (`oc login ...` or `KUBECONFIG`) with permission to get and patch secrets in the `ldap-sync` namespace

## Usage

```bash
# Review what would be retrieved, without changing the cluster
python day2/scripts/openshift_ldap_sync_update_ca.py -s ldap-server.example.com --dry-run

# Update the secret
python day2/scripts/openshift_ldap_sync_update_ca.py -s ldap-server.example.com
```

| Option | Environment Variable | Default | Description |
|--------|----------------------|---------|-------------|
| `-s`, `--server` | `LDAP_SERVER` | (required) | LDAP server hostname or IP |
| `-p`, `--port` | `LDAP_PORT` | `636` | LDAPS port |
| `-n`, `--namespace` | `LDAP_SYNC_NAMESPACE` | `ldap-sync` | OpenShift namespace |
| `-S`, `--secret` | `LDAP_SYNC_SECRET` | `ldap-sync` | Secret name |
| `--dry-run` | | | Show certificates, do not patch the secret |
| `-d`, `--debug` | | | Enable debug logging |

The script exits non-zero on any failure.

## What It Does

1. Retrieves the certificate chain from the LDAP server with `openssl s_client -showcerts`.
2. Validates each certificate and logs its subject, issuer, and expiry.
3. Confirms the secret exists, then patches `data.ca.crt` with the base64-encoded chain.
4. Reads the secret back and confirms `ca.crt` matches the retrieved chain.

The chain includes the server certificate and any intermediates the server sends, the same as the manual command.

## Troubleshooting

### No certificates retrieved
Check the server name, port, and network path: `openssl s_client -connect <server>:636 </dev/null`.

### Secret not found / Forbidden
Confirm the login with `oc whoami` and that the secret exists: `oc get secret ldap-sync -n ldap-sync`.
