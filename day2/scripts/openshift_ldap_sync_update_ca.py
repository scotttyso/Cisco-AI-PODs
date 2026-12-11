"""
Update the LDAP CA certificate used by OpenShift LDAP authentication.

Retrieves the certificate chain presented by the LDAP server over LDAPS (or
reads it from a file) and replaces ``ca.crt`` in both places the
openshift_auth role writes it:

  * ConfigMap ``ldap-ca-cert`` in ``openshift-config`` - trusted by the OAuth
    server for user logins
  * Secret ``ldap-sync`` in ``ldap-sync`` - trusted by the group sync job

Requires the ``openssl`` and ``oc`` CLIs, and an authenticated ``oc`` session
(or KUBECONFIG) with permission to patch secrets in the target namespace.

Environment Variables (optional, overridden by arguments):
    LDAP_SERVER: LDAP server hostname or IP
    LDAP_PORT: LDAPS port (default 636)
    LDAP_SYNC_NAMESPACE: OpenShift namespace (default ldap-sync)
    LDAP_SYNC_SECRET: Secret name (default ldap-sync)
    LDAP_OAUTH_CONFIGMAP: OAuth CA ConfigMap name (default ldap-ca-cert)
    LDAP_OAUTH_NAMESPACE: OAuth CA ConfigMap namespace (default openshift-config)
"""

import argparse
import base64
import json
import logging
import os
import re
import subprocess
import sys

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

CERT_PATTERN = re.compile(
    r'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----',
    re.DOTALL
)


def run(cmd: list, input_text: str = None, timeout: int = 60) -> subprocess.CompletedProcess:
    """Run a command and return the result, exiting with a clear message if the tool is missing."""
    try:
        return subprocess.run(
            cmd, input=input_text, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError:
        logger.error("'%s' not found in PATH", cmd[0])
        sys.exit(1)
    except subprocess.TimeoutExpired:
        logger.error("Timed out running: %s", ' '.join(cmd))
        sys.exit(1)


def get_ldap_certificates(server: str, port: int) -> str:
    """Return the PEM certificate chain presented by the LDAP server."""
    logger.info("Retrieving certificates from %s:%d", server, port)
    result = run(
        ['openssl', 's_client', '-showcerts', '-connect', f'{server}:{port}'],
        input_text='',
        timeout=30
    )
    certs = CERT_PATTERN.findall(result.stdout)
    if not certs:
        logger.error("No certificates retrieved from %s:%d", server, port)
        if result.stderr.strip():
            logger.debug(result.stderr.strip())
        sys.exit(1)
    return '\n'.join(certs) + '\n'


def describe_certificates(pem: str) -> None:
    """Log subject, issuer, and expiry of each certificate; exit if any is invalid."""
    for index, cert in enumerate(CERT_PATTERN.findall(pem), start=1):
        result = run(['openssl', 'x509', '-noout', '-subject', '-issuer', '-enddate'], input_text=cert)
        if result.returncode != 0:
            logger.error("Certificate %d is not valid PEM: %s", index, result.stderr.strip())
            sys.exit(1)
        logger.info("Certificate %d:\n  %s", index, result.stdout.strip().replace('\n', '\n  '))


def oc(args: list) -> subprocess.CompletedProcess:
    return run(['oc'] + args)


def update_resource(kind: str, namespace: str, name: str, pem: str) -> None:
    """Replace ca.crt in a secret (base64 data) or configmap (plain data) and verify it."""
    expected = base64.b64encode(pem.encode()).decode() if kind == 'secret' else pem

    result = oc(['get', kind, name, '-n', namespace, '-o', 'name'])
    if result.returncode != 0:
        logger.error(
            "%s '%s' not found in namespace '%s' (check 'oc whoami'): %s",
            kind, name, namespace, result.stderr.strip()
        )
        sys.exit(1)

    patch = json.dumps({'data': {'ca.crt': expected}})
    result = oc(['patch', kind, name, '-n', namespace, '-p', patch])
    if result.returncode != 0:
        logger.error("Failed to patch %s %s/%s: %s", kind, namespace, name, result.stderr.strip())
        sys.exit(1)
    logger.info(result.stdout.strip())

    result = oc(['get', kind, name, '-n', namespace, '-o', r'jsonpath={.data.ca\.crt}'])
    if result.returncode != 0 or result.stdout.strip() != expected.strip():
        logger.error("ca.crt in %s %s/%s does not match the new certificate", kind, namespace, name)
        sys.exit(1)
    logger.info("Verified: ca.crt in %s %s/%s updated", kind, namespace, name)


def main() -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='Update the LDAP CA (OAuth ConfigMap and ldap-sync secret) from the LDAP server certificate',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        '-s', '--server',
        default=os.environ.get('LDAP_SERVER'),
        help='LDAP server hostname or IP (env: LDAP_SERVER)'
    )
    parser.add_argument(
        '-p', '--port',
        type=int,
        default=int(os.environ.get('LDAP_PORT', 636)),
        help='LDAPS port (default: 636)'
    )
    parser.add_argument(
        '-n', '--namespace',
        default=os.environ.get('LDAP_SYNC_NAMESPACE', 'ldap-sync'),
        help='OpenShift namespace (default: ldap-sync)'
    )
    parser.add_argument(
        '-S', '--secret',
        default=os.environ.get('LDAP_SYNC_SECRET', 'ldap-sync'),
        help='ldap-sync secret name (default: ldap-sync)'
    )
    parser.add_argument(
        '--oauth-namespace',
        default=os.environ.get('LDAP_OAUTH_NAMESPACE', 'openshift-config'),
        help='Namespace of the OAuth CA ConfigMap (default: openshift-config)'
    )
    parser.add_argument(
        '--oauth-configmap',
        default=os.environ.get('LDAP_OAUTH_CONFIGMAP', 'ldap-ca-cert'),
        help='OAuth CA ConfigMap name (default: ldap-ca-cert)'
    )
    parser.add_argument(
        '-f', '--ca-file',
        help='Use this PEM file (e.g. the issuing CA chain) instead of retrieving certificates from the server'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Retrieve and display the certificates without modifying the cluster'
    )
    parser.add_argument(
        '-d', '--debug',
        action='store_true',
        help='Enable debug logging'
    )
    args = parser.parse_args()

    if args.debug:
        logger.setLevel(logging.DEBUG)

    if args.ca_file:
        try:
            with open(args.ca_file, encoding='utf-8') as handle:
                certs = CERT_PATTERN.findall(handle.read())
        except OSError as e:
            logger.error("Cannot read %s: %s", args.ca_file, e)
            sys.exit(1)
        if not certs:
            logger.error("No PEM certificates found in %s", args.ca_file)
            sys.exit(1)
        pem = '\n'.join(certs) + '\n'
    elif args.server:
        pem = get_ldap_certificates(args.server, args.port)
    else:
        parser.error("LDAP server (-s/--server or LDAP_SERVER) or --ca-file is required")

    describe_certificates(pem)

    if args.dry_run:
        logger.info("Dry run: cluster not modified")
        return

    update_resource('configmap', args.oauth_namespace, args.oauth_configmap, pem)
    update_resource('secret', args.namespace, args.secret, pem)


if __name__ == '__main__':
    main()
