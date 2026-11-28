"""Process-local, bounded cooldowns. No retries, sleeps, credentials or disk writes."""
import hashlib
import math
import re
import time
from threading import Lock


def reported_quota(message):
    """Extract only fixed quota units/numbers and a bounded provider wait.

    Never return the raw message, model/org identifiers, or arbitrary fragments.
    Header counters describe RPD/TPM, so they cannot explain an RPM/ITPM/OTPM 429.
    """
    if not isinstance(message, str) or len(message) > 4096:
        return {}, None
    number = r"(\d{1,12}(?:\.\d{1,6})?)"
    match = re.search(r"\((RPM|RPD|TPM|TPD|ITPM|OTPM)\):\s*Limit\s+" + number
                      + r",\s*Used\s+" + number + r",\s*Requested\s+" + number, message)
    if not match:
        return {}, None
    quota = {"reported_window": match[1], "reported_limit": math.ceil(float(match[2])),
             "reported_used": math.ceil(float(match[3])), "reported_requested": math.ceil(float(match[4]))}
    wait = re.search(r"\bPlease try again in\s+((?:\d+(?:\.\d+)?(?:ms|s|m|h|d)\s*){1,6})(?:[.]|$)", message)
    seconds = duration(re.sub(r"\s", "", wait[1])) if wait else None
    return quota, seconds


def request_budget(messages, completion_limit):
    """Diagnostic heuristic, NOT Groq's tokenizer or admission/reservation rule."""
    estimates = [math.ceil(len(m["content"]) / 4) + 4 for m in messages]
    prompt = 3 + sum(estimates)
    return {"estimate_method": "chars_div4_plus_chat_overhead",
            "messages": len(messages), "input_bytes": sum(len(m["content"].encode()) for m in messages),
            "estimated_prompt_tokens": prompt,
            "estimated_system_tokens": sum(n for m, n in zip(messages, estimates) if m["role"] == "system"),
            "estimated_history_tokens": sum(n for m, n in zip(messages[:-1], estimates[:-1]) if m["role"] != "system"),
            "configured_max_completion_tokens": completion_limit, "configured_max_tokens": None,
            "estimated_prompt_plus_cap": prompt + completion_limit}


def duration(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", value)
    if not parts or "".join(n + u for n, u in parts) != value:
        return None
    seconds = math.ceil(sum(float(n) * {"ms": .001, "s": 1, "m": 60, "h": 3600, "d": 86400}[u] for n, u in parts))
    return seconds if 0 <= seconds <= 86400 else None


class Cooldown:
    def __init__(self, clock=time.monotonic):
        self.clock, self.entries, self.lock = clock, {}, Lock()

    def key(self, credential, model):
        return hashlib.sha256((credential + "\0" + model).encode()).digest()

    def remaining(self, key):
        with self.lock:
            return max(0, math.ceil(self.entries.get(key, 0) - self.clock()))

    def block(self, key, seconds):
        with self.lock:
            now = self.clock()
            self.entries = {k: t for k, t in self.entries.items() if t > now}
            if len(self.entries) >= 64 and key not in self.entries:
                self.entries.pop(next(iter(self.entries)))
            self.entries[key] = max(self.entries.get(key, 0), now + max(1, min(seconds, 86400)))


cooldown = Cooldown()
