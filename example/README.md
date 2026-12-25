# Dispatch API

This small, local Python library prepares events, normalizes subscriber identifiers and delivers webhooks. The caller supplies a function that accepts one event and returns an HTTP status code. No real network calls are required.

Run the tests from this directory with `python -m unittest discover -s tests`.
