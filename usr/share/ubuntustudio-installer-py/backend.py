"""Backend logic for Ubuntu Studio Installer.

Handles apt-cache queries, dpkg status checks, package installation
via qapt-batch, and package removal via the recursive autoremove flow.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

from i18n import _

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

APP_TITLE = _("Ubuntu Studio Installer")

ICON_PATH = "/usr/share/icons/hicolor/scalable/apps/ubuntustudio-installer.svg"

INSTALLER_FIX = "/usr/sbin/ubuntustudio-installer-fix"

# The metapackages offered for install / removal.
METAPACKAGES: tuple[str, ...] = (
    "ubuntustudio-lowlatency-settings",
    "ubuntustudio-performance-tweaks",
    "ubuntustudio-audio",
    "ubuntustudio-graphics",
    "ubuntustudio-photography",
    "ubuntustudio-publishing",
    "ubuntustudio-video",
    "ubuntustudio-wallpapers",
    "ubuntustudio-menu",
    "ubuntu-edu-music",
)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class PackageInfo:
    """Describes a single metapackage row for the checklist."""

    name: str
    description: str
    installed: bool


# ---------------------------------------------------------------------------
# System helpers
# ---------------------------------------------------------------------------


def dpkg_installed(package: str) -> bool:
    """Return True if *package* is currently installed."""
    try:
        result = subprocess.run(
            ["dpkg", "-s", package],
            capture_output=True,
            text=True,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False


def apt_cache_description(package: str) -> str:
    """Return the short description for *package* from ``apt-cache``."""
    try:
        result = subprocess.run(
            ["apt-cache", "search", f"^{package}$"],
            capture_output=True,
            text=True,
        )
        for line in result.stdout.strip().splitlines():
            if line.startswith(package):
                # Format: "package-name - Some description"
                parts = line.split(" - ", 1)
                if len(parts) == 2:
                    return parts[1].strip()
        return ""
    except FileNotFoundError:
        return ""


def apt_cache_depends(package: str) -> list[str]:
    """Return the direct dependency names of *package* from ``apt-cache``."""
    try:
        result = subprocess.run(
            ["apt-cache", "depends", package],
            capture_output=True,
            text=True,
        )
        deps: list[str] = []
        for line in result.stdout.strip().splitlines():
            if ":" in line:
                dep = line.split(":", 1)[1].strip()
                # Filter out architecture markers like "386"
                if dep and dep != "386":
                    deps.append(dep)
        return deps
    except FileNotFoundError:
        return []


def update_apt_cache() -> bool:
    """Run ``qapt-batch --update`` to refresh the package cache.

    Returns True on success.
    """
    try:
        result = subprocess.run(["qapt-batch", "--update"])
        return result.returncode == 0
    except FileNotFoundError:
        # qapt-batch not available, try apt-get
        try:
            result = subprocess.run(
                ["pkexec", "apt-get", "update"],
                capture_output=True,
            )
            return result.returncode == 0
        except FileNotFoundError:
            return False


def build_package_table() -> list[PackageInfo]:
    """Query dpkg / apt-cache and return a list of :class:`PackageInfo`
    for every metapackage in :data:`METAPACKAGES`."""
    table: list[PackageInfo] = []
    for pkg in METAPACKAGES:
        installed = dpkg_installed(pkg)
        description = apt_cache_description(pkg)
        table.append(PackageInfo(name=pkg, description=description, installed=installed))
    return table


def install_packages(packages: list[str]) -> bool:
    """Install *packages* using ``qapt-batch``.  Returns True on success."""
    if not packages:
        return True
    try:
        result = subprocess.run(
            ["qapt-batch", "--install", "--qwindowtitle", APP_TITLE] + packages,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False


def run_installer_fix() -> bool:
    """Run the privileged installer-fix script via ``pkexec``."""
    try:
        result = subprocess.run(["pkexec", INSTALLER_FIX])
        return result.returncode == 0
    except FileNotFoundError:
        return False


def autoremove_packages(packages: list[str]) -> bool:
    """Auto-mark dependencies and autoremove *packages* via ``pkexec``.

    This mirrors the original bash script's recursive call to itself
    with package names as arguments.
    """
    if not packages:
        return True
    try:
        result = subprocess.run(
            ["pkexec", "/usr/bin/ubuntustudio-installer-py", "--autoremove"]
            + packages,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False


def autoremove_packages_cli(packages: list[str]) -> None:
    """Mark dependencies as auto and run ``apt-get autoremove``.

    This is the function called when the script is invoked with
    ``--autoremove <pkg> …`` (under pkexec, as root).
    """
    for pkg in packages:
        deps = apt_cache_depends(pkg)
        for dep in deps:
            subprocess.run(["apt-mark", "auto", dep], capture_output=True)
        subprocess.run(["apt-get", "autoremove", pkg, "-y"])
