"""Pause, then Resume while a worker still finishes its item (no AI: the item itself is faked)."""
import threading
import time

from summary_hub import runner
from summary_hub.library import Catalog
from summary_hub.pipeline import Outcome
from test_p5 import app_for, claim


def wait_for(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class Rig:
    """The real queue runner with one worker; run_item waits for `gate`."""

    def __init__(self, tmp_path, monkeypatch):
        self.s, self.app = app_for(tmp_path)
        self.control = self.app.state.control
        self.control.workers = 1
        self.c = claim(self.app)
        self.gate, self.started = threading.Event(), []
        self.active = self.most_active = 0
        cat = Catalog(self.s.catalog_path)
        for n in (1, 2):
            cat.enqueue(f"https://example.com/{n}", f"k{n}")
        cat.close()

        def run_item(s, ai, cat, row, **k):
            self.started.append(row["source"][-1])
            self.active += 1
            self.most_active = max(self.most_active, self.active)
            self.gate.wait(20)
            self.active -= 1
            cat.update(row["id"], status="done")
            return Outcome("done")

        monkeypatch.setattr(runner, "run_item", run_item)
        self.control.start()
        assert wait_for(lambda: self.started == ["1"])

    def press(self, action):
        assert self.c.post(f"/worker/{action}").status_code == 303

    def close(self):
        self.gate.set()
        self.control.stop(wait=10)


def test_resume_while_an_item_finishes_starts_the_queue_again(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    try:
        rig.press("pause")
        rig.press("resume")
        time.sleep(0.3)
        assert rig.started == ["1"]                     # the old run ends first: nothing runs twice
        rig.gate.set()
        assert wait_for(lambda: rig.started == ["1", "2"])
        assert rig.most_active == 1 and rig.control.running
    finally:
        rig.close()
    assert not rig.control.running


def test_pause_after_resume_cancels_the_restart(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    try:
        for action in ("pause", "resume", "pause"):
            rig.press(action)
        rig.gate.set()
        assert wait_for(lambda: not rig.control.running)
        time.sleep(0.3)
        assert rig.started == ["1"] and not rig.control.running
        rig.press("resume")                             # a normal start after a full stop still works
        assert wait_for(lambda: rig.started == ["1", "2"])
    finally:
        rig.close()


def test_queue_page_offers_resume_while_pausing(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    try:
        assert 'action="/worker/pause"' in rig.c.get("/").text
        rig.press("pause")
        page = rig.c.get("/").text
        assert 'action="/worker/resume"' in page and '<b class="muted">pausing</b>' in page
        rig.press("resume")
        assert 'action="/worker/pause"' in rig.c.get("/").text
    finally:
        rig.close()
