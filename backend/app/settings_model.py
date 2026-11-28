"""Validated device settings and Python-owned conversation behavior."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from .personality import PersonalitySettings


class StrictSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ChatBehavior(StrictSettings):
    natural_style: bool = True
    follow_up_frequency: Literal["never", "rare", "sometimes"] = "rare"
    verbosity: Literal["personality", "concise", "balanced", "detailed"] = "personality"
    history_retention: Literal["off", "session", "24h", "7d"] = "session"


class ProactivePreferences(StrictSettings):
    enabled: bool = False
    teasing: int = Field(default=1, ge=0, le=4)
    check_in: Literal["daily", "weekly", "monthly"] = "weekly"
    quiet_start: str = Field(default="22:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    quiet_end: str = Field(default="08:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    daily_limit: int = Field(default=1, ge=0, le=10)


class GeneralPreferences(StrictSettings):
    dark_mode: Literal["system", "light", "dark"] = "system"


class VoicePreferences(StrictSettings):
    voice_name: Literal["default", "calm", "bright"] = "default"
    speed: Literal["slow", "normal", "fast"] = "normal"


class DeviceSettings(StrictSettings):
    personality: PersonalitySettings = Field(default_factory=PersonalitySettings)
    behavior: ChatBehavior = Field(default_factory=ChatBehavior)
    proactive: ProactivePreferences = Field(default_factory=ProactivePreferences)
    general: GeneralPreferences = Field(default_factory=GeneralPreferences)
    voice: VoicePreferences = Field(default_factory=VoicePreferences)


def behavior_prompt(behavior: ChatBehavior) -> str:
    style = ("Speak naturally. Short acknowledgments can get a short reply; do not keep a topic alive by interrogating the user."
             if behavior.natural_style else "Use a clear, neutral, task-focused conversational style.")
    questions = {
        "never": "Do not ask optional follow-up questions. Ask only a necessary clarification.",
        "rare": "Ask a follow-up only when it is needed or explicitly invited. Most replies should not end in a question.",
        "sometimes": "Ask an occasional useful follow-up, without chaining questions or forcing the conversation to continue.",
    }
    return " " + style + " " + questions[behavior.follow_up_frequency]
