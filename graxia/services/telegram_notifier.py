"""
Standalone shim for graxia.services.telegram_notifier.UnifiedTelegramNotifier.

Used by 5 files: celery/tasks/{affiliate_review,growth_digest,incident_alerter,rollout_gate_checker}.py
and channels/supplier_pod.py. Real implementation sends Telegram; shim logs and no-ops so tests
and local dev don't require Telegram credentials.

Evidence: Select-String found 5 imports of this symbol — all call `await notifier.send(...)` or similar.
"""
import logging
import structlog

logger = structlog.get_logger(__name__)


class UnifiedTelegramNotifier:
    """No-op shim that logs instead of sending Telegram."""

    def __init__(self, *args, **kwargs):
        self._args = args
        self._kwargs = kwargs
        logger.info("telegram_notifier_shim_init", args=args, kwargs=kwargs)

    async def send(self, *args, **kwargs):
        logger.info("telegram_notifier_shim_send", args=args, kwargs=kwargs)
        return {"status": "shim_skipped", "args": args, "kwargs": kwargs}

    async def send_message(self, *args, **kwargs):
        return await self.send(*args, **kwargs)

    async def notify(self, *args, **kwargs):
        return await self.send(*args, **kwargs)

    async def send_incident(self, *args, **kwargs):
        return await self.send(*args, **kwargs)

    async def send_alert(self, *args, **kwargs):
        return await self.send(*args, **kwargs)

    def __call__(self, *args, **kwargs):
        logger.info("telegram_notifier_shim_call", args=args, kwargs=kwargs)
        return self.send(*args, **kwargs)
