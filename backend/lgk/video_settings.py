"""Video preferences share the library settings table. No download side effects."""
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from . import db


class VideoSettings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    playback_mode: Literal["online", "local"] = "online"
    auto_transcribe: bool = True
    auto_download: bool = False
    video_cache_days: Literal[1, 3, 7, 15, 30, 0] = 3
    clear_read_videos: bool = True

    @field_validator("video_cache_days", mode="before")
    @classmethod
    def integer_days(cls, value):
        if type(value) is not int:
            raise ValueError("Expected an integer day count")
        return value


def preferences(changes: VideoSettings | None = None):
    with db.connect(write=changes is not None) as connection:
        keys = (*VideoSettings.model_fields, "cache_days")
        values = {key: json.loads(value) for key, value in connection.execute(
            f"SELECT key,value FROM settings WHERE key IN ({','.join('?' for _ in keys)})", keys
        )}
        values.setdefault("video_cache_days", values.pop("cache_days", 3))
        if changes is not None:
            values.update(changes.model_dump(exclude_unset=True))
        if values["video_cache_days"] == 0:
            values["clear_read_videos"] = False
        result = VideoSettings(**values)
        if changes is not None:
            for key, value in result.model_dump().items():
                db.set_value(connection, key, value)
        return result
