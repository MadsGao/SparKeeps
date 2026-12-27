"""Build the public runtime and its independently installable archives."""
import hashlib
import importlib.metadata
import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path("backend").resolve()))
from capture_components import build_capture
from lgk.runtime_integrity import tree_hash

resources = Path(sys.argv[1]).resolve()
with Path("desktop/Info.plist").open("rb") as stream:
    info = plistlib.load(stream)
version, build = info["CFBundleShortVersionString"], info["CFBundleVersion"]
output = Path(f"dist/light-{build}").resolve()
output.mkdir(exist_ok=True)
site = resources / "python/lib/python3.12/site-packages"
if sys.version_info[:2] != (3, 12):
    raise SystemExit("公开包使用 CPython 3.12")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    requirements = root / "requirements.txt"
    subprocess.run(["uv","export","--locked","--no-dev","--no-emit-project","--prune","mlx-whisper",
                    "--output-file",requirements], stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["uv","pip","install","--python",sys.executable,"--target",site,
                    "--require-hashes","--no-deps","-r",requirements], check=True)
    # Console wrappers point at the build virtualenv. The app uses modules directly.
    shutil.rmtree(site / "bin", ignore_errors=True)
    lib = resources / "python/lib/libpython3.12.dylib"
    subprocess.run(["install_name_tool", "-id", "@rpath/" + lib.name, lib], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", lib], check=True)
    for config in site.parent.glob("_sysconfigdata*.py"):
        config.write_text(config.read_text().replace(sys.base_prefix, "/usr/local"))
    manifest = build_capture(site, root, output, version)
    asr = resources / "asr-engine"
    asr.mkdir()
    lock = {p["name"]:p for p in tomllib.loads(Path("uv.lock").read_text())["package"]}
    base = {dist.metadata["Name"].lower().replace("_", "-"): dist.version
            for dist in importlib.metadata.distributions(path=[str(site)])}
    for name in ["mlx-whisper", "tiktoken", "regex", "more-itertools"]:
        if name in base:
            if name == "mlx-whisper" or base[name] != lock[name]["version"]:
                raise RuntimeError(f"Unexpected bundled dependency: {name} {base[name]}")
            continue
        package = lock[name]
        req = root / (name + ".txt")
        req.write_text(name+"=="+package["version"]+" "+" ".join("--hash="+w["hash"] for w in package["wheels"]))
        subprocess.run(["uv","pip","install","--target",asr,"--python",sys.executable,"--require-hashes","--no-deps","-r",req],check=True)
    for item in json.loads(Path("desktop/compat-wheels.json").read_text()):
        name = item["filename"].split("-", 1)[0].replace("_", "-")
        if name in base:
            raise RuntimeError(f"ASR compatibility wheel overlaps the base runtime: {name}")
        wheel = root / item["filename"]
        urllib.request.urlretrieve(item["url"], wheel)
        with wheel.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != item["sha256"]:
                raise ValueError(f"ASR wheel checksum mismatch: {wheel.name}")
        with zipfile.ZipFile(wheel) as z:
            z.extractall(asr)
    from whisper_timing import prepare_timing
    prepare_timing(asr / "mlx_whisper/timing.py")
    for generated in ("bin", "build", ".lock"):
        entry = asr / generated
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink(missing_ok=True)
    manifest["asr"] = {
        "bundled": True, "version": lock["mlx-whisper"]["version"],
        "arch": "arm64", "minimum": "13.5", "tree": tree_hash(asr),
        "bytes": sum(path.stat().st_size for path in asr.rglob("*") if path.is_file()),
    }
(resources / "components.json").write_text(json.dumps(manifest,indent=2))
