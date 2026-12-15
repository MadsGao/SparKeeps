"""Integrity checks shared by the desktop builder and runtime."""
import hashlib
import json
import platform
import plistlib
import subprocess
import stat as mode
from functools import lru_cache


# Independently reviewed against the official mac-arm64 ZIP. Never derive
# these values from the artifact being built, installed or reused.
CFT_VERSION = "159.0.8154.6"
CFT_REVISION = "1255"
CFT_PAIR = f"pw-1.65.1-chromium-{CFT_REVISION}"
CFT_TREE = "159cc24ab0305bc30f1194c8fc25f99955f0d01dd36e06e47234147d7fcddb94"


@lru_cache(maxsize=16384)
def _digest(path, fingerprint):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_hash(path):
    stat = path.stat()
    return _digest(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns, stat.st_mtime_ns))


def tree_hash(folder, *, installed_browser=False):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("invalid runtime root")
    entries = []
    for path in sorted(folder.rglob("*")):
        stat = path.lstat()
        # Playwright writes an empty host-check cache after first launch.
        # Never allow it in the upstream ZIP or the packaged archive.
        if path == folder / ".complete" or (
            installed_browser and path == folder / f"chromium-{CFT_REVISION}/DEPENDENCIES_VALIDATED"
        ):
            if not mode.S_ISREG(stat.st_mode) or stat.st_nlink != 1 or stat.st_size or stat.st_mode & 0o111:
                raise ValueError("invalid runtime marker")
            continue
        if path.is_symlink():
            if path.readlink().is_absolute() or not path.resolve(strict=True).is_relative_to(folder.resolve()):
                raise ValueError("external symlink")
            value = ["link", str(path.readlink())]
        elif path.is_dir():
            value = ["dir"]
        elif path.is_file():
            value = ["file", bool(stat.st_mode & 0o111),
                     _digest(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns, stat.st_mtime_ns))]
        else:
            raise ValueError("invalid runtime entry")
        entries.append([str(path.relative_to(folder)), value])
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def verify_signature(path, identifier, team):
    requirement = f'anchor apple generic and identifier "{identifier}" and certificate leaf[subject.OU] = "{team}"'
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + requirement, str(path)],
                   check=True, capture_output=True, timeout=45)


def driver_revision(driver):
    package = driver / "package"
    version = json.loads((package / "package.json").read_text())["version"]
    browsers = json.loads((package / "browsers.json").read_text())["browsers"]
    chromium = next(item for item in browsers if item["name"] == "chromium")
    return f'pw-{version}-chromium-{chromium["revision"]}', chromium["browserVersion"]


def check_cft_signature(app):
    # This one pinned tree has a linker-generated ad hoc signature only.
    # Any distribution signature must pass strict verification. Never catch
    # failed verification and reinterpret it as a digest-only artifact.
    metadata = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", app],
                              check=True, capture_output=True, text=True, timeout=30).stderr.splitlines()
    if ("Signature=adhoc" in metadata and "TeamIdentifier=not set" in metadata
            and "Sealed Resources=none" in metadata
            and not any(line.startswith("Authority=") for line in metadata)):
        return
    verify_signature(app, "com.google.chrome.for.testing", "EQHXZ8M8AV")


def verify_runtime(name, folder, version, browser_version=None, *, installed_browser=False):
    """Authenticate the specific pair before any self-test or launch."""
    if version != CFT_PAIR or platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("unsupported browser pair or host")
    if name == "driver":
        driver = folder / "driver"
        if driver_revision(driver) != (CFT_PAIR, CFT_VERSION):
            raise ValueError("unexpected driver revision")
        verify_signature(driver / "node", "node", "HX7739G8FX")
        return driver / "node"
    if (name != "browser" or browser_version != CFT_VERSION
            or tree_hash(folder, installed_browser=installed_browser or (folder / ".complete").is_file()) != CFT_TREE):
        raise ValueError("unexpected browser version or tree")
    app = folder / f"chromium-{CFT_REVISION}/chrome-mac-arm64/Google Chrome for Testing.app"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if (info["CFBundleShortVersionString"] != CFT_VERSION
            or info["CFBundleIdentifier"] != "com.google.chrome.for.testing"):
        raise ValueError("unexpected browser metadata")
    binary = app / "Contents/MacOS/Google Chrome for Testing"
    with binary.open("rb") as stream:
        if stream.read(8) != bytes.fromhex("cffaedfe0c000001"):  # Mach-O 64, CPU_TYPE_ARM64
            raise ValueError("unexpected browser architecture")
    check_cft_signature(app)
    return binary
