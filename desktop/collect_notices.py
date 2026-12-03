"""Copy the Python licence notices that the packaged distributions provide."""
from importlib.metadata import distributions
from pathlib import Path
from shutil import copyfile
import sys

resources = Path(sys.argv[1])
notices = resources / "ThirdPartyNotices"
notices.mkdir()
inventory = []
for package in sorted(distributions(), key=lambda dist: dist.metadata["Name"].lower()):
    name = package.metadata["Name"]
    inventory.append(f'{name} {package.version}')
    for relative in package.files or ():
        is_notice = "licenses" in relative.parts or relative.name.upper().startswith(
            ("LICENSE", "COPYING", "NOTICE", "AUTHORS")
        )
        if is_notice and ".." not in relative.parts:
            source = Path(package.locate_file(relative))
            if source.is_file():
                target = notices / name / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                copyfile(source, target)
(notices / "python-packages.txt").write_text("\n".join(inventory) + "\n")
runtime_licence = Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt"
if runtime_licence.exists():
    copyfile(runtime_licence, notices / "CPython-LICENSE.txt")
