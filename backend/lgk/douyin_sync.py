"""Opt-in, library-local Douyin favorites. All time windows are [start, end)."""
import asyncio
import hashlib
import logging
import time
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter

from . import cloud_host, db, douyin_cli as cli, jobs, library

router = APIRouter(prefix="/api/v1/douyin-cli/favorites")
KEY = "douyin-favorites-v1"
INTERVAL = 1800
sync_lock = asyncio.Lock()


def plan():
    return db.setting(KEY, {})


def save(state):
    with db.connect(write=True) as conn:
        db.set_value(conn, KEY, state)


def check_library(root):
    if db.profile_data() != root or cloud_host.current.get() is not cloud_host.active:
        raise cli.fail("资料库已切换，请在当前资料库重新打开设置。")


async def identity():
    # status never refreshes credentials. An expired access token can still
    # identify the owner; only the CLI business command can attempt renewal.
    try:
        state = await cli.call("auth", "status")
    except (OSError, TimeoutError):
        raise cli.fail("暂时无法读取抖音授权，请稍后重试。")
    reason = state.get("reauthorization_reason")
    credential = state.get("credential_status")
    if reason in ("credentials_missing", "token_missing") or credential in ("missing", "token_missing"):
        raise jobs.JobError("DOUYIN_AUTH", "未找到本机抖音授权，请扫码授权。")
    if reason == "scope_metadata_missing" or state.get("scope_metadata_missing"):
        raise jobs.JobError("DOUYIN_AUTH", "旧授权缺少权限记录，请重新扫码授权。")
    missing = state.get("missing_scopes")
    if "user.video.engagement.records" in (missing or []):
        raise jobs.JobError("DOUYIN_AUTH", "缺少读取抖音收藏的权限，请重新扫码授权。")
    if reason == "scope_insufficient" and not missing:
        raise jobs.JobError("DOUYIN_AUTH", "无法确认读取收藏的权限，请重新扫码授权。")
    if not state.get("open_id"):
        raise jobs.JobError("DOUYIN_AUTH", "无法确认抖音账号，请重新扫码授权。")
    # reauthorization_required covers all CLI scopes, including unrelated ones.
    # Older clients may omit logged_in. Do not infer expiry from a fixed TTL.
    expired = state.get("token_expired") or credential == "expired" or reason == "token_expired"
    if not expired and state.get("logged_in") is False and state.get("expires_at"):
        # Legacy status can omit token_expired. Only use an explicit, zoned
        # timestamp to recognize an expired token, never to schedule refresh.
        try:
            deadline = datetime.fromisoformat(state["expires_at"])
            expired = deadline <= datetime.now(timezone.utc)
        except (ValueError, TypeError):
            pass
    if state.get("logged_in") is False and not expired and credential != "valid":
        raise cli.fail("暂时无法确认抖音登录状态，请稍后重试。")
    return hashlib.sha256(state["open_id"].encode()).hexdigest()


def authorized():
    """A successful interactive login clears a challenge, never a user pause."""
    state = plan()
    if state.get("needs_auth"):
        save({**state, "needs_auth": False, "error": ""})


@router.get("")
async def status():
    state = plan()
    result = {k: state.get(k) for k in ("enabled", "last", "added", "error", "attempt")}
    result.update(bound=bool(state), installed=bool(cli.executable()), connected=False,
                  needs_auth=bool(state.get("needs_auth")))
    if result["installed"]:
        try:
            account = await identity()
            changed = bool(state and account != state["account"])
            result.update(connected=not result["needs_auth"], binding=account, changed=changed)
            if result["needs_auth"]:
                result["auth_error"] = state["error"]
        except jobs.JobError as exc:
            result["auth_error"] = exc.message
            result["needs_auth"] = exc.code == "DOUYIN_AUTH"
    return result


@router.post("/{action}")
async def change(action: Literal["enable", "pause", "disconnect", "sync"], binding: str = ""):
    root = db.profile_data()
    check_library(root)
    state = plan()
    if action in ("pause", "disconnect"):
        save({**state, "enabled": False, "generation": db.uid()} if state and action == "pause" else {})
        return {"ok": True}
    if sync_lock.locked():
        raise cli.fail("正在同步，请稍后查看结果。")
    async with sync_lock:
        if action == "enable":
            if state.get("needs_auth"):
                raise jobs.JobError("DOUYIN_AUTH", state["error"])
            account = await identity()
            check_library(root)
            if account != binding:
                raise cli.fail("抖音账号已变化，请核对后重新开启。")
            if plan() != state:
                raise cli.fail("同步设置已变化，请重试。")
            if state and state["account"] != account:
                raise cli.fail("抖音账号已变化，请先断开原账号。")
            save({**(state or {"account": account, "since": time.time()}),
                  "enabled": True, "generation": db.uid(), "error": ""})
        else:
            if not state.get("enabled"):
                raise cli.fail("请先开启同步。")
            if time.time() - state.get("attempt", 0) < 60:
                raise cli.fail("刚刚检查过，请一分钟后再试。")
            await sync(state, root)
    return {"ok": True}


async def sync(state, root):
    async def guard():
        account = await identity()
        check_library(root)
        if plan().get("generation") != state["generation"]:
            raise cli.fail("同步设置已变化。")
        if account != state["account"]:
            raise jobs.JobError("DOUYIN_ACCOUNT_CHANGED", "抖音账号已变化。请换回原账号，或断开后重新开启。")

    state["attempt"] = time.time()
    save(state)
    try:
        end = min(state["attempt"], state["since"] + 86400)
        if end <= state["since"]:
            raise cli.fail("请检查本机时间，已保留同步进度。")
        posts = await cli.collect("favorites", state["since"], end, guard=guard)
        await guard()
        added = 0
        # The receipt, queue entry and watermark commit together or all roll back.
        with db.connect(write=True) as conn:
            for key, post in reversed(posts.items()):
                if conn.execute("""SELECT 1 FROM contents WHERE platform='douyin' AND external_id=?
                    UNION ALL SELECT 1 FROM removed_links WHERE platform='douyin' AND external_id=?
                    UNION ALL SELECT 1 FROM deleted_subscription_posts WHERE platform='douyin' AND external_id=?""",
                                (key, key, key)).fetchone():
                    continue
                library.save_link(conn, {"url": post.url, "note": "抖音收藏"})
                added += 1
            db.set_value(conn, KEY, {**state, "since": end, "last": time.time(),
                                     "added": added, "error": ""})
    except Exception as exc:
        check_library(root)
        error = exc if isinstance(exc, jobs.JobError) else cli.fail("同步失败，已保留进度，请稍后重试。")
        if plan().get("generation") == state["generation"]:
            save({**state, "error": error.message,
                  "needs_auth": error.code == "DOUYIN_AUTH",
                  "enabled": error.code not in ("DOUYIN_AUTH", "DOUYIN_ACCOUNT_CHANGED")})
        raise error


async def watch(stop):
    startup = True
    while not stop or not stop.is_set():
        try:
            if cloud_host.current.get() is cloud_host.active:
                state = plan()
                if state.get("enabled"):
                    delay = 60 if not state.get("error") and time.time() - state["since"] > 86400 else INTERVAL
                    if startup and not state.get("error"):
                        delay = 60
                    if time.time() - state.get("attempt", 0) >= delay:
                        startup = False
                        await change("sync")
                else:
                    startup = True
        except jobs.JobError:
            pass
        except Exception:
            logging.getLogger(__name__).exception("Douyin favorites check failed")
        if stop:
            try:
                await asyncio.wait_for(stop.wait(), 30)
            except TimeoutError:
                pass
        else:
            await asyncio.sleep(30)
