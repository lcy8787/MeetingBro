"""Process-local progress for the desktop server. Never store transcript text."""
from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic

_lock = Lock()
_active = {}
# Moving average of completed calls, scoped to a model and stage. Initial
# estimates are seconds per call, not artificial deadlines for the provider.
_baseline = {'inventory': 5, 'planning': 12, 'writing': 35, 'review': 18, 'saving': 1}
_timings = OrderedDict()


class Progress:
    def __init__(self, meeting_id):
        self.meeting_id = meeting_id
        self.stage = 'queued'
        self.model = ''
        self.index = self.total = 1
        self.future = 0
        self.started = monotonic()
        self.floor = 0
        with _lock:
            _active[meeting_id] = self

    def begin(self, stage, index=1, total=1, *, future=0):
        with _lock:
            now = monotonic()
            self.floor = self._snapshot(now)['percent']
            self.stage, self.index, self.total = stage, index, total
            self.future, self.started = future, now

    def record_call(self, seconds):
        with _lock:
            key = (self.model, self.stage)
            if self.stage in _baseline and seconds > 0:
                _timings[key] = 0.6 * _timings.get(key, seconds) + 0.4 * seconds
                if len(_timings) > 64:
                    _timings.popitem(last=False)

    def _snapshot(self, now):
        if self.stage == 'queued':
            return dict(stage='queued', percent=0, remaining_seconds=None, index=0, total=0)
        low, high = {'inventory': (2, 15), 'planning': (15, 20), 'writing': (20, 90),
                     'review': (90, 97), 'saving': (98, 99)}[self.stage]
        if self.stage == 'writing' and self.total == 1 and self.floor < 15:
            low = 3
        def estimate(stage):
            return max(1, _timings.get((self.model, stage), _baseline[stage]))
        elapsed = max(0, now - self.started)
        expected = estimate(self.stage)
        # Model calls are non-streaming. Interpolate only inside the current unit
        # and reserve its final portion until the response actually arrives.
        fraction = min(.92, .8 * elapsed / expected)
        percent = low + (high - low) * (self.index - 1 + fraction) / self.total
        remaining = max(expected - elapsed, expected * .1) + (self.total - self.index) * expected
        remaining += self.future * estimate('writing') + (estimate('planning') if self.stage == 'inventory' else 0)
        # Another recording may change the per-model estimates between polls.
        # Changes to those estimates must not move this progress bar backwards.
        self.floor = max(self.floor, int(percent))
        return dict(stage=self.stage, percent=self.floor, index=self.index, total=self.total,
                    remaining_seconds=ceil(remaining), overrun=elapsed > expected and not self.future)

    def close(self):
        with _lock:
            if _active.get(self.meeting_id) is self:
                del _active[self.meeting_id]


def current_progress(meeting_id):
    with _lock:
        tracker = _active.get(meeting_id)
        return tracker._snapshot(monotonic()) if tracker else None
