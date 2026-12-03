import json
import time
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from . import db, jobs


# The client reports covered ranges in ten-thousandths of the whole work.
Position = Annotated[int, Field(ge=0, le=10000, strict=True)]
Track = Literal["article", "transcript", "polished", "gallery", "video"]


class Checkpoint(BaseModel):
    version: int = Field(ge=0)
    track: Track
    ranges: list[tuple[Position, Position]] = Field(max_length=1000)
    session: str = Field(pattern=r"^[a-f0-9-]{36}$")
    elapsed: int = Field(ge=0, le=86400000)

    @model_validator(mode="after")
    def validate_ranges(self):
        if any(start >= end for start, end in self.ranges):
            raise ValueError("阅读进度区间无效")
        return self


def threshold():
    return db.setting("read_threshold", 50)


def state(row):
    progress = json.loads(row["reading"])
    return {
        "read_at": row["read_at"],
        "ignored": bool(row["ignored"]),
        "version": row["reading_version"],
        "percent": max((coverage(ranges) // 100 for ranges in progress.get("tracks", {}).values()), default=0),
    }


def coverage(ranges):
    return sum(end - start for start, end in ranges)


def merge(ranges):
    merged = []
    for start, end in sorted(ranges, key=tuple):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged


def save(content_id, checkpoint):
    with db.connect(write=True) as connection:
        row = connection.execute("SELECT * FROM contents WHERE id=?", (content_id,)).fetchone()
        if not row:
            raise jobs.JobError("NOT_FOUND", "找不到这条作品。")
        if row["ignored"] or row["read_at"] or row["reading_version"] != checkpoint.version:
            return state(row)
        progress = json.loads(row["reading"])
        tracks = progress.setdefault("tracks", {})
        track = checkpoint.track
        tracks[track] = merge(tracks.get(track, []) + checkpoint.ranges)
        sessions = progress.setdefault("sessions", {})
        previous = sessions.pop(checkpoint.session, 0)
        sessions[checkpoint.session] = max(previous, checkpoint.elapsed)
        progress["elapsed"] = progress.get("elapsed", 0) + max(0, checkpoint.elapsed - previous)
        if len(sessions) > 32:
            del sessions[next(iter(sessions))]
        target = threshold() * 100
        video_read = coverage(tracks.get("video", [])) >= target
        other_read = progress["elapsed"] >= 8000 and any(
            coverage(ranges) >= target for name, ranges in tracks.items() if name != "video"
        )
        updated = connection.execute(
            "UPDATE contents SET reading=?, read_at=? WHERE id=? RETURNING *",
            (db.pack(progress), time.time() if video_read or other_read else None, content_id),
        ).fetchone()
        return state(updated)


def restore(connection, content_id):
    connection.execute(
        """UPDATE contents SET ignored=0, read_at=NULL, queued_at=?, reading='{}',
           reading_version=reading_version+1 WHERE id=? AND (ignored=1 OR read_at IS NOT NULL)""",
        (time.time(), content_id),
    )
