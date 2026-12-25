from unittest import TestCase

from dispatch.webhooks import Delivery, deliver


class DeliveryTests(TestCase):
    def test_success(self):
        self.assertEqual(deliver(lambda _: 200, {}), Delivery(200, 1))
