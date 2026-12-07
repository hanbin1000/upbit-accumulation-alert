"""Guard against drift between live scanner and historical signal scoring."""
import itertools
import unittest

from main import score_candidate as live_score_candidate
from historical_backtest import scanner_scores as replay_score_candidate
from scoring import classify_candidate, score_candidate as canonical_score_candidate


class ScannerBacktestParityTests(unittest.TestCase):
    def test_candidate_classification_matches_live_boundaries(self):
        cases = [
            (1.49, 0.90, True, None),
            (1.50, 0.55, True, "초기 매집 의심 후보"),
            (1.99, 0.64, True, "초기 매집 의심 후보"),
            (2.00, 0.65, True, "강한 매집 후보"),
            (2.00, 0.20, True, "거래량 급증 후보"),
            (2.00, 0.90, False, "거래량 급증 후보"),
            (1.99, 0.90, False, None),
        ]
        for volume, close_pos, bullish, expected in cases:
            with self.subTest(volume=volume, close_pos=close_pos, bullish=bullish):
                self.assertEqual(classify_candidate(volume, close_pos, bullish), expected)

    def test_score_formula_matches_across_boundary_and_extreme_inputs(self):
        # Include momentum boundaries, bullish/bearish candles, and score caps.
        volume_ratios = [1.5, 1.999, 2.0, 3.5, 8.0]
        close_positions = [0.0, 0.54, 0.55, 0.65, 1.0]
        changes = [-4.0, -3.0, -1.0, -0.001, 0.0, 3.0, 3.001, 6.0, 6.001]
        turnovers = [0.0, 1_000_000_000, 5_000_000_000, 20_000_000_000]

        for volume, close_pos, change, turnover, bullish in itertools.product(
            volume_ratios, close_positions, changes, turnovers, [False, True]
        ):
            with self.subTest(
                volume=volume, close_pos=close_pos, change=change,
                turnover=turnover, bullish=bullish,
            ):
                live = live_score_candidate(
                    volume, close_pos, change, turnover, bullish
                )
                replay = replay_score_candidate(
                    volume, close_pos, change, turnover, bullish
                )
                self.assertEqual(live, replay)
                self.assertEqual(live, canonical_score_candidate(
                    volume, close_pos, change, turnover, bullish
                ))


if __name__ == "__main__":
    unittest.main()
