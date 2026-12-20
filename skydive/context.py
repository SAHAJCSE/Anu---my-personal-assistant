"""Shared runtime context handed to every tool."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .config import Settings, settings as default_settings
from .memory import Memory
from .permissions import Gate


@dataclass
class Context:
    memory: Memory
    gate: Gate = field(default_factory=Gate)
    settings: Settings = field(default_factory=lambda: default_settings)
    notify: Callable[[str], None] = print
    attachments: list[tuple[bytes, str]] = field(default_factory=list)
