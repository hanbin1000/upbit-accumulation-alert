import json
import os
import tempfile
import unittest
from unittest.mock import patch

import main


class PaperStateTests(unittest.TestCase):
    def test_state_round_trip_preserves_cash_and_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            state = main.empty_state()
            state["cash"] = 812_345
            state["positions"]["KRW-BTC"] = {
                "entry": 100_000,
                "quantity": 1.0,
                "cost_remaining": 100_000,
                "stop": 98_000,
                "target1": 103_000,
                "target2": 106_000,
                "target1_done": False,
            }
            with patch.object(main, "STATE_FILE", path):
                main.save_state(state)
                loaded = main.load_state()
            self.assertEqual(loaded["cash"], 812_345)
            self.assertIn("KRW-BTC", loaded["positions"])

    def test_exit_ledger_and_account_totals_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            state = main.empty_state()
            state["cash"] = 845_250.75
            state["realized_pnl"] = -4_749.25
            state["daily_realized_pnl"] = -4_749.25
            state["positions"]["KRW-BTC"] = {
                "entry": 100_000.0,
                "quantity": 1.5,
                "cost_remaining": 150_000.0,
                "stop": 98_000.0,
                "target1": 103_000.0,
                "target2": 106_000.0,
                "target1_done": True,
                "trade_id": "restart-trade-001",
            }
            state["closed_trades"] = [{
                "market": "KRW-BTC",
                "trade_id": "restart-trade-001",
                "pnl": -4_749.25,
                "reason": "stop_loss",
                "closed_at": main.now_utc().isoformat(),
            }]
            state["cooldowns"] = {
                "KRW-BTC": main.now_utc().isoformat(),
            }
            state["equity_snapshots"] = [
                {"timestamp": "before-exit", "equity": 1_000_000.0,
                 "unrealized_pnl": 0.0},
                {"timestamp": "after-exit", "equity": 995_250.75,
                 "unrealized_pnl": 0.0},
            ]
            with patch.object(main, "STATE_FILE", path):
                main.save_state(state)
                restored = main.load_state()

            self.assertEqual(restored["cash"], state["cash"])
            self.assertEqual(restored["realized_pnl"], state["realized_pnl"])
            self.assertEqual(restored["daily_realized_pnl"], state["daily_realized_pnl"])
            self.assertEqual(restored["positions"], state["positions"])
            self.assertEqual(restored["closed_trades"], state["closed_trades"])
            self.assertEqual(restored["cooldowns"], state["cooldowns"])
            self.assertEqual(restored["equity_snapshots"], state["equity_snapshots"])

            # Continue the same position lifecycle after process restart:
            # the already-realized first leg must remain and the second leg
            # must close against only the remaining cost basis.
            with patch.object(main, "STATE_FILE", path):
                alerts = main.manage_positions(
                    restored, {"KRW-BTC": {"trade_price": 107_000.0}}
                )
            self.assertNotIn("KRW-BTC", restored["positions"])
            self.assertEqual(len(restored["closed_trades"]), 2)
            self.assertEqual(
                [row["trade_id"] for row in restored["closed_trades"]],
                ["restart-trade-001", "restart-trade-001"],
            )
            self.assertEqual(restored["closed_trades"][0]["pnl"], -4_749.25)
            self.assertAlmostEqual(
                restored["realized_pnl"],
                sum(row["pnl"] for row in restored["closed_trades"]),
                places=2,
            )
            self.assertAlmostEqual(
                restored["daily_realized_pnl"],
                sum(row["pnl"] for row in restored["closed_trades"]),
                places=2,
            )
            self.assertIn("KRW-BTC", restored["cooldowns"])
            self.assertTrue(any("2차 목표 도달" in alert for alert in alerts))

    def test_new_account_starts_drawdown_history_at_initial_equity(self):
        state = main.empty_state()
        self.assertEqual(state["equity_snapshots"][0]["equity"], main.STARTING_CASH)
        self.assertEqual(state["equity_snapshots"][0]["unrealized_pnl"], 0.0)

    def test_legacy_account_without_snapshots_gets_migration_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            legacy = main.empty_state()
            legacy["equity_snapshots"] = []
            legacy["cash"] = 700_000
            legacy["positions"]["KRW-BTC"] = {
                "entry": 100_000,
                "quantity": 2.0,
                "cost_remaining": 200_000,
            }
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(legacy, handle)
            with patch.object(main, "STATE_FILE", path):
                loaded = main.load_state()
            self.assertEqual(len(loaded["equity_snapshots"]), 1)
            self.assertEqual(loaded["equity_snapshots"][0]["equity"], 900_000)
            self.assertEqual(loaded["equity_snapshots"][0]["timestamp"], "migration-baseline")

    def test_legacy_snapshot_history_migrates_peak_and_max_drawdown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            legacy = main.empty_state()
            legacy.pop("peak_equity", None)
            legacy.pop("max_drawdown_pct", None)
            legacy["equity_snapshots"] = [
                {"timestamp": "old-peak", "equity": 1_000_000},
                {"timestamp": "old-trough", "equity": 900_000},
                {"timestamp": "recent", "equity": 950_000},
            ]
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(legacy, handle)
            with patch.object(main, "STATE_FILE", path):
                loaded = main.load_state()
            self.assertEqual(loaded["peak_equity"], 1_000_000)
            self.assertAlmostEqual(loaded["max_drawdown_pct"], 10.0)

    def test_existing_persisted_drawdown_survives_trimmed_legacy_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            legacy = main.empty_state()
            legacy["equity_snapshots"] = [
                {"timestamp": "recent", "equity": 950_000},
            ]
            legacy["peak_equity"] = 1_000_000
            legacy["max_drawdown_pct"] = 10.0
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(legacy, handle)
            with patch.object(main, "STATE_FILE", path):
                loaded = main.load_state()
            self.assertEqual(loaded["peak_equity"], 1_000_000)
            self.assertAlmostEqual(loaded["max_drawdown_pct"], 10.0)

    def test_invalid_cooldown_ledger_is_rejected_without_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            state = main.empty_state()
            state["cooldowns"] = []
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(state, handle)
            with patch.object(main, "STATE_FILE", path):
                with self.assertRaises(RuntimeError):
                    main.load_state()
            with open(path, "r", encoding="utf-8") as handle:
                persisted = json.load(handle)
            self.assertEqual(persisted["cooldowns"], [])

    def test_malformed_account_ledgers_are_rejected_without_reset(self):
        invalid_states = [
            ("boolean cash", {"cash": True}),
            ("non_finite cash", {"cash": float("nan")}),
            ("boolean daily pnl", {"daily_realized_pnl": False}),
            ("malformed closed trades", {"closed_trades": {}}),
            ("malformed approvals", {"pending_approvals": []}),
        ]
        for label, mutation in invalid_states:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, "paper_state_v3.json")
                state = main.empty_state()
                state.update(mutation)
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(state, handle)
                with patch.object(main, "STATE_FILE", path):
                    with self.assertRaises(RuntimeError):
                        main.load_state()
                with open(path, "r", encoding="utf-8") as handle:
                    persisted = json.load(handle)
                key = next(iter(mutation))
                expected = mutation[key]
                if isinstance(expected, float) and expected != expected:
                    self.assertNotEqual(persisted[key], persisted[key])
                else:
                    self.assertEqual(persisted.get(key), expected)

    def test_malformed_nested_financial_state_is_rejected_without_reset(self):
        invalid_states = [
            ("boolean position quantity", lambda state: state["positions"].update({
                "KRW-BTC": {"entry": 100_000, "quantity": True, "cost_remaining": 100_000}
            }), "positions"),
            ("non-finite position cost", lambda state: state["positions"].update({
                "KRW-BTC": {"entry": 100_000, "quantity": 1, "cost_remaining": float("inf")}
            }), "positions"),
            ("boolean snapshot equity", lambda state: state["equity_snapshots"].__setitem__(
                0, {"timestamp": "bad", "equity": True, "unrealized_pnl": 0}
            ), "equity_snapshots"),
            ("boolean drawdown", lambda state: state.update({"max_drawdown_pct": True}), "max_drawdown_pct"),
            ("malformed position record", lambda state: state["positions"].update({"KRW-BTC": []}), "positions"),
            ("malformed snapshot record", lambda state: state["equity_snapshots"].__setitem__(0, []), "equity_snapshots"),
        ]
        for label, mutate, key in invalid_states:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, "paper_state_v3.json")
                state = main.empty_state()
                mutate(state)
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(state, handle)
                with patch.object(main, "STATE_FILE", path):
                    with self.assertRaises(RuntimeError):
                        main.load_state()
                with open(path, "r", encoding="utf-8") as handle:
                    persisted = json.load(handle)
                self.assertIn(key, persisted)

    def test_malformed_closed_trade_pnl_is_rejected_without_reset(self):
        invalid_trades = [
            {"trade_id": "bad-bool", "pnl": True},
            {"trade_id": "bad-nan", "pnl": float("nan")},
            {"trade_id": "bad-text", "pnl": "not-a-number"},
            {"trade_id": "missing-pnl"},
            None,
        ]
        for trade in invalid_trades:
            with self.subTest(trade=trade), tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, "paper_state_v3.json")
                state = main.empty_state()
                # Exercise legacy daily-ledger migration as well as history validation.
                state.pop("daily_pnl_date", None)
                state.pop("daily_realized_pnl", None)
                state["closed_trades"] = [trade]
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(state, handle)
                with patch.object(main, "STATE_FILE", path):
                    with self.assertRaises(RuntimeError):
                        main.load_state()
                with open(path, "r", encoding="utf-8") as handle:
                    persisted = json.load(handle)
                self.assertEqual(len(persisted["closed_trades"]), 1)

    def test_non_object_state_is_rejected_without_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump([], handle)
            with patch.object(main, "STATE_FILE", path):
                with self.assertRaises(RuntimeError):
                    main.load_state()
            with open(path, "r", encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), [])

    def test_corrupt_state_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{broken json")
            with patch.object(main, "STATE_FILE", path):
                with self.assertRaises(RuntimeError):
                    main.load_state()
            with open(path, "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "{broken json")

    def test_daily_loss_guard_uses_realized_ledger_not_lifetime_open_pnl(self):
        state = {
            "daily_pnl_date": main.datetime.now(main.KST).date().isoformat(),
            "daily_realized_pnl": 0.0,
            "positions": {
                "KRW-BTC": {
                    "entry": 100_000,
                    "quantity": 1.0,
                    "cost_remaining": 100_000,
                }
            },
        }
        # A carried position's estimated exit costs belong to account valuation,
        # not today's realized-loss circuit breaker.
        pnl = main.daily_pnl_including_open_positions(
            state, {"KRW-BTC": {"trade_price": 100_000}}
        )
        self.assertEqual(pnl, 0.0)


if __name__ == "__main__":
    unittest.main()
