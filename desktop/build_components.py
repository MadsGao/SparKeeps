"""Build the public runtime and its independently installable archives."""
import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

resources = Path(sys.argv[1]).resolve()
with Path("desktop/Info.plist").open("rb") as stream:
    info = plistlib.load(stream)
version, build = info["CFBundleShortVersionString"], info["CFBundleVersion"]
output = Path(f"dist/light-{build}").resolve()
output.mkdir(exist_ok=True)
site = resources / "python/lib/python3.12/site-packages"
if sys.version_info[:2] != (3, 12):
    raise SystemExit("公开包使用 CPython 3.12")
manifest = {}


def archive(name, directory):
    filename = f"SparKeeps-{version}-{build}-{name}-arm64.tar.gz"
    path = output / filename
    with tarfile.open(path, "w:gz", compresslevel=5) as tar:
        for child in sorted(directory.iterdir()):
            tar.add(child, arcname=child.name)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest[name] = dict(version=build, minimum="13.5", bytes=path.stat().st_size,
                          sha256=digest, url=f"https://github.com/MadsGao/SparKeeps/releases/download/v{version}/{filename}")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    requirements = root / "requirements.txt"
    subprocess.run(["uv","export","--locked","--no-dev","--no-emit-project","--prune","mlx-whisper",
                    "--output-file",requirements], stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["uv","pip","install","--python",sys.executable,"--target",site,
                    "--require-hashes","--no-deps","-r",requirements], check=True)
    driver = root / "driver"
    driver.mkdir()
    shutil.move(site / "playwright/driver", driver / "driver")
    module = site / "playwright/_impl/_driver.py"
    line = 'Path(inspect.getfile(playwright)).parent / "driver"'
    source = module.read_text()
    assert source.count(line) == 1
    module.write_text(source.replace(line, f'Path(os.environ.get("LGK_DRIVER_PATH", {line}))'))
    shutil.copy2(next(site.glob("playwright-*.dist-info/licenses/LICENSE")), driver / "Playwright-LICENSE")
    archive("driver", driver)
    browser = root / "browser"
    browser.mkdir()
    revision = json.loads((driver / "driver/package/browsers.json").read_text())["browsers"]
    chromium_revision = next(item["revision"] for item in revision if item["name"] == "chromium")
    folder = Path("data/browser-engines") / f"chromium-{chromium_revision}"
    shutil.copytree(folder, browser / folder.name, symlinks=True)
    archive("browser", browser)
    asr = root / "asr"
    asr.mkdir()
    lock = {p["name"]:p for p in tomllib.loads(Path("uv.lock").read_text())["package"]}
    for name in ["mlx-whisper","tiktoken","regex","more-itertools"]:
        package = lock[name]
        req = root / (name + ".txt")
        req.write_text(name+"=="+package["version"]+" "+" ".join("--hash="+w["hash"] for w in package["wheels"]))
        subprocess.run(["uv","pip","install","--target",asr,"--python",sys.executable,"--require-hashes","--no-deps","-r",req],check=True)
    for item in json.loads(Path("desktop/compat-wheels.json").read_text()):
        wheel = root / item["filename"]
        urllib.request.urlretrieve(item["url"], wheel)
        with wheel.open("rb") as f:
            assert hashlib.file_digest(f,"sha256").hexdigest() == item["sha256"]
        with zipfile.ZipFile(wheel) as z:
            z.extractall(asr)
    module = asr / "mlx_whisper/transcribe.py"
    source = module.read_text()
    assert source.count("from .timing import add_word_timestamps") == 1
    module.write_text(source.replace("from .timing import add_word_timestamps\n","").replace(
        "                    add_word_timestamps(", "                    from .timing import add_word_timestamps\n                    add_word_timestamps("))
    archive("asr", asr)
(resources / "components.json").write_text(json.dumps(manifest,indent=2))
