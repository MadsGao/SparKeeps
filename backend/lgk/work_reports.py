"""Read the selected work's creator report and cache platform-reported daily values."""
import asyncio
import json
import time
from datetime import date, datetime, timedelta, timezone
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

import httpx

from . import db, jobs, metrics, platforms

SUPPORTED = {"douyin", "bilibili", "youtube", "x"}
_locks = WeakValueDictionary()


def current_owner(platform, key):
    if platform == "x":
        identity = (db.setting("x-profile") or {}).get("user_id")
    else:
        account = db.one("SELECT identity FROM accounts WHERE platform=? AND role='owner'", (platform,))
        identity = account and account["identity"]
    if not identity or not db.one("SELECT 1 FROM work_samples WHERE platform=? AND identity=? AND work_id=? LIMIT 1",
                                  (platform, identity, key)):
        raise jobs.JobError("NOT_FOUND", "当前连接的账号没有这条作品记录。")
    return identity


def cached(platform, identity, key):
    row = db.one("SELECT captured,series FROM work_reports WHERE platform=? AND identity=? AND work_id=?",
                 (platform, identity, key))
    return {"supported": platform in SUPPORTED, "series": json.loads(row["series"]) if row else [],
            "captured": row["captured"] if row else None,
            "fresh": bool(row and row["captured"] > time.time() - 3600)}


def daily_points(rows):
    result = {}
    for day, value in rows:
        day = date.fromisoformat(day).isoformat()
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError("Invalid daily value")
        number = float(value)
        if not number.is_integer() or number < 0:
            raise ValueError("Invalid daily count")
        if day in result and result[day] != int(number):
            raise ValueError("Conflicting daily observations")
        result[day] = int(number)
    if not result:
        raise jobs.JobError("REPORT_EMPTY", "平台暂未提供这条作品的逐日播放报表。")
    return sorted(result.items())


async def creator_report(page, platform, identity, key):
    if platform == "douyin":
        origin = "https://creator.douyin.com"
        profile = await page.request.get(origin + "/aweme/v1/creator/pc/user/info/", timeout=8000)
        user = await profile.json() if profile.ok else {}
        if user.get("status_code") != 0 or str(user.get("uid")) != identity:
            raise jobs.JobError("ACCOUNT_IDENTITY", "请在创作者中心确认当前抖音账号。")
        response = await page.request.get(origin + "/janus/douyin/creator/data/item_analysis/metrics_trend",
            params={"item_id": key, "trend_type": 1, "time_unit": 1, "metrics_group": "0,1,3", "metrics": "view_count"},
            headers={"Referer": origin + "/creator-micro/work-management/work-detail/" + key}, timeout=12000)
        report = await response.json() if response.ok else {}
        if report.get("status_code") != 0:
            raise jobs.JobError("REPORT_UNAVAILABLE", "抖音暂未返回这条作品的播放报表。")
        points = ((report.get("trend_map") or {}).get("view_count") or {}).get("0") or []
        return daily_points((datetime.strptime(p["date_time"], "%Y-%m-%d %H:%M:%S").date().isoformat(),
                             p["value"]) for p in points)

    origin = "https://member.bilibili.com"
    profile = await page.request.get("https://api.bilibili.com/x/web-interface/nav", timeout=8000)
    user = ((await profile.json()).get("data") or {}) if profile.ok else {}
    if not user.get("isLogin") or str(user.get("mid")) != identity:
        raise jobs.JobError("ACCOUNT_IDENTITY", "请在创作中心确认当前 B 站账号。")
    response = await page.request.get(origin + "/x/web/data/archive_diagnose/trend", params={"bvid": key, "type": "play"},
        headers={"Referer": origin + "/platform/upload-manager/article/data/" + key}, timeout=12000)
    report = await response.json() if response.ok else {}
    if report.get("code") != 0:
        raise jobs.JobError("REPORT_UNAVAILABLE", "B 站暂未返回这条稿件的逐日播放报表。")
    points = (report.get("data") or {}).get("last_30_day_tendency") or []
    return daily_points((metrics.creator_day(p["date_key"]), p["total_inc"]) for p in points)


async def read_youtube(identity, key):
    token = await asyncio.to_thread(metrics.youtube_token)
    end = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=15) as client:
        r = await client.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
            "ids": "channel==" + identity, "filters": "video==" + key, "metrics": "views", "dimensions": "day",
            "sort": "day", "startDate": (end - timedelta(days=29)).isoformat(), "endDate": end.isoformat()})
        r.raise_for_status()
        return daily_points(r.json().get("rows") or [])


async def read_x(key):
    token = await asyncio.to_thread(platforms.x_api_token)
    if not token:
        raise jobs.JobError("X_API_REQUIRED", "请先在设置里连接 X API。")
    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    async with platforms.x_api_client(token) as client:
        data = await platforms.x_api_read(client, "tweets/analytics", {"ids": key, "granularity": "daily",
            "start_time": (end - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_time": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "analytics.fields": "timestamped_metrics,impressions"})
    item = next((row for row in data.get("data") or [] if row.get("id") == key), {})
    return daily_points((p["timestamp"][:10], p["metrics"]["impressions"])
                        for p in item.get("timestamped_metrics") or [] if "impressions" in (p.get("metrics") or {}))


async def refresh(platform, key):
    identity = current_owner(platform, key)
    if platform not in SUPPORTED:
        return cached(platform, identity, key)
    lock = _locks.setdefault((platform, identity, key), asyncio.Lock())
    async with lock:
        report = cached(platform, identity, key)
        if report["fresh"]:
            return report
        try:
            if platform == "youtube":
                points = await read_youtube(identity, key)
            elif platform == "x":
                points = await read_x(key)
            else:
                points = await platforms.on_page(platform, "owner", None,
                    lambda page: creator_report(page, platform, identity, key))
        except (ValueError, KeyError, TypeError, OverflowError, httpx.HTTPError) as exc:
            raise jobs.JobError("REPORT_UNAVAILABLE", "平台的单条作品报表暂不可读，请稍后重试。") from exc
        if current_owner(platform, key) != identity:
            raise jobs.JobError("ACCOUNT_IDENTITY", "连接的账号已切换，请重新打开作品。")
        with db.connect(write=True) as connection:
            connection.execute("""INSERT INTO work_reports VALUES(?,?,?,?,?)
                                  ON CONFLICT(platform,identity,work_id) DO UPDATE SET
                                  captured=excluded.captured,series=excluded.series""",
                               (platform, identity, key, time.time(), db.pack(points)))
        return cached(platform, identity, key)
