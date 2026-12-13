"""Budget-accounting tests for the SQLite ledger and the guarded API provider.

These protect the study's spending guarantees: a reservation is charged before
the request, survives a crash or a restart, is never refunded by reopening the
database, and is serialized across processes. No real network call is made.
"""
import copy
from contextlib import closing
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import shutil
import uuid
import unittest
from unittest import mock

from funpack.ledger import BudgetLedger, LedgerBudgetExceeded, LedgerConfigMismatch, LedgerStateError
from funpack.providers import ApiProvider, BudgetExceeded


class WorkspaceTemporaryDirectory:
    """Use inherited Windows ACLs, like the other project integration tests."""
    def __init__(self, prefix):
        """Create a UUID-named scratch directory under the repository's .test-tmp root."""
        self.root = (Path(__file__).resolve().parents[1] / ".test-tmp").resolve()
        self.root.mkdir(exist_ok=True)
        self.path = self.root / (prefix + uuid.uuid4().hex)
        self.path.mkdir()
        self.name = str(self.path)

    def cleanup(self):
        """Remove the scratch directory, refusing to delete anything outside .test-tmp or a symlink."""
        if self.path.resolve().parent != self.root or self.path.is_symlink():
            raise RuntimeError("refusing cleanup outside test workspace")
        shutil.rmtree(self.path)


def config():
    """Return a complete, enabled provider/ledger config: 3 requests, 1.0 USD cap, unusable base URL and key name only."""
    return {"enabled": True, "base_url": "https://unused.invalid/v1", "model": "test-model",
            "api_key_env": "FUNPACK_LEDGER_TEST_KEY", "max_tokens": 100, "max_requests": 3,
            "timeout_seconds": 2, "temperature": 0.8, "extra_body": {},
            "budget": {"currency": "USD", "max_cost": 1.0, "input_per_million": 1.0,
                       "output_per_million": 2.0, "pricing_source": "test-price-source"}}


def _reserve_in_process(path, cfg, result_path):
    """Report each independent reservation without a Windows named pipe."""
    try:
        ledger = BudgetLedger(path, cfg)
        result = ("reserved", ledger.reserve(0.4)["request_index"])
    except LedgerBudgetExceeded:
        result = ("blocked", None)
    except Exception as exc:
        result = ("unexpected", type(exc).__name__)
    result_path.write_text(json.dumps(result), encoding="utf-8")


