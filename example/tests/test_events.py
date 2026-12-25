from unittest import TestCase

from dispatch.events import make_event


class EventTests(TestCase):
    def test_event(self):
        self.assertEqual(make_event("order.new", {})["name"], "order.new")
