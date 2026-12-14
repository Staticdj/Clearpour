"""MAX API live gaming feed for the Clearpour connector (AVDA, read-only).

Subscribes to the in-venue MAX PC-MID over STOMP/TLS, decodes the enveloped Avro
EGM meter readings, aggregates them into a per-trading-day venue summary, and
pushes that to the Clearpour cloud - replacing the Utopia email feed with a live
machine feed. See service.run() for the loop and README.md for interop steps.
"""
from .registry import SchemaRegistry
from .meters import MeterTracker
from .stompc import StompTLSClient, StompError

__all__ = ["SchemaRegistry", "MeterTracker", "StompTLSClient", "StompError"]
