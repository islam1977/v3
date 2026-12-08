import csv
import os
import tempfile
import unittest

from loss_guard import evaluate_loss_risk, load_history


class LossGuardTests(unittest.TestCase):
    def _history(self, rows):
        handle = tempfile.NamedTemporaryFile("w", newline="", encoding="utf-8", delete=False)
        writer = csv.DictWriter(handle, fieldnames=[
            "symbol", "setup", "lane", "liquidity", "score", "status",
            "outcome", "exit_pct", "result_4h",
        ])
        writer.writeheader()
        writer.writerows(rows)
        handle.close()
        self.addCleanup(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
        return handle.name

    def test_ignores_unresolved_rows(self):
        path = self._history([{
            "symbol": "AAAUSDT", "setup": "TEST", "lane": "STRICT",
            "liquidity": "LOW", "score": "80", "status": "TRACKING",
            "outcome": "", "exit_pct": "",
        }])
        self.assertEqual(load_history(path), [])

    def test_high_loss_symbol_can_be_blocked_after_minimum_sample(self):
        rows = [{
            "symbol": "AAAUSDT", "setup": "TEST", "lane": "STRICT",
            "liquidity": "LOW", "score": "80", "status": "COMPLETED",
            "outcome": "SL", "exit_pct": "-3.5",
        } for _ in range(4)]
        path = self._history(rows)
        result = evaluate_loss_risk({
            "symbol": "AAAUSDT", "setup": "TEST", "lane": "STRICT",
            "liquidity": "LOW", "score": 80,
        }, path)
        self.assertTrue(result["block"])
        self.assertGreaterEqual(result["risk"], 78)

    def test_small_sample_never_blocks(self):
        rows = [{
            "symbol": "AAAUSDT", "setup": "TEST", "lane": "STRICT",
            "liquidity": "LOW", "score": "80", "status": "COMPLETED",
            "outcome": "SL", "exit_pct": "-3.5",
        } for _ in range(3)]
        path = self._history(rows)
        result = evaluate_loss_risk({
            "symbol": "AAAUSDT", "setup": "TEST", "lane": "STRICT",
            "liquidity": "LOW", "score": 80,
        }, path)
        self.assertFalse(result["block"])


if __name__ == "__main__":
    unittest.main()
