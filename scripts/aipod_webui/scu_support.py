"""Which operating systems a Server Configuration Utility (SCU) image can install on which server models.

The SCU ISO carries the answer itself: ``drivers/<model>_catalog.json`` lists, per server model, every operating system
the utility has drivers for. The ISO is read directly (ISO 9660 with the Joliet names), so nothing has to be mounted
or extracted. Intersight fails an installation at about 22% when the operating system is not in that list, so the
install page checks it first."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

SECTOR = 2048
# Intersight vendor name -> operating system name used in the SCU catalogs
FLAVOURS = {"Ubuntu": "Ubuntu", "VMware": "ESXi", "Microsoft": "Server", "Red Hat": "RHEL", "SuSE": "SLES",
            "Rocky Linux": "Rocky", "CentOS": "CentOS"}
CATALOG = re.compile(r"_catalog\.json$", re.IGNORECASE)
_cache: dict[tuple[str, float], dict] = {}


# How the catalog names read to a person
DISPLAY = {"Server": "Windows Server", "HyperV": "Windows Hyper-V", "OEL": "Oracle Linux", "RHEL": "Red Hat Enterprise Linux",
           "SLES": "SUSE Linux Enterprise Server", "ESXi": "VMware ESXi", "Rocky": "Rocky Linux"}


class ScuError(Exception):
    pass


class Iso:
    """Minimal ISO 9660 reader that uses the Joliet tree, which keeps the long, mixed-case file names."""

    def __init__(self, path: Path):
        self.handle = path.open("rb")
        self.root = self._joliet_root()

    def __enter__(self) -> "Iso":
        return self

    def __exit__(self, *_args) -> None:
        self.handle.close()

    def _read(self, offset: int, size: int) -> bytes:
        self.handle.seek(offset)
        return self.handle.read(size)

    def _joliet_root(self) -> tuple[int, int]:
        sector = 16
        while True:
            block = self._read(sector * SECTOR, SECTOR)
            if len(block) < SECTOR or block[1:6] != b"CD001" or block[0] == 255:
                raise ScuError("The image has no Joliet file names, so its contents cannot be read.")
            if block[0] == 2 and block[88:91] in (b"%/@", b"%/C", b"%/E"):
                return struct.unpack("<I", block[158:162])[0], struct.unpack("<I", block[166:170])[0]
            sector += 1

    def entries(self, directory: tuple[int, int]) -> dict[str, tuple[int, int, bool]]:
        """name -> (first sector, size, is a directory)."""
        data = self._read(directory[0] * SECTOR, directory[1])
        found, position = {}, 0
        while position < len(data):
            length = data[position]
            if length == 0:
                position = (position // SECTOR + 1) * SECTOR
                continue
            record = data[position:position + length]
            position += length
            name = record[33:33 + record[32]]
            if name in (b"\x00", b"\x01"):
                continue
            text = name.decode("utf-16-be", "replace").split(";")[0]
            found[text] = (struct.unpack("<I", record[2:6])[0], struct.unpack("<I", record[10:14])[0],
                           bool(record[25] & 2))
        return found

    def directory(self, path: str) -> dict[str, tuple[int, int, bool]]:
        current = self.entries(self.root)
        for part in (item for item in path.split("/") if item):
            entry = current.get(part)
            if entry is None or not entry[2]:
                raise ScuError(f"{path} is not in the image.")
            current = self.entries((entry[0], entry[1]))
        return current

    def read(self, entry: tuple[int, int, bool]) -> bytes:
        return self._read(entry[0] * SECTOR, entry[1])


def numbers(text: str) -> tuple[int, ...]:
    """The numbers of a version label with trailing zeros dropped: ``7.0 U3`` and ``7.0.3`` are (7, 0, 3), ``8.0`` is (8,)."""
    found = [int(item) for item in re.findall(r"\d+", text or "")]
    while found and found[-1] == 0:
        found.pop()
    return tuple(found)


def load(path: Path) -> dict:
    """{"models": {model: {flavour: [version, ...]}}} for the utility ISO, cached until the file changes."""
    key = (str(path), path.stat().st_mtime)
    if key not in _cache:
        models: dict[str, dict[str, list[str]]] = {}
        with Iso(path) as iso:
            drivers = iso.directory("drivers")
            for name, entry in drivers.items():
                if not CATALOG.search(name) or entry[2]:
                    continue
                catalog = json.loads(iso.read(entry))
                systems: dict[str, list[str]] = {}
                for item in catalog.get("components", {}).get("operating_system", []):
                    versions = systems.setdefault(item.get("os_flavour") or "", [])
                    if item.get("os_version") and item["os_version"] not in versions:
                        versions.append(item["os_version"])
                for model in (catalog.get("platform") or {}).get("platform_supported_pids", []):
                    models[model.upper()] = systems
        if not models:
            raise ScuError("The image lists no server models; it does not look like a Server Configuration Utility.")
        _cache.clear()
        _cache[key] = {"models": models}
    return _cache[key]


def systems(path: Path, model: str) -> dict[str, list[str]] | None:
    """The operating systems (name -> versions) the utility installs on a server model; None when the model is not listed."""
    return load(path)["models"].get((model or "").upper())


def check(path: Path, model: str, vendor: str, version: str) -> dict:
    """Whether the utility can install this OS image on the model: state is supported, unsupported or unknown."""
    flavour = FLAVOURS.get(vendor or "")
    if flavour is None or "coreos" in (version or "").lower():
        return {"state": "unknown", "message": f"The utility's operating system list cannot be matched to {version}."}
    listed = systems(path, model)
    if listed is None:
        return {"state": "unknown", "message": f"{path.name} does not list the model {model}."}
    versions = listed.get(flavour, [])
    if any(numbers(item) == numbers(version) for item in versions) and numbers(version):
        return {"state": "supported", "message": ""}
    detail = f"supports {vendor} {', '.join(versions)}" if versions else f"has no {vendor} support"
    return {"state": "unsupported", "message": f"{path.name} {detail} on {model}, so {version} cannot be installed."}
