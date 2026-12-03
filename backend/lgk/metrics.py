import asyncio
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import keyring
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from . import db, jobs, llm, platforms

SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
YOUTUBE_SECRET = db.credential_key("youtube")
CREATOR_TZ = ZoneInfo("Asia/Shanghai")


def creator_day(timestamp):
    return datetime.fromtimestamp(timestamp, CREATOR_TZ).date().isoformat()


def youtube_config():
    location = Path(os.environ.get("LGK_YOUTUBE_CLIENT", db.DATA / "youtube-client.json"))
    return location.is_file()


def authorize_google():
    location = Path(os.environ.get("LGK_YOUTUBE_CLIENT", db.DATA / "youtube-client.json"))
    if not location.is_file():
        raise jobs.JobError("YOUTUBE_CLIENT", "YouTube 授权需要项目的 Google 桌面 OAuth 配置。")
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(location), SCOPES, autogenerate_code_verifier=True)
        creds = flow.run_local_server(host="127.0.0.1", port=0, timeout_seconds=180,
                                      authorization_prompt_message="", success_message="授权已收到，可以返回灵感库。")
        keyring.set_password(llm.SERVICE, YOUTUBE_SECRET, creds.to_json())
    except Exception as exc:
        raise jobs.JobError("YOUTUBE_AUTH", "Google 授权未完成，请重新连接频道。") from exc


def youtube_token():
    secret = keyring.get_password(llm.SERVICE, YOUTUBE_SECRET)
    if not secret:
        raise jobs.JobError("LOGIN_REQUIRED", "请先在创作者中心授权 YouTube 频道。")
    creds = Credentials.from_authorized_user_info(json.loads(secret), SCOPES)
    if creds.expired or not creds.valid:
        try:
            creds.refresh(Request())
        except GoogleAuthError as exc:
            raise jobs.JobError("LOGIN_REQUIRED", "YouTube 授权已失效，请重新连接。") from exc
        keyring.set_password(llm.SERVICE, YOUTUBE_SECRET, creds.to_json())
    return creds.token


async def youtube_metrics(days):
    token = await asyncio.to_thread(youtube_token)
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(headers=headers, timeout=20) as client:
            channel = await client.get("https://youtube.googleapis.com/youtube/v3/channels",
                                       params={"mine": "true", "part": "snippet,statistics"})
            channel.raise_for_status()
            channels = channel.json().get("items", [])
            if len(channels) != 1:
                raise jobs.JobError("YOUTUBE_CHANNEL", "授权需要对应一个可读的 YouTube 频道。")
            item = channels[0]
            report = await client.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
                "ids": f"channel=={item['id']}", "startDate": start.isoformat(), "endDate": end.isoformat(),
                "metrics": "views", "dimensions": "day", "sort": "day",
            })
            report.raise_for_status()
    except httpx.HTTPError as exc:
        raise jobs.JobError("METRICS_UNAVAILABLE", "YouTube 未返回报表，请检查授权和两个 API 是否已启用。") from exc
    values = report.json().get("rows", [])
    subscribers = item["statistics"].get("subscriberCount")
    return {"identity": item["id"], "name": item["snippet"]["title"],
            "posts": int(item["statistics"]["videoCount"]), "metric": "views",
            "fans": int(subscribers) if subscribers is not None and not item["statistics"].get("hiddenSubscriberCount") else None,
            "value": sum(row[1] for row in values) if values else None,
            "period_start": values[0][0] if values else None, "period_end": values[-1][0] if values else None,
            "coverage": "频道 Analytics 有返回的日期", "trend": values}


def number(value):
    match = re.fullmatch(r"([\d,.]+)\s*([万亿KMB萬億]?)", value.strip(), re.I)
    if not match:
        return None
    scale = {"万": 1e4, "萬": 1e4, "亿": 1e8, "億": 1e8, "K": 1e3, "M": 1e6, "B": 1e9}
    try:
        return int(float(match[1].replace(",", "")) * scale.get(match[2].upper(), 1))
    except (OverflowError, ValueError):
        return None


