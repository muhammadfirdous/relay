"""Reproducible tutorials. These inputs are separate from free-form model tasks."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Recipe:
    title: str
    request: str
    module: str
    query: str
    plan: str
    change: str
    summary: str
    tests: str

    @property
    def paths(self):
        return [f"dispatch/{self.module}.py", f"tests/test_{self.module}.py"]

    def edit(self, originals):
        source, test = self.paths
        code = originals[source]
        if self.module == "webhooks":
            code = code.replace(
                "from dataclasses import dataclass",
                "from dataclasses import dataclass\nfrom time import sleep",
            )
            code = code.replace("RETRYABLE =", "MAX_RETRIES = 3\nRETRYABLE =")
            code = code[: code.index("def deliver")]
        elif self.module == "contacts":
            code = code[: code.index("    return email")]
        else:
            code = code[: code.index("    return {")]
        return {source: code + self.change, test: originals[test] + self.tests}


RECIPES = {
    "events": Recipe(
        "Validate event names",
        "Reject empty event names and trim whitespace before enqueueing. Add tests for both cases.",
        "events",
        "validate event names",
        "Check how events are created and look up the naming rules.",
        """    name = name.strip()
    if not name:
        raise ValueError("An event name is required")
    return {"name": name, "data": data}
""",
        "Added a guard for blank names and covered whitespace handling.",
        """
    def test_blank(self):
        with self.assertRaises(ValueError):
            make_event("  ", {})

    def test_trims_name(self):
        self.assertEqual(make_event(" order.new ", {})["name"], "order.new")
""",
    ),
    "contacts": Recipe(
        "Normalize subscriber emails",
        "Normalize email addresses for subscriber lookup without losing plus tags.",
        "contacts",
        "normalize contact email",
        "Find the subscriber lookup key and verify the email rules.",
        """    return email.strip().lower()
""",
        "Trimmed whitespace and normalized email casing while preserving plus tags.",
        """
    def test_case(self):
        self.assertEqual(contact_key(" A@B.IO "), "a@b.io")

    def test_plus_tag(self):
        self.assertEqual(contact_key("A+tag@b.io"), "a+tag@b.io")
""",
    ),
    "webhooks": Recipe(
        "Retry failed webhook deliveries",
        "Retry failed webhooks with exponential backoff. Follow our delivery policy and add tests.",
        "webhooks",
        "webhook delivery retries exponential backoff",
        "The policy allows 3 retries for transient errors, with 1, 2 and 4 second delays.",
        '''def deliver(send, event, wait=sleep):
    """Retry transient failures with exponential backoff."""
    for attempt in range(MAX_RETRIES + 1):
        status = send(event)
        if status not in RETRYABLE:
            break
        if attempt < MAX_RETRIES:
            wait(2 ** attempt)

    return Delivery(status, attempt + 1)
''',
        "Added backoff and tests for recovery, retry limits and permanent failures.",
        """
    def test_recovers(self):
        responses = iter([503, 429, 200])
        waits = []
        result = deliver(lambda _: next(responses), {}, waits.append)
        self.assertEqual(result, Delivery(200, 3))
        self.assertEqual(waits, [1, 2])

    def test_stops_after_three_retries(self):
        waits = []
        result = deliver(lambda _: 503, {}, waits.append)
        self.assertEqual(result, Delivery(503, 4))
        self.assertEqual(waits, [1, 2, 4])

    def test_permanent_failure(self):
        result = deliver(lambda _: 400, {}, self.fail)
        self.assertEqual(result, Delivery(400, 1))
""",
    ),
}
