"""Temporary HOME, synthetic session and agents. No desktop lifespan, keychain or external network."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from lgk import agents, api, cli_bridge, cli_install, cloud_host, db
from lgk.app import application

URL = "http://127.0.0.1:19661"
ENDPOINT = "/api/v1/cli/install"


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("LGK_DESKTOP_BUILD", raising=False)
    monkeypatch.setattr(api, "SESSION", "lgk_dev_19661")
    monkeypatch.setattr(db, "DATA", tmp_path / "data")
    monkeypatch.setattr(cloud_host, "active", None)
    monkeypatch.setattr(cloud_host, "signed_in", None)
    db.DATA.mkdir()
    with db.connect() as conn:
        db.migrate(conn)
        secret = secrets.token_hex(32)
        db.set_value(conn, "auth", {"secret":secret})
        conn.commit()
    client = TestClient(application, base_url=URL, client=("127.0.0.1", 43000))
    client.headers["Origin"] = URL
    expiry = str(int(time.time()) + 600)
    client.cookies.set(api.SESSION, expiry + "." + api.signature(secret, expiry))
    return client


def test_endpoint(desktop, tmp_path):
    for target in ("cli", "skill"):
        response = desktop.post(ENDPOINT, json={"target":target})
        assert response.status_code == 200
        assert response.json()["install_supported"]
        assert response.json()["installed"]
        assert response.json()["skill_installed"] == (target == "skill")
        assert response.json() == desktop.get("/api/v1/cli/status").json()
        path = tmp_path / cli_install.TARGETS[target][1]
        assert path.stat().st_mode & 0o777 == cli_install.TARGETS[target][2]
        assert desktop.post(ENDPOINT, json={"target":target}).status_code == 409


def test_no_overwrite(desktop,tmp_path):
    target = tmp_path / ".local/bin/sparkeeps"
    target.parent.mkdir(parents=True)
    target.write_text("foreign")
    target.chmod(0o700)
    assert not cli_bridge.status()["installed"]
    assert desktop.post(ENDPOINT,json={"target":"cli"}).status_code == 409
    assert target.read_text()=="foreign"
    target.unlink()
    target.symlink_to(tmp_path/"missing")
    assert desktop.post(ENDPOINT,json={"target":"cli"}).status_code == 409
    assert not (tmp_path/"missing").exists()
    (tmp_path/".agents").symlink_to(tmp_path)
    assert desktop.post(ENDPOINT,json={"target":"skill"}).status_code == 422
    assert not (tmp_path/"skills").exists()


def test_denials(desktop, tmp_path, monkeypatch):
    data={"target":"cli"}
    for headers, code in [({"Authorization":"Bearer lgk_dummy"},403),({"Origin":"http://localhost:123"},403),
                          ({"X-Forwarded-For":"192.0.2.1"},403),({"Sec-Fetch-Site":"cross-site"},403),
                          ({"X-Sparkeeps-Profile":"stale"},409)]:
        assert desktop.post(ENDPOINT,json=data,headers=headers).status_code==code
    for body in ({"target":"../cli"},{"target":"cli","path":"x"},{"target":"skill","command":"other"},{}):
        assert desktop.post(ENDPOINT,json=body).status_code==422
    remote = TestClient(application,base_url=URL,client=("192.0.2.1",1000))
    remote.cookies.update(desktop.cookies)
    assert remote.post(ENDPOINT,json=data,headers={"Origin":URL}).status_code==403
    del desktop.headers["Origin"]
    assert desktop.post(ENDPOINT,json=data).status_code==403
    desktop.cookies.clear()
    assert desktop.post(ENDPOINT,json=data,headers={"Origin":URL}).status_code==401
    assert not (tmp_path/".local").exists()


def test_preview_guard(desktop,tmp_path,monkeypatch):
    from types import SimpleNamespace
    import pwd
    monkeypatch.setattr(pwd,"getpwuid",lambda uid: SimpleNamespace(pw_dir=str(tmp_path)))
    monkeypatch.setenv("LGK_DESKTOP_BUILD","fake")
    assert desktop.post(ENDPOINT,json={"target":"cli"}).status_code==403
    monkeypatch.delenv("LGK_DESKTOP_BUILD")
    monkeypatch.setattr(api,"SESSION","test")
    desktop.cookies.set("test",desktop.cookies["lgk_dev_19661"])
    assert desktop.post(ENDPOINT,json={"target":"cli"}).status_code==403
    assert not (tmp_path/".local").exists()


def test_http_process(desktop,tmp_path):
    assert desktop.post(ENDPOINT,json={"target":"cli"}).status_code==200
    token = "lgk_" + secrets.token_urlsafe(32)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO agents(id,name,token_hash,scopes,created,token_saved) VALUES(?,?,?,?,?,0)",
                     ("temporary","temporary",agents.digest(token),db.pack(["read"]),time.time()))
        db.set_value(conn,"x-profile",dict(user_id="321",identity="example",fans=81,captured_at=100))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(application,lifespan="off",log_config=None,access_log=False,
                                              proxy_headers=False,ws="none",host="127.0.0.1",port=port))
        thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            deadline=time.monotonic()+5
            while not server.started and thread.is_alive() and time.monotonic()<deadline:
                time.sleep(.02)
            assert server.started
            def read():
                r=subprocess.run([tmp_path/".local/bin/sparkeeps","stats","followers","--platform","x",
                                  "--port",str(port),"--token-fd","0"],input=token+"\n",text=True,
                                 env={"PATH":os.environ["PATH"],"HOME":str(tmp_path)},timeout=5,capture_output=True)
                if token in r.stdout+r.stderr:
                    pytest.fail("unexpected credential output",pytrace=False)
                return r.returncode,json.loads(r.stdout)
            rc,result=read()
            assert rc==0 and result["data"]["items"][0]["followers"]==81
            agents.revoke("temporary")
            assert read()==(1,{"ok":False,"error":"UNAUTHORIZED"})
        finally:
            server.should_exit=True
            thread.join(5)
            assert not thread.is_alive()

def test_desktop_resources(desktop, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "SESSION", "desktop")
    desktop.cookies.set("desktop",desktop.cookies["lgk_dev_19661"])
    monkeypatch.setenv("LGK_DESKTOP_BUILD","test")
    assert desktop.post(ENDPOINT+"?path=x",json={"target":"cli"}).status_code==422
    assert desktop.post(ENDPOINT,json={"target":"skill"}).status_code==200
    monkeypatch.setattr(cli_install,"ROOT",tmp_path)
    assert not desktop.get("/api/v1/cli/status").json()["install_supported"]
    assert desktop.post(ENDPOINT,json={"target":"cli"}).status_code==422
    assert not (tmp_path/".local").exists()


def test_manual_target(tmp_path):
    script = cli_install.ROOT/"cli/install.sh"
    env = {"HOME":str(tmp_path),"PATH":os.environ["PATH"]}
    for target in ("invalid","skill","cli"):
        result=subprocess.run([script,target],env=env,capture_output=True)
        assert (result.returncode==0)==(target!="invalid")
        assert cli_install.installed(tmp_path,"cli")== (target=="cli")
        assert cli_install.installed(tmp_path,"skill")== (target!="invalid")