async def bili_archives(page, identity, name, days):
    archive_url = "https://member.bilibili.com/x/web/archives"
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    end = date.today().isoformat()
    counts = []
    works = []
    selected = 0
    known_dates = 0
    seen = set()
    total = None
    reached_start = False
    for page_number in range(1, 6):
        response = await page.request.get(
            archive_url, params={"status": "pubed", "pn": page_number, "ps": 50, "coop": 1},
            headers={"Referer": "https://member.bilibili.com/platform/upload-manager/article"}, timeout=12000,
        )
        if not response.ok:
            raise jobs.JobError("METRICS_UNAVAILABLE", "B 站稿件后台未返回已发布作品数据。")
        try:
            result = await response.json()
        except ValueError as exc:
            raise jobs.JobError("METRICS_UNAVAILABLE", "B 站稿件后台响应不是报表数据。") from exc
        if result.get("code") != 0 or not isinstance(data := result.get("data"), dict):
            raise jobs.JobError("METRICS_UNAVAILABLE", "无法读取 B 站已发布稿件，请检查主号创作中心。")
        rows = data.get("arc_audits")
        page_info = data.get("page") or {}
        if isinstance(page_info.get("count"), int):
            total = page_info["count"]
        if not isinstance(rows, list):
            raise jobs.JobError("METRICS_UNAVAILABLE", "B 站稿件列表格式已变化。")
        if not rows:
            reached_start = True
            break
        oldest = None
        for row in rows:
            archive = row.get("Archive") or {}
            bvid = archive.get("bvid")
            published = archive.get("pubtime") or archive.get("ptime") or archive.get("ctime")
            if not bvid or bvid in seen:
                continue
            seen.add(bvid)
            if not isinstance(published, (int, float)) or published <= 0:
                continue
            known_dates += 1
            day = creator_day(published)
            oldest = min(oldest or day, day)
            if not start <= day <= end:
                continue
            selected += 1
            count = (row.get("stat") or {}).get("view")
            if type(count) is int and count >= 0:
                counts.append(count)
            if archive.get("title"):
                works.append({"title": archive["title"], "day": day, "views": count})
        if (oldest and oldest < start) or len(rows) < 50 or (total is not None and len(seen) >= total):
            reached_start = True
            break
    if not counts and not (reached_start and known_dates == len(seen) and not selected):
        raise jobs.JobError("METRICS_UNAVAILABLE", "B 站当前区间没有可核对播放量的已发布稿件。")
    coverage = f"{len(counts)} 条区间发布作品的累计播放量"
    if selected > len(counts):
        coverage += f"（{selected - len(counts)} 条缺播放量）"
    if not reached_start:
        coverage += "（仅覆盖后台最近可读的稿件）"
    return {
        "identity": identity, "name": name, "posts": total if total is not None else len(seen),
        "metric": "cumulative_views", "value": sum(counts), "period_start": start, "period_end": end,
        "coverage": coverage, "works": works,
        "published_days": sorted({work["day"] for work in works}),
    }


async def creator_response(page, origin, path, action):
    endpoint = origin + path
    async with page.expect_response(lambda response: response.url.split("?", 1)[0] == endpoint and response.ok,
                                    timeout=18000) as pending:
        await action()
    return await (await pending.value).json()


async def follower_count(page, url, field, **options):
    try:
        response = await page.request.get(url, timeout=6000, **options)
        payload = await response.json() if response.ok else {}
        count = (payload.get("data") or {}).get(field)
        return count if type(count) is int and count >= 0 else None
    except (platforms.BrowserError, ValueError):
        return None


async def douyin_metrics(page, days):
    origin = "https://creator.douyin.com"
    dashboard = "/janus/douyin/creator/data/overview/dashboard"
    report = await creator_response(page, origin, dashboard,
                                    lambda: platforms.visit(page, origin + "/creator-micro/data-center/operation"))
    if days == 30:
        report = await creator_response(page, origin, dashboard,
                                        lambda: page.get_by_text("近30天", exact=True).first.click())
    metrics = {metric["english_metric_name"]: metric for metric in report.get("metrics", [])}

    def series_for(key):
        return sorted([datetime.strptime(point["date_time"], "%Y%m%d").date().isoformat(), point["value"]]
                      for point in metrics.get(key, {}).get("trends", []))

    series = series_for("play_cnt")
    if report.get("status_code") != 0 or len(series) != days:
        raise jobs.JobError("METRICS_UNAVAILABLE", "抖音创作者中心没有返回所选周期的播放报表。")

    profile = await page.request.get(origin + "/aweme/v1/creator/pc/user/info/")
    account = await profile.json() if profile.ok else {}
    if account.get("status_code") != 0 or not account.get("uid"):
        raise jobs.JobError("ACCOUNT_IDENTITY", "抖音创作者中心未返回当前账号身份。")
    details = await page.request.get(origin + "/aweme/v1/creator/user/info/")
    details = await details.json() if details.ok else {}
    posts = await creator_response(page, origin, "/janus/douyin/creator/pc/work_list",
                                   lambda: platforms.visit(page, origin + "/creator-micro/content/manage"))
    identity = str(account["uid"])
    profile = details.get("user_profile") or {}
    works = [{"title": item.get("desc") or item["caption"], "day": creator_day(item["create_time"]),
              "views": (item.get("statistics") or {}).get("play_count")}
             for item in posts.get("aweme_list") or []
             if item.get("create_time") and (item.get("desc") or item.get("caption"))]
    return {"identity": identity, "name": profile.get("nick_name") or identity,
            "posts": posts.get("total") if posts.get("status_code") == 0 else None,
            "metric": "views", "value": metrics["play_cnt"].get("metric_value"),
            "period_start": series[0][0], "period_end": series[-1][0], "trend": series,
            "fans": profile.get("follower_count"), "fans_daily": series_for("net_fans_cnt"), "works": works,
            "published_days": [day for day, count in series_for("publish_cnt") if count > 0],
            "coverage": "创作者中心的区间播放量，作品数来自内容管理"}


