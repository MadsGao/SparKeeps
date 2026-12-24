"""Desktop-only ownership and paid-step checkpoints in the account database."""
import asyncio
import hashlib
import json
from . import db

CONFIRM = "上次 AI 请求结果未知，可能已计费。请核对后确认是否重新请求。"


def installed(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name='delivery_jobs'").fetchone()


def install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS delivery_jobs(
        job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        delivery TEXT NOT NULL REFERENCES web_delivery(id) ON DELETE CASCADE)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS delivery_owner ON delivery_jobs(delivery)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS delivery_calls(
        job TEXT NOT NULL REFERENCES delivery_jobs(job) ON DELETE CASCADE,
        slot TEXT NOT NULL, fingerprint TEXT NOT NULL, result TEXT,
        PRIMARY KEY(job,slot))""")
    # Older builds had only the native receipt. Never attribute by URL.
    conn.execute("""INSERT OR IGNORE INTO delivery_jobs
        SELECT j.id,w.id FROM web_delivery w JOIN jobs j ON w.receipt=j.id
        WHERE j.kind='submit' AND json_extract(j.payload,'$.id')=w.cid""")
    conn.execute("""INSERT OR IGNORE INTO delivery_jobs
        SELECT j.id,w.id FROM web_delivery w JOIN jobs first ON first.id=w.receipt
        JOIN jobs j ON json_extract(j.payload,'$.id')=w.cid AND j.created>=first.created
        WHERE w.phase!='done' AND j.state IN ('queued','running','waiting')
        AND j.kind IN ('process','cover','analyze','work_document','video','gallery','image_text','brief')
        AND NOT coalesce(json_extract(j.payload,'$.manual'),0)
        AND NOT EXISTS (SELECT 1 FROM sources s WHERE s.content_id=w.cid AND s.id<>w.receipt)""")


def inherit(conn, parent, job, cid):
    if parent and cid and installed(conn):
        conn.execute("""INSERT OR IGNORE INTO delivery_jobs
            SELECT ?,w.id FROM delivery_jobs d JOIN web_delivery w ON d.delivery=w.id
            WHERE d.job=? AND w.cid=? AND w.phase NOT IN ('removed','done')""",(job,parent,cid))


def retire(conn, identity):
    row=conn.execute('SELECT cid,receipt,phase FROM web_delivery WHERE id=?',(identity,)).fetchone()
    if not row:
        return
    cid,receipt,_=row
    conn.execute("UPDATE web_delivery SET phase='removed' WHERE id=? AND phase!='removed'",(identity,))
    if not cid or not receipt:
        return
    # The projected share is an alias for this delivery, never an independent receipt.
    conn.execute("DELETE FROM sources WHERE content_id=? AND id IN (?,?)",(cid,"sync:"+identity,"web:"+identity))
    conn.execute("""UPDATE contents SET cloud_member=0 WHERE id=? AND EXISTS
        (SELECT 1 FROM sync_objects WHERE key='post:'||? AND id=?)""",(cid,cid,identity))
    owned=conn.execute("""SELECT 1 FROM sources WHERE id=? AND content_id=? AND kind='share'""",
                       (receipt,cid)).fetchone()
    # A provider can return before the next pull. The 404 path may already
    # have removed the source, so identify this save by the immutable job.
    # A missing work URL alone is not evidence of a cloud deletion.
    conn.execute("""UPDATE contents SET favorite=0 WHERE id=? AND favorite=1
        AND EXISTS (SELECT 1 FROM jobs j JOIN delivery_jobs d ON d.job=j.id
            WHERE j.id=? AND d.delivery=? AND j.kind='submit'
            AND json_extract(j.payload,'$.id')=contents.id
            AND (contents.favorited_at IS NULL OR contents.favorited_at<=j.created))
        AND NOT EXISTS (SELECT 1 FROM sources WHERE content_id=? AND id<>?)
        AND EXISTS (SELECT 1 FROM sync_objects WHERE id=? AND key='post:'||?
            AND json_type(data,'$.remote.body')='null')""",
        (cid,receipt,identity,cid,receipt,identity,cid))
    if owned:
        conn.execute("DELETE FROM sources WHERE id=? AND content_id=? AND kind='share'",(receipt,cid))
        # A later, independent receipt must keep its own pending flag and identity.
        conn.execute("""UPDATE contents SET link_pending=0,card_only=CASE WHEN link_pending THEN 0 ELSE card_only END
            WHERE id=? AND NOT EXISTS (SELECT 1 FROM submissions b
            JOIN sources s ON s.id=b.receipt JOIN jobs j ON j.id=b.job_id
            WHERE s.content_id=? AND j.state IN ('queued','running','waiting') AND j.id<>?)""",
            (cid,cid,receipt))
    conn.execute("""UPDATE jobs SET state='failed',error_code='REMOVED',error='云端已删除投递。',
        step=NULL,wait_account=NULL WHERE id IN (SELECT job FROM delivery_jobs WHERE delivery=?)
        AND state IN ('queued','running','waiting')""",(identity,))
    conn.execute("DELETE FROM delivery_calls WHERE job IN (SELECT job FROM delivery_jobs WHERE delivery=?)",(identity,))


def sweep(conn):
    if not installed(conn):
        return
    rows=conn.execute("""SELECT w.id FROM web_delivery w JOIN sync_objects o
        ON o.id=w.id AND o.key='post:'||w.cid
        WHERE (w.phase='removed' AND EXISTS (SELECT 1 FROM sources WHERE id=w.receipt AND content_id=w.cid))
        OR (json_extract(o.data,'$.rev')!='0' AND
         ((w.phase!='removed' AND json_type(o.data,'$.base')='null' AND json_type(o.data,'$.local')='null')
          OR (json_type(o.data,'$.remote.body')='null' AND (w.phase!='removed'
              OR EXISTS (SELECT 1 FROM contents WHERE id=w.cid AND favorite=1)))))""").fetchall()
    for (identity,) in rows:
        retire(conn,identity)
    conn.execute("""UPDATE contents SET cloud_member=0 WHERE cloud_member=1 AND id IN (
        SELECT w.cid FROM web_delivery w JOIN sync_objects o ON o.id=w.id AND o.key='post:'||w.cid
        WHERE w.phase='removed' AND json_type(o.data,'$.remote.body')='null')""")
    # Native mark() records an explicit re-save separately from imported savedAt.
    # The generic tombstone projection must not erase that later local choice.
    conn.execute("""UPDATE contents SET favorite=1 WHERE favorite=0 AND id IN (
        SELECT r.cid FROM delivery_resaves r JOIN web_delivery w ON w.id=r.delivery
        WHERE w.cid=r.cid AND w.phase='removed')""")
    # SQLite defaults subscription_verified to 1 even for standalone URLs.
    # A tombstoned placeholder with no creator or surviving source has no feed.
    conn.execute("""UPDATE contents SET subscription_verified=0 WHERE favorite=0
        AND creator_id IS NULL AND subscription_verified=1
        AND id IN (SELECT cid FROM web_delivery WHERE phase='removed' AND receipt IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM sources WHERE content_id=contents.id)
        AND NOT EXISTS (SELECT 1 FROM ideas WHERE content_id=contents.id AND deleted IS NULL)""")



def publish_resaves(client):
    """Consume explicit saves only after a matching cloud tombstone is durable."""
    conn = client.db
    if not installed(conn):
        return False
    client.load()
    candidates = conn.execute("""SELECT r.cid,r.delivery,w.url FROM delivery_resaves r
        JOIN web_delivery w ON w.id=r.delivery AND w.cid=r.cid
        JOIN contents c ON c.id=r.cid
        WHERE w.phase='removed' AND w.epoch=? AND c.favorite=1""", (client.epoch,)).fetchall()
    promoted = {}
    for cid, identity, url in candidates:
        key = 'post:' + cid
        row = client.rows.get(key)
        if not row or row['id'] != identity or row['flight'] or row['error'] not in (None, 'deleted'):
            continue
        head = client.head(row)
        if head['body'] is not None or head['rev'] == '0':
            continue
        # Preserve the old ID for replay, without binding the new save to its
        # lease, paid checkpoints, error or revision. Both mappings commit together.
        retired = 'post:retired-' + identity
        conn.execute("DELETE FROM sync_objects WHERE key=? AND id=?", (key, identity))
        tomb = client.new(retired, 'item', id=identity)
        tomb['rev'] = head['rev']
        client.put(tomb)
        conn.execute("DELETE FROM delivery_resaves WHERE cid=? AND delivery=?", (cid, identity))
        promoted[key] = url
    if not promoted:
        return False
    client.load()
    client.capture()
    for key, url in promoted.items():
        row = client.rows[key]
        # The standard light metadata path validates the URL separately.
        if row["local"].get("text") in (None, "", url):
            row['local']['text'] = row['local'].get('title') or '已收藏链接'
        client.put(row)
    return True

def release_identity(conn,cid):
    if not installed(conn):
        return False
    # A removed delivery cannot reserve the platform identity forever. Keep the
    # tombstoned content UUID and any annotations, leaving unrelated saves alone.
    return conn.execute("""UPDATE contents SET external_id='retired:'||id WHERE favorite=0 AND id=?
        AND id IN (SELECT cid FROM web_delivery WHERE phase='removed' AND receipt IS NOT NULL)
        AND external_id NOT LIKE 'retired:%' AND subscription_verified=0 AND creator_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM sources WHERE content_id=contents.id)
        AND NOT EXISTS (SELECT 1 FROM ideas WHERE content_id=contents.id AND deleted IS NULL)""",(cid,)).rowcount==1


def interrupted(conn):
    if installed(conn):
        conn.execute("""UPDATE jobs SET state='waiting',error_code='MODEL_CONFIRM',error=?,step=NULL,
            wait_account=NULL WHERE state IN ('running','queued')
            AND id IN (SELECT job FROM delivery_calls WHERE result IS NULL)""",(CONFIRM,))


def checkpoint(job, slot, fingerprint, result=None):
    from . import jobs
    with db.connect(write=True) as conn:
        if not installed(conn):
            return False,None
        row=conn.execute("""SELECT w.phase,j.state FROM delivery_jobs d JOIN web_delivery w ON w.id=d.delivery
            JOIN jobs j ON j.id=d.job WHERE d.job=?""",(job,)).fetchone()
        if not row:
            return False,None
        if row[0]=='removed' or row[1]!='running':
            raise jobs.JobError('REMOVED','原投递已失效。')
        if result is not None:
            changed=conn.execute("""UPDATE delivery_calls SET result=?
                WHERE job=? AND slot=? AND fingerprint=? AND result IS NULL""",
                (db.pack(result),job,slot,fingerprint)).rowcount
            if not changed:
                raise jobs.JobError('MODEL_CONFIRM',CONFIRM,wait=True)
            return True,result
        old=conn.execute('SELECT fingerprint,result FROM delivery_calls WHERE job=? AND slot=?',(job,slot)).fetchone()
        if old:
            if old[0]!=fingerprint:
                raise jobs.JobError('STALE_SOURCE','作品原文已更新，请重新核对。')
            if old[1] is None:
                raise jobs.JobError('MODEL_CONFIRM',CONFIRM,wait=True)
            return True,json.loads(old[1])
        conn.execute("INSERT INTO delivery_calls VALUES(?,?,?,NULL)",(job,slot,fingerprint))
        return True,None


async def model(job,slot,call,*args):
    from . import jobs,cloud_host
    profile=cloud_host.current.get()
    if not profile:
        return await call(*args)
    info=db.one("""SELECT w.cid FROM web_delivery w JOIN delivery_jobs d ON w.id=d.delivery
        WHERE d.job=?""",(job,))
    if not info:
        return await call(*args)
    from .web_delivery import authorize_job
    await asyncio.to_thread(authorize_job,profile,info["cid"],job)
    fingerprint=hashlib.sha256(db.pack(args).encode()).hexdigest()
    guarded,previous=checkpoint(job,slot,fingerprint)
    if not guarded:
        return await call(*args)
    if previous is not None:
        return previous
    try:
        result=await call(*args)
    except Exception as exc:
        if isinstance(exc,jobs.JobError) and exc.code=='LLM_NOT_CONFIGURED':
            with db.connect(write=True) as conn:
                conn.execute('DELETE FROM delivery_calls WHERE job=? AND slot=?',(job,slot))
            raise
        raise jobs.JobError('MODEL_CONFIRM',CONFIRM,wait=True) from exc
    try:
        saved=checkpoint(job,slot,fingerprint,result)[1]
    except jobs.JobError:
        raise
    except Exception as exc:
        # If saving a returned response fails, an ordinary retry is unsafe.
        raise jobs.JobError('MODEL_CONFIRM',CONFIRM,wait=True) from exc

    # Persist the reply first so a transient failure cannot cause a second bill.
    # Removal deletes this checkpoint and fences the enclosing job transaction.
    await asyncio.to_thread(authorize_job,profile,info["cid"],job)
    return saved
