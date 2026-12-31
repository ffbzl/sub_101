from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import random
import sys
import unittest

import numpy as np

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from data_acquisition import (  # noqa: E402
    AcquisitionEngine,
    DatasetCatalog,
    DatasetFormatError,
)
from data_acquisition.engine import DEFAULT_SYNTHETIC_SIGMA  # noqa: E402
from data_acquisition.errors import (  # noqa: E402
    DuplicateStreamError,
    InvalidDeviceSignatureError,
    InvalidIntervalError,
    NoActiveStreamError,
    UnknownProfileError,
    UnknownStreamError,
)


@dataclass(frozen=True)
class FakeOutcome:
    kind: str
    signature: str
    accepted_count: int = 0
    total_samples: int = 0
    feature_dim: int = 0
    model_version: int | None = None
    threshold: float | None = None
    predictions: tuple[dict[str, object], ...] = ()

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class FakeModel:
    def __init__(self, *, predicting: bool = False) -> None:
        self.calls: list[tuple[str, np.ndarray]] = []
        self.total: dict[str, int] = {}
        self.predicting = predicting
        self.fail_next = False

    def process(self, signature: str, features: np.ndarray) -> FakeOutcome:
        matrix = np.asarray(features)
        self.calls.append((signature, matrix.copy()))
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("fake model failure")
        rows = int(matrix.shape[0])
        self.total[signature] = self.total.get(signature, 0) + rows
        if self.predicting:
            return FakeOutcome(
                kind="prediction",
                signature=signature,
                feature_dim=int(matrix.shape[1]),
                model_version=1,
                threshold=0.5,
                predictions=tuple(
                    {"is_anomaly": False, "anomaly_score": 0.25} for _ in range(rows)
                ),
            )
        return FakeOutcome(
            kind="training",
            signature=signature,
            accepted_count=rows,
            total_samples=self.total[signature],
            feature_dim=int(matrix.shape[1]),
        )

    def describe(self) -> dict[str, object]:
        return {"kind": "fake"}


class ManualClock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


