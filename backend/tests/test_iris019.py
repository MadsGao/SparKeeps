import subprocess
from contextlib import closing
import sqlite3, json, asyncio, io, time
from pathlib import Path
from uuid import uuid4,uuid5,UUID
import httpx
from PIL import Image
import pytest
from lgk import db,api,jobs,library,cloud_host as host,account_cache,video_settings,covers,platforms
from cloud.desktop_sync import codec,history

@pytest.fixture
def lab(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"DATA",tmp_path)
    monkeypatch.setattr(host,"active",None)
    monkeypatch.setattr(host,"signed_in",None)
    monkeypatch.setattr(host,"vault",lambda:None)
    monkeypatch.setattr(jobs,"_claimed_paths",set())
    monkeypatch.setattr(jobs,"_update_pause_until",0)
    monkeypatch.setattr(jobs,"_executing",set())
    monkeypatch.setattr(jobs,"_claims_in_progress",0)
    monkeypatch.setattr(jobs,"_writers",0)
    db.initialize()
    yield tmp_path

def put(c,i,ext,p="douyin",key="7234567890123456789"):
    c.execute("INSERT INTO contents(id,platform,external_id,url,title,author,kind,discovered,favorite,cloud_member) VALUES(?,?,?,?,?,?,'video',?,1,1)",(i,p,ext,"https://www."+p+".com/video/"+key,"fixture","author",time.time()))
    c.execute("INSERT INTO sources(id,content_id,kind,created) VALUES(?,?,'share',?)",(i,i,time.time()))

def account():
    p=host.Profile(str(uuid4()),str(uuid4()),host.Transport(),"test@example.invalid")
    p.initialize()
    host.active=host.signed_in=p
    return p

def image():
    b=io.BytesIO()
    Image.new("RGB",(96,84),"navy").save(b,"PNG")
    return codec.encode_asset(b.getvalue(),"itemCover")

@pytest.mark.parametrize("platform,key",[("douyin","7234567890123456789"),("bilibili","BV1ab411c7mD")])
def test_play_download(lab,platform,key,monkeypatch):
    cloud=str(uuid4())
    with db.connect(write=True) as c:put(c,"record",cloud,platform,key)
    assert api.detail("record")["external_id"]==key
    async def download(jid,content):
        assert content["external_id"]==key
        return "download"
    monkeypatch.setattr(library.video_downloads,"run",download)
    assert asyncio.run(library.video("test",{"id":"record"}))=="download"
    assert db.one("SELECT external_id FROM contents")["external_id"]==cloud
    with db.connect(write=True) as c:c.execute("UPDATE contents SET url='https://example.invalid/video/7234567890123456789'")
    assert library.get("record")["external_id"]==cloud

def test_write_lock(lab):
    with closing(sqlite3.connect(lab/"library.sqlite3")) as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO settings VALUES('protected','1')")
        assert not jobs.reserve_desktop_restart()
        c.commit()
    assert db.setting("protected")==1
    ticket=jobs.reserve_desktop_restart()
    assert ticket and jobs.cancel_desktop_restart(ticket)

def test_offline_device(lab,monkeypatch):
    video_settings.preferences(video_settings.VideoSettings(playback_mode="local"))
    p=account()
    token=host.current.set(p)
    try:
        assert video_settings.preferences().playback_mode=="local"
        k=db.credential_key("x-api")
        folder=db.profile_data()
        with db.connect(write=True) as c:put(c,"mine","7234567890123456789")
        monkeypatch.setattr(p.api,"request",lambda *a,**kw: (_ for _ in ()).throw(httpx.ConnectError("offline")))
        assert not host.logout()["revoked"]
        with closing(p.open()) as c:assert c.execute("SELECT count(*) FROM sync_objects").fetchone()[0]
    finally:host.current.reset(token)
    q=account()
    token=host.current.set(q)
    try:
        assert db.credential_key("x-api")!=k and db.profile_data()!=folder
        assert not db.one("SELECT 1 FROM contents")
    finally:host.current.reset(token)

