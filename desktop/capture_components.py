"""Build capture components from the hash-locked wheel and pinned upstream ZIP."""
import hashlib
import shutil
import subprocess
import tarfile
import urllib.request

from lgk.runtime_integrity import (CFT_PAIR, CFT_REVISION, CFT_TREE, CFT_VERSION,
                                   driver_revision, tree_hash, verify_runtime)

CFT_URL = "https://storage.googleapis.com/chrome-for-testing-public/159.0.8154.6/mac-arm64/chrome-mac-arm64.zip"
CFT_SIZE = 201252789
CFT_ZIP_SHA256 = "43609676a41e29d1c7667935eb914a422eca98b2e49dcbfd6f3e9794202de12a"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download_cft(path):
    with urllib.request.build_opener(NoRedirect).open(CFT_URL, timeout=90) as source:
        if source.status != 200 or source.geturl() != CFT_URL:
            raise ValueError("unexpected CfT origin")
        with path.open("xb") as output:
            while chunk := source.read(1024**2):
                if output.tell() + len(chunk) > CFT_SIZE:
                    raise ValueError("oversized CfT download")
                output.write(chunk)


def extract_cft(path, browser):
    with path.open("rb") as stream:
        if path.stat().st_size != CFT_SIZE or hashlib.file_digest(stream, "sha256").hexdigest() != CFT_ZIP_SHA256:
            raise ValueError("unexpected CfT archive")
    if "com.apple.quarantine" in subprocess.check_output(["/usr/bin/xattr", path], text=True).splitlines():
        raise ValueError("quarantined CfT source")
    target = browser / f"chromium-{CFT_REVISION}"
    target.mkdir(parents=True)
    subprocess.run(["/usr/bin/ditto", "-x", "-k", path, target], check=True, timeout=120)
    if tree_hash(browser) != CFT_TREE:
        raise ValueError("unexpected extracted CfT tree")


def archive(name, directory, revision, output, version):
    digest_tree = tree_hash(directory)
    if name == "browser" and digest_tree != CFT_TREE:
        raise ValueError("unexpected CfT tree before archiving")
    filename = f"SparKeeps-{revision}-{name}-arm64.tar.gz"
    path = output / filename
    with tarfile.open(path, "w:gz", compresslevel=5) as tar:
        for child in sorted(directory.iterdir()):
            tar.add(child, arcname=child.name)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(version=revision, tree=digest_tree, arch="arm64", minimum="13.5", bytes=path.stat().st_size,
                sha256=digest, url=f"https://github.com/MadsGao/SparKeeps/releases/download/v{version}/{filename}")


def build_capture(site, root, output, version):
    driver = root / "driver"
    driver.mkdir()
    shutil.move(site / "playwright/driver", driver / "driver")
    module = site / "playwright/_impl/_driver.py"
    line = 'Path(inspect.getfile(playwright)).parent / "driver"'
    source = module.read_text()
    if source.count(line) != 1:
        raise ValueError("unexpected Playwright launcher")
    module.write_text(source.replace(line, f'Path(os.environ.get("LGK_DRIVER_PATH", {line}))'))
    shutil.copy2(next(site.glob("playwright-*.dist-info/licenses/LICENSE")), driver / "Playwright-LICENSE")
    if driver_revision(driver / "driver") != (CFT_PAIR, CFT_VERSION):
        raise ValueError("unreviewed browser/driver pair")
    verify_runtime("driver", driver, CFT_PAIR)
    path = root / "chrome-mac-arm64.zip"
    download_cft(path)
    return archive_capture(driver, path, root / "browser", output, version)


def archive_capture(driver, path, browser, output, version):
    verify_runtime("driver", driver, CFT_PAIR)
    extract_cft(path, browser)
    verify_runtime("browser", browser, CFT_PAIR, CFT_VERSION)
    return {name: archive(name, folder, CFT_PAIR, output, version)
            for name, folder in (("driver", driver), ("browser", browser))}


def prepare_local_browser(base, playwright_dir):
    """Keep the pinned macOS payload separate from Playwright's shared cache."""
    import tempfile
    from pathlib import Path

    verify_runtime("driver", playwright_dir, CFT_PAIR)
    root = base / CFT_PAIR
    if not root.exists():
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            path = Path(tmp) / "chrome-mac-arm64.zip"
            folder = Path(tmp) / "browser"
            download_cft(path)
            extract_cft(path, folder)
            verify_runtime("browser", folder, CFT_PAIR, CFT_VERSION)
            (folder / ".complete").touch()
            folder.rename(root)
    verify_runtime("browser", root, CFT_PAIR, CFT_VERSION)
    return root


if __name__ == "__main__":
    import sys
    from pathlib import Path

    import playwright

    print(prepare_local_browser(Path(sys.argv[1]).resolve(), Path(playwright.__file__).parent))
