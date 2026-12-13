"""The help assistant: answers questions from the wiki and can guide you through the screen.

It is generic on purpose. The wiki is any folder of markdown; what can be pointed at is whatever
the browser reports as anchors on the current screen. See ``service.HelpService``.
"""

from .llm import LlmClient, LlmError, build_llm
from .routes import build_help_router
from .service import Busy, HelpService

__all__ = ["Busy", "HelpService", "LlmClient", "LlmError", "build_help_router", "build_llm"]