async def xhs_metrics(page, days):
    origin = "https://creator.xiaohongshu.com"
    report = await creator_response(page, origin, "/api/galaxy/v2/creator/datacenter/account/base",
                                    lambda: platforms.visit(page, origin + "/new/home"))
    period = (report.get("data") or {}).get({7: "seven", 30: "thirty"}[days]) or {}
    if not report.get("success") or not period.get("begin_time") or not period.get("end_time"):
        raise jobs.JobError("METRICS_UNAVAILABLE", "小红书创作服务平台没有返回所选周期的观看报表。")

    profile = await page.request.get(origin + "/api/galaxy/user/info")
    profile = await profile.json() if profile.ok else {}
    account = profile.get("data") or {}
    if not profile.get("success") or not account.get("userId"):
        raise jobs.JobError("ACCOUNT_IDENTITY", "小红书创作服务平台未返回当前账号身份。")
    fans = await follower_count(page, origin + "/api/galaxy/creator/home/personal_info", "fans_count")
    posts = await creator_response(page, origin, "/api/galaxy/v2/creator/note/user/posted",
                                   lambda: platforms.visit(page, origin + "/new/note-manager"))
    notes = posts.get("data") or {}
    tags = notes.get("tags") or []
    total = next((tag.get("notes_count") for tag in tags if tag.get("id") == "special.note_time_desc"), None)

    def series_for(key):
        return sorted([creator_day(point["date"] / 1000), point["count"]] for point in period.get(key) or [])

    works = [{"title": note["display_title"], "day": creator_day(note["visible_time"]), "views": note.get("view_count")}
             for note in notes.get("notes") or [] if note.get("visible_time", 0) > 0 and note.get("display_title")]
    return {"identity": str(account["userId"]), "name": account.get("userName") or str(account["userId"]),
            "posts": total if posts.get("success") else None, "metric": "views", "value": period.get("view_count"),
            "period_start": creator_day(period["begin_time"] / 1000), "period_end": creator_day(period["end_time"] / 1000),
            "trend": series_for("view_list"), "fans": fans, "fans_daily": series_for("net_rise_fans_count_list"), "works": works,
            "published_days": [day for day, count in series_for("publish_note_num_list") if count > 0],
            "coverage": "创作服务平台的区间观看数，作品数来自笔记管理"}


