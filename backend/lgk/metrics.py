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

from . import db, jobs, llm, platforms, work_metrics

SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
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
        keyring.set_password(llm.SERVICE, db.credential_key("youtube"), creds.to_json())
    except Exception as exc:
        raise jobs.JobError("YOUTUBE_AUTH", "Google 授权未完成，请重新连接频道。") from exc


def youtube_token():
    secret = keyring.get_password(llm.SERVICE, db.credential_key("youtube"))
    if not secret:
        raise jobs.JobError("LOGIN_REQUIRED", "请先在创作者中心授权 YouTube 频道。")
    creds = Credentials.from_authorized_user_info(json.loads(secret), SCOPES)
    if creds.expired or not creds.valid:
        try:
            creds.refresh(Request())
        except GoogleAuthError as exc:
            raise jobs.JobError("LOGIN_REQUIRED", "YouTube 授权已失效，请重新连接。") from exc
        keyring.set_password(llm.SERVICE, db.credential_key("youtube"), creds.to_json())
    return creds.token


async def youtube_works(client, playlist):
    base = "https://youtube.googleapis.com/youtube/v3"
    if not playlist:
        raise ValueError("missing uploads playlist")
    works = []
    seen = set()
    params = {"playlistId": playlist, "part": "contentDetails", "maxResults": 50}
    while True:
        response = await client.get(base + "/playlistItems", params=params)
        response.raise_for_status()
        ids = [item["contentDetails"]["videoId"] for item in response.json()["items"]]
        if not ids:
            break
        next_page = response.json().get("nextPageToken")
        response = await client.get(base + "/videos", params={"id": ",".join(ids), "part": "snippet,statistics"})
        response.raise_for_status()
        for video in response.json()["items"]:
            snippet = video["snippet"]
            published = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00")).timestamp()
            stats = video.get("statistics") or {}
            counts = {name: int(stats[key]) for name, key in
                      (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount"))
                      if str(stats.get(key, "")).isascii() and str(stats.get(key, "")).isdigit()}
            works.append(work_metrics.publication(video["id"], snippet["title"], published,
                                                  creator_day(published), "视频", **counts))
        if not next_page or next_page in seen:
            break
        seen.add(next_page)
        params["pageToken"] = next_page
    return list({w["id"]: w for w in works}.values())


async def youtube_metrics(days, *, summary_only=False):
    token = await asyncio.to_thread(youtube_token)
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(headers=headers, timeout=20) as client:
            channel = await client.get("https://youtube.googleapis.com/youtube/v3/channels",
                                       params={"mine": "true", "part": "snippet,statistics,contentDetails"})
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
            try:
                uploads = item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
                work_data = {} if summary_only else {"works": await youtube_works(client, uploads)}
            except (httpx.HTTPError, ValueError, KeyError):
                work_data = {"works_notice": "本次未能读取频道近期视频，可以稍后刷新。"}
    except httpx.HTTPError as exc:
        raise jobs.JobError("METRICS_UNAVAILABLE", "YouTube 未返回报表，请检查授权和两个 API 是否已启用。") from exc
    values = report.json().get("rows", [])
    subscribers = item["statistics"].get("subscriberCount")
    return {"identity": item["id"], "name": item["snippet"]["title"],
            "posts": int(item["statistics"]["videoCount"]), "metric": "views",
            "fans": int(subscribers) if subscribers is not None and not item["statistics"].get("hiddenSubscriberCount") else None,
            "value": sum(row[1] for row in values) if values else None,
            "period_start": values[0][0] if values else None, "period_end": values[-1][0] if values else None,
            "coverage": "频道 Analytics 有返回的日期", "trend": values, **work_data}


def number(value):
    match = re.fullmatch(r"([\d,.]+)\s*([万亿KMB萬億]?)", value.strip(), re.I)
    if not match:
        return None
    scale = {"万": 1e4, "萬": 1e4, "亿": 1e8, "億": 1e8, "K": 1e3, "M": 1e6, "B": 1e9}
    try:
        return int(float(match[1].replace(",", "")) * scale.get(match[2].upper(), 1))
    except (OverflowError, ValueError):
        return None


async def bili_archives(page, identity, name, days, *, scan_all=True):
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
    for page_number in range(1, 201):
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
        before = len(seen)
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
            in_period = start <= day <= end
            selected += in_period
            stats = row.get("stat") or {}
            count = stats.get("view")
            if in_period and type(count) is int and count >= 0:
                counts.append(count)
            works.append(work_metrics.publication(bvid, archive.get("title") or "无标题稿件", published, day, "视频",
                             views=count, likes=stats.get("like"), comments=stats.get("reply"),
                             saves=stats.get("favorite"), coins=stats.get("coin"), shares=stats.get("share")))
        if (not scan_all and oldest and oldest < start) or len(rows) < 50 or (total is not None and len(seen) >= total):
            reached_start = True
            break
        if len(seen) == before:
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
        "coverage": coverage, "inventory": works, "works": [w for w in works if start <= w["day"] <= end],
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


async def douyin_metrics(page, days, *, scan_all=True):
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
    endpoint = origin + "/janus/douyin/creator/pc/work_list"
    cursor = 0
    fetched = {}
    total = None
    while True:
        response = await page.request.get(endpoint, params={"max_cursor": cursor, "count": 12},
                                          headers={"Referer": origin + "/creator-micro/content/manage"}, timeout=12000)
        posts = await response.json() if response.ok else {}
        if posts.get("status_code") != 0 or not isinstance(posts.get("aweme_list"), list):
            raise jobs.JobError("METRICS_UNAVAILABLE", "抖音作品列表暂不可读，请稍后刷新。")
        if total is None:
            total = posts.get("total")
        before = len(fetched)
        for item in posts["aweme_list"]:
            if not item.get("aweme_id") or not (published := item.get("create_time")):
                continue
            stats = item.get("statistics") or {}
            fetched[str(item["aweme_id"])] = work_metrics.publication(item.get("aweme_id"), item.get("desc") or item.get("caption") or "无标题作品",
                         published, creator_day(published), "图文" if item.get("images") else "视频" if item.get("video") else "作品",
                         views=stats.get("play_count"), likes=stats.get("digg_count"), comments=stats.get("comment_count"),
                         saves=stats.get("collect_count"), shares=stats.get("share_count"))
        next_cursor = posts.get("max_cursor")
        if (not scan_all or not posts.get("has_more") or len(fetched) == before
                or not next_cursor or next_cursor == cursor or (total is not None and len(fetched) >= total)):
            break
        cursor = next_cursor
    identity = str(account["uid"])
    profile = details.get("user_profile") or {}
    works = list(fetched.values())
    return {"identity": identity, "name": profile.get("nick_name") or identity,
            "posts": total,
            "metric": "views", "value": metrics["play_cnt"].get("metric_value"),
            "period_start": series[0][0], "period_end": series[-1][0], "trend": series,
            "fans": profile.get("follower_count"), "fans_daily": series_for("net_fans_cnt"), "works": works,
            "published_days": [day for day, count in series_for("publish_cnt") if count > 0],
            "coverage": "创作者中心的区间播放量，作品数来自内容管理"}


async def xhs_metrics(page, days, *, scan_all=True):
    origin = "https://creator.xiaohongshu.com"
    profile = await page.request.get(origin + "/api/galaxy/user/info")
    if profile.status == 401:
        raise jobs.JobError("LOGIN_REQUIRED", "小红书创作者登录已过期，请重新连接。")
    profile = await profile.json() if profile.ok else {}
    account = profile.get("data") or {}
    if not profile.get("success") or not account.get("userId"):
        raise jobs.JobError("ACCOUNT_IDENTITY", "小红书创作服务平台未返回当前账号身份。")
    report = await creator_response(page, origin, "/api/galaxy/v2/creator/datacenter/account/base",
                                    lambda: platforms.visit(page, origin + "/new/home"))
    period = (report.get("data") or {}).get({7: "seven", 30: "thirty"}[days]) or {}
    if not report.get("success") or not period.get("begin_time") or not period.get("end_time"):
        raise jobs.JobError("METRICS_UNAVAILABLE", "小红书创作服务平台没有返回所选周期的观看报表。")

    fans = await follower_count(page, origin + "/api/galaxy/creator/home/personal_info", "fans_count")
    posts = await creator_response(page, origin, "/api/galaxy/v2/creator/note/user/posted",
                                   lambda: platforms.visit(page, origin + "/new/note-manager"))
    notes = posts.get("data") or {}
    tags = notes.get("tags") or []
    total = next((tag.get("notes_count") for tag in tags if tag.get("id") == "special.note_time_desc"), None)

    all_notes = list(notes.get("notes") or [])
    while scan_all and total is not None and len(all_notes) < total:
        next_page = page.locator('button.btn-next, [aria-label="下一页"], [title="下一页"], .pagination-next button').first
        if not await next_page.is_visible() or not await next_page.is_enabled():
            break
        try:
            batch = await creator_response(page, origin, "/api/galaxy/v2/creator/note/user/posted", next_page.click)
        except platforms.BrowserTimeout:
            break
        known = {n.get("id") or n.get("note_id") for n in all_notes}
        new = [n for n in (batch.get("data") or {}).get("notes") or []
               if (n.get("id") or n.get("note_id")) not in known]
        if not new:
            break
        all_notes.extend(new)

    def series_for(key):
        return sorted([creator_day(point["date"] / 1000), point["count"]] for point in period.get(key) or [])

    works = []
    for note in all_notes:
        if not (published := note.get("visible_time")) or published <= 0:
            continue
        works.append(work_metrics.publication(note.get("id") or note.get("note_id"),
                     note.get("display_title") or "无标题笔记", published, creator_day(published), "笔记",
                     views=note.get("view_count"), likes=note.get("like_count"), comments=note.get("comment_count"),
                     saves=note.get("collect_count"), shares=note.get("share_count")))
    return {"identity": str(account["userId"]), "name": account.get("userName") or str(account["userId"]),
            "posts": total if posts.get("success") else None, "metric": "views", "value": period.get("view_count"),
            "period_start": creator_day(period["begin_time"] / 1000), "period_end": creator_day(period["end_time"] / 1000),
            "trend": series_for("view_list"), "fans": fans, "fans_daily": series_for("net_rise_fans_count_list"), "works": works,
            "published_days": [day for day, count in series_for("publish_note_num_list") if count > 0],
            "coverage": "创作服务平台的区间观看数，作品数来自笔记管理"}


async def browser_metrics(platform, days, *, scan_all=True):
    read_dashboard = {"douyin": douyin_metrics, "xhs": xhs_metrics}.get(platform)
    if read_dashboard:
        return await platforms.on_page(platform, "owner", None, lambda page: read_dashboard(page, days, scan_all=scan_all))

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
        snapshot = await bili_archives(page, identity, name, days, scan_all=scan_all)
        snapshot["fans"] = await follower_count(page, "https://api.bilibili.com/x/relation/stat", "follower",
                                               params={"vmid": identity})
        return snapshot

    url = "https://x.com/home" if platform == "x" else platforms.HOME[platform][1]
    return await platforms.on_page(platform, "owner", url, read)


x_settings_lock = asyncio.Lock()


async def x_profile(username, token):
    async with platforms.x_api_client(token) as client:
        result = await platforms.x_api_read(client, f"users/by/username/{username}",
                                            {"user.fields": "public_metrics"})
    user = result.get("data") or {}
    fields = user.get("public_metrics") or {}
    fans = fields.get("followers_count")
    if str(user.get("username", "")).lower() != username.lower() or type(fans) is not int or fans < 0:
        raise jobs.JobError("X_API_ERROR", "X API 未返回该账号的粉丝数。")
    return {"identity": user["username"], "user_id": user.get("id"), "name": "@" + user["username"], "fans": fans,
            "posts": fields.get("tweet_count"), "captured_at": time.time(), "value": None,
            "metric": "profile", "trend": [], "coverage": "X API 公开账号数据"}


async def x_works(user_id, token):
    works = []
    params = {"max_results": 100, "exclude": "retweets,replies", "tweet.fields": "created_at,note_tweet,public_metrics,attachments",
              "expansions": "attachments.media_keys", "media.fields": "type"}
    seen = set()
    async with platforms.x_api_client(token) as client:
        while True:
            result = await platforms.x_api_read(client, f"users/{user_id}/tweets", params)
            media = {item["media_key"]: item["type"] for item in result.get("includes", {}).get("media", [])}
            for tweet in result.get("data") or []:
                published = datetime.fromisoformat(tweet["created_at"].replace("Z", "+00:00")).timestamp()
                stats = tweet.get("public_metrics") or {}
                keys = (tweet.get("attachments") or {}).get("media_keys") or []
                types = {media.get(key) for key in keys}
                kind = "视频" if types & {"video", "animated_gif"} else "图文" if "photo" in types else "帖子" if keys else "文字"
                title = (tweet.get("note_tweet") or {}).get("text") or tweet.get("text") or "X 帖子"
                works.append(work_metrics.publication(tweet["id"], title, published, creator_day(published), kind,
                             views=stats.get("impression_count"), likes=stats.get("like_count"), comments=stats.get("reply_count"),
                             shares=stats.get("retweet_count"), saves=stats.get("bookmark_count")))
            next_page = (result.get("meta") or {}).get("next_token")
            if not next_page or next_page in seen:
                break
            seen.add(next_page)
            params["pagination_token"] = next_page
    return list({w["id"]: w for w in works}.values())


async def refresh(job_id, payload):
    if any(key.startswith("cli_") for key in payload):
        if not payload.get("cli_account") or not all(
            key in payload for key in ("cli_agent", "cli_scope", "cli_profile", "platform")
        ):
            raise jobs.JobError("ACCOUNT_CHANGED", "CLI 刷新缺少账号绑定，请重新发起。")
        from .cli_followers import refresh_bound
        return await refresh_bound(job_id, payload)
    platform = payload["platform"]
    if platform == "x":
        async with x_settings_lock:
            previous = db.setting("x-profile")
            token = await asyncio.to_thread(platforms.x_api_token)
            if not previous or not token:
                raise jobs.JobError("X_API_REQUIRED", "请先在设置中配置 X API 和本人的用户名。")
            snapshot = await x_profile(previous["identity"], token)
            try:
                snapshot["works"] = await x_works(snapshot["user_id"], token)
            except jobs.JobError as exc:
                snapshot["works_notice"] = exc.message
            except (KeyError, ValueError, TypeError):
                snapshot["works_notice"] = "X API 未返回可读取的帖子数据。"
            snapshot["captured_at"] = time.time()
            with db.connect(write=True) as connection:
                work_metrics.record(connection, platform, snapshot)
                if "works" in snapshot:
                    db.set_value(connection, f"work-inventory:x:{snapshot['user_id']}",
                                 {"count": len(snapshot["works"]), "total": None, "captured": snapshot["captured_at"]})
                if "works" in snapshot:
                    cutoff = (date.today() - timedelta(days=29)).isoformat()
                    snapshot["works"] = [w for w in snapshot["works"] if w["day"] >= cutoff]
                db.set_value(connection, "x-profile", snapshot)
            return {"platform": "x", "identity": snapshot["identity"]}
    days = payload.get("days", 7)
    jobs.progress(job_id, "读取创作数据")
    try:
        if platform == "youtube":
            snapshot = await youtube_metrics(days, summary_only=bool(payload.get("summary_only")))
        elif payload.get("summary_only"):
            snapshot = await browser_metrics(platform, days, scan_all=False)
        else:
            snapshot = await browser_metrics(platform, days)
        if snapshot["posts"] is None or (snapshot["value"] is None and platform != "youtube"):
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
        inventory = snapshot.pop("inventory", snapshot.get("works", []))
        if not payload.get("summary_only") and ("works" in snapshot or inventory):
            work_metrics.record(connection, platform, {**snapshot, "works": inventory})
            db.set_value(connection, f"work-inventory:{platform}:{snapshot['identity']}",
                         {"count": len(inventory), "total": snapshot.get("posts"), "captured": captured})
        snapshot["works"] = [w for w in snapshot.get("works", [])
                             if not snapshot.get("period_start") or w["day"] >= snapshot["period_start"]]
        db.set_value(connection, f"metrics:{platform}:{snapshot['identity']}:{days}", snapshot)
        connection.execute("INSERT OR IGNORE INTO account_snapshots VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (platform, snapshot["identity"], captured, snapshot["posts"], snapshot["metric"],
                            snapshot["value"], snapshot["period_start"], snapshot["period_end"], snapshot["coverage"], days))
    return {"platform": platform, "identity": snapshot["identity"]}


