import threading
import time

from summary_hub import runner
from test_p2 import settings


class CountingEvent(threading.Event):
    waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        return super().wait(timeout)


def test_stop_waits_for_the_current_items_without_spinning(tmp_path, monkeypatch):
    """Once stop is set, stop.wait() returns at once: looping on it used a whole CPU core."""
    finished = []

    def worker(s, stats, stop, *, name, keep_waiting):
        time.sleep(0.5)                 # an item that is still being worked on
        finished.append(name)

    monkeypatch.setattr(runner, "worker", worker)
    stop = CountingEvent()
    stop.set()
    runner.run(settings(tmp_path), workers=2, watch=True, stop=stop)
    assert sorted(finished) == ["w1", "w2"]      # it still waits for both
    assert stop.waits <= 2
