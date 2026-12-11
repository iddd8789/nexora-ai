import json

from smart_mode.stores import ChainedStore, FileStore, GistStore, MemoryStore


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, content=None):
        self.content = content
        self.patches = []

    def get(self, url, **kwargs):
        if self.content is None:
            return FakeResponse(404)
        return FakeResponse(200, {"files": {"smart_mode_config.json": {"content": self.content}}})

    def patch(self, url, json=None, **kwargs):
        self.patches.append(json)
        self.content = json["files"]["smart_mode_config.json"]["content"]
        return FakeResponse(200, {})


def test_file_store_roundtrip(tmp_path):
    path = str(tmp_path / "cfg.json")
    store = FileStore(path)
    assert store.get() is None
    assert store.put({"a": 1}) is True
    assert store.get() == {"a": 1}
    assert oct((tmp_path / "cfg.json").stat().st_mode)[-3:] == "600"


def test_file_store_survives_junk(tmp_path):
    path = tmp_path / "cfg.json"
    path.write_text("not json", encoding="utf-8")
    assert FileStore(str(path)).get() is None


def test_gist_store_reads_and_writes():
    session = FakeSession(content=json.dumps({"version": 2}))
    store = GistStore("token", "gist1", session=session)
    assert store.get() == {"version": 2}
    assert store.put({"version": 2, "tenants": {"1": {}}}) is True
    assert json.loads(session.patches[-1]["files"]["smart_mode_config.json"]["content"])["tenants"] == {"1": {}}


def test_gist_store_throttles_then_flushes():
    session = FakeSession(content="{}")
    store = GistStore("token", "gist1", session=session)
    store.MIN_INTERVAL = 3600  # keep the throttle window open for the test
    assert store.put({"n": 1}) is True
    assert store.put({"n": 2}) is True
    assert len(session.patches) == 1          # second write was coalesced
    assert store.flush() is True
    assert len(session.patches) == 2
    assert json.loads(session.patches[-1]["files"]["smart_mode_config.json"]["content"]) == {"n": 2}
    if store._timer is not None:
        store._timer.cancel()


def test_gist_store_reports_errors():
    session = FakeSession(content="{}")

    def boom(*args, **kwargs):
        raise RuntimeError("network down")

    session.patch = boom
    assert GistStore("token", "gist1", session=session).put({"n": 1}) is False


def test_chained_store_prefers_first_available_and_writes_all(tmp_path):
    first = MemoryStore(None)
    second = FileStore(str(tmp_path / "cfg.json"))
    chain = ChainedStore([first, second])
    assert chain.get() is None
    assert chain.put({"x": 1}) is True
    assert first.data == {"x": 1}
    assert second.get() == {"x": 1}
    assert chain.get() == {"x": 1}
    assert chain.name() == "memory+file"


def test_chained_store_skips_empty_first_backend(tmp_path):
    empty = MemoryStore(None)
    filled = MemoryStore({"x": 2})
    assert ChainedStore([empty, filled]).get() == {"x": 2}