async def browser_metrics(platform, days):
    read_dashboard = {"douyin": douyin_metrics, "xhs": xhs_metrics}.get(platform)
    if read_dashboard:
        return await platforms.on_page(platform, "owner", None, lambda page: read_dashboard(page, days))

    async def read(page):
        if platform == "x":
            profile = page.locator('[data-testid="AppTabBar_Profile_Link"]').first
            await profile.wait_for(timeout=12000)
            href = await profile.get_attribute("href")
            identity = href.strip("/").lower()
            await platforms.visit(page, f"https://x.com/{identity}")
            await page.locator('[data-testid="UserName"]').first.wait_for(timeout=10000)
            header = await page.get_by_role("heading").first.inner_text()
            articles = await page.locator('article[data-testid="tweet"]').evaluate_all(
                """items => items.map(item => ({
                    url: item.querySelector('a:has(time)')?.href || '',
                    time: item.querySelector('time')?.dateTime,
                    analytics: item.querySelector('a[href$="/analytics"]')?.getAttribute('aria-label')
                }))"""
            )
            seen = set()
            values = []
            start = (date.today() - timedelta(days=days - 1)).isoformat()
            for article in articles:
                url = article["url"]
                key = platforms.content_id("x", url)
                if not key or key in seen or url.split("/")[3].lower() != identity:
                    continue
                seen.add(key)
                if (article["time"] or "")[:10] < start:
                    continue
                matched = re.search(r"([0-9,.]+\s*[KMB万]?)\s*(?:views|浏览|次观看|查看)", article["analytics"] or "", re.I)
                if matched and (count := number(matched[1])) is not None:
                    values.append(count)
            return {"identity": identity, "name": header, "posts": len(seen), "metric": "cumulative_views",
                    "value": sum(values) if values else None, "period_start": start, "period_end": date.today().isoformat(),
                    "coverage": f"主页可见 {len(seen)} 条作品，区间内 {len(values)} 条有累计浏览量"}
        result = await page.request.get("https://api.bilibili.com/x/web-interface/nav")
        account = (await result.json()).get("data", {}) if result.ok else {}
        if not account.get("isLogin") or not account.get("mid"):
            raise jobs.JobError("LOGIN_REQUIRED", "请在 B 站创作中心完成登录。")
        identity, name = str(account["mid"]), account.get("uname") or str(account["mid"])
        snapshot = await bili_archives(page, identity, name, days)
        snapshot["fans"] = await follower_count(page, "https://api.bilibili.com/x/relation/stat", "follower",
                                               params={"vmid": identity})
        return snapshot

    url = "https://x.com/home" if platform == "x" else platforms.HOME[platform][1]
    return await platforms.on_page(platform, "owner", url, read)


async def refresh(job_id, payload):
    platform = payload["platform"]
    days = payload.get("days", 7)
    jobs.progress(job_id, "读取创作数据")
    try:
        snapshot = await youtube_metrics(days) if platform == "youtube" else await browser_metrics(platform, days)
        if snapshot["value"] is None or snapshot["posts"] is None:
            raise jobs.JobError("METRICS_UNAVAILABLE", "当前账号没有返回可核对的作品数和播放或曝光数据。")
    except jobs.JobError as exc:
        if exc.wait:
            raise
        platforms.record_account(platform, "owner", "attention", error=exc.message)
        raise
    platforms.record_account(platform, "owner", "ok", snapshot["identity"], snapshot["name"])
    captured = time.time()
    snapshot["captured_at"] = captured
    with db.connect(write=True) as connection:
        db.set_value(connection, f"metrics:{platform}:{snapshot['identity']}:{days}", snapshot)
        connection.execute("INSERT OR IGNORE INTO account_snapshots VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (platform, snapshot["identity"], captured, snapshot["posts"], snapshot["metric"],
                            snapshot["value"], snapshot["period_start"], snapshot["period_end"], snapshot["coverage"], days))
    return {"platform": platform, "identity": snapshot["identity"]}


async def youtube_login(job_id, payload):
    jobs.progress(job_id, "等待 Google 授权")
    await asyncio.to_thread(authorize_google)
    result = await refresh(job_id, {"platform": "youtube"})
    jobs.submit("metrics", {"platform": "youtube", "days": 30}, "metrics:youtube:30")
    return result


def overview(days, *, include_works=False):
    result = {}
    for platform in platforms.NAMES:
        account = db.one("SELECT * FROM accounts WHERE platform=? AND role='owner'", (platform,))
        if not account or not account["identity"]:
            result[platform] = {"account": account, "snapshot": None, "trend": []}
            continue
        identity = account["identity"]
        snapshot = db.setting(f"metrics:{platform}:{identity}:{days}")
        trend = snapshot.get("trend", []) if snapshot else []
        if snapshot and "trend" not in snapshot:
            trend = [[int(row["captured"]), row["value"]] for row in db.rows(
                """SELECT captured,value FROM account_snapshots
                   WHERE platform=? AND identity=? AND requested_days=? AND captured>=? AND value IS NOT NULL ORDER BY captured""",
                (platform, identity, days, time.time() - days * 86400),
            )]
        if snapshot and not include_works:
            snapshot.pop("works", None)
        result[platform] = {"account": account, "snapshot": snapshot, "trend": trend}
    return result


def schedule():
    with db.connect(write=True) as connection:
        for account in connection.execute(
            """SELECT platform FROM accounts WHERE role='owner' AND state='ok'
                 AND last_success <= ?""", (time.time() - 86400,)
        ).fetchall():
            platform = account["platform"]
            for days in (7, 30):
                jobs.enqueue(connection, "metrics", {"platform": platform, "days": days}, f"metrics:{platform}:{days}")