def test_52(lab):
    p=account()
    raw=image()
    digest=codec.validate_asset(raw,"itemCover")["digest"]
    token=host.current.set(p)
    try:
        with closing(p.open()) as c,c:
            for i in range(52):
                uid=str(uuid4())
                put(c,uid,uid)
                c.execute("INSERT INTO sync_objects VALUES(?,?,?)",("post:"+uid,uid,"{}"))
                c.execute("INSERT INTO asset_docs(k,rev,digest) VALUES(?,'1',?)",("itemCover:"+uid,digest))
                c.execute("INSERT INTO jobs(id,kind,dedupe,payload,state,due,created) VALUES(?,'cover',?,?,'failed',0,0)",(uid,"cover:"+uid,json.dumps(dict(id=uid))))
        account_cache.store_received(p,digest,raw)
        account_cache.store_received(p,digest,raw)
        assert len(list((db.profile_data()/"covers").glob("*.webp")))==52
        assert not api.active_jobs()
        assert covers.local_cover(uid)
    finally:host.current.reset(token)

def test_undo(lab):
    with db.connect(write=True) as c:put(c,"a","7234567890123456789")
    token=api.delete_article("a", undo=True)["undo"]
    assert not db.one("SELECT id FROM contents")
    assert api.recover_work(token)["id"]=="a"
    assert db.one("SELECT title FROM contents")["title"]=="fixture"
    assert not db.one("SELECT token FROM local_recovery")


def test_account_material_undo_after_confirmed_cloud_delete(lab):
    from cloud.desktop_sync.tests.test_sync import Server
    server = Server()
    p = host.Profile(server.account, server.lib, server, "recovery@example.invalid")
    p.initialize()
    host.active = host.signed_in = p
    token = host.current.set(p)
    try:
        with db.connect(write=True) as conn:
            put(conn, "confirmed-recovery", "7234567890123456789")
            conn.execute("INSERT INTO transcripts VALUES('confirmed-recovery','full','fixture',NULL,'[]',1)")
        with closing(p.open()) as conn:
            client = host.Desktop(conn, p.account, p.library)
            client.sync(server, auxiliary=False)
            original = client.rows['post:confirmed-recovery']['id']
        receipt = api.delete_article("confirmed-recovery", undo=True)["undo"]
        with closing(p.open()) as conn:
            host.Desktop(conn, p.account, p.library).sync(server, auxiliary=False)
        assert server.state[original]['body'] is None
        api.recover_work(receipt)
        assert db.one("SELECT * FROM transcripts WHERE content_id='confirmed-recovery'")
        assert db.one("SELECT id FROM sources WHERE content_id='confirmed-recovery'")['id'] == 'confirmed-recovery'
        with closing(p.open()) as conn:
            client = host.Desktop(conn, p.account, p.library)
            assert client.rows['post:confirmed-recovery']['id'] != original
            assert not client.sync(server, auxiliary=False)
            restored = client.rows['post:confirmed-recovery']['id']
        assert server.state[restored]['body']['title'] == 'fixture'
        assert server.state[original]['body'] is None
    finally:
        host.current.reset(token)

@pytest.mark.parametrize("version",["17","18"])
def test_upgrade(lab,version):
    root = Path(__file__).resolve().parents[2]
    tag = f"v0.1.{version}"
    migrations = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", tag, "backend/lgk/migrations"], cwd=root, text=True
    ).splitlines()
    path=lab/("old"+version+".sqlite3")
    with closing(sqlite3.connect(path)) as c:
        c.execute("CREATE TABLE migrations(name TEXT PRIMARY KEY)")
        for migration in sorted(migrations):
            sql = subprocess.check_output(["git", "show", f"{tag}:{migration}"], cwd=root, text=True)
            c.executescript(sql)
            c.execute("INSERT INTO migrations VALUES(?)", (Path(migration).name,))
        put(c,"legacy","7234567890123456789")
        c.commit()
        def interrupt(action,table,*args):
            return sqlite3.SQLITE_DENY if table=="local_recovery" and action==sqlite3.SQLITE_CREATE_TABLE else sqlite3.SQLITE_OK
        c.set_authorizer(interrupt)
        with pytest.raises(sqlite3.DatabaseError):db.migrate(c)
        c.rollback()
        c.set_authorizer(None)
        db.migrate(c)
        db.migrate(c)
        assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert c.execute("SELECT id FROM contents").fetchone()[0]=="legacy"
    with closing(sqlite3.connect(lab/"backups"/(path.name+".before-036"))) as old:
        assert old.execute("SELECT id FROM contents").fetchone()[0]=="legacy"
        assert not old.execute("SELECT 1 FROM migrations WHERE name LIKE '036%'").fetchone()

