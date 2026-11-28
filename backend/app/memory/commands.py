"""Explicit, cancellable user commands. Not connected to chat or a model.

Prepare makes no persistent changes. Confirm must come from the same conversation
within ten minutes. Pending text stays only in bounded process RAM, never SQLite.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import RLock
from uuid import uuid4

from .policy import check_text, opaque_id
from .store import MemoryStore


@dataclass(frozen=True)
class PendingCommand:
    id: str
    action: str
    context_id: str
    expires_at: datetime
    memory_id: int | None = None
    text: str | None = None
    category: str = "other"
    confirm_sensitive: bool = False
    fact_key: str | None = None
    initial_level: int = 4


class MemoryCommands:
    def __init__(self, store: MemoryStore):
        self.store = store
        self._pending: dict[str, PendingCommand] = {}
        self._lock = RLock()

    def _clean(self):
        now = self.store._now()
        self._pending = {key: value for key, value in self._pending.items() if value.expires_at > now}

    def prepare(self, command: str, context_id: str, *, category="other", confirm_sensitive=False,
                fact_key: str | None = None, initial_level=4) -> PendingCommand | None:
        context_id = opaque_id(context_id)
        if fact_key is not None:
            fact_key = opaque_id(fact_key)
        if type(initial_level) is not int or initial_level not in range(1, 5):
            raise ValueError("Initial memory level must be 1 through 4.")
        if not isinstance(command, str) or len(command) > 8200:
            raise ValueError("Invalid memory command.")
        command = command.strip()
        with self._lock:
            self._clean()
            if command.casefold() == "cancel":
                self._pending = {key: value for key, value in self._pending.items() if value.context_id != context_id}
                return None
            action, memory_id, text = "", None, None
            remember = re.fullmatch(r"(always remember this|remember this)\s*:\s*(.+)", command, re.I | re.S)
            correction = re.fullmatch(r"correct\s+([1-9]\d*)\s*:\s*(.+)", command, re.I | re.S)
            target = re.fullmatch(r"(forget|pause|resume|discontinue|cancel project)\s+([1-9]\d*)", command, re.I)
            if remember:
                action = "permanent" if remember[1].casefold() == "always remember this" else "remember"
                text = check_text(remember[2], category, automatic=False, sensitivity="unknown",
                                  confirm_sensitive=confirm_sensitive)
            elif correction:
                action, memory_id, text = "correct", int(correction[1]), correction[2]
                memory = self.store.get(memory_id)
                if memory is None:
                    raise KeyError("Memory not found or expired.")
                category = memory.category
                text = check_text(text, category, automatic=False, sensitivity="unknown", confirm_sensitive=confirm_sensitive)
            elif target:
                action, memory_id = target[1].casefold(), int(target[2])
                if self.store.get(memory_id) is None:
                    raise KeyError("Memory not found or expired.")
            elif command.casefold() == "reset memory":
                action = "reset"
            else:
                raise ValueError("Use remember this:, always remember this:, forget ID, correct ID:, pause/resume/discontinue ID, reset memory, or cancel.")
            if len(self._pending) >= 32:
                raise ValueError("Too many pending memory commands; confirm or cancel existing ones.")
            pending = PendingCommand(uuid4().hex, action, context_id,
                                     self.store._now() + timedelta(minutes=10), memory_id, text, category, confirm_sensitive, fact_key, initial_level)
            self._pending[pending.id] = pending
            return pending

    def cancel(self, command_id: str, context_id: str) -> bool:
        context_id = opaque_id(context_id)
        with self._lock:
            self._clean()
            pending = self._pending.get(command_id)
            if pending is None:
                return False
            if pending.context_id != context_id:
                raise ValueError("Command belongs to a different conversation.")
            del self._pending[command_id]
            return True

    def confirm(self, command_id: str, context_id: str):
        context_id = opaque_id(context_id)
        with self._lock:
            self._clean()
            pending = self._pending.get(command_id)
            if pending is None:
                raise KeyError("Command not found, cancelled, expired or already applied.")
            if pending.context_id != context_id:
                raise ValueError("Command belongs to a different conversation.")
            # Consume once, including failed writes; retry requires a fresh user decision.
            del self._pending[command_id]
            if pending.action in {"remember", "permanent"}:
                return self.store.remember(pending.text, pending.category, context_id,
                    permanent=pending.action == "permanent", permanent_confirmed=pending.action == "permanent",
                    confirm_sensitive=pending.confirm_sensitive, fact_key=pending.fact_key,
                    initial_level=pending.initial_level)
            if pending.action == "correct":
                return self.store.correct(pending.memory_id, pending.text, context_id,
                                          confirm_sensitive=pending.confirm_sensitive)
            if pending.action == "forget":
                return self.store.delete(pending.memory_id)
            if pending.action == "reset":
                return self.store.reset()
            activity = {"pause": "paused", "resume": "active", "discontinue": "discontinued", "cancel project": "discontinued"}[pending.action]
            return self.store.set_activity(pending.memory_id, activity, context_id)
