"""Durable per-library receipts. Never derive user intent from arbitrary synced text."""
from contextlib import closing
import json
import sqlite3
import logging
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from cloud.desktop_sync import Desktop, Rejected, light, asset_source, schedule
from cloud.desktop_sync.codec import encode_asset
from . import db, jobs, library, delivery_guard
from .delivery_urls import canonical

PROTOCOL = "sparkeeps.delivery/2"


def setup(conn):
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS web_machine(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), machine TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS web_delivery(
            id TEXT PRIMARY KEY, epoch TEXT NOT NULL, lease TEXT NOT NULL, url TEXT NOT NULL,
            cid TEXT, receipt TEXT, phase TEXT NOT NULL, reported REAL NOT NULL DEFAULT 0)""")
        conn.execute("INSERT OR IGNORE INTO web_machine VALUES(1,?)", (str(uuid4()),))
        conn.execute("""CREATE TABLE IF NOT EXISTS delivery_resaves(
            cid TEXT PRIMARY KEY REFERENCES contents(id) ON DELETE CASCADE,
            delivery TEXT NOT NULL REFERENCES web_delivery(id) ON DELETE CASCADE)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS capture_public(
            id TEXT PRIMARY KEY, epoch TEXT NOT NULL, body TEXT NOT NULL, attempted REAL)""")
        if not delivery_guard.installed(conn):
            delivery_guard.install(conn)
        delivery_guard.sweep(conn)
    return conn.execute("SELECT machine FROM web_machine").fetchone()[0]


def enrich(client):
    conn = client.db
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='web_delivery'").fetchone():
        return
    for r in conn.execute("""SELECT w.id AS cloud_id,c.id,c.author,c.author_avatar,c.platform,c.url,c.discovered,
        (SELECT body FROM briefs WHERE content_id=c.id) AS brief,
        (SELECT json_extract(body,'$.summary') FROM analyses WHERE content_id=c.id AND agent_id IS NULL
         AND kind='full' AND json_valid(body) ORDER BY created DESC LIMIT 1) AS summary
        FROM web_delivery w JOIN contents c ON c.id=w.cid WHERE w.epoch=? AND w.receipt IS NOT NULL
        AND c.link_pending=0 AND c.cloud_member=1 AND w.phase!='removed'""", (client.epoch,)):
        row = client.rows.get('post:'+r['id'])
        if not row or not row['local'] or row['error']:
            continue
        identity = r['cloud_id']
        key = 'meta:'+identity
        prior = conn.execute("SELECT coalesce(pending,body), conflict FROM light_docs WHERE k=?", (key,)).fetchone()
        if not prior or not prior[1]:
            old = json.loads(prior[0] or '{}') if prior else {}
            fresh = light.compact(dict(platform=light.clean(r['platform'],64,True),
                author=light.clean(r['author'],160,True),url=light.public(r['url']),
                summary=light.clean(r['summary'] or r['brief'],16384),savedAt=int(r['discovered'])))
            if old != {**old, **fresh}:
                light.queue(conn,key,{**old,**fresh})
        for kind,folder,name in (('itemCover','covers',r['id']),('itemAvatar','avatars',asset_source.avatar(r['author_avatar']))):
            slot = kind+':'+identity
            if not name or conn.execute("SELECT 1 FROM asset_docs WHERE k=?", (slot,)).fetchone():
                continue
            raw = asset_source.cached(db.profile_data(),folder,name)
            if raw:
                try:
                    data = encode_asset(raw,kind)
                except (ValueError, OSError):
                    continue
                conn.execute("INSERT INTO asset_docs(k,op,pending) VALUES(?,?,?)",(slot,str(uuid4()),data))


def progress(conn,cid):
    latest = {}
    for kind,state in conn.execute("""SELECT j.kind,j.state FROM jobs j JOIN delivery_jobs d ON d.job=j.id
            JOIN web_delivery w ON d.delivery=w.id WHERE w.cid=?
            ORDER BY j.created DESC,j.rowid DESC""",(cid,)):
        latest.setdefault(kind,state)
    if conn.execute("SELECT 1 FROM jobs WHERE json_extract(payload,'$.id')=? AND state='waiting' AND error_code='MODEL_CONFIRM'",(cid,)).fetchone():
        return 'waiting'
    states = set(latest.values())
    if states & {'running','queued'}:
        return 'processing'
    if 'waiting' in states:
        return 'waiting'
    if 'failed' in states or not states:
        return 'failed'
    return 'done'


def delivery_source(client, profile, identity, url):
    # The claim contains an ID and a URL, but no revision or object body.
    # Read from the shared cursor and project only the claimed source. Leave
    # the cursor untouched so the next library sync still sees every change.
    source = client.rows.get(client.ids.get(identity))
    if source and source["local"] and source["local"].get("url") == url:
        return source
    after, remote = client.cursor, None
    while True:
        page = profile.api.pull(epoch=client.epoch, after=after, limit=100)
        changes = page["changes"]
        end = changes[-1]["seq"] if changes else after
        if page["epoch"] != client.epoch or page["next"] != end or page["hasMore"] and int(end) <= int(after):
            raise ValueError("invalid delivery source page")
        for change in changes:
            if change["id"] == identity and change["lib"] == client.lib:
                remote = change
        if not page["hasMore"]:
            break
        after = end
    if not remote or remote["kind"] != "item" or (remote["body"] or {}).get("url") != url:
        return None
    with client.db:
        if source is None:
            source = client.new("post:" + db.uid(), "item", identity)
        if int(remote["rev"]) > int(source["rev"]):
            source["remote"] = remote
            client.reconcile(source)
    if source["local"] and not source["error"] and source["local"].get("url") == url:
        return source
    return None


def poll(profile):
    from . import cloud_host as host
    with host.lock, closing(profile.open()) as conn:
        if host.require_profile() is not profile:
            return
        machine = setup(conn)
        client = Desktop(conn,profile.account,profile.library)
        if not client.epoch or client.epoch=='reset':
            return
        def call(action, **fields):
            return profile.api.request('POST','deliveries',json=dict(action=action,lib=client.lib,
                epoch=client.epoch,machine=machine,protocol=PROTOCOL,**fields),timeout=4)
        # Persist the claim before begin. Replays use the same native SQLite receipt.
        def handle(r):
            nonlocal client
            x,lease,cid = r['id'],r['lease'],r['cid']
            if not cid:
                source = delivery_source(client, profile, x, r['url'])
                if not source:
                    return
                cid = source['key'][5:]
                call('begin',id=x,lease=lease)
                # Fence an expired preparation before creating any executable job.
                # From this point only this durable machine can resume paid work.
                call('report',id=x,lease=lease,phase='processing')
                try:
                    if canonical(r['url'])!=r['url']:
                        raise ValueError('invalid')
                    with db.connect(write=True) as tx:
                        receipt = library.save_link(tx,dict(url=r['url'],agent_id=None,note=None),cloud_id=cid)
                        tx.execute("UPDATE web_delivery SET cid=?,receipt=?,phase='processing',reported=? WHERE id=?",(cid,receipt,time.time(),x))
                        tx.execute("INSERT INTO delivery_jobs VALUES(?,?)",(receipt,x))
                except sqlite3.Error as error:
                    logging.getLogger(__name__).warning("Delivery enqueue deferred (%s)", type(error).__name__)
                    raise
                except (jobs.JobError,ValueError):
                    with conn:
                        conn.execute("UPDATE web_delivery SET cid=?,phase='failed' WHERE id=?",(cid,x))
                    call('report',id=x,lease=lease,phase='failed')
                return
            phase = progress(conn,cid) if r['receipt'] else 'failed'
            if phase == r['phase'] and 0 <= time.time()-r['reported'] < 25:
                return
            if time.time()-r['reported']>=60:
                lease=call('resume',id=x,lease=lease)['lease']
                with conn:
                    conn.execute("UPDATE web_delivery SET lease=?,reported=? WHERE id=?",(lease,time.time(),x))
            call('report',id=x,lease=lease,phase=phase)
            with conn:
                conn.execute("UPDATE web_delivery SET phase=?,reported=? WHERE id=?", (phase,time.time(),x))
        for row in conn.execute("SELECT * FROM web_delivery WHERE epoch=? AND phase NOT IN ('removed','done')",(client.epoch,)).fetchall():
            try:
                handle(row)
            except httpx.HTTPStatusError as err:
                if err.response.status_code!=404:
                    raise
                if err.response.headers.get('content-type','').startswith('application/json') and err.response.json().get('code')=='missing':
                    with conn:
                        delivery_guard.retire(conn,row['id'])
            except Rejected as err:
                if str(err)=='conflict' and not row['cid']:
                    with conn:
                        conn.execute("DELETE FROM web_delivery WHERE id=? AND cid IS NULL",(row['id'],))
                if str(err)!='conflict':
                    raise
        epoch = client.epoch
    # Waiting for a new claim is safe outside the local lock. A stale claim
    # must not create a receipt after an account change or epoch reset.
    claim = call('take')
    with host.lock, closing(profile.open()) as conn:
        if profile is not host.active:
            return
        client = Desktop(conn,profile.account,profile.library)
        if client.epoch != epoch:
            return
        schedule.connected(conn)
        if claim:
            with conn:
                conn.execute("""INSERT INTO web_delivery(id,epoch,url,lease,phase) VALUES(?,?,?,?,'claimed')
                    ON CONFLICT(id) DO UPDATE SET lease=excluded.lease WHERE cid IS NULL""",
                    (claim['id'],client.epoch,claim['url'],claim['lease']))
            row=conn.execute("SELECT * FROM web_delivery WHERE id=?",(claim['id'],)).fetchone()
            handle(row)


def restore_sources(client, profile):
    """Only confirmed web deliveries get a manual source on other desktops."""
    if not client.epoch or client.epoch=='reset':
        return
    try:
        status = profile.api.request('POST','deliveries',json=dict(action='list',lib=client.lib,
            epoch=client.epoch),timeout=4)
    except httpx.HTTPStatusError as error:
        if error.response.status_code==404:
            return
        raise
    if 'completed' not in status:
        return
    conn=client.db
    with conn:
        if 'metadata' in status:
            restore_public(client, status['metadata'])
        conn.execute("""DELETE FROM sources WHERE id LIKE 'web:%' AND content_id IN
            (SELECT id FROM contents WHERE cloud_member=0)""")
        for identity in status['completed']:
            if identity in status.get('metadata', {}):
                continue
            key=client.ids.get(identity)
            if not key or not key.startswith('post:') or not client.rows[key]['local']:
                continue
            cid=key[5:]
            record=conn.execute("""SELECT c.url,c.discovered,coalesce(d.pending,d.body)
                FROM contents c LEFT JOIN light_docs d ON d.k='meta:'||c.external_id
                WHERE c.id=? AND c.external_id=? AND c.cloud_member=1""",(cid,identity)).fetchone()
            if not record:
                continue
            url,created,raw=record
            meta=json.loads(raw or '{}')
            kind='video' if (meta.get('cues') or meta.get('transcript') or
                (url or '').startswith(('https://www.bilibili.com/video/','https://youtu.be/','https://www.douyin.com/video/'))) else None
            conn.execute("""INSERT OR IGNORE INTO sources VALUES(?,?,'share',NULL,NULL,?)""",
                         ('web:'+identity,cid,meta.get('savedAt') or created))
            conn.execute("""UPDATE contents SET kind=coalesce(?,kind)
                            WHERE id=? AND kind IN ('text','video')""",(kind,cid))


def public_image(value):
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme == 'https' and parsed.netloc == parsed.hostname and not any(c.isspace() for c in value):
        return value
    return None


def project_public(conn, cid, meta, *, old_url=None):
    from .capture_topics import fields
    meta = fields(meta, captured=True)
    current = conn.execute("SELECT url,kind FROM contents WHERE id=? AND cloud_member=1", (cid,)).fetchone()
    if not current or current['url'] not in {meta['url'], old_url}:
        return
    platform = 'xhs' if meta['platform'] == 'xiaohongshu' else meta['platform']
    is_video = meta['url'].startswith(
        ('https://www.bilibili.com/video/', 'https://youtu.be/', 'https://www.douyin.com/video/'))
    conn.execute("""UPDATE contents SET url=?,
        title=coalesce(nullif(title,''), nullif(?,''),title),
        author=coalesce(nullif(author,''),nullif(?,''),author),
        description=coalesce(nullif(description,''),nullif(?,''),description),
        cover=coalesce(nullif(cover,''),?),
        author_avatar=coalesce(nullif(author_avatar,''),?),
        platform=CASE WHEN platform='cloud' AND NOT EXISTS(
            SELECT 1 FROM contents existing WHERE existing.platform=? AND existing.external_id=contents.external_id
        ) THEN ? ELSE platform END,
        kind=CASE WHEN kind='text' AND ? THEN 'video' ELSE kind END
        WHERE id=?""",
        (meta['url'], meta['title'], meta['author'], meta['description'], public_image(meta['cover']),
         public_image(meta['avatar']), platform, platform, is_video, cid))
    library.reindex(conn, cid)


def restore_public(client, metadata):
    conn = client.db
    conn.execute("DELETE FROM capture_public WHERE epoch<>?", (client.epoch,))
    # Pull reconciliation is authoritative. Delete projections for removed or merged IDs.
    for entity, in conn.execute("SELECT id FROM capture_public").fetchall():
        if entity not in metadata:
            conn.execute("DELETE FROM capture_public WHERE id=?", (entity,))
    for identity, meta in metadata.items():
        old = conn.execute("SELECT body FROM capture_public WHERE id=?", (identity,)).fetchone()
        if meta['kind'] == 'item':
            from .capture_topics import fields
            meta = fields(meta, captured=True)
            key = client.ids.get(identity)
            if not key or not key.startswith('post:') or not client.rows[key]['local']:
                continue
            if old and json.loads(old[0]) == meta:
                continue
            old_url = json.loads(old[0])['url'] if old else None
            project_public(conn, key[5:], meta, old_url=old_url)
        elif not conn.execute("SELECT 1 FROM light_docs WHERE k=? AND body IS NOT NULL",
                              ('creator:' + identity,)).fetchone():
            continue
        payload = db.pack(meta)
        conn.execute("""INSERT INTO capture_public(id,epoch,body) VALUES(?,?,?)
            ON CONFLICT(id) DO UPDATE SET body=excluded.body,
            attempted=CASE WHEN capture_public.body=excluded.body THEN capture_public.attempted END""",
            (identity, client.epoch, payload))


def retry_public(profile, resolver=None):
    """Use the desktop connection for a bounded fallback without touching paid jobs."""
    from . import cloud_host as host
    from .public_meta import resolve

    with host.lock, closing(profile.open()) as conn, conn:
        if profile is not host.active or jobs.paused():
            return
        job = conn.execute("""SELECT id,epoch,body FROM capture_public
            WHERE json_extract(body,'$.metadataStatus')='fallback'
              AND (attempted IS NULL OR attempted<?)
            ORDER BY attempted,id LIMIT 1""", (time.time() - 86400,)).fetchone()
        if not job:
            return
        conn.execute("UPDATE capture_public SET attempted=? WHERE id=?", (time.time(), job['id']))
    original = json.loads(job['body'])
    try:
        result = (resolver or resolve)(original['url'])
    except (ValueError, OSError):
        return
    if not any(result[field] for field in ('title', 'author', 'cover', 'avatar', 'description')) and (
        result['url'],result['kind']) == (original['url'],original['kind']):
        return
    with host.lock:
        if profile is not host.active:
            return
        profile.api.request('POST', 'deliveries', json=dict(
            action='complete', id=job['id'], epoch=job['epoch'], lib=profile.library,
            url=original['url'], metadata=result), timeout=5)



def authorize_job(profile,cid,job_id=None):
    """Fence each queued step before calling providers, including after a restart."""
    from . import cloud_host as host
    if not cid:
        return
    with host.lock, closing(profile.open()) as conn:
        if host.require_profile() is not profile:
            raise jobs.JobError('REMOVED','账户已切换。')
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='web_delivery'").fetchone():
            return
        if job_id:
            row=conn.execute("""SELECT w.* FROM web_delivery w JOIN delivery_jobs d ON w.id=d.delivery
                WHERE d.job=? AND w.cid=?""",(job_id,cid)).fetchone()
        else:
            row=conn.execute('SELECT * FROM web_delivery WHERE cid=?',(cid,)).fetchone()
        if not row or row['phase']=='done':
            return
        if row['phase']=='removed':
            raise jobs.JobError('REMOVED','投递已撤回。')
        machine=conn.execute('SELECT machine FROM web_machine').fetchone()[0]
        fields=dict(id=row['id'],lease=row['lease'],epoch=row['epoch'],lib=profile.library,machine=machine,protocol=PROTOCOL)
        try:
            if row['phase']=='waiting' or not 0<=time.time()-row['reported']<60:
                fields['lease']=profile.api.request('POST','deliveries',json=dict(fields,action='resume'),timeout=4)['lease']
                with conn:
                    conn.execute('UPDATE web_delivery SET lease=? WHERE id=?',(fields['lease'],row['id']))
            profile.api.request('POST','deliveries',json=dict(fields,action='report',phase='processing'),timeout=4)
            with conn:
                conn.execute("UPDATE web_delivery SET phase='processing',reported=? WHERE id=?",(time.time(),row['id']))
        except (Rejected,httpx.HTTPError) as error:
            if isinstance(error,httpx.HTTPStatusError) and error.response.status_code==404 and 'missing' in error.response.text:
                with conn:
                    delivery_guard.retire(conn,row['id'])
                raise jobs.JobError('REMOVED','云端已删除投递。') from None
            raise jobs.JobError('DELIVERY_OFFLINE','等待重新确认投递。') from None


def restored_detail(result):
    """Read cloud-only documents without manufacturing new local AI jobs or writes."""
    from . import cloud_host
    if not cloud_host.current.get():
        return {}
    from cloud.desktop_sync import detail
    with db.connect() as conn:
        meta = detail.read(conn, result["id"])
    rich = meta.get("detail") or {}
    if result.get("kind") == "video" and not detail.dimensions(result.get("video_width"), result.get("video_height")):
        size = meta.get("videoSize")
        if isinstance(size, list) and len(size) == 2 and detail.dimensions(*size):
            result["video_width"], result["video_height"] = size
    if result['kind']=='video' and not result['transcript']:
        segments=[dict(text=c['text'],start=c['startMs']/1000,end=c['endMs']/1000)
                  for c in meta.get('cues',[])]
        original=meta.get('transcript','')
        if original and ''.join(original.split())!=''.join(''.join(c['text'].split()) for c in segments):
            segments=[dict(text=original,start=0,end=0)]
        if rich.get("schema") == 1 and rich.get("segments"):
            segments = rich["segments"]
        if segments:
            result['transcript']=dict(segments=segments,engine='cloud',model=None,language=None)
            result['capture']['transcript']=dict(state='done',engine='cloud')
    return meta


def restored_documents(result,meta):
    if not meta:
        return
    ai=result['work_ai']
    ai['restored']=True
    from . import work_ai
    from cloud.desktop_sync.detail import source_key
    rich = meta.get("detail") or {}
    kind, blocks = work_ai.source(result, result["transcript"])
    try:
        matches = rich.get("schema") == 1 and rich.get("source") == source_key(kind, blocks)
    except (KeyError, TypeError, ValueError):
        matches = False
    if matches:
        if rich.get("edited"):
            ai["documents"].setdefault("edited", rich["edited"])
        if rich.get("overview") and not any(
            r["kind"] == "full" and not r["agent_id"] for r in result["analyses"]
        ):
            ai["available"] = True
            result["analyses"].append(dict(kind="full", agent_id=None, body=json.dumps(
                {**rich["overview"], "version": ai["version"]}
            )))
    if meta.get('summary') and not any(r['kind']=='full' and not r['agent_id'] for r in result['analyses']):
        ai['available']=True
        result['analyses'].append(dict(kind='full',agent_id=None,body=json.dumps(dict(
            version=ai['version'],summary=meta['summary'],points=[]))))
    if meta.get('polished') and result['transcript']:
        cues=result['transcript']['segments']
        lines=meta['polished'].splitlines()
        ai['documents'].setdefault('edited',[dict(index=i,end_index=i,text=line,
            start=cues[i]['start'] if len(lines)==len(cues) else 0) for i,line in enumerate(lines)])

    if result.get("id") and ai.get("translatable"):
        from . import jobs
        ai["manual_translation"] = {}
        with db.connect() as connection:
            connection.execute("BEGIN")
            local_kind, local_blocks = work_ai.current_source(result["id"], connection)
            if local_kind != kind or work_ai.version_of(local_kind, local_blocks) != ai["version"]:
                ai["translation_error"] = ("仅有云端临时字幕，请先在本机准备原稿再翻译。"
                    if local_kind == "description" else "本机原文版本已变化，请重新打开作品。")
                return
            for task in ("translation", "edited_zh"):
                if task == "edited_zh" and not ai["documents"].get("edited"):
                    continue
                try:
                    bound = work_ai.translation_source(connection, result["id"], kind, blocks, task)
                except jobs.JobError as exc:
                    ai["translation_error"] = exc.message
                    continue
                if not bound:
                    continue
                binding, edited, storage_version = bound
                if edited and edited != ai["documents"]["edited"]:
                    continue
                ai["manual_translation"][task] = binding
                if storage_version != ai["version"]:
                    ai["documents"].pop(task, None)
                    row = connection.execute(
                        "SELECT body FROM work_ai_documents WHERE content_id=? AND version=? AND kind=?",
                        (result["id"], storage_version, task)).fetchone()
                    if row:
                        ai["documents"][task] = json.loads(row[0])
