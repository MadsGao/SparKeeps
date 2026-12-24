"""Offline only. Exact legacy payload and UUID mapping. Missing receipt permits preview only."""
from uuid import UUID, uuid5
from hashlib import sha256
from .core import encode

FIELDS=("favorite","origins","ignored","readAt")

def _preview(client, source, evidence):
    db=client.db
    original={str(uuid5(UUID(client.lib),"stage5-import:"+client.account+":post:"+x["id"])):x
              for x in source[0] if x["saved"]}
    result={"restore":[],"protected":[],"review":[],"changes":[]}
    db.execute("BEGIN IMMEDIATE")
    try:
        client.load()
        for key,r in client.rows.items():
            if r["kind"]!="item":continue
            uid=r["id"]
            b=r["local"]
            if not b or b.get("sourceOnly") or any(f in b for f in FIELDS):
                result["protected"].append(uid)
                continue
            x=original.get(uid)
            if (not x or evidence.get(uid)!=b or r["rev"]!="1" or r["base"]!=b or r["error"] or r["remote"] or r["flight"]
                or not key.startswith("post:")):
                result["review"].append(uid)
                continue
            current=db.execute("SELECT favorite,ignored,read_at FROM contents WHERE id=? AND bookmark_explicit=0",(key[5:],)).fetchone()
            if not current or tuple(current)!=(1,0,None):
                result["review"].append(uid)
                continue
            r["local"]=dict(b,favorite=bool(x["favorite"]),ignored=bool(x["ignored"]),readAt=x["read_at"],
                            origins=(["share"] if x["shared"] else [])+(["monitor"] if x["monitored"] else []))
            result["changes"].append(dict(id=uid,originalId=x["id"],revision=r["rev"],
                local=dict(favorite=bool(current[0]),ignored=bool(current[1]),readAt=current[2]),
                proposed={k:r["local"][k] for k in FIELDS}))
            result["restore"].append(uid)
        db.rollback()
    except BaseException:
        db.rollback()
        raise
    finally:
        client.load()
    return result

def legacy_preview(client, source, owner, *, receipt=None, approve=None):
    """Exact stage-5 ID and full payload match. Without a historical receipt,
    emit a proposal only. Caller must authenticate the archived source itself:
    the legacy digest did not cover favorite, readAt, ignored, or source kinds.
    """
    from types import SimpleNamespace
    from .import_local import plan
    if client.db.in_transaction or not client.epoch:
        raise ValueError("idle copy required")
    client.load()
    scope=(client.account,client.lib,client.epoch)
    if scope!=tuple(owner) or tuple(client.db.execute("SELECT account,lib,epoch FROM sync_owner").fetchone())!=scope:
        raise ValueError("owner mismatch")
    legacy=[{key:x[key] for key in ("id","title","saved","recent","text")} for x in source[0]]
    digest=sha256(encode([*scope,[legacy,*source[1:]]]).encode()).hexdigest()
    if receipt and receipt!=digest: raise ValueError("legacy digest mismatch")
    _,_,entries=plan(SimpleNamespace(account=scope[0],library=scope[1]),
                     SimpleNamespace(ids={},rows={}),source,dict(epoch=scope[2],limit=None,used=0))
    evidence={r["id"]:{k:v for k,v in r["local"].items() if k not in FIELDS and k!="feedId"}
              for k,r in entries.items() if k.startswith("post:")}
    if len({r["id"] for r in source[0]})!=len(source[0]):
        raise ValueError("ambiguous source ids")
    report=_preview(client,source,evidence)
    review=sha256(encode([scope,source,report,client.rows]).encode()).hexdigest()
    if approve is not None:
        raise ValueError("historical receipts never authorize state changes")
    return dict(report,reviewHash=review,receiptVerified=bool(receipt))
