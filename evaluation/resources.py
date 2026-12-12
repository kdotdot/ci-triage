"""Sample process RSS, including initialization, without retaining per-tick data."""

from threading import Event, Thread

import psutil


class MemoryMonitor:
    interval_seconds = 0.02

    def __enter__(self):
        self.process = psutil.Process()
        self.peak = self.process.memory_info().rss
        self.stop = Event()
        self.thread = Thread(target=self._sample, daemon=True)
        self.thread.start()
        return self

    def _sample(self):
        while not self.stop.wait(self.interval_seconds):
            self.observe()

    def observe(self):
        self.peak = max(self.peak, self.process.memory_info().rss)

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()
        self.observe()
