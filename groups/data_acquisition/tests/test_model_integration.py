from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import sys
import tempfile
import unittest

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from data_acquisition import (  # noqa: E402
    AcquisitionEngine,
    DatasetCatalog,
    ModelLayerPort,
)


class ManualClock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


def fixed_wall_clock() -> datetime:
    return datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)


class RealModelLayerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = DatasetCatalog()

    def test_real_model_training_promote_then_normal_and_source_anomaly_prediction(self) -> None:
        with tempfile.TemporaryDirectory(prefix="da_real_model_") as temporary:
            port = ModelLayerPort.open(Path(temporary) / "model_store")
            try:
                self.assertEqual(port.model_version, "0.3.0")
                self.assertEqual(port.describe()["manager_type"], "ModelManager")
                clock = ManualClock()
                engine = AcquisitionEngine(
                    self.catalog,
                    port,
                    interval_seconds=2.0,
                    seed=42,
                    clock=clock,
                    wall_clock=fixed_wall_clock,
                )
                event = engine.start_device("lab_batch_distillation")
                signature = event.signature
                self.assertTrue(event.ok)
                self.assertEqual(event.outcome_kind, "training")
                self.assertEqual(event.outcome["accepted_count"], 1)
                self.assertEqual(event.outcome["total_samples"], 1)
                self.assertEqual(event.outcome["feature_dim"], 72)
                # Still in training: scheduled input must continue returning only TrainingAccepted.
                for _ in range(39):
                    clock.value += 2.0
                    events = engine.tick()
                    self.assertEqual(len(events), 1)
                    self.assertTrue(events[0].ok)
                    self.assertEqual(events[0].outcome_kind, "training")
                self.assertEqual(engine.status()["counters"]["normal_samples_sent"], 40)

                # This is the developer-only shortcut. Production promotion belongs
                # to the model management/authorization layer, not this module.
                activation = port.promote_for_debug(signature)
                self.assertEqual(activation["version"], 1)
                self.assertGreaterEqual(activation["threshold"], 0.0)

                clock.value += 2.0
                predicted = engine.tick()[0]
                self.assertTrue(predicted.ok)
                self.assertEqual(predicted.outcome_kind, "prediction")
                outcome = predicted.outcome
                self.assertEqual(outcome["signature"], signature)
                self.assertEqual(outcome["model_version"], 1)
                self.assertEqual(len(outcome["predictions"]), 1)
                self.assertIsInstance(outcome["predictions"][0]["is_anomaly"], bool)
                self.assertTrue(math.isfinite(outcome["predictions"][0]["anomaly_score"]))
                self.assertAlmostEqual(outcome["threshold"], activation["threshold"])

                injected = engine.inject_anomaly()
                self.assertTrue(injected.ok)
                self.assertEqual(injected.trigger, "immediate_anomaly")
                self.assertEqual(injected.provenance, "source_anomaly")
                self.assertEqual(injected.source_label, 1)
                self.assertEqual(injected.outcome_kind, "prediction")
                self.assertEqual(len(injected.outcome["predictions"]), 1)
                self.assertIsInstance(injected.outcome["predictions"][0]["is_anomaly"], bool)
                self.assertTrue(
                    math.isfinite(injected.outcome["predictions"][0]["anomaly_score"])
                )
                self.assertEqual(injected.outcome["model_version"], 1)
                self.assertEqual(engine.status()["counters"]["model_errors"], 0)
            finally:
                port.close()

    def test_reference_only_profile_synthetic_injection_reaches_active_model(self) -> None:
        with tempfile.TemporaryDirectory(prefix="da_real_hydraulic_") as temporary:
            port = ModelLayerPort.open(Path(temporary) / "model_store")
            try:
                engine = AcquisitionEngine(
                    self.catalog,
                    port,
                    interval_seconds=10.0,
                    seed=3,
                    clock=ManualClock(),
                    wall_clock=fixed_wall_clock,
                )
                event = engine.start_device("general_hydraulic_test_rig")
                self.assertEqual(event.outcome_kind, "training")
                self.assertEqual(event.feature_dim, 136)
                self.assertIsNone(event.source_label)
                activation = port.promote_for_debug(event.signature)
                self.assertEqual(activation["version"], 1)
                injected = engine.inject_anomaly()
                self.assertTrue(injected.ok)
                self.assertEqual(injected.input_kind, "anomaly")
                self.assertEqual(injected.provenance, "random_generated_anomaly")
                self.assertIsNone(injected.source_label)
                self.assertEqual(injected.outcome_kind, "prediction")
                record = injected.outcome["predictions"][0]
                self.assertIsInstance(record["is_anomaly"], bool)
                self.assertTrue(math.isfinite(record["anomaly_score"]))
                self.assertEqual(injected.outcome["model_version"], 1)
            finally:
                port.close()

    def test_training_phase_never_exposes_a_prediction_before_promote(self) -> None:
        with tempfile.TemporaryDirectory(prefix="da_real_training_only_") as temporary:
            port = ModelLayerPort.open(Path(temporary) / "model_store")
            try:
                clock = ManualClock()
                engine = AcquisitionEngine(
                    self.catalog,
                    port,
                    interval_seconds=1.0,
                    seed=1,
                    clock=clock,
                    wall_clock=fixed_wall_clock,
                )
                engine.start_device("lab_circulation_loop_skab")
                for _ in range(5):
                    clock.value += 1.0
                    events = engine.tick()
                    self.assertEqual(events[0].outcome_kind, "training")
                event = engine.inject_anomaly()
                # Injecting a label into a training-stage signature only adds
                # training data; the model layer decides when it can predict.
                self.assertEqual(event.outcome_kind, "training")
                self.assertNotIn("predictions", event.outcome)
            finally:
                port.close()

    def test_two_new_ult_freezer_profiles_are_model_ready_with_source_anomaly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="da_real_freezers_") as temporary:
            port = ModelLayerPort.open(Path(temporary) / "model_store")
            try:
                clock = ManualClock()
                engine = AcquisitionEngine(
                    self.catalog,
                    port,
                    interval_seconds=1.0,
                    seed=2026,
                    clock=clock,
                    wall_clock=fixed_wall_clock,
                )
                signatures: set[str] = set()
                for profile_id in ("lab_ult_freezer_806016", "lab_ult_freezer_806269"):
                    event = engine.start_device(profile_id)
                    signatures.add(event.signature)
                    self.assertEqual(event.feature_dim, 64)
                    self.assertEqual(event.outcome_kind, "training")
                    self.assertIn("806016" if "806016" in profile_id else "806269", event.signature)
                    for _ in range(24):
                        clock.value += 1.0
                        events = engine.tick()
                        self.assertEqual(len(events), 1)
                        self.assertEqual(events[0].outcome_kind, "training")
                    activation = port.promote_for_debug(event.signature)
                    self.assertEqual(activation["version"], 1)
                    injected = engine.inject_anomaly(stream_id=event.stream_id)
                    self.assertTrue(injected.ok)
                    self.assertEqual(injected.input_kind, "anomaly")
                    self.assertEqual(injected.provenance, "source_anomaly")
                    self.assertEqual(injected.source_label, 1)
                    self.assertEqual(injected.outcome_kind, "prediction")
                    record = injected.outcome["predictions"][0]
                    self.assertIsInstance(record["is_anomaly"], bool)
                    self.assertTrue(math.isfinite(record["anomaly_score"]))
                    engine.stop_device(event.stream_id)
                self.assertEqual(len(signatures), 2)
            finally:
                port.close()


if __name__ == "__main__":
    unittest.main()
