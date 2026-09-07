"""
Revenue OS Celery Application Factory
Creates and configures Celery app for 24/7 automation
"""
from celery import Celery
from celery.schedules import crontab
from kombu import Queue
import structlog

import importlib
import inspect

logger = structlog.get_logger()


def create_revenue_os_celery_app(settings) -> Celery:
    """
    Create and configure Celery application for Revenue OS.

    Args:
        settings: Application settings object

    Returns:
        Celery: Configured Celery application
    """
    app = Celery("graxia_revenue_os")

    app.config_from_object({
        # Broker & Backend
        "broker_url": settings.CELERY_BROKER_URL,
        "result_backend": settings.CELERY_RESULT_BACKEND,

        # Serialization
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],

        # Timezone
        "timezone": "UTC",
        "enable_utc": True,

        # Task Execution
        "task_track_started": True,
        "task_acks_late": True,  # Prevents task loss on worker crash
        "worker_prefetch_multiplier": 1,  # Fair dispatch for long tasks
        "task_reject_on_worker_lost": True,

        # Time Limits
        "task_soft_time_limit": 300,  # 5 min soft limit → raises SoftTimeLimitExceeded
        "task_time_limit": 360,  # 6 min hard kill

        # Testing
        "task_always_eager": settings.APP_ENV == "test",

        # Queues
        "task_queues": (
            Queue("critical", routing_key="critical"),
            Queue("default", routing_key="default"),
            Queue("email", routing_key="email"),
            Queue("reporting", routing_key="reporting"),
        ),
        "task_default_queue": "default",

        # Task modules the worker must import so tasks register under revenue_os.worker.tasks.*
        # (must match beat_schedule task strings exactly — no explicit name= is used)
        "include": [
            "revenue_os.worker.tasks.hourly_monitor",
            "revenue_os.worker.tasks.daily_revenue_ops",
            "revenue_os.worker.tasks.weekly_review",
            "revenue_os.worker.tasks.send_pending_emails",
            "revenue_os.worker.tasks.outreach_tick",
            "revenue_os.worker.tasks.campaign_engine",
            "revenue_os.worker.tasks.process_outbox",
            "revenue_os.worker.tasks.agent_consumers",
            "revenue_os.worker.tasks.digital_fulfillment",
            "revenue_os.worker.tasks.process_refunds",
            "revenue_os.worker.tasks.commerce_ops",
            "revenue_os.worker.tasks.incident_alerter",
            "revenue_os.worker.tasks.rollout_gate_checker",
            "revenue_os.worker.tasks.shopify_sync",
            "revenue_os.worker.tasks.supplier_poll",
            "revenue_os.worker.tasks.ads_sync",
            "revenue_os.worker.tasks.backtest_runner",
            "revenue_os.worker.tasks.marketplace_poll",
            "revenue_os.worker.tasks.inventory_sync",
            "revenue_os.worker.tasks.fx_refresh",
            "revenue_os.worker.tasks.affiliate_review",
            "revenue_os.worker.tasks.payout_recon",
            "revenue_os.worker.tasks.repricing",
            "revenue_os.worker.tasks.channel_health",
            "revenue_os.worker.tasks.delivery_sla",
            "revenue_os.worker.tasks.growth_digest",
            "revenue_os.worker.tasks.payout_csv_import",
            "revenue_os.worker.tasks.promptpay_dead_letter_retry",
            # ── Phase 2 / Phase 3 (SEA Proof-to-Profit) ──
            # sea_pii_purge: per-spec L229-239 PII quarantine sweep
            # (Phase 0 add, beat binding added Phase 3 prep).
            "revenue_os.worker.tasks.sea_pii_purge",
            # sea_paid_diagnostic: Phase 2 paid-diagnostic consumer.
            # Bind but NO beat_schedule entry (Phase 2 internal proof fires
            # via the in-process DiagnosticQueue, not Celery). Phase 3+ may
            # add a beat entry for daily margin recompute.
            "revenue_os.worker.tasks.sea_paid_diagnostic",
            # sea_write_publisher: Phase 6 per-leg skip-if-done publisher
            # (pattern from C:\auto-post\backend\tasks\content_engine_tasks.py:
            # _publish_reel). Bound but no beat_schedule: writers fire it
            # directly from api/sea/writes.py:/execute (Phase 6+).
            "revenue_os.worker.tasks.sea_write_publisher",
        ],

        # Beat Schedule (24/7 Automation)
        "beat_schedule": {
            "outreach-tick": {
                "task": "revenue_os.worker.tasks.outreach_tick",
                "schedule": crontab(minute="*"),
                "options": {"queue": "email"},
            },
            # Hourly monitoring - checks system health
            "hourly-monitor": {
                "task": "revenue_os.worker.tasks.hourly_monitor",
                "schedule": crontab(minute=0),  # Every hour at :00
                "options": {"queue": "critical"},
            },

            # Daily revenue operations - main automation
            "daily-revenue-ops": {
                "task": "revenue_os.worker.tasks.daily_revenue_ops",
                "schedule": crontab(hour=6, minute=0),  # 06:00 UTC daily
                "options": {"queue": "default"},
            },

            # Weekly review - strategy analysis
            "weekly-review": {
                "task": "revenue_os.worker.tasks.weekly_review",
                "schedule": crontab(day_of_week=1, hour=7, minute=0),  # Monday 07:00 UTC
                "options": {"queue": "reporting"},
            },

            # Send pending emails - high frequency
            "send-pending-emails": {
                "task": "revenue_os.worker.tasks.send_pending_emails",
                "schedule": crontab(minute="*/5"),  # Every 5 minutes
                "options": {"queue": "email"},
            },

            # Campaign engine - budget & incident monitoring
            "campaign-engine": {
                "task": "revenue_os.worker.tasks.campaign_engine",
                "schedule": crontab(minute="*/15"),  # Every 15 minutes
                "options": {"queue": "default"},
            },

            # Process outbox - publish events to Redis Streams
            "process-outbox": {
                "task": "revenue_os.worker.tasks.process_outbox",
                "schedule": 60.0,  # Every 60 seconds
                "options": {"queue": "critical"},
            },

            # Agent consumers - consume Redis Stream events
            "agent-consumers": {
                "task": "revenue_os.worker.tasks.agent_consumers",
                "schedule": 30.0,  # Every 30 seconds
                "options": {"queue": "critical"},
            },

            # Digital fulfillment - sweep PAID orders missing delivery (locked)
            "digital-fulfillment": {
                "task": "revenue_os.worker.tasks.digital_fulfillment",
                "schedule": 300.0,  # Every 5 minutes
                "options": {"queue": "default"},
            },

            # Process pending refunds against Stripe (idempotent)
            "process-refunds": {
                "task": "revenue_os.worker.tasks.process_refunds",
                "schedule": 300.0,  # Every 5 minutes
                "options": {"queue": "default"},
            },

            # Commerce ops agent - autonomous decision cycle (locked)
            "commerce-ops": {
                "task": "revenue_os.worker.tasks.commerce_ops",
                "schedule": 3600.0,  # Hourly
                "options": {"queue": "default"},
            },

            # Incident alerter - Telegram for MEDIUM+ incidents (sent once)
            "incident-alerter": {
                "task": "revenue_os.worker.tasks.incident_alerter",
                "schedule": 300.0,  # Every 5 minutes
                "options": {"queue": "critical"},
            },

            # Rollout gate checker - daily autonomy stage readiness (never auto-advances)
            "rollout-gate-checker": {
                "task": "revenue_os.worker.tasks.rollout_gate_checker",
                "schedule": 86400.0,  # Daily
                "options": {"queue": "reporting"},
            },

            # ── Phase 2 ─────────────────────────────────────────────────
            "shopify-sync": {
                "task": "revenue_os.worker.tasks.shopify_sync",
                "schedule": 300.0,  # Every 5 min
                "options": {"queue": "default"},
            },
            "supplier-poll": {
                "task": "revenue_os.worker.tasks.supplier_poll",
                "schedule": 900.0,  # Every 15 min
                "options": {"queue": "default"},
            },
            "ads-sync": {
                "task": "revenue_os.worker.tasks.ads_sync",
                "schedule": 3600.0,  # Hourly
                "options": {"queue": "default"},
            },
            "backtest-runner": {
                "task": "revenue_os.worker.tasks.backtest_runner",
                "schedule": 86400.0,  # Nightly
                "options": {"queue": "reporting"},
            },

            # ── Phase 3 ─────────────────────────────────────────────────
            "marketplace-poll": {
                "task": "revenue_os.worker.tasks.marketplace_poll",
                "schedule": 600.0,  # every 10 min
                "options": {"queue": "default"},
            },
            "inventory-sync": {
                "task": "revenue_os.worker.tasks.inventory_sync",
                "schedule": 900.0,  # every 15 min
                "options": {"queue": "default"},
            },
            "fx-refresh": {
                "task": "revenue_os.worker.tasks.fx_refresh",
                "schedule": 86400.0,  # daily
                "options": {"queue": "reporting"},
            },
            "affiliate-review": {
                "task": "revenue_os.worker.tasks.affiliate_review",
                "schedule": 86400.0,  # daily
                "options": {"queue": "reporting"},
            },
            "payout-recon": {
                "task": "revenue_os.worker.tasks.payout_recon",
                "schedule": 3600.0,  # hourly
                "options": {"queue": "reporting"},
            },
            "repricing": {
                "task": "revenue_os.worker.tasks.repricing",
                "schedule": 3600.0,  # hourly
                "options": {"queue": "default"},
            },
            "channel-health": {
                "task": "revenue_os.worker.tasks.channel_health",
                "schedule": 3600.0,  # hourly
                "options": {"queue": "default"},
            },
            "delivery-sla": {
                "task": "revenue_os.worker.tasks.delivery_sla",
                "schedule": 86400.0,  # daily
                "options": {"queue": "default"},
            },
            "growth-digest": {
                "task": "revenue_os.worker.tasks.growth_digest",
                "schedule": 86400.0,  # daily
                "options": {"queue": "reporting"},
            },
            "payout-csv-import": {
                "task": "revenue_os.worker.tasks.payout_csv_import",
                "schedule": crontab(minute=0, hour="*/6"),  # every 6 hours
                "options": {"queue": "reporting"},
            },
            "promptpay-dead-letter-retry": {
                "task": "revenue_os.worker.tasks.promptpay_dead_letter_retry",
                "schedule": 900.0,  # every 15 minutes
                "options": {"queue": "default"},
            },

            # ── Phase 2 / Phase 3 (SEA Proof-to-Profit) ──
            # sea-pii-purge: daily PII quarantine sweep (spec L229-239).
            # Hard-delete expired rows + emit pii.purged audit events.
            # Cadence: 14d/30d retention (spec L235) means hourly would be
            # 99% no-op. Daily at 03:07 UTC (off-peak + randomized minute
            # to avoid thundering-herd if multiple workers boot together).
            "sea-pii-purge": {
                "task": "revenue_os.worker.tasks.sea_pii_purge",
                "schedule": crontab(hour=3, minute=7),  # daily 03:07 UTC
                "options": {"queue": "default"},
            },
            # sea_paid_diagnostic is registered for Celery but is NOT in
            # beat_schedule. Phase 2 fires via the in-process DiagnosticQueue
            # from the API layer; Phase 3+ may add a daily beat entry for
            # margin recompute (see KNOWN_DEBT.md "Phase 2 -> Phase 3").
        },
    })

    # ── Task registration ────────────────────────────────────────────
    # Task modules define plain runner functions named after the module stem
    # (no decorators in this snapshot), so bind them explicitly with names
    # matching beat_schedule exactly. Functions whose first parameter is
    # `self: Task` are registered bound; the rest unbound.
    for _mod_name in list(app.conf.include or []):
        _stem = _mod_name.rsplit(".", 1)[-1]
        # Skip sea_write_publisher: it now exposes TWO callables; the
        # @app.task decorator on sea_write_publisher_task already
        # registers under its fully-qualified name, so we just import
        # the module to trigger that side effect.
        if _stem == "sea_write_publisher":
            importlib.import_module(_mod_name)
            continue
        _fn = getattr(importlib.import_module(_mod_name), _stem)
        _bind = "self" == next(iter(inspect.signature(_fn).parameters), None)
        app.task(name=_mod_name, bind=_bind)(_fn)

    logger.info(
        "revenue_os_celery_app_created",
        broker=settings.CELERY_BROKER_URL,
        backend=settings.CELERY_RESULT_BACKEND,
        queues=["critical", "default", "email", "reporting"],
    )

    return app
