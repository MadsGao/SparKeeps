"""Fixed, exclusive local installation shared by the desktop and cli/install.sh."""
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import stat
import sys

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {
    "cli": ("cli/sparkeeps", ".local/bin/sparkeeps", 0o700),
    "skill": ("skills/sparkeeps/SKILL.md", ".agents/skills/sparkeeps/SKILL.md", 0o600),
}


def _directory(stack, root, parts, create=False):
    def opened(path, parent=None):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        stack.callback(os.close, fd)
        return fd

    fd = opened(root)
    for part in parts:
        if create:
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
        fd = opened(part, fd)
    return fd


def _read(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 2**20:
            raise OSError("invalid file")
        return file.read(), info.st_mode


def source(stack, target):
    path = Path(TARGETS[target][0])
    return _read(_directory(stack, ROOT, path.parent.parts), path.name)[0]


def available():
    with ExitStack() as stack:
        return all(source(stack, target) for target in TARGETS)


def installed(home, target):
    path = Path(TARGETS[target][1])
    try:
        with ExitStack() as stack:
            data, mode = _read(_directory(stack, home, path.parent.parts), path.name)
            return data == source(stack, target) and (target != "cli" or bool(mode & stat.S_IXUSR))
    except OSError:
        return False


def install(home, targets):
    if not home.is_absolute() or home == Path("/"):
        raise PermissionError()
    with ExitStack() as stack:
        planned = []
        for target in targets:
            _, dest, mode = TARGETS[target]
            data = source(stack, target)
            path = Path(dest)
            parent = _directory(stack, home, path.parent.parts, create=True)
            try:
                os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                planned.append((parent, path.name, mode, data))
            else:
                raise FileExistsError()
        for parent, name, mode, data in planned:
            temporary = ".sparkeeps-" + secrets.token_hex(16)
            fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(data)
                    os.fchmod(file.fileno(), mode)
                # Publish complete bytes atomically. link never replaces a racing destination.
                os.link(temporary, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
            finally:
                os.unlink(temporary, dir_fd=parent)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and (len(args) != 1 or args[0] not in TARGETS):
        sys.exit("用法 sh cli/install.sh [cli|skill]")
    try:
        install(Path(os.environ["HOME"]), args or TARGETS)
    except FileExistsError:
        sys.exit("目标已存在，未覆盖。")
    except (KeyError, OSError):
        sys.exit("安装失败，请检查安装资源和目录权限。")
    print("安装完成")