class LedgerTests(unittest.TestCase):
    """The persistent ledger's accounting invariants, exercised directly on one SQLite file.

    A passing run shows money and request counts only ever move forward: an
    unresolved reservation still counts, reopening never resets anything, and a
    changed configuration is refused instead of silently starting a new budget.
    """
    def setUp(self):
        """Give each test a private workspace, a ledger path and the shared test config."""
        self.temporary = WorkspaceTemporaryDirectory(prefix="ledger-test-")
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "budget.sqlite3"
        self.cfg = config()

    def test_restart_preserves_unresolved_reservation_and_request_limit(self):
        """A reservation abandoned by a discarded ledger object still counts against both caps after reopening."""
        first = BudgetLedger(self.path, self.cfg)
        reservation = first.reserve(0.4)
        restarted = BudgetLedger(self.path, self.cfg)
        self.assertEqual(restarted.summary()["attempts"], 1)
        self.assertEqual(restarted.summary()["unresolved_reservations"], 1)
        self.assertAlmostEqual(restarted.summary()["accounted_cost"], 0.4)
        restarted.reserve(0.4)
        with self.assertRaises(LedgerBudgetExceeded):
            restarted.reserve(0.3)
        self.assertEqual(restarted.summary()["attempts"], 2)
        restarted.settle(reservation["reservation_id"], 0.1, 1, 2)
        self.assertAlmostEqual(first.summary()["accounted_cost"], 0.5)

    def test_unknown_settlement_retains_reservation(self):
        """Settling without a known cost keeps the full reservation as an unknown-cost request, even after reopening."""
        ledger = BudgetLedger(self.path, self.cfg)
        reservation = ledger.reserve(0.4)
        result = ledger.settle(reservation["reservation_id"], input_tokens=10)
        self.assertAlmostEqual(result["accounted_cost"], 0.4)
        self.assertEqual(result["unknown_cost_requests"], 1)
        self.assertEqual(result["unresolved_reservations"], 0)
        reopened = BudgetLedger(self.path, self.cfg)
        self.assertAlmostEqual(reopened.summary()["accounted_cost"], 0.4)

    def test_request_count_never_refunded_and_settlement_idempotent(self):
        """Requests are never refunded: identical re-settlement is a no-op, a conflicting one fails, and the 4th is refused."""
        ledger = BudgetLedger(self.path, self.cfg)
        for _ in range(3):
            reservation = ledger.reserve(0.1)
            ledger.settle(reservation["reservation_id"], 0.001, 1, 2)
            ledger.settle(reservation["reservation_id"], 0.001, 1, 2)
        self.assertEqual(ledger.summary()["attempts"], 3)
        self.assertAlmostEqual(ledger.summary()["accounted_cost"], 0.003)
        with self.assertRaises(LedgerBudgetExceeded):
            BudgetLedger(self.path, self.cfg).reserve(0.1)
        with self.assertRaises(LedgerStateError):
            ledger.settle(reservation["reservation_id"], 0.0, 1, 2)

    def test_known_overrun_is_recorded_and_stops_further_requests(self):
        """A settled cost above the reservation is recorded in full, so the cap blocks every later request."""
        ledger = BudgetLedger(self.path, self.cfg)
        reservation = ledger.reserve(0.2)
        ledger.settle(reservation["reservation_id"], 1.1, 1, 2)
        self.assertAlmostEqual(ledger.summary()["accounted_cost"], 1.1)
        self.assertEqual(ledger.summary()["remaining_budget"], 0)
        with self.assertRaises(LedgerBudgetExceeded):
            ledger.reserve(0.01)

    def test_parameter_and_budget_changes_rejected_without_resetting_ledger(self):
        """Reopening with any changed model/price/budget/limit is refused, so a cap cannot be bypassed by editing config."""
        ledger = BudgetLedger(self.path, self.cfg)
        ledger.reserve(0.1)
        changes = [dict(model="changed"), dict(base_url="https://other.invalid"),
                   dict(max_tokens=200), dict(temperature=0.2), dict(max_requests=4),
                   dict(expected_model_version="v2"), dict(extra_body={"thinking": {"type": "disabled"}})]
        for change in changes:
            modified = copy.deepcopy(self.cfg)
            modified.update(change)
            with self.assertRaises(LedgerConfigMismatch):
                BudgetLedger(self.path, modified)
        for name, value in (("max_cost", 2.0), ("input_per_million", 3), ("currency", "CNY")):
            modified = copy.deepcopy(self.cfg)
            modified["budget"][name] = value
            with self.assertRaises(LedgerConfigMismatch):
                BudgetLedger(self.path, modified)
        self.assertEqual(ledger.summary()["attempts"], 1)

    def test_atomic_reservations_across_processes(self):
        """Four racing processes on one ledger yield exactly two 0.4 reservations; the check and insert are one transaction."""
        BudgetLedger(self.path, self.cfg)
        context = multiprocessing.get_context("spawn")
        # Separate result files keep all four workers competing on the same SQLite ledger.
        paths = [self.path.with_name(f"worker-{i}.json") for i in range(4)]
        processes = [context.Process(target=_reserve_in_process, args=(str(self.path), self.cfg, path))
                     for path in paths]
        try:
            for process in processes:
                process.start()
            for process in processes:
                process.join(timeout=30)
                self.assertEqual(process.exitcode, 0)
            results = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
            self.assertEqual(sum(result[0] == "reserved" for result in results), 2)
            self.assertEqual(sum(result[0] == "blocked" for result in results), 2)
            summary = BudgetLedger(self.path, self.cfg).summary()
            self.assertEqual(summary["attempts"], 2)
            self.assertAlmostEqual(summary["accounted_cost"], 0.8)
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join()

    def test_database_stores_no_credentials_prompt_or_raw_config(self):
        """A full SQL dump of the ledger contains neither the key, its variable name, the model nor the pricing source."""
        cfg = copy.deepcopy(self.cfg)
        cfg["api_key"] = "not-a-real-secret-test-string"
        ledger = BudgetLedger(self.path, cfg)
        ledger.reserve(0.2)
        with closing(sqlite3.connect(self.path)) as connection:
            dump = "\n".join(connection.iterdump())
        for forbidden in ("not-a-real-secret", "FUNPACK_LEDGER_TEST_KEY", "test-model", "test-price-source"):
            self.assertNotIn(forbidden, dump)


