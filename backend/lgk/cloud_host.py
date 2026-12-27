"""Authenticated desktop bridge. Login, sync and local import are distinct decisions."""
import asyncio
import json
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import sqlite3
import sys
import logging
import threading
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, SecretStr

from . import db

from cloud.desktop_sync import Desktop, Rejected, install, profile as options, schedule

router = APIRouter(prefix="/api/v1/cloud")
lock = threading.RLock()
current = ContextVar("cloud_profile", default=None)
active = None
signed_in = None
running_sync = ContextVar('running_sync', default=False)


class SyncInterrupted(Exception):
    pass
SERVICE = "SparKeeps desktop cloud"


def scope():
    profile = signed_in
    if not profile:
        return ""
    return ("sync-" if active is profile else "login-") + profile.generation


def vault():
    # Fail closed on unrecognised backends. Never use a file fallback.
    from keyring.backends.macOS import Keyring
    backend = Keyring()
    if type(backend).__module__ != "keyring.backends.macOS":
        raise RuntimeError("macOS Keychain unavailable")
    return backend


def credential():
    return db.credential_key("sparkeeps-cloud-v1")


def marker():
    return db.DATA / ".cloud-session"


def remember(profile, token, enabled):
    # A fresh non-secret generation prevents a failed Keychain deletion
    # from silently restoring an earlier session or consent.
    generation = db.uid()
    try:
        vault().set_password(SERVICE, credential(), json.dumps(dict(
            token=token, account=profile.account, library=profile.library,
            email=profile.email, enabled=enabled, generation=generation)))
        marker().write_text(generation)
        profile.remembered = True
    except Exception:
        profile.remembered = False


def forget():
    marker().unlink(missing_ok=True)
    try:
        vault().delete_password(SERVICE, credential())
        return True
    except Exception:
        return False


def restore():
    global signed_in, active
    with lock:
        if signed_in or not marker().is_file():
            return
        api = Transport()
        try:
            info = json.loads(vault().get_password(SERVICE, credential()) or '{}')
            if info.get("generation") != marker().read_text():
                return
            api.http.headers["Authorization"] = "Bearer " + info["token"]
            try:
                me = api.me(timeout=4)
            except httpx.TransportError:
                if info['enabled'] is not True:
                    raise
                profile = Profile(info['account'], info['library'], api, info['email'], True, offline=True)
                if not profile.path.is_file():
                    raise
                profile.initialize()
                signed_in = active = profile
                return
            if info["account"] != me["accountId"] or info["library"] not in me["libraryIds"]:
                forget()
                return
            profile = Profile(info["account"], info["library"], api, info["email"], True)
            if info["enabled"] is True:
                profile.initialize()
                active = profile
                with closing(profile.open()) as conn:
                    schedule.connected(conn)
            signed_in = profile
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                forget()
        except Exception:
            return  # Keychain locked or offline. Keep the local library available.
        finally:
            if signed_in is None:
                api.http.close()


class Transport:
    deliveries_supported = True
    def __init__(self):
        self.summary = {}
        self.http = httpx.Client(base_url="https://sparkeeps.com/v1/", verify=True,
                                 trust_env=False, follow_redirects=False, timeout=15)

    def request(self, method, path, **kw):
        if running_sync.get():
            from . import jobs
            if jobs.paused():
                raise SyncInterrupted()
            kw.setdefault("timeout", 8)
        if method == "POST" and path in ("sync","sync/delete-group","light"):
            kw["headers"]={"X-Spark-State":"1"}
        response = self.http.request(method, path, **kw)
        if response.status_code in (409, 422, 413):
            try:
                code = response.json()["code"]
            except (KeyError, TypeError, ValueError):
                code = "invalid_response"
            raise Rejected(code)
        response.raise_for_status()
        return response.json() if response.content else None

    def me(self, **options):
        self.summary = self.request("GET", "me", **options)
        return self.summary

    def pull(self, **query):
        return self.request("GET", "sync", params=query)

    def delete_group(self, data):
        try:
            return self.request("POST", "sync/delete-group", json=data)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (404,405,501):
                raise Rejected("unavailable") from None
            raise

    def push(self, data):
        return self.request("POST", "sync", json=data)


