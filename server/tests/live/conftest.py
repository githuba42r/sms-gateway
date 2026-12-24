import json
import time

import pytest

from contacts.conftest import World


class Sse:
    """Reads a streamed /api/v1/events test response synchronously. Each next() on the body returns within the hub's
    keepalive interval (the tests set it short), so reads never hang."""

    def __init__(self, resp):
        self.resp = resp
        self.it = iter(resp.response)
        self.raw = ""
        self.frames = []          # parsed: {"id","event","data"(parsed json),"comment"}

    def _pull(self) -> bool:
        try:
            chunk = next(self.it)
        except StopIteration:
            return False
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        self.raw += text
        for block in text.split("\n\n"):
            if not block.strip():
                continue
            f = {"id": None, "event": None, "data": None, "comments": [], "retry": None}
            for line in block.split("\n"):
                if line.startswith(":"):
                    f["comments"].append(line[1:].strip())
                elif line.startswith("id: "):
                    f["id"] = line[4:]
                elif line.startswith("event: "):
                    f["event"] = line[7:]
                elif line.startswith("data: "):
                    f["data"] = json.loads(line[6:])
                elif line.startswith("retry: "):
                    f["retry"] = int(line[7:])
            self.frames.append(f)
        return True

    def events(self, name=None):
        """Typed events; ``ping`` (Task 50 health beat) only when asked for by name."""
        return [f for f in self.frames if f["event"] and (f["event"] == name if name else f["event"] != "ping")]

    def until(self, pred, timeout=3.0) -> bool:
        """Reads until pred(self) is true; False on timeout or end of stream."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred(self):
                return True
            if not self._pull():
                return pred(self)
        return pred(self)

    def wait_event(self, name, timeout=3.0):
        assert self.until(lambda s: s.events(name), timeout), f"no {name} event; got {self.raw!r}"
        return self.events(name)[-1]

    def drain(self, seconds=0.3):
        end = time.monotonic() + seconds
        while time.monotonic() < end and self._pull():
            pass

    def ended(self, timeout=3.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self._pull():
                return True
        return False

    def close(self):
        self.resp.close()


class LiveWorld(World):
    def __init__(self, tmp_path, **kw):
        super().__init__(tmp_path, **kw)
        self.hub = self.ns.live
        self.hub.keepalive_s, self.hub.tick_s, self.hub.recheck_s = 0.25, 0.02, 0.1

    def open(self, client=None, headers=None, **kw):
        r = (client or self.client).get("/api/v1/events", headers=headers or {}, buffered=False, **kw)
        return r

    def stream(self, client=None, headers=None) -> Sse:
        r = self.open(client, headers)
        assert r.status_code == 200, r.get_data()
        s = Sse(r)
        assert s.until(lambda s: s.frames), "no greeting frame"
        return s


@pytest.fixture
def lw(tmp_path):
    w = LiveWorld(tmp_path)
    yield w
    w.hub.close_all()
