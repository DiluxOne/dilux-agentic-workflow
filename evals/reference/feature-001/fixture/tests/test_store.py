import os
import tempfile
import unittest

from notes import store


class StoreTest(unittest.TestCase):
    def test_add_then_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "notes.json")
            store.add("first", path)
            store.add("second, with a comma", path)
            self.assertEqual([n["title"] for n in store.load(path)],
                             ["first", "second, with a comma"])


if __name__ == "__main__":
    unittest.main()