class ProviderLedgerTests(unittest.TestCase):
    """ApiProvider wired to a persistent ledger, with the HTTP opener mocked out.

    A passing run shows provider instances and restarts share one cumulative
    request/cost cap, and that a transport crash or an unknown-cost failure
    leaves its reservation charged rather than freeing budget.
    """
    def setUp(self):
        """Point the config at a private ledger, supply a fake key env var and replace the URL opener with a mock."""
        self.temporary = WorkspaceTemporaryDirectory(prefix="provider-ledger-test-")
        self.addCleanup(self.temporary.cleanup)
        self.cfg = config()
        self.cfg["ledger_path"] = str(Path(self.temporary.name) / "api-budget.sqlite3")
        self.env = mock.patch.dict(os.environ, {"FUNPACK_LEDGER_TEST_KEY": "mock-ledger-key-not-real"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.patch = mock.patch("funpack.providers.request.build_opener")
        self.opener = self.patch.start().return_value
        self.addCleanup(self.patch.stop)
        self.messages = [{"role": "user", "content": "Generate a function."}]

    def set_response(self):
        """Make the mocked opener return one canned chat-completion body: 10 prompt and 20 completion tokens."""
        value = {"model": "test-version", "choices": [{"message": {"content": "code"}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 20}}
        self.opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(value).encode()

    def test_two_providers_and_restart_share_attempt_and_cost_caps(self):
        """Request indices and accounted cost continue across provider instances; the 4th call is refused before any HTTP request."""
        self.set_response()
        first = ApiProvider(self.cfg, allow_paid=True)
        second = ApiProvider(self.cfg, allow_paid=True)
        self.assertEqual(first.generate(self.messages)["request_index"], 1)
        self.assertEqual(second.generate(self.messages)["request_index"], 2)
        third = ApiProvider(self.cfg, allow_paid=True)
        self.assertEqual(third.attempts, 2)
        self.assertAlmostEqual(third.accounted_cost, 0.0001)
        self.assertEqual(third.generate(self.messages)["request_index"], 3)
        with self.assertRaises(BudgetExceeded):
            first.generate(self.messages)
        self.assertEqual(self.opener.open.call_count, 3)

    def test_crash_retains_reservation_across_provider_restart(self):
        """An interrupt after the reservation leaves it charged and unresolved, so crashing cannot reset the budget."""
        first = ApiProvider(self.cfg, allow_paid=True)
        self.opener.open.side_effect = KeyboardInterrupt("simulated process interruption")
        with self.assertRaises(KeyboardInterrupt):
            first.generate(self.messages)
        second = ApiProvider(self.cfg, allow_paid=True)
        self.assertEqual(second.attempts, 1)
        self.assertGreater(second.accounted_cost, 0)
        self.assertEqual(second.ledger.summary()["unresolved_reservations"], 1)
        self.assertEqual(self.opener.open.call_count, 1)

    def test_unknown_failure_persists_and_prevents_cap_reset(self):
        """A timeout with unknown cost keeps the full reservation, so a fresh provider on the same ledger is blocked at once."""
        first = ApiProvider(self.cfg, allow_paid=True)
        reservation = first.estimate_reservation(self.messages)["cost"]
        # A new ledger path/config is used BEFORE spending, never to reset spent budget.
        self.cfg["ledger_path"] = str(Path(self.temporary.name) / "small-budget.sqlite3")
        self.cfg["budget"]["max_cost"] = reservation * 1.5
        first = ApiProvider(self.cfg, allow_paid=True)
        self.opener.open.side_effect = TimeoutError("test timeout")
        response = first.generate(self.messages)
        self.assertFalse(response["cost_known"])
        second = ApiProvider(self.cfg, allow_paid=True)
        with self.assertRaises(BudgetExceeded):
            second.generate(self.messages)
        self.assertEqual(self.opener.open.call_count, 1)


if __name__ == "__main__":
    unittest.main()
