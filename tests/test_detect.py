"""worker.py: which satellite a port sees, from the probes' results (real ones, from the box)."""
import sys
import types
import unittest
from unittest import mock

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

    def test_equal_evidence_goes_to_the_announced_one(self):
        """PurE2 7.3's list of 2024: 9E locked 2 out of 5 (the first lock included), Astra 1 out of 4."""
        self.assertEqual(self.best([score(90, 1, 4, 1), score(192, 1, 4), score(100, 0, 1)], 192, 90), 192)

    def test_nilesat_next_to_8w(self):
        for hint in (3530, 0, None):  # one network on 7W announces 0; for a neighbour, see Confirm
            self.assertEqual(self.best([score(3530, 2, 4, 1), score(3520, 2, 4)], hint, 3530), 3530, hint)

    def test_a_wrong_announcement_does_not_decide(self):
        self.assertEqual(self.best([score(3530, 2, 4, 1), score(0, 0, 4)], 0, 3530), 3530)
        self.assertIsNone(self.best([score(3530, 0, 4, 1), score(0, 0, 4)], 0, 3530))

    def test_nothing_confirmed(self):
        self.assertIsNone(self.best([score(192, 0, 4, 1)], 192, 192))
        self.assertIsNone(self.best([], None, 192))


class Confirm(unittest.TestCase):
    """confirm() with a dish on 19.2E, where only some of the listed transponders still exist."""
    def run_it(self, alive, hint):
        def tps(first, n):  # one band and polarisation: probed in this order
            return [(first + 20000 * i, 27500 - i, 0, 0, 1) for i in range(n)]
        sats = {192: {"name": "Astra", "tps": tps(10710000, 10)}, 200: {"name": "Next", "tps": tps(11000000, 10)}}
        self.tuned = []

        def tune(fd, job, port, tp):
            self.tuned.append(tp[0] // 1000)
            return 100 if tp[0] // 1000 in alive else None
        with mock.patch.object(worker, "tune", tune), mock.patch.object(worker, "emit", lambda **kw: None):
            best, scores = worker.confirm(0, {}, sats, 0, "A", hint, 200, (12000000, 27500, 1, 0, 1))
        return best and best["orbital"], {s["orbital"]: (s["hits"], s["tried"]) for s in scores}

    def test_a_clear_winner_needs_no_more_probes(self):
        self.assertEqual(self.run_it({10710, 10730, 10750}, 192), (192, {192: (3, 4), 200: (0, 4)}))
        self.assertEqual(len(self.tuned), 8)

    def test_close_ones_get_more_probes(self):
        got = self.run_it({10710, 10790, 10810, 11000, 11020}, None)  # 1 against 2 at first
        self.assertEqual(got, (192, {192: (3, 8), 200: (2, 8)}))
        self.assertEqual((len(self.tuned), len(set(self.tuned))), (16, 16))  # none twice

    def test_a_neighbour_announced_by_mistake(self):
        """2 locks each at first, and the announcement for the wrong one: the added probes decide."""
        got = self.run_it({10710, 10730, 10790, 10810, 10830, 11000, 11020}, 200)
        self.assertEqual(got, (192, {192: (5, 8), 200: (2, 8)}))


if __name__ == "__main__":
    unittest.main()
