"""Smart Mode for NEXORA AI: AI replies on a connected Telegram Business account.

Public entry point::

    from smart_mode import SmartRuntime
    smart = SmartRuntime(api=tg, config_path="/tmp/smart_mode_config.json")
    smart.start()
    smart.handle_update(update)

``api`` is a callable with the same signature as ``bot.py``'s ``tg(method, **params)``:
it posts to the Bot API and returns the decoded JSON body.
"""
from .runtime import SmartRuntime

__all__ = ["SmartRuntime"]