@dataclass
class Profile:
    account: str
    library: str
    api: Transport
    email: str
    remembered: bool = False
    offline: bool = False
    generation: str = field(default_factory=db.uid)

    @property
    def path(self):
        return db.DATA / f"cloud-{UUID(self.account)}-{UUID(self.library)}.sqlite3"

    def open(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def initialize(self, *, initial=False):
        self.path.with_suffix(".files").mkdir(mode=0o700, exist_ok=True)
        with closing(self.open()) as conn:
            db.migrate(conn)
            options.setup(conn, initial=initial)
            Desktop(conn, self.account, self.library)
            from .web_delivery import setup
            setup(conn)


class Email(BaseModel):
    email: str


@router.post("/code")
def send_code(body: Email):
    return code(body, "register")


@router.post("/reset-code")
def reset_code(body: Email):
    return code(body, "reset")


def code(body, purpose):
    api = Transport()
    try:
        response = api.http.post("auth/code", json={"email": body.email.strip(), "purpose": purpose})
        if response.status_code == 429:
            raise HTTPException(429, "请稍后再获取验证码")
        if response.status_code == 422:
            raise HTTPException(422, "请检查邮箱地址")
        response.raise_for_status()
        return {"accepted": True}
    except httpx.HTTPError:
        raise HTTPException(503, "无法连接账号服务") from None
    finally:
        api.http.close()


class Login(Email):
    password: SecretStr


class Register(Login):
    code: SecretStr


@router.post("/reset")
def reset(body: Register):
    api = Transport()
    try:
        api.request("POST", "auth/reset", json={"email": body.email.strip(),
                    "password": body.password.get_secret_value(), "code": body.code.get_secret_value()})
        return {"ok": True}
    except (Rejected, httpx.HTTPStatusError):
        raise HTTPException(422, "请检查邮箱、验证码和新密码") from None
    except httpx.HTTPError:
        raise HTTPException(503, "无法连接账号服务") from None
    finally:
        api.http.close()


@router.post("/register")
def register(body: Register):
    return login(body)


@router.post("/login")
def login(body: Login):
    global signed_in
    with lock:
        if signed_in:
            raise HTTPException(409, "请先退出当前云账号")
        api = Transport()
        try:
            payload = {"email": body.email.strip(), "password": body.password.get_secret_value()}
            if isinstance(body, Register):
                payload["code"] = body.code.get_secret_value()
            result = api.request("POST", "auth/register" if "code" in payload else "auth/login", json=payload)
            api.http.headers["Authorization"] = "Bearer " + result["token"]
            me = api.me()
            profile = Profile(me["accountId"], me["libraryIds"][0], api, body.email.strip().lower())
            UUID(profile.account)
            UUID(profile.library)
        except (httpx.HTTPError, Rejected) as error:
            api.http.close()
            status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 503
            raise HTTPException(status, "请检查邮箱、密码或验证码" if status < 500 or isinstance(error, Rejected)
                                else "无法连接同步服务，请稍后重试") from None
        except (ValueError, KeyError, IndexError, TypeError):
            api.http.close()
            raise HTTPException(502, "账号服务返回异常，请稍后重试") from None
        marker().unlink(missing_ok=True)
        from . import cli_pairing
        cli_pairing.invalidate()
        remember(profile, result["token"], False)
        signed_in = profile
        return {"accountId": profile.account, "expiresAt": result.get("expiresAt")}


class Enable(BaseModel):
    history: bool = False
    accountId: str
    confirm: bool


@router.post("/enable")
def enable(body: Enable):
    global active
    with lock:
        profile = signed_in
        if not profile or profile.account != body.accountId or not body.confirm:
            raise HTTPException(409, "请重新核对要同步的账户")
        if active is None:
            profile.initialize(initial=True)
            if body.history:
                from cloud.desktop_sync.history import grant
                grant(profile,db.DATA)
            from . import cli_pairing
            cli_pairing.invalidate()
            remember(profile, profile.api.http.headers["Authorization"][7:], True)
            active = profile
        return {"accountId": profile.account}


@router.post("/logout")
def logout():
    global active, signed_in
    expected = signed_in
    with lock:
        if expected is not signed_in or (current.get() and current.get() is not active):
            raise HTTPException(409,"账号已切换，请刷新。")
        profile = signed_in
        from . import cli_pairing
        cli_pairing.invalidate()
        active = signed_in = None
        if not profile:
            return {"revoked": False}
        cleared = forget()
        if profile.api is None:
            return {"revoked": False,"cleared":cleared}
    try:
        profile.api.request("POST", "auth/logout", timeout=2)
        revoked = True
    except httpx.HTTPStatusError as exc:
        revoked = exc.response.status_code == 401
    except (httpx.HTTPError, Rejected):
        revoked = False
    finally:
        profile.api.http.close()
    return {"revoked": revoked, "cleared": cleared or not profile.remembered}


@router.get("/session")
def session():
    profile = signed_in
    if not profile:
        return {"accountId": None, "enabled": False}
    if profile is not active:
        return dict(accountId=profile.account, email=profile.email, enabled=False,
                    remembered=profile.remembered)
    with closing(profile.open()) as conn:
        items = [json.loads(row[0]) for row in conn.execute("SELECT data FROM sync_objects")]
        detail=options.describe(profile,conn,items)
        pending = [r for r in items if r["flight"] or r["error"] or r["remote"] or r["base"] != r["local"]]
    return dict(accountId=profile.account, email=profile.email, enabled=True, remembered=profile.remembered,
                offline=profile.offline, pending=len(pending),
                legacyPending=sum(bool(r.get("legacyPending") or r["error"] in ("upgrade_required","invalid")) for r in pending),
                deleteConflicts=sum(r["local"] is None and r["error"] == "conflict" for r in pending),
                issues=sum(bool(r["error"]) for r in pending),
                **detail, **{k: profile.api.summary.get(k) for k in ("used", "limit", "unlimitedUntil","nickname","profileRev")})


def require_profile():
    profile = current.get()
    if not profile or profile is not active:
        raise HTTPException(401, "请重新登录云账号")
    return profile


def capture(conn):
    profile = require_profile()
    client = Desktop.attach(conn, profile.account, profile.library)
    try:
        client.capture()
        from .web_delivery import enrich
        enrich(client)
    except ValueError as error:
        raise HTTPException(409, "请先确认关联删除范围或检查父对象") from error


@router.get("/me")
def me():
    with lock:
        profile = require_profile()
        try:
            return require_profile().api.me()
        except httpx.HTTPStatusError as error:
            profile.offline = True
            invalidate(error)
        except httpx.HTTPError:
            raise HTTPException(503, "无法获取账号额度") from None


def invalidate(error):
    global active, signed_in
    if error.response.status_code == 401:
        forget()
        active.api.http.close()
        from . import cli_pairing
        cli_pairing.invalidate()
        active = signed_in = None
        raise HTTPException(401, "云会话已过期") from None
    raise HTTPException(503, "稍后重试同步") from None


@router.post("/sync")
def sync(*, scheduled=False):
    with reserve_sync():
        return run_sync(require_profile(), scheduled)


def run_sync(profile, scheduled, *, probe=False):
    state_token = running_sync.set(True)
    outcome = "unavailable"
    try:
        # Authentication and offline detection do not depend on a local
        # transaction. Snapshot the Desktop only after taking the lock again,
        # so writes made during this request are included in the same run.
        initial_me = profile.api.me(timeout=4) if probe else profile.api.me()
        with lock, closing(require_profile().open()) as conn:
            if profile is not active:
                raise HTTPException(409, "账号已切换，请刷新。")
            client = Desktop(conn, profile.account, profile.library)
            from .delivery_guard import sweep, publish_resaves
            from cloud.desktop_sync import history
            from cloud.desktop_sync.progress import current as manual_progress
            run = manual_progress.get()
            recheck = None
            if run and run.recheck_legacy:
                recheck = lambda client, api, me: history.retry_legacy(profile, db.DATA, client, api, me)
            authorized_history = bool(history.status(conn))
            try:
                result = client.sync(profile.api, recheck=recheck, auxiliary=not authorized_history, initial_me=initial_me)
            finally:
                with conn:
                    sweep(conn)
            with conn:
                promoted = publish_resaves(client)
            if promoted:
                result = client.sync(profile.api, auxiliary=not authorized_history)
            result = history.run(profile,client,db.DATA,result)
            from .web_delivery import restore_sources
            if getattr(profile.api, 'deliveries_supported',False):
                restore_sources(client,profile)
            profile.api.me()
            profile.offline = False
            from .account_cache import repair_missing
            repair_missing(profile, client, db.DATA)
            outcome = None if options.finished(conn, result) else "partial"
            profile.offline = False
            return {"pending": result}
    except RuntimeError:
        if profile is active:
            raise
        raise HTTPException(409, "账号已切换，请刷新。") from None
    except httpx.HTTPStatusError as error:
        outcome = 'unavailable' if error.response.status_code >= 500 or error.response.status_code == 429 else 'failed'
        with lock:
            if error.response.status_code == 401 and profile is active:
                invalidate(error)
        raise HTTPException(502, "同步服务未接受请求，待同步资料已保留") from None
    except httpx.TransportError:
        outcome = 'offline'
        profile.offline = True
        raise HTTPException(503, "连接中断，本机待同步资料已保留") from None
    except SyncInterrupted:
        outcome = 'interrupted'
        raise HTTPException(409, '同步已暂停，资料已保留') from None
    except Rejected as error:
        outcome = 'failed'
        if str(error) in ("conflict", "deleted", "reset_required"):
            raise HTTPException(409, "云端版本或资料范围已变化，请核对") from None
        raise HTTPException(502, "同步服务拒绝了部分资料，请核对") from None
    except (httpx.HTTPError, ValueError, KeyError):
        outcome = 'failed'
        raise HTTPException(409, "同步范围或返回结果无法核实，待同步资料已保留") from None

    finally:
        running_sync.reset(state_token)
        with lock:
            if profile is active:
                with closing(profile.open()) as conn:
                    schedule.finished(conn, outcome, scheduled=scheduled)


@router.get("/objects/{key}/dependents")
def dependencies(key: str):
    with lock, closing(require_profile().open()) as conn:
        return Desktop(conn, active.account, active.library).dependents(key)


@router.post("/objects/{key}/delete")
def remove(key: str, confirmed: list[str], seen: str | None = None):
    with lock, closing(require_profile().open()) as conn:
        client = Desktop(conn, active.account, active.library)
        if key not in client.rows:
            raise HTTPException(404)
        try:
            client.remove(key, confirmed, seen)
        except ValueError:
            raise HTTPException(409, "关联范围已变化") from None
        return {"ok": True}


class Decision(BaseModel):
    epoch: str
    rev: str
    choice: str
    version: str | None = None


class RecoveryConfirmation(BaseModel):
    accountId: str
    epoch: str
    confirm: bool


@router.post("/objects/{key}/recover")
def recover_deleted_object(key: str, body: RecoveryConfirmation):
    with lock:
        profile = require_profile()
        if body.accountId != profile.account or not body.confirm:
            raise HTTPException(409, "请确认恢复范围及当前账户。")
        sync()
        with closing(profile.open()) as conn:
            client = Desktop(conn, profile.account, profile.library)
            if client.epoch != body.epoch:
                raise HTTPException(409, "云端资料范围已变化。")
            try:
                identities = client.restore_deleted(key)
            except ValueError:
                raise HTTPException(409, "删除尚未确认或关联已变化，恢复凭据仍保留。") from None
        return {"pending": True, "identities": identities}


@router.get("/deletions")
def deletions():
    with lock, closing(require_profile().open()) as conn:
        return Desktop(conn, active.account, active.library).deletion_conflicts()


@router.post("/objects/{key}/decision")
def decide(key: str, decision: Decision):
    with lock:
        sync()
        with closing(require_profile().open()) as conn:
            client = Desktop(conn, active.account, active.library)
            try:
                client.decide_delete(key, decision.epoch, decision.rev, decision.choice, decision.version)
            except ValueError:
                raise HTTPException(409, "云端内容已变化或已处理，请重新核对。") from None
        sync()
        if any(x["key"] == key for x in deletions()):
            raise HTTPException(409, "云端出现新编辑，请重新核对。")
        return {"ok": True}


sync_gate = threading.RLock()


@contextmanager
def reserve_sync():
    from . import jobs
    if not sync_gate.acquire(blocking=False):
        raise HTTPException(409, "同步正在进行，请读取当前进度")
    try:
        if jobs.paused():
            raise HTTPException(409, "正在准备更新，请稍后同步")
        with jobs.transaction():
            yield
    finally:
        sync_gate.release()


def scheduled_step(profile):
    from . import jobs
    if jobs.paused() or not sync_gate.acquire(blocking=False):
        return
    try:
        with jobs.transaction():
            if not lock.acquire(blocking=False):
                return
            try:
                if profile is not active:
                    return
                with closing(profile.open()) as conn:
                    if not schedule.due(conn):
                        return
                    action = schedule.claim(conn)
            finally:
                lock.release()
            if action:
                run_sync(profile, scheduled=True, probe=action == "probe")
    finally:
        sync_gate.release()


delivery_gate = threading.Lock()


def delivery_step(profile):
    from . import jobs
    from .web_delivery import poll, retry_public
    if not delivery_gate.acquire(blocking=False):
        return
    try:
        if jobs.paused() or profile is not active or not getattr(profile.api, "deliveries_supported", False):
            return
        try:
            poll(profile)
        except httpx.HTTPStatusError as error:
            with lock:
                if error.response.status_code == 401 and profile is active:
                    invalidate(error)
            raise
        retry_public(profile)
    finally:
        delivery_gate.release()


async def pump():
    from . import jobs
    from time import monotonic
    next_restore = next_delivery = 0
    delivery_profile = None
    while True:
        await asyncio.sleep(1)
        if jobs.paused():
            continue
        stamp = monotonic()
        if not signed_in and stamp >= next_restore and marker().is_file():
            next_restore = stamp + 30
            await asyncio.to_thread(restore)
        profile = active
        if not profile:
            continue
        if profile is not delivery_profile:
            delivery_profile = profile
            next_delivery = 0
        token = current.set(profile)
        try:
            await asyncio.to_thread(scheduled_step, profile)
        except HTTPException:
            pass
        except Exception as exc:
            logging.getLogger(__name__).warning("Scheduled sync deferred (%s)", type(exc).__name__)
        try:
            if stamp >= next_delivery:
                next_delivery = stamp + 30
                await asyncio.to_thread(delivery_step, profile)
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            next_delivery = stamp + 120
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code != 404:
                logging.getLogger(__name__).warning("Delivery request deferred (%s)", type(exc).__name__)
        except Exception as exc:
            logging.getLogger(__name__).warning("Delivery loop deferred (%s)", type(exc).__name__)
        finally:
            current.reset(token)


install(sys.modules[__name__], db.DATA)
