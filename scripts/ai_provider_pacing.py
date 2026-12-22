"""Serial live-evaluation pacing and conservative rate-limit admission."""
import re
from time import monotonic, sleep


class BudgetExhausted(Exception):
    pass


def reset_seconds(value):
    if not isinstance(value, str):
        return None
    matches = re.findall(r"([0-9]+(?:\.[0-9]+)?)([dhms])", value)
    if not matches:
        return None
    scales = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(float(number) * scales[unit] for number, unit in matches)


class LivePacing:
    def __init__(self, interval, *, timer=monotonic, wait=sleep):
        self.interval = interval
        self.timer = timer
        self.wait = wait
        self.last_start = None
        self.last_response = None
        self.limits = {}
        self.stop_reason = None
        self.waited_seconds = 0.0

    def observe(self, attempt):
        self.last_response = self.timer()
        self.limits = attempt.get("rate_limits", {})
        if attempt.get("http_status") == 429:
            self.stop_reason = "provider_rate_limit"

    def __call__(self, reserved_tokens):
        if self.stop_reason:
            raise BudgetExhausted()
        if self.last_start is not None:
            started_wait = self.timer()
            delay = self.interval - (started_wait - self.last_start)
            if delay > 0:
                self.wait(delay)
                self.waited_seconds += max(0, self.timer() - started_wait)
        if self.last_response is not None:
            elapsed = self.timer() - self.last_response
            for unit, required in (("requests", 1), ("tokens", reserved_tokens)):
                remaining = self.limits.get(f"x-ratelimit-remaining-{unit}")
                refresh = reset_seconds(self.limits.get(f"x-ratelimit-reset-{unit}"))
                if remaining is not None and remaining < required and (refresh is None or elapsed < refresh):
                    self.stop_reason = f"provider_{unit}_remaining"
                    raise BudgetExhausted()
        self.last_start = self.timer()
