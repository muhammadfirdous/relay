from unittest import TestCase

from dispatch.contacts import contact_key


class ContactTests(TestCase):
    def test_address(self):
        self.assertEqual(contact_key("a@b.io"), "a@b.io")
