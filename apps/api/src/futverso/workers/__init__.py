"""Background workers: Celery application, tasks and beat schedule (ADR-005).

The API process never imports this package; worker and beat run as separate processes.
"""
