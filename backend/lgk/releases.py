"""Render the public Mac release notes without allowing embedded HTML."""
import httpx
from fastapi import HTTPException
from markdown_it import MarkdownIt

RELEASES = "https://api.github.com/repos/MadsGao/SparKeeps/releases"
markdown = MarkdownIt("commonmark", {"html": False}).disable("image")
markdown.validateLink = lambda url: url.startswith(("https://", "http://"))


async def release_notes():
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(RELEASES, params={"per_page": 30})
            response.raise_for_status()
        releases = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "暂时无法读取更新日志") from exc
    return [
        {
            "id": f"github-{release['id']}",
            "version": release["tag_name"],
            "date": release["published_at"][:10],
            "published_at": release["published_at"],
            "html": markdown.render((release.get("body") or "")[:40000]),
        }
        for release in releases
        if not release["draft"] and not release["prerelease"]
        and release["published_at"]
        and any(asset["name"].endswith("-macOS-arm64.dmg") for asset in release["assets"])
    ]
