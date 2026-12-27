"""Local observations only. Never infer followers from views or daily deltas."""
import json
import math
from . import db, platforms, work_metrics


def sample(snapshot):
    count, stamp = snapshot.get("fans"), snapshot.get("captured_at")
    if (type(count) is int and 0 <= count < 2**63 and type(stamp) in (int, float)
            and stamp > 0 and math.isfinite(stamp)):
        return stamp, count


def observe(connection, key, value):
    # Preserve a pre-upgrade snapshot before even a failed refresh replaces it.
    prior = connection.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if prior:
        _record(connection, key, json.loads(prior[0]))
    _record(connection, key, value)


def _record(connection, key, value):
    if not isinstance(value, dict):
        return
    platform = "x" if key == "x-profile" else key.split(":")[1] if key.startswith("metrics:") else ""
    if platform not in platforms.NAMES:
        return
    account = work_metrics.owner(platform, value)
    point = sample(value)
    if not account or not point:
        return
    connection.execute("""CREATE TABLE IF NOT EXISTS cli_followers(
        platform TEXT, account TEXT, captured REAL, followers INTEGER NOT NULL,
        PRIMARY KEY(platform,account,captured))""")
    connection.execute("INSERT OR IGNORE INTO cli_followers VALUES(?,?,?,?)",
                       (platform, str(account), *point))


def followers(platform=None, account=None, history=False, offset=0, limit=25):
    if platform and platform not in platforms.NAMES:
        raise ValueError()
    stored = db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cli_followers'")
    result = []
    for name in ([platform] if platform else platforms.NAMES):
        if name == "x":
            snapshots = [db.setting("x-profile") or {}]
            owner = work_metrics.owner(name, snapshots[0])
        else:
            row = db.one("SELECT identity FROM accounts WHERE role='owner' AND platform=?", (name,))
            owner = row and row["identity"]
            snapshots = [db.setting(f"metrics:{name}:{owner}:{days}") or {} for days in (7, 30)] if owner else []
        owner = str(owner) if owner else None
        if account is not None and owner != account:
            continue
        points = {}
        if stored and owner:
            for row in db.rows("""SELECT captured,followers FROM cli_followers
                    WHERE platform=? AND account=? ORDER BY captured DESC LIMIT ?""",
                    (name, owner, offset + limit + 2 if history else 2)):
                points[row["captured"]] = row["followers"]
        for snapshot in snapshots:
            if owner and str(work_metrics.owner(name, snapshot)) == owner and (point := sample(snapshot)):
                points[point[0]] = point[1]
        ordered = sorted(points.items(), reverse=True)
        latest, count = ordered[0] if ordered else (None, None)
        item = dict(platform=name, account=owner, followers=count, captured_at=latest,
                    growth=count - ordered[1][1] if len(ordered)>1 else None,
                    previous_at=ordered[1][0] if len(ordered)>1 else None,
                    status="ok" if ordered else "missing" if owner else "unconnected")
        if history:
            item["history"] = [dict(captured_at=t, followers=n,
                                    growth=n-ordered[i+1][1] if i+1<len(ordered) else None)
                               for i,(t,n) in enumerate(ordered[offset:offset+limit], offset)]
            item["history_next"] = offset+limit if len(ordered)>offset+limit else None
        result.append(item)
    return result


def _check(conn, payload):
    from . import cloud_host, jobs
    platform, account = payload["platform"], payload["cli_account"]
    profile = cloud_host.current.get()
    if (profile is not cloud_host.active or cloud_host.scope() != payload["cli_scope"]
            or (profile.generation if profile else "local") != payload["cli_profile"]):
        raise jobs.JobError("PROFILE_CHANGED", "资料库已切换，请重新授权。")
    agent = conn.execute("SELECT scopes FROM agents WHERE id=? AND revoked IS NULL",
                         (payload["cli_agent"],)).fetchone()
    if not agent or not {"read","cli_refresh"}.issubset(json.loads(agent[0])):
        raise jobs.JobError("CLI_DENIED", "授权已失效。")
    if platform == "x":
        row = conn.execute("SELECT value FROM settings WHERE key='x-profile'").fetchone()
        data = (json.loads(row[0]) or {}) if row else {}
        owner, name = data.get("user_id"), data.get("identity")
    else:
        row = conn.execute("SELECT identity FROM accounts WHERE platform=? AND role='owner'",(platform,)).fetchone()
        owner = name = row and row[0]
    if not owner or not name or str(owner) != account:
        raise jobs.JobError("ACCOUNT_CHANGED", "平台账号已切换或身份缺失。")
    return name


def enqueue_refresh(platform, account, agent_id):
    from . import cloud_host, jobs
    profile = cloud_host.current.get()
    payload = dict(platform=platform, cli_account=account, cli_agent=agent_id,
                   cli_scope=cloud_host.scope(), cli_profile=profile.generation if profile else "local")
    with db.connect(write=True) as conn:
        _check(conn,payload)
        return jobs.enqueue(conn,"metrics",payload,"cli:followers:"+db.pack(payload))


async def refresh_bound(job_id, payload):
    """Refresh only the follower series. Do not retimestamp unrelated dashboard data."""
    import asyncio
    import time
    from . import cloud_host, jobs, metrics
    platform, account = payload["platform"], payload["cli_account"]
    if platform not in platforms.NAMES or not account:
        raise jobs.JobError("ACCOUNT_CHANGED","缺少账号。")
    with cloud_host.lock, db.connect() as conn:
        name = _check(conn,payload)
    if platform == "x":
        async with metrics.x_settings_lock:
            token = await asyncio.to_thread(platforms.x_api_token)
            if not token:
                raise jobs.JobError("X_API_REQUIRED","请检查 X 授权。")
            with cloud_host.lock, db.connect() as conn:
                name = _check(conn,payload)
            snapshot = await metrics.x_profile(name,token)
    elif platform == "youtube":
        snapshot = await metrics.youtube_metrics(7, summary_only=True)
    else:
        snapshot = await metrics.browser_metrics(platform,7,scan_all=False)
    observed = work_metrics.owner(platform,snapshot)
    if not observed or str(observed) != account:
        raise jobs.JobError("ACCOUNT_CHANGED","采集账号与授权账号不一致。")
    snapshot = {**snapshot,"captured_at":time.time()}
    if not sample(snapshot):
        raise jobs.JobError("FOLLOWERS_MISSING","平台未提供可核验的粉丝数。")
    with cloud_host.lock, db.connect(write=True) as conn:
        _check(conn,payload)
        _record(conn,"x-profile" if platform=="x" else f"metrics:{platform}:{account}:7",snapshot)
    return {"platform":platform,"identity":account,"captured_at":snapshot["captured_at"]}
