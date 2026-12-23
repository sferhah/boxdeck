"""worker.py: which satellite a port sees, from the probes' results (real ones, from the box)."""
import sys
import types
import unittest

import boxstubs  # noqa: F401  (the plugin's folder on the path)

sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))  # Linux only
from BoxDeck import worker


def score(orbital, confirmed, tried, listed=0):
    return {"orbital": orbital, "name": str(orbital), "hits": confirmed + listed, "tried": tried + listed, "confirmed": confirmed}


class Ranking(unittest.TestCase):
    def best(self, scores, hint, centre):
        found = worker.rank(scores, hint, centre)
        return found and found["orbital"]

    def test_nilesat_not_taken_for_a_satellite_with_one_probe(self):
        """EGAMI 10.5's list of 2024: 25.5E was 2 out of 2, Nilesat 2 out of 4 and announced."""
        scores = [score(255, 1, 1, 1), score(3530, 2, 4), score(3520, 1, 2), score(257, 0, 0), score(260, 0, 4)]
        self.assertEqual(self.best(scores, 3530, 255), 3530)

    def test_astra(self):
        self.assertEqual(self.best([score(192, 2, 4), score(90, 1, 4, 1), score(100, 0, 1)], 192, 90), 192)
        self.assertEqual(self.best([score(192, 4, 4, 1)], 192, 192), 192)

    def test_nilesat_next_to_8w(self):
        for hint in (3530, 3520, 0, None):  # some networks announce a neighbour, or 0
            self.assertEqual(self.best([score(3530, 2, 4, 1), score(3520, 2, 4)], hint, 3530), 3530, hint)

    def test_a_wrong_announcement_does_not_decide(self):
        self.assertEqual(self.best([score(3530, 2, 4, 1), score(0, 0, 4)], 0, 3530), 3530)
        self.assertIsNone(self.best([score(3530, 0, 4, 1), score(0, 0, 4)], 0, 3530))

    def test_nothing_confirmed(self):
        self.assertIsNone(self.best([score(192, 0, 4, 1)], 192, 192))
        self.assertIsNone(self.best([], None, 192))


if __name__ == "__main__":
    unittest.main()
