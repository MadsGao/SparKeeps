"""Read only named cover and avatar cache entries. Never request a remote URL."""

from contextlib import closing
from hashlib import sha256
import os
import re
import sqlite3
import stat


def cached(root, folder, key):
    if folder not in ("covers", "avatars") or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", key):
        return
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        directory = os.open(root / folder, flags | os.O_DIRECTORY)
    except OSError:
        return
    try:
        for ext in ("jpeg", "png", "webp"):
            try:
                fd = os.open(key + "." + ext, flags | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(fd)
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_uid != os.getuid()
                        or info.st_nlink != 1
                        or not 0 < info.st_size <= 16 * 1024**2
                    ):
                        continue
                    data = stream.read(info.st_size + 1)
                    if len(data) == info.st_size:
                        return data
            except OSError:
                continue
    finally:
        os.close(directory)


def avatar(url):
    return sha256(url.encode()).hexdigest() if url else ""


def rows(path, selection=None):
    if selection is not None and not (selection["work"] or selection["creator"]):
        return
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("snapshot unavailable")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        works = tuple(selection["work"]) if selection is not None else ()
        authors = tuple(selection["creator"]) if selection is not None else ()
        work_sql = "" if selection is None else " WHERE id IN (" + ",".join("?" for _ in works) + ")"
        author_sql = "" if selection is None else " WHERE id IN (" + ",".join("?" for _ in authors) + ")"
        creators = {}
        for identity, paused, url in db.execute("SELECT id,paused,profile_avatar FROM creators" + author_sql, authors):
            creators[identity] = (paused, [avatar(url)] if url else [])
        for cid, url in db.execute("""SELECT creator_id,author_avatar FROM contents
                WHERE subscription_verified=1 AND creator_id IS NOT NULL AND author_avatar!=''
                AND creator_id IN (SELECT id FROM creators """ + author_sql + ") ORDER BY discovered DESC", authors):
            if cid in creators and avatar(url) not in creators[cid][1]:
                creators[cid][1].append(avatar(url))
        for key, (paused, urls) in creators.items():
            yield "creator", key, urls, paused
        for cid, url, saved, feed in db.execute("""SELECT id,author_avatar,
                (favorite=1 AND creator_id IS NULL AND NOT EXISTS(
                    SELECT 1 FROM sources WHERE content_id=contents.id AND kind='monitor'))
                    OR EXISTS(SELECT 1 FROM sources WHERE content_id=contents.id AND kind='share'),
                subscription_verified=1 AND creator_id IN (SELECT id FROM creators) AND NOT EXISTS(
                    SELECT 1 FROM hidden_subscription_posts WHERE content_id=contents.id)
                FROM contents""" + work_sql + " ORDER BY id", works):
            if saved:
                yield "item", cid, [avatar(url)], None
            if feed:
                yield "feed", cid, [avatar(url)], None
