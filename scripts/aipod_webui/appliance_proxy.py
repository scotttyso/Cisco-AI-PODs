"""Edit the appliance-wide HTTP/HTTPS proxy that aipod-config manages (curl, git, pip, ansible, UI jobs)."""

from __future__ import annotations

import ipaddress
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import yaml

PROXY_ENV = Path("/etc/aipod/proxy.env")
CONFIG_TOOL = Path("/usr/local/sbin/aipod-config")
PROXY_URL = re.compile(r"https?://([^\s'\"\\`/?#]+@)?([A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(:\d{1,5})?/?")
NO_PROXY_ENTRY = re.compile(r"[A-Za-z0-9._*:/\[\]-]+")
ADDRESS_KEYS = ("ip", "dhcp_ip")


def available() -> bool:
    """True on a standard appliance, where aipod-config can be run through sudo and systemd-run."""
    return CONFIG_TOOL.is_file() and shutil.which("systemd-run") is not None and shutil.which("sudo") is not None


def split_entries(text: str) -> list[str]:
    return list(dict.fromkeys(item for item in re.split(r"[,\s]+", text or "") if item))


def read_proxy(path: Path = PROXY_ENV) -> dict:
    """The proxy aipod-config last applied: {"http": url, "https": url, "no": [entries]}."""
    values = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip().isupper():
                values[name.strip()] = " ".join(shlex.split(value))
    except (OSError, ValueError):
        pass
    return {"http": values.get("HTTP_PROXY", ""), "https": values.get("HTTPS_PROXY", ""),
            "no": split_entries(values.get("NO_PROXY", ""))}


def validate(http: str, https: str, bypass: list[str]) -> tuple[str, str, list[str]]:
    """Normalized (http, https, bypass); 'none' in both URLs removes the proxy. Mirrors aipod-config."""
    http, https = (http or "").strip(), (https or "").strip()
    if not (http or https):
        raise ValueError("Enter an HTTP or HTTPS proxy URL, or 'none' to remove the proxy")
    if "none" in (http.lower(), https.lower()):
        if (http or https).lower() != (https or http).lower():
            raise ValueError("'none' cannot be combined with a proxy URL")
        return "none", "none", []
    for label, url in (("HTTP", http), ("HTTPS", https)):
        if url and not PROXY_URL.fullmatch(url):
            raise ValueError(f"The {label} proxy must look like http://[user:password@]host[:port] "
                             "(encode special characters in credentials as %XX)")
    for entry in bypass:
        if not NO_PROXY_ENTRY.fullmatch(entry):
            raise ValueError(f"Invalid bypass entry {entry!r}")
    return http, https, bypass


def proxy_input(http: str, https: str, bypass: list[str]) -> str:
    lines = [f"HTTP_PROXY={shlex.quote(http)}", f"HTTPS_PROXY={shlex.quote(https)}"]
    if bypass:
        lines.append(f"NO_PROXY={shlex.quote(','.join(bypass))}")
    return "\n".join(lines) + "\n"


def proxy_unit(now: float | None = None) -> str:
    return f"aipod-proxy-{time.strftime('%Y%m%d%H%M%S', time.localtime(now))}"


def apply_command(unit: str) -> list[str]:
    """Run aipod-config in its own transient unit; the proxy text goes in on stdin, never to disk."""
    if not re.fullmatch(r"aipod-proxy-[0-9]+", unit):
        raise ValueError("Invalid unit name")
    return ["sudo", "-A", "-p", "", "systemd-run", f"--unit={unit}", "--collect", "--quiet", "--pipe",
            str(CONFIG_TOOL), "--proxy", "-"]


def apply_proxy(http: str, https: str, bypass: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess:
    """Apply the proxy. When it changes, aipod-config restarts the UI, so the caller may never see a result."""
    http, https, bypass = validate(http, https, bypass)
    return subprocess.run(apply_command(proxy_unit()), input=proxy_input(http, https, bypass), capture_output=True,
                          text=True, timeout=120, check=False, env=environment)


def _addresses(node, found: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ADDRESS_KEYS and isinstance(value, str):
                found.append(value)
            else:
                _addresses(value, found)
    elif isinstance(node, list):
        for item in node:
            _addresses(item, found)


def management_addresses(inventory_dir: Path, rows: list[dict]) -> list[str]:
    """Device IPv4 addresses from the initial inventory and the generated stage inventory host_vars.

    Python's urllib (used by Ansible) matches NO_PROXY by host or domain suffix only, so devices are listed
    individually instead of as CIDR ranges.
    """
    found = [str(row.get("ip", "")) for row in rows]
    for path in sorted((Path(inventory_dir) / "host_vars").glob("*.yml")):
        try:
            _addresses(yaml.safe_load(path.read_text(encoding="utf-8")), found)
        except (OSError, yaml.YAMLError):
            continue
    addresses = []
    for value in found:
        try:
            addresses.append(str(ipaddress.IPv4Address(value.strip())))
        except ValueError:
            continue
    return sorted(dict.fromkeys(addresses), key=ipaddress.IPv4Address)