def fixed_wall_clock() -> datetime:
    return datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = DatasetCatalog()

    def make_engine(
        self,
        *,
        interval: float = 2.0,
        seed: int | None = 7,
        max_history: int = 50,
        predicting: bool = False,
    ) -> tuple[AcquisitionEngine, FakeModel, ManualClock]:
        clock = ManualClock()
        model = FakeModel(predicting=predicting)
        engine = AcquisitionEngine(
            self.catalog,
            model,
            interval_seconds=interval,
            seed=seed,
            max_history=max_history,
            clock=clock,
            wall_clock=fixed_wall_clock,
        )
        return engine, model, clock

    def test_start_device_immediately_sends_one_model_ready_normal_matrix(self) -> None:
        engine, model, _clock = self.make_engine()
        event = engine.start_device("lab_batch_distillation")
        self.assertTrue(event.ok)
        self.assertEqual(event.trigger, "start_device")
        self.assertEqual(event.input_kind, "normal")
        self.assertEqual(event.provenance, "normal_pool")
        self.assertEqual(event.outcome_kind, "training")
        self.assertEqual(event.outcome["accepted_count"], 1)
        self.assertEqual(event.outcome["total_samples"], 1)
        self.assertEqual(event.feature_dim, 72)
        self.assertEqual(len(model.calls), 1)
        signature, matrix = model.calls[0]
        self.assertEqual(signature, self.catalog.get("lab_batch_distillation").signature)
        self.assertEqual(matrix.shape, (1, 72))
        self.assertEqual(matrix.dtype, np.float64)
        self.assertTrue(np.isfinite(matrix).all())
        self.assertEqual(engine.status()["target_stream_id"], event.stream_id)
        self.assertEqual(engine.status()["counters"]["normal_samples_sent"], 1)

    def test_tick_respects_interval_and_set_interval_resets_next_due(self) -> None:
        engine, model, clock = self.make_engine(interval=2.0)
        engine.start_device("lab_batch_distillation")
        self.assertEqual(len(model.calls), 1)
        clock.value = 101.99
        self.assertEqual(engine.tick(), [])
        clock.value = 102.0
        events = engine.tick()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].trigger, "scheduled")
        self.assertEqual(events[0].event_id, 2)
        clock.value = 103.0
        changed = engine.set_interval(5.0)
        self.assertEqual(changed, {"previous_interval_seconds": 2.0, "interval_seconds": 5.0})
        clock.value = 107.99
        self.assertEqual(engine.tick(), [])
        clock.value = 108.0
        self.assertEqual(len(engine.tick()), 1)
        self.assertEqual(len(model.calls), 3)

    def test_invalid_intervals_are_rejected_without_changing_current(self) -> None:
        engine, _model, _clock = self.make_engine(interval=2.0)
        for bad in (0, -1, 0.049, 86400.1, math.nan, math.inf, True, "2", None):
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidIntervalError):
                    engine.set_interval(bad)  # type: ignore[arg-type]
                self.assertEqual(engine.interval_seconds, 2.0)
        self.assertEqual(engine.set_interval(0.05)["interval_seconds"], 0.05)
        self.assertEqual(engine.set_interval(86400)["interval_seconds"], 86400.0)

    def test_inject_anomaly_uses_source_label_pool_and_does_not_wait_for_timer(self) -> None:
        engine, model, clock = self.make_engine(interval=2.0)
        engine.start_device("lab_batch_distillation")
        clock.value = 100.01  # before the next scheduled due time
        event = engine.inject_anomaly()
        self.assertTrue(event.ok)
        self.assertEqual(event.trigger, "immediate_anomaly")
        self.assertEqual(event.input_kind, "anomaly")
        self.assertEqual(event.provenance, "source_anomaly")
        self.assertEqual(event.source_label, 1)
        self.assertEqual(event.window_end - event.window_start + 1, 60)
        self.assertEqual(event.outcome_kind, "training")
        self.assertEqual(len(model.calls), 2)
        injected = model.calls[-1][1]
        self.assertEqual(injected.shape, (1, 72))
        self.assertTrue(np.isfinite(injected).all())
        # The injected sample is from a fully anomaly-labelled window and must
        # not be one of the baseline vectors.
        prepared = self.catalog.prepare("lab_batch_distillation")
        normal_matrix = np.asarray([item.features for item in prepared.normal_samples])
        self.assertFalse(np.any(np.all(np.isclose(normal_matrix, injected[0]), axis=1)))
        anomaly_matrix = np.asarray([item.features for item in prepared.anomaly_samples])
        self.assertTrue(
            np.any(np.all(np.isclose(anomaly_matrix, injected[0]), axis=1)),
            "annotated profiles must inject an existing labelled anomaly window",
        )
        self.assertTrue(prepared.has_annotations)
        source = next(
            item
            for item in prepared.anomaly_samples
            if item.source_run == event.source_run
            and item.window_start == event.window_start
            and item.window_end == event.window_end
        )
        self.assertEqual(source.source_label, 1)
        counters = engine.status()["counters"]
        self.assertEqual(counters["normal_samples_sent"], 1)
        self.assertEqual(counters["anomaly_injections"], 1)

    def test_reference_only_profile_injects_random_generated_anomaly(self) -> None:
        engine, model, _clock = self.make_engine()
        start_event = engine.start_device("general_hydraulic_test_rig")
        self.assertEqual(start_event.feature_dim, 136)
        self.assertIsNone(start_event.source_label)
        injected = engine.inject_anomaly()
        self.assertEqual(injected.provenance, "random_generated_anomaly")
        self.assertEqual(injected.input_kind, "anomaly")
        self.assertIsNone(injected.source_label)
        self.assertTrue(injected.ok)
        normal_matrix, injected_matrix = model.calls[0][1], model.calls[1][1]
        self.assertEqual(normal_matrix.shape, (1, 136))
        self.assertEqual(injected_matrix.shape, (1, 136))
        self.assertTrue(np.isfinite(injected_matrix).all())
        self.assertFalse(np.array_equal(normal_matrix, injected_matrix))
        self.assertEqual(
            engine.status()["streams"][0]["anomaly_injection_source"],
            "random_generated_anomaly",
        )
        self.assertFalse(engine.status()["streams"][0]["has_annotations"])
        self.assertGreater(DEFAULT_SYNTHETIC_SIGMA, 0)

    def test_start_another_device_updates_target_and_supports_signature_lookup(self) -> None:
        engine, model, _clock = self.make_engine()
        first = engine.start_device("lab_batch_distillation")
        second = engine.start_device(
            "general_hydraulic_test_rig",
            signature="液压试验台-调试B-01",
            stream_id="hyd-b",
        )
        self.assertNotEqual(first.stream_id, second.stream_id)
        self.assertEqual(second.stream_id, "hyd-b")
        self.assertEqual(second.signature, "液压试验台-调试B-01")
        self.assertEqual(engine.status()["target_stream_id"], "hyd-b")
        by_default = engine.inject_anomaly()
        self.assertEqual(by_default.stream_id, "hyd-b")
        by_signature = engine.inject_anomaly(signature=first.signature)
        self.assertEqual(by_signature.stream_id, first.stream_id)
        self.assertEqual(by_signature.provenance, "source_anomaly")
        with self.assertRaises(UnknownStreamError):
            engine.inject_anomaly(signature="不存在的签名")

    def test_duplicate_stream_and_signature_guards(self) -> None:
        engine, _model, _clock = self.make_engine()
        first = engine.start_device("lab_batch_distillation", stream_id="same")
        with self.assertRaises(DuplicateStreamError):
            engine.start_device("lab_circulation_loop_skab", stream_id="same")
        with self.assertRaises(DuplicateStreamError):
            engine.start_device("lab_circulation_loop_skab", signature=first.signature)
        with self.assertRaises(UnknownProfileError):
            engine.start_device("missing_profile")
        for bad in ("", "   ", 123):
            with self.assertRaises(InvalidDeviceSignatureError):
                engine.start_device("lab_circulation_loop_skab", signature=bad)  # type: ignore[arg-type]

    def test_stop_device_updates_target_and_no_stream_is_an_error(self) -> None:
        engine, _model, _clock = self.make_engine()
        first = engine.start_device("lab_batch_distillation")
        second = engine.start_device("lab_circulation_loop_skab")
        result = engine.stop_device(second.stream_id)
        self.assertEqual(result["target_stream_id"], first.stream_id)
        engine.stop_device(first.stream_id)
        self.assertIsNone(engine.status()["target_stream_id"])
        with self.assertRaises(NoActiveStreamError):
            engine.inject_anomaly()
        with self.assertRaises(UnknownStreamError):
            engine.stop_device("missing")

    def test_pause_blocks_ticks_but_manual_actions_still_work(self) -> None:
        engine, _model, clock = self.make_engine(interval=2.0)
        first = engine.start_device("lab_batch_distillation")
        engine.pause()
        clock.value = 110.0
        self.assertEqual(engine.tick(), [])
        self.assertTrue(engine.inject_anomaly().ok)
        engine.resume()
        self.assertEqual(engine.tick(), [])  # resume makes streams due one interval later
        clock.value = 112.0
        self.assertEqual(len(engine.tick()), 1)
        engine.pause()
        new_device = engine.start_device("lab_circulation_loop_skab")
        self.assertTrue(new_device.ok)  # explicit start is visible even while paused
        self.assertEqual(engine.tick(), [])

    def test_model_exception_becomes_failed_event_and_next_tick_continues(self) -> None:
        engine, model, clock = self.make_engine(interval=2.0)
        engine.start_device("lab_batch_distillation")
        model.fail_next = True
        clock.value = 102.0
        events = engine.tick()
        self.assertEqual(len(events), 1)
        failed = events[0]
        self.assertFalse(failed.ok)
        self.assertEqual(failed.outcome_kind, "error")
        self.assertIsNone(failed.outcome)
        self.assertIn("RuntimeError: fake model failure", failed.error)
        self.assertEqual(engine.status()["counters"]["model_errors"], 1)
        clock.value = 104.0
        recovered = engine.tick()
        self.assertTrue(recovered[0].ok)
        self.assertEqual(recovered[0].outcome_kind, "training")

    def test_history_is_bounded_and_can_be_filtered(self) -> None:
        engine, _model, clock = self.make_engine(interval=2.0, max_history=3)
        engine.start_device("lab_batch_distillation")
        for step in range(4):
            clock.value += 2.0
            engine.tick()
        hist = engine.history(limit=10)
        # deque(maxlen=3) has already dropped #1 and #2
        self.assertEqual([item["event_id"] for item in hist], [3, 4, 5])
        self.assertEqual([item["event_id"] for item in engine.history(limit=2)], [4, 5])
        self.assertEqual([item["event_id"] for item in engine.history(after_event_id=4)], [5])
        with self.assertRaises(ValueError):
            engine.history(limit=0)

    def test_same_seed_is_reproducible_for_model_inputs(self) -> None:
        engine_one, model_one, _ = self.make_engine(seed=1234)
        engine_two, model_two, _ = self.make_engine(seed=1234)
        engine_one.start_device("lab_batch_distillation")
        engine_two.start_device("lab_batch_distillation")
        engine_one.inject_anomaly()
        engine_two.inject_anomaly()
        self.assertEqual(len(model_one.calls), len(model_two.calls))
        for (_, left), (_, right) in zip(model_one.calls, model_two.calls, strict=True):
            np.testing.assert_array_equal(left, right)

    def test_status_shows_interval_counters_and_prepared_profile_pools(self) -> None:
        # Use a private catalog so this test can observe the lazy cache state
        # independently of other tests that share the class-level catalog.
        engine = AcquisitionEngine(
            DatasetCatalog(),
            FakeModel(),
            interval_seconds=3.5,
            seed=7,
            clock=ManualClock(),
            wall_clock=fixed_wall_clock,
        )
        before = engine.status()
        self.assertEqual(before["interval_seconds"], 3.5)
        self.assertFalse(before["paused"])
        self.assertIsNone(before["target_stream_id"])
        self.assertTrue(all(not item["prepared"] for item in before["profiles"]))
        engine.start_device("lab_circulation_loop_skab")
        after = engine.status()
        self.assertTrue(after["profiles"][1]["prepared"])
        self.assertEqual(after["profiles"][1]["baseline_windows"], 334)
        self.assertEqual(after["profiles"][1]["anomaly_windows"], 11)
        self.assertEqual(after["streams"][0]["signature"], self.catalog.get("lab_circulation_loop_skab").signature)
        self.assertEqual(after["streams"][0]["next_due_in_seconds"], 3.5)
        self.assertEqual(after["model_port"], {"kind": "fake"})
        self.assertEqual(after["counters"]["events"], 1)
        # Status payload is JSON-serializable for the control plane.
        import json

        json.dumps(after, ensure_ascii=False, allow_nan=False)

    def test_inject_anomaly_with_both_mismatched_filters_is_unknown_stream(self) -> None:
        engine, _model, _clock = self.make_engine()
        first = engine.start_device("lab_batch_distillation")
        with self.assertRaises(UnknownStreamError):
            engine.inject_anomaly(stream_id=first.stream_id, signature="wrong")


if __name__ == "__main__":
    unittest.main()
