"""Default-off capability reporting shared by API and dispatch."""
import os

from .channels.messages import MessageAdapter
from .channels.publishers import PublishAdapter


def flag(name):
    return os.getenv(name, "false").strip().lower() in {"true", "1", "yes"}


def channel_enabled(channel):
    return flag("OUTREACH_ENABLED") and flag(f"OUTREACH_{channel.upper()}_ENABLED")


def capabilities():
    return {"outreach_enabled": flag("OUTREACH_ENABLED"), "channels": [
        {"channel": channel, "messages": channel in MessageAdapter.SUPPORTED,
         "publishing": channel in PublishAdapter.SUPPORTED, "enabled": channel_enabled(channel)}
        for channel in sorted(MessageAdapter.SUPPORTED | PublishAdapter.SUPPORTED)
    ]}