async def youtube_login(job_id, payload):
    jobs.progress(job_id, "等待 Google 授权")
    await asyncio.to_thread(authorize_google)
    jobs.resume_account("youtube", "owner")
    result = await refresh(job_id, {"platform": "youtube"})
    jobs.submit("metrics", {"platform": "youtube", "days": 30}, "metrics:youtube:30")
    return result


def overview(days, *, include_works=False, performance=False):
    result = {}
    for platform in platforms.NAMES:
        if platform == "x":
            profile = db.setting("x-profile")
            result["x"] = {"account": {"name": profile["name"]} if profile else None,
                           "snapshot": profile, "trend": []}
            if profile and not include_works:
                profile.pop("works", None)
            continue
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
    if performance:
        today = datetime.now(CREATOR_TZ).date()
        for platform, entry in result.items():
            snapshot = entry["snapshot"] or {}
            identity = work_metrics.owner(platform, snapshot) or (entry["account"] or {}).get("identity")
            entry["growth"] = work_metrics.growth(platform, identity, days, today) if identity else {}
            entry["inventory"] = db.setting(f"work-inventory:{platform}:{identity}") if identity else None
            entry["works"] = work_metrics.recent(platform, identity, snapshot, days, today) if identity else []
    return result


def schedule():
    profile = db.setting("x-profile")
    with db.connect(write=True) as connection:
        if profile and profile["captured_at"] <= time.time() - 86400:
            last = connection.execute("SELECT MAX(created) FROM jobs WHERE dedupe='metrics:x:daily'").fetchone()[0]
            if not last or last <= time.time() - 86400:
                jobs.enqueue(connection, "metrics", {"platform": "x"}, "metrics:x:daily")
        for account in connection.execute(
            """SELECT platform FROM accounts WHERE platform!='x' AND role='owner' AND state='ok'
                 AND last_success <= ?""", (time.time() - 86400,)
        ).fetchall():
            platform = account["platform"]
            for days in (7, 30):
                jobs.enqueue(connection, "metrics", {"platform": platform, "days": days, "summary_only": days == 7}, f"metrics:{platform}:{days}")
