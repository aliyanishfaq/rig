import unittest
from server import byte_range


class RangeTests(unittest.TestCase):
    def test_seek_and_suffix(self):
        self.assertEqual(byte_range('bytes=25-49', 100), (25,49,True))
        self.assertEqual(byte_range('bytes=50-', 100), (50,99,True))
        self.assertEqual(byte_range('bytes=-20', 100), (80,99,True))
        self.assertEqual(byte_range(None, 100), (0,99,False))

    def test_invalid_ranges(self):
        for value in ['bytes=100-', 'bytes=-0', 'bytes=9-2', 'bytes=0-1,4-5', 'bytes=-']:
            with self.assertRaises(ValueError):
                byte_range(value,100)
