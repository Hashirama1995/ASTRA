import unittest
from shipping import fee

class TestShipping(unittest.TestCase):
    def test_empty(self): self.assertEqual(fee(0),0)
    def test_one(self): self.assertEqual(fee(1),10)
    def test_many(self): self.assertEqual(fee(5),38)
