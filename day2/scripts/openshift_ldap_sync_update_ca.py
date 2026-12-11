"""
Update the LDAP CA certificate used by the OpenShift ldap-sync secret.

Retrieves the certificate chain presented by the LDAP server over LDAPS and
replaces the ``ca.crt`` key in the ldap-sync secret.

Requires the ``openssl`` and ``oc`` CLIs, and an authenticated ``oc`` session
(or KUBECONFIG) with permission to patch secrets in the target namespace.

Environment Variables (optional, overridden by arguments):
    LDAP_SERVER: LDAP server hostname or IP
    LDAP_PORT: LDAPS port (default 636)
    LDAP_SYNC_NAMESPACE: OpenShift namespace (default ldap-sync)
    LDAP_SYNC_SECRET: Secret name (default ldap-sync)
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


def update_secret(namespace: str, secret: str, pem: str) -> None:
    """Replace ca.crt in the secret and verify the change."""
    encoded = base64.b64encode(pem.encode()).decode()

    result = oc(['get', 'secret', secret, '-n', namespace, '-o', 'name'])
    if result.returncode != 0:
        logger.error(
            "Secret '%s' not found in namespace '%s' (check 'oc whoami'): %s",
            secret, namespace, result.stderr.strip()
        )
        sys.exit(1)

    patch = json.dumps({'data': {'ca.crt': encoded}})
    result = oc(['patch', 'secret', secret, '-n', namespace, '-p', patch])
    if result.returncode != 0:
        logger.error("Failed to patch secret: %s", result.stderr.strip())
        sys.exit(1)
    logger.info(result.stdout.strip())

    result = oc(['get', 'secret', secret, '-n', namespace, '-o', r'jsonpath={.data.ca\.crt}'])
    if result.returncode != 0 or result.stdout.strip() != encoded:
        logger.error("ca.crt in secret %s/%s does not match the retrieved certificate", namespace, secret)
        sys.exit(1)
    logger.info("Verified: ca.crt in secret %s/%s updated", namespace, secret)


def main() -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='Update ca.crt in the OpenShift ldap-sync secret from the LDAP server certificate',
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
        help='Secret name (default: ldap-sync)'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Retrieve and display the certificates without patching the secret'
    )
    parser.add_argument(
        '-d', '--debug',
        action='store_true',
        help='Enable debug logging'
    )
    args = parser.parse_args()

    if args.debug:
        logger.setLevel(logging.DEBUG)

    if not args.server:
        parser.error("LDAP server is required (-s/--server or LDAP_SERVER)")

    pem = get_ldap_certificates(args.server, args.port)
    describe_certificates(pem)

    if args.dry_run:
        logger.info("Dry run: secret %s/%s not modified", args.namespace, args.secret)
        return

    update_secret(args.namespace, args.secret, pem)


if __name__ == '__main__':
    main()
