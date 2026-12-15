import asyncio
import hashlib

from lgk import api, db, llm, speech


def test_model_detection_survives_app_replacement(tmp_path, monkeypatch):
    # The test data root stands in for Application Support; no user data is read.
    data = tmp_path / "Application Support" / "灵感库" / "data"
    model = data / "models" / "small"
    model.mkdir(parents=True)
    (model / "config.json").write_text("{}")
    (model / "weights.npz").write_bytes(b"test")
    monkeypatch.setattr(db, "DATA", data)
    monkeypatch.setitem(speech.MODELS, "small", ("sample", "revision", "weights.npz", 4, hashlib.sha256(b"test").hexdigest()))
    monkeypatch.setitem(speech.CONFIG_HASHES, "small", hashlib.sha256(b"{}").hexdigest())
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(db, "setting", lambda key: "small" if key == "asr_model" else None)
    app = tmp_path / "Applications" / "灵感库.app"
    app.mkdir(parents=True)
    app.rmdir()  # Finder-style app removal leaves the separate data root intact.
    app.mkdir()
    assert speech.model_dir("small") == model
    assert speech.installed("small")
    assert speech.verified_model() == "small"


def test_model_list_preserves_gateway_ids(monkeypatch):
    async def response(config, method, path, key=None, include_status=False):
        assert (method, path, include_status) == ("GET", "/models", True)
        return {"data": [{"id": "codex-auto review"}, {"id": "gpt-sample"}, {"name": "ignored"}]}, 200

    monkeypatch.setattr(llm, "request", response)
    monkeypatch.setattr(api, "gateway_key", lambda config: "sample-key")
    config = api.LLMConfig(base="https://example.test/v1", key="sample-key", model="")
    assert asyncio.run(api.model_list(config)) == {
        "models": ["codex-auto review", "gpt-sample"], "raw_count": 3,
        "parsed_count": 2, "upstream_status": 200, "path": "/models", "has_more": None,
    }
