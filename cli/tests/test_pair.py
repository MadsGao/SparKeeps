"""In-process transport to the registered app, no listeners or real keychain."""
from collections import deque
import http.client
import io
import json
from pathlib import Path
import runpy
import secrets
import shlex
import shutil
import sys
import time

import pytest
from fastapi.testclient import TestClient
from keyring.backends import macOS
from lgk import agents, api, cli_install, cli_pairing, cloud_host, db
from lgk.app import application


@pytest.fixture
def pairing(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPARKEEPS_TOKEN_FD", "99999")
    monkeypatch.setenv("SPARKEEPS_PORT", "9999")
    monkeypatch.setattr(db, "DATA", home / "data")
    monkeypatch.setattr(api, "SESSION", "lgk_dev_19661")
    monkeypatch.setattr(cloud_host, "active", None)
    monkeypatch.setattr(cloud_host, "signed_in", None)
    monkeypatch.setattr(cli_pairing, "_ticket", None)
    for key in ("_issued", "_attempted"):
        monkeypatch.setattr(cli_pairing, key, deque())
    db.DATA.mkdir(parents=True)
    bundle = tmp_path / "Mac 助手's app/Contents/Resources/project"
    for src, _, _ in cli_install.TARGETS.values():
        (bundle/src).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(db.ROOT/src, bundle/src)
    monkeypatch.setattr(db, "ROOT", bundle)
    monkeypatch.setattr(cli_install, "ROOT", bundle)
    secret = secrets.token_hex(32)
    with db.connect() as conn:
        db.migrate(conn)
        db.set_value(conn,"auth",{"secret":secret})
        db.set_value(conn,"x-profile",dict(identity="owner",user_id="123",fans=76,captured_at=100))
        conn.commit()
    origin = "http://127.0.0.1:19661"
    desktop = TestClient(application,base_url=origin,client=("127.0.0.1",43210))
    caller = TestClient(application,base_url=origin,client=("127.0.0.1",43211))
    expiry = str(int(time.time())+600)
    desktop.cookies.set(api.SESSION,expiry+"."+api.signature(secret,expiry))
    desktop.headers["Origin"] = origin
    values = {}
    forbidden = [secret]

    class MockVault:
        priority = 5
        keychain = None
        def set_password(self, service, key, token):
            assert (service,key) not in values
            values[service,key] = token
        def get_password(self,service,key):
            return values.get((service,key))

    class Local:
        def __init__(self,host,port,timeout):
            assert (host,port)==("127.0.0.1",19661)
        def request(self,method,path,data,headers):
            assert method=="POST"
            self.response=caller.post(path,content=data,headers=headers)
            if path=="/cli/v1/pair" and self.response.status_code==200:
                forbidden.append(self.response.json()["token"])
        def getresponse(self):
            response=io.BytesIO(self.response.content)
            response.status=self.response.status_code
            return response
        def close(self):
            pass

    monkeypatch.setattr(macOS,"Keyring",MockVault)
    monkeypatch.setattr(http.client,"HTTPConnection",Local)
    monkeypatch.setattr(agents,"store_token",lambda *a: pytest.fail("unexpected server keychain access"))

    def start():
        response=desktop.post("/api/v1/cli/pairing",json={})
        assert response.status_code==200
        line=next(line for line in response.json()["instructions"].splitlines() if line.startswith("printf "))
        args=shlex.split(line)
        assert args[0]=="printf" and args[3]=="|"
        forbidden.append(args[2])
        return args[4:],args[2]

    def invoke(argv,stdin=""):
        assert argv[:4]==[sys.executable,"-I","-B",str(bundle/"cli/sparkeeps")]
        monkeypatch.setattr(sys,"argv",argv[3:])
        monkeypatch.setattr(sys,"stdin",io.StringIO(stdin+"\n"))
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(argv[3],run_name="__main__")
        out,err=capsys.readouterr()
        if any(v in out+err+str(argv) for v in forbidden):
            pytest.fail("sensitive output",pytrace=False)
        result=json.loads(out)
        assert exc.value.code==(0 if result["ok"] else 1)
        return result
    yield start,invoke,desktop,values
    assert not (home/".local").exists() and not (home/".agents").exists()
    if any(s in db.pack(db.rows("SELECT * FROM agent_calls")) for s in forbidden):
        pytest.fail("sensitive audit entry",pytrace=False)


def test_pair_and_revoke(pairing):
    start,invoke,desktop,values=pairing
    argv,code=start()
    first=invoke(argv,code)["data"]
    assert invoke(argv,code)["error"]=="PAIR_DENIED"
    assert "name: sparkeeps" in Path(first["skill_path"]).read_text()
    one=shlex.split(first["command"])
    assert set(invoke(one+["ping"])["data"]["scopes"])=={"read","cli_refresh","cli_write","cli_submit"}
    data=invoke(one+["stats","followers","--platform","x"])["data"]
    assert data["items"][0]["followers"]==76
    assert invoke(one+["process","--id","abc"])["error"]=="DENIED"
    second=invoke(*start())["data"]
    two=shlex.split(second["command"])
    assert one!=two and len(values)==2
    assert desktop.delete("/api/v1/agents/"+first["agent_id"]).status_code==200
    assert invoke(one+["ping"])["error"]=="UNAUTHORIZED"
    assert invoke(two+["ping"])["ok"]
    assert invoke(two[:-1]+["0"*32,"ping"])["error"]=="CONNECTION_NOT_FOUND"
    assert invoke(two+["--port","19662","ping"])["error"]=="CONNECTION_NOT_FOUND"


def test_keychain_errors(pairing,monkeypatch):
    start,invoke,_,values=pairing
    argv,code=start()
    monkeypatch.setattr(macOS.Keyring,"priority",0)
    assert invoke(argv,code)["error"]=="KEYCHAIN_UNAVAILABLE"
    monkeypatch.setattr(macOS.Keyring,"priority",5)
    def locked(self,service,key,token):
        raise RuntimeError(token)
    monkeypatch.setattr(macOS.Keyring,"set_password",locked)
    assert invoke(argv,code)["error"]=="KEYCHAIN_SAVE_FAILED"
    assert not values