def test_undo_keeps_documents_and_relations(lab):
    with db.connect(write=True) as c:
        put(c, 'full', '7234567890123456789')
        c.execute("UPDATE contents SET body='original',description='description',read_at=123,ignored=1,video_width=1920,video_height=1080 WHERE id='full'")
        c.execute("UPDATE sources SET note='receipt',agent_id='agent' WHERE content_id='full'")
        c.execute("INSERT INTO transcripts VALUES('full','full','engine','model','[]',1)")
        c.execute("INSERT INTO work_ai_documents VALUES('full','full','edited','draft','model')")
        c.execute("INSERT INTO analyses VALUES('analysis','full','me',NULL,NULL,'analysis body','selection',1)")
        c.execute("INSERT INTO ideas(id,content_id,text,analysis_id,created) VALUES('idea','full','retained','analysis',1)")
        before=dict(c.execute("SELECT * FROM contents WHERE id='full'").fetchone())
        source=dict(c.execute("SELECT * FROM sources WHERE content_id='full'").fetchone())
    receipt=api.delete_article('full', undo=True)
    assert db.one("SELECT analysis_id FROM ideas WHERE id='idea'")["analysis_id"] is None
    api.recover_work(receipt['undo'])
    assert db.one("SELECT * FROM contents WHERE id='full'")==before
    assert db.one("SELECT * FROM sources WHERE content_id='full'")==source
    assert db.one("SELECT body FROM work_ai_documents WHERE content_id='full'")['body']=='draft'
    assert db.one("SELECT analysis_id FROM ideas WHERE id='idea'")['analysis_id']=='analysis'
    assert db.one("SELECT segments FROM transcripts WHERE content_id='full'")['segments']=='[]'


def test_undo_conflict_keeps_receipt(lab):
    from fastapi import HTTPException
    with db.connect(write=True) as c: put(c,'conflict','7234567890123456789')
    receipt=api.delete_article('conflict', undo=True)
    with db.connect(write=True) as c: put(c,'conflict','7234567890123456789')
    with pytest.raises(HTTPException) as error: api.recover_work(receipt['undo'])
    assert error.value.status_code==409
    assert db.one('SELECT token FROM local_recovery')['token']==receipt['undo']


def test_missing_cover_requires_online_authorization(lab,monkeypatch):
    from cloud.desktop_sync.core import Desktop
    p=account()
    token=host.current.set(p)
    try:
        with closing(p.open()) as c:
            client=Desktop(c,p.account,p.library)
            p.offline=True
            p.api.me=lambda:pytest.fail('offline must not request source authorization')
            assert not account_cache.source_allowed(p,client,lab,dict(platform='douyin',external_id='7234567890123456789',kind='video'))
    finally: host.current.reset(token)


