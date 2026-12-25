"""Deliver signed events to webhook subscribers."""

from dataclasses import dataclass

RETRYABLE = {429, 500, 502, 503, 504}


@dataclass
class Delivery:
    status: int
    attempts: int


def deliver(send, event):
    """Send an event and record its final status."""
    status = send(event)
    return Delivery(status, 1)