def test_new_device_cover_cloud_then_offline(lab, monkeypatch):
    from types import SimpleNamespace

    p = account()
    raw = image()
    image_buffer=io.BytesIO()
    Image.new("RGB",(96,84),"red").save(image_buffer,"PNG")
    replacement=codec.encode_asset(image_buffer.getvalue(),"itemCover")
    digest = codec.validate_asset(raw, "itemCover")["digest"]
    cid = "fresh-device"
    token = host.current.set(p)
    calls = []

    def download(path, **kwargs):
        calls.append(path)
        request = httpx.Request("GET", "http://127.0.0.1/" + path)
        if len(calls) == 1:
            raise httpx.ConnectError("isolated cloud unavailable", request=request)
        return httpx.Response(200, content=raw, request=request)

    try:
        with closing(p.open()) as conn, conn:
            put(conn, cid, "7234567890123456789")
            conn.execute("INSERT INTO sync_objects VALUES(?,?,?)", ("post:" + cid, cid, "{}"))
            conn.execute("INSERT INTO asset_docs(k,rev,digest) VALUES(?,'1',?)", ("itemCover:" + cid, digest))
        monkeypatch.setattr(p.api, "http", SimpleNamespace(get=download))
        assert covers.local_cover(cid) is None
        with pytest.raises(jobs.JobError):
            account_cache.restore(cid)
        assert covers.local_cover(cid) is None
        assert account_cache.restore(cid)
        assert len(calls) == 2
        p.offline = True
        assert api.content_cover(cid).path.read_bytes() == raw
        assert len(calls) == 2
        p.offline = False
        host.current.set(p)
        assert account_cache.publish(p,cid,replacement,replace=True)
        new_digest=codec.validate_asset(replacement,"itemCover")["digest"]
        with closing(p.open()) as conn,conn:
            conn.execute("UPDATE asset_docs SET digest=? WHERE k=?", (new_digest,"itemCover:"+cid))
        assert api.content_cover(cid).path.read_bytes() == replacement
        p.offline = True
        assert api.content_cover(cid).path.read_bytes() == replacement
        assert len(calls) == 2
    finally:
        host.current.reset(token)


def test_history_journal_commits_edits_and_deletions(lab):
    from cloud.desktop_sync import history_changes

    source = lab / "library.sqlite3"
    with closing(sqlite3.connect(":memory:")) as receipt_db:
        with db.connect(write=True) as conn:
            put(conn, "changed", "7234567890123456789")
            put(conn, "untouched", "7234567890123456790")
        selection, receipt = history_changes.read(receipt_db, source, "approved")
        assert selection is None
        history_changes.acknowledge(receipt_db, receipt)
        assert not any(history_changes.read(receipt_db, source, "approved")[0].values())
        with db.connect(write=True) as conn:
            conn.execute("INSERT INTO polished VALUES('changed','[]',0,'fixture',1)")
        selection, receipt = history_changes.read(receipt_db, source, "approved")
        assert selection["work"] == {"changed"}
        assert history_changes.read(receipt_db, source, "approved")[0] == selection
        history_changes.acknowledge(receipt_db, receipt)
        with db.connect(write=True) as conn:
            conn.execute("DELETE FROM polished WHERE content_id='changed'")
        assert history_changes.read(receipt_db, source, "approved")[0]["work"] == {"changed"}
        assert history_changes.read(receipt_db, source, "other")[0] is None



def test_explicit_cloud_cover_delete_stays_deleted(lab):
    from cloud.desktop_sync import assets
    p=account()
    token=host.current.set(p)
    raw=image()
    try:
        with closing(p.open()) as conn:
            client=host.Desktop(conn,p.account,p.library)
            conn.execute("INSERT INTO asset_docs(k,rev,digest) VALUES('itemCover:item','2','placeholder')")
            assets.setup(conn)
            class Api:
                summary={"assetsSupported":True}
                def request(self,method,path,params=None,json=None):
                    if method=="GET":return {"epoch":client.epoch,"changes":[{"lib":client.lib,"kind":"itemCover","id":"item","rev":"3","body":None}],"next":"1","hasMore":False}
                    raise AssertionError("deletion sends no upload")
            assets.pull(client,Api())
            assert conn.execute("SELECT digest FROM asset_docs WHERE k='itemCover:item'").fetchone()[0] is None
            assert not conn.execute("SELECT 1 FROM asset_docs WHERE k='itemCover:item' AND pending IS NOT NULL").fetchone()
    finally:host.current.reset(token)


def test_duplicate_missing_cover_scheduling(lab):
    from concurrent.futures import ThreadPoolExecutor
    from cloud.desktop_sync.tests.test_sync import Server

    server = Server()
    server.summary = {"assetsSupported": True}
    me = server.me
    server.me = lambda: {**me(), **server.summary}
    p = host.Profile(server.account, server.lib, server, "fixture@example.invalid")
    p.initialize()
    host.active = host.signed_in = p
    token = host.current.set(p)
    try:
        with db.connect(write=True) as conn:
            put(conn, "missing", "7234567890123456789")
        with closing(p.open()) as conn:
            host.Desktop(conn, p.account, p.library).sync(server, auxiliary=False)
        history.grant(p, lab)

        def scan():
            context = host.current.set(p)
            try:
                with closing(p.open()) as conn:
                    account_cache.repair_missing(p, host.Desktop(conn,p.account,p.library), lab)
            finally:
                host.current.reset(context)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: scan(), range(2)))
        p.offline = True
        scan()
        p.offline = False
        scan()
        with closing(p.open()) as conn:
            assert conn.execute("SELECT count(*) FROM jobs WHERE dedupe='cover:missing'").fetchone()[0] == 1
    finally:
        host.current.reset(token)


def test_cover_binding_replacement_and_tombstone_on_two_devices(lab, monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException
    from cloud.desktop_sync import assets
    from cloud.desktop_sync.tests.test_sync import Server

    server = Server()
    first = host.Profile(server.account, server.lib, server, "fixture@example.invalid")

    class SecondDevice(host.Profile):
        @property
        def path(self):
            return lab / "second-device.sqlite3"

    second = SecondDevice(server.account, server.lib, server, first.email)
    changes, blobs, downloads = [], {}, []
    server.summary = {"assetsSupported": True}

    def request(method, path, *, params):
        assert method == "GET" and path == "assets"
        return {"epoch": params["epoch"], "changes": changes[int(params["after"]):],
                "next": str(len(changes)), "hasMore": False}

    def download(path, **kwargs):
        digest = path.split("/")[1]
        downloads.append(digest)
        return httpx.Response(200, content=blobs[digest],
                              request=httpx.Request("GET", "http://127.0.0.1/" + path))

    server.request = request
    server.http = SimpleNamespace(get=download)
    from fastapi import APIRouter
    monkeypatch.setattr(host, "router", APIRouter())
    assets.install(host, lab, None, None)
    read = next(r.endpoint for r in host.router.routes if r.path.endswith("/assets/{digest}"))
    cloud_id = str(uuid4())
    cid = "cover-device"
    raw = image()
    buf = io.BytesIO()
    Image.new("RGB", (96, 84), "red").save(buf, "PNG")
    replacement = codec.encode_asset(buf.getvalue(), "itemCover")
    previous = None
    for profile in (first, second):
        profile.initialize()
        with closing(profile.open()) as conn, conn:
            put(conn, cid, "7234567890123456789")
            conn.execute("INSERT INTO sync_objects VALUES(?,?,?)", ("post:" + cid, cloud_id, json.dumps({"id": cloud_id})))

    for revision, data in enumerate((raw, replacement, None), 1):
        digest = codec.validate_asset(data, "itemCover")["digest"] if data else None
        if data:
            blobs[digest] = data
        changes.append({"lib": server.lib, "kind": "itemCover", "id": cloud_id,
                        "rev": str(revision), "body": {"digest": digest} if data else None})
        for profile in (first, second):
            host.active = host.signed_in = profile
            token = host.current.set(profile)
            try:
                with closing(profile.open()) as conn:
                    client = host.Desktop(conn, profile.account, profile.library)
                    assets.pull(client, server)
                    assert account_cache.binding(cid)["digest"] == digest
                    assert covers.local_cover(cid) is None
                    if previous:
                        with pytest.raises(HTTPException) as caught:
                            read(previous, profile.account)
                        assert caught.value.status_code == 404
                    if digest:
                        assert read(digest, profile.account).body == data
                        assert api.content_cover(cid).path.read_bytes() == data
                        if profile is second and revision == 2:
                            api.content_cover(cid).path.unlink()
                            assert digest in blobs
                            assert read(digest, profile.account).body == data
                            profile.offline = True
                            assert api.content_cover(cid).path.read_bytes() == data
                            profile.offline = False
                    else:
                        assert assets.flush(client, server) == {}
                        assert covers.with_local_images(dict(db.one(
                            "SELECT * FROM contents WHERE id=?", (cid,))))["cover"] is None
            finally:
                host.current.reset(token)
        previous = digest
    assert len(downloads) == 5


def test_automatic_cover_origin_calls_across_reconnect_and_restart(lab, monkeypatch):
    from types import SimpleNamespace

    from cloud.desktop_sync.tests.test_sync import Server

    server = Server()
    server.summary = {"assetsSupported": True}
    me = server.me
    server.me = lambda: {**me(), **server.summary}
    calls = []
    p = host.Profile(server.account, server.lib, server, "fixture@example.invalid")
    p.initialize()
    host.active = host.signed_in = p
    token = host.current.set(p)

    def unavailable():
        return httpx.ConnectError("simulated cloud disconnected")

    def cloud_get(method, path, *, params):
        assert method == "GET" and path == "assets"
        return {"epoch": params["epoch"], "changes": [], "next": params["after"], "hasMore": False}

    async def origin(url, external_id):
        calls.append(("post", external_id))
        return SimpleNamespace(external_id=external_id,
                               cover="https://p3-pc-sign.douyinpic.com/test.jpeg")

    async def cdn(folder, cid, url, referer):
        calls.append(("cdn", cid))
        if len(calls) == 2:
            raise asyncio.CancelledError
        return False

    def requeue():
        with db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET state='queued',due=0 WHERE dedupe='cover:missing'")

    def run():
        job = jobs.claim(("cover",))
        assert job
        asyncio.run(jobs._execute({"cover": covers.fetch}, job))

    monkeypatch.setattr(platforms, "douyin_page", origin)
    monkeypatch.setattr(covers, "download", cdn)
    monkeypatch.setattr(platforms, "douyin_image", lambda url: url)
    server.request = cloud_get
    server.http = SimpleNamespace(get=lambda *a, **kw: (_ for _ in ()).throw(unavailable()))
    try:
        with db.connect(write=True) as conn:
            put(conn, "missing", "7234567890123456789")
        with closing(p.open()) as conn:
            host.Desktop(conn, p.account, p.library).sync(server, auxiliary=False)
        history.grant(p, lab)
        with closing(p.open()) as conn:
            client = host.Desktop(conn, p.account, p.library)
            account_cache.repair_missing(p, client, lab)
            key = "itemCover:" + client.rows["post:missing"]["id"]
            with conn:
                conn.execute("INSERT INTO asset_docs(k,rev,digest) VALUES(?,'1',?)", (key, "a" * 64))
        run()
        assert not calls
        assert db.one("SELECT error_code FROM jobs")["error_code"] == "COVER_OFFLINE"
        with db.connect(write=True) as conn:
            conn.execute("UPDATE asset_docs SET digest=NULL WHERE k=?", (key,))
        requeue()
        run()
        assert not calls
        with db.connect(write=True) as conn:
            conn.execute("DELETE FROM asset_docs WHERE k=?", (key,))
        p.offline = True
        requeue()
        run()
        assert not calls
        p.offline = False
        with monkeypatch.context() as temporary:
            def fail(*args, **kw):
                raise unavailable()
            temporary.setattr(server, "request", fail)
            requeue()
            run()
            assert db.one("SELECT error_code FROM jobs")["error_code"] == "COVER_OFFLINE"
            assert not calls
        requeue()
        with pytest.raises(asyncio.CancelledError):
            run()
        assert len(calls) == 2
        jobs.reset_interrupted()
        new_login = host.Profile(p.account, p.library, server, p.email)
        new_login.initialize()
        host.active = host.signed_in = new_login
        login_token = host.current.set(new_login)
        try:
            with closing(new_login.open()) as conn:
                account_cache.repair_missing(new_login, host.Desktop(conn, p.account, p.library), lab)
            run()
            requeue()
            run()
            assert calls == [("post", "7234567890123456789"), ("cdn", "missing")] * 3
            assert db.one("SELECT count(*) AS n FROM jobs WHERE dedupe='cover:missing'")["n"] == 1
            assert db.one("SELECT state FROM jobs WHERE dedupe='cover:missing'")["state"] == "failed"
        finally:
            host.current.reset(login_token)
    finally:
        host.current.reset(token)


def test_background_sync_wakes_one_authorized_cover_job(lab, monkeypatch):
    from types import SimpleNamespace

    from cloud.desktop_sync import assets
    from cloud.desktop_sync.tests.test_sync import Server

    server = Server()
    server.summary = {"assetsSupported": True}
    original_me = server.me
    server.me = lambda: {**original_me(), **server.summary}
    profile = host.Profile(server.account, server.lib, server, "fixture@example.invalid")
    profile.initialize()
    host.active = host.signed_in = profile
    monkeypatch.setattr(host, "dirty", type(host.dirty)())
    monkeypatch.setattr(host.options, "automatic", lambda selected: selected is profile)
    connected = False
    calls = []

    def request(method, path, *, params):
        assert method == "GET" and path == "assets"
        if not connected:
            raise httpx.ConnectError("isolated cloud disconnected")
        return {"epoch": params["epoch"], "changes": [], "next": params["after"], "hasMore": False}

    server.request = request

    def sync_history(selected, client, data, previous):
        assert selected is profile
        return {**previous, **assets.flush(client, server)}

    monkeypatch.setattr(history, "run", sync_history)

    async def origin(url, external_id):
        calls.append(external_id)
        return SimpleNamespace(external_id=external_id, cover="https://p3-pc-sign.douyinpic.com/test.jpeg")

    async def download(folder, cid, url, referer):
        return account_cache.publish(profile, cid, image())

    monkeypatch.setattr(platforms, "douyin_page", origin)
    monkeypatch.setattr(platforms, "douyin_image", lambda url: url)
    monkeypatch.setattr(covers, "download", download)

    def task():
        return db.one("SELECT id,state,error_code,attempts FROM jobs WHERE dedupe='cover:missing'")

    async def wait_for(state):
        async with asyncio.timeout(8):
            while not task() or task()["state"] != state:
                await asyncio.sleep(.05)
        return task()

    async def check():
        nonlocal connected
        worker = asyncio.create_task(jobs.work({"cover": covers.fetch}))
        sync = asyncio.create_task(host.pump())
        try:
            waiting = await wait_for("waiting")
            assert waiting["error_code"] == "COVER_OFFLINE" and waiting["attempts"] == 0
            assert calls == []
            host.dirty.set()
            await asyncio.sleep(1.2)
            assert task()["state"] == "waiting" and not calls
            connected = True
            host.dirty.set()
            done = await wait_for("done")
            assert done["id"] == waiting["id"]
            assert done["attempts"] == 1 and calls == ["7234567890123456789"]
            host.dirty.set()
            await asyncio.sleep(1.2)
            assert db.one("SELECT count(*) AS n FROM jobs WHERE dedupe='cover:missing'")["n"] == 1
            assert covers.local_cover("missing")
        finally:
            worker.cancel()
            sync.cancel()
            await asyncio.gather(worker, sync, return_exceptions=True)

    token = host.current.set(profile)
    try:
        with db.connect(write=True) as conn:
            put(conn, "missing", "7234567890123456789")
        with closing(profile.open()) as conn:
            host.Desktop(conn, profile.account, profile.library).sync(server, auxiliary=False)
        history.grant(profile, lab)
        with closing(profile.open()) as conn:
            account_cache.repair_missing(profile, host.Desktop(conn, profile.account, profile.library), lab)
        asyncio.run(check())
    finally:
        host.current.reset(token)
