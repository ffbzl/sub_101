from __future__ import annotations

import json
import sys
import tempfile
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest

# 让测试在未执行 pip install、也不需要设置 PYTHONPATH 的情况下直接使用 src 布局。
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from model_layer import (
    ActivationResult,
    AUTO_PROMOTE_AFTER_SECONDS,
    ArtifactLoadError,
    DEFAULT_DATASET_CAPACITY,
    DEFAULT_FEEDBACK_CAPACITY,
    FeedbackRequestError,
    FeedbackStoreError,
    FeedbackType,
    FineTuneResult,
    InsufficientTrainingDataError,
    InvalidConfigError,
    InvalidContaminationError,
    InvalidFeedbackTypeError,
    InvalidFeatureError,
    InvalidSignatureError,
    InvalidVersionError,
    ModelAlreadyActiveError,
    ModelConfig,
    ModelManager,
    ModelManagerAlreadyOpenError,
    ModelManagerClosedError,
    ModelNotFoundError,
    ModelNotActiveError,
    ModelNotTrainingError,
    ModelStatus,
    NoArtifactsError,
    PredictionBatch,
    REQUIRED_SKLEARN_VERSION,
    RegistryError,
    StorageError,
    TrainingAccepted,
    TrainingAnomalyResult,
    UnknownSampleError,
)


class FakeClock:
    """可控 UTC 时钟，用于确定性验证 24 小时训练窗口。"""

    def __init__(self) -> None:
        self.value = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs: float) -> None:
        self.value = self.value + timedelta(**kwargs)


class ModelManagerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="model-layer-test-")
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name) / "model_store"
        self.signature = "离心机-达康D80"
        self.rng = np.random.default_rng(2026)
        self.normal = self.rng.normal(size=(160, 4))
        self.clock = FakeClock()

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def manager(self, **kwargs: object) -> ModelManager:
        kwargs.setdefault("clock", self.clock)
        manager = ModelManager(self.root, **kwargs)
        self.addCleanup(manager.close)
        return manager

    def restart(self, old: ModelManager, **kwargs: object) -> ModelManager:
        """模拟进程重启：关闭旧实例释放目录独占，再声明一个新实例。"""

        old.close()
        return self.manager(**kwargs)

    def artifact_path(self, manager: ModelManager, version: int) -> Path:
        for info in manager.list_artifacts(self.signature):
            if info.version == version:
                return Path(info.path)
        raise AssertionError(f"version {version} not found")

    def make_active(
        self,
        manager: ModelManager | None = None,
        *,
        report_error: bool = False,
    ) -> ModelManager:
        if manager is None:
            manager = self.manager()
        manager.process(self.signature, self.normal)
        if report_error:
            manager.declare_training_error(self.signature)
        result = manager.promote(self.signature)
        self.assertEqual(result.version, 1)
        return manager

    # ------------------------------------------------------------------
    # 训练期与设备-模型表
    # ------------------------------------------------------------------
    def test_new_signature_enters_runtime_training_and_cannot_predict(self) -> None:
        manager = self.manager()
        first = manager.process(self.signature, self.normal[:70])
        self.assertIsInstance(first, TrainingAccepted)
        self.assertEqual(first.kind, "training")
        self.assertEqual(first.accepted_count, 70)
        self.assertEqual(first.total_samples, 70)
        self.assertEqual(first.feature_dim, 4)

        info = manager.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.TRAINING)
        self.assertEqual(info.feature_dim, 4)
        self.assertEqual(info.training_samples, 70)
        self.assertIsNone(info.active_version)
        self.assertEqual(info.next_version, 1)
        self.assertEqual(info.available_versions, ())
        self.assertIsNone(info.threshold)
        self.assertIsNone(info.contamination)

        training = manager.list_training_models()
        self.assertEqual([item.signature for item in training], [self.signature])
        self.assertEqual(
            [item.signature for item in manager.list_models(status="training")],
            [self.signature],
        )
        self.assertEqual(manager.list_models(status=ModelStatus.ACTIVE), ())

        with self.assertRaises(ModelNotActiveError):
            manager.predict(self.signature, self.normal[0])
        with self.assertRaises(ModelNotActiveError):
            manager.readapt(self.signature)
        with self.assertRaises(ModelNotActiveError):
            manager.fallback(self.signature, 1)

        second = manager.observe(self.signature, self.normal[70:])
        self.assertEqual(second.kind, "training")
        self.assertEqual(second.accepted_count, 90)
        self.assertEqual(second.total_samples, 160)
        self.assertEqual(manager.get_model(self.signature).training_samples, 160)
        self.assertEqual(manager.list_artifacts(self.signature), ())

    def test_observe_auto_registers_unknown_signature_but_predict_does_not(self) -> None:
        manager = self.manager()
        with self.assertRaises(ModelNotFoundError):
            manager.predict("新设备/一型", [[0.0, 0.0]])
        self.assertEqual(manager.list_models(), ())

        accepted = manager.observe("新设备/一型", [1.0, 2.0, 3.0])
        self.assertIsInstance(accepted, TrainingAccepted)
        self.assertEqual(accepted.accepted_count, 1)
        self.assertEqual(accepted.feature_dim, 3)
        self.assertEqual(len(manager.list_training_models()), 1)

        # 即使只有一个样本，模型层也可完成数值意义上的转正；是否足够由上层判断。
        result = manager.promote("新设备/一型")
        self.assertEqual(result.version, 1)
        self.assertEqual(result.artifact_id, "新设备/一型_v1")
        self.assertEqual(manager.get_model("新设备/一型").status, ModelStatus.ACTIVE)

    def test_bad_input_does_not_register_unknown_signature(self) -> None:
        manager = self.manager()
        bad_values = [
            [],
            np.empty((0, 3)),
            np.ones((2, 0)),
            np.ones((2, 2, 1)),
            1.0,
            [True, False],
            ["1.0", "2.0"],
            [1.0, np.nan],
            [1.0, np.inf],
            [1 + 2j, 2 + 3j],
            [[1.0, 2.0], [3.0]],
        ]
        for bad in bad_values:
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(InvalidFeatureError):
                    manager.process("不应登记", bad)
        self.assertEqual(manager.list_models(), ())
        document = json.loads((self.root / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(document["models"], [])

    def test_training_feature_dimension_is_fixed(self) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:20])
        with self.assertRaises(InvalidFeatureError):
            manager.observe(self.signature, np.ones((3, 5)))
        info = manager.get_model(self.signature)
        self.assertEqual(info.training_samples, 20)
        self.assertEqual(info.feature_dim, 4)
        # 失败后仍可继续用正确维度训练。
        accepted = manager.observe(self.signature, self.normal[20:25])
        self.assertEqual(accepted.total_samples, 25)

    def test_one_live_manager_per_storage_dir_per_process_and_close(self) -> None:
        first = self.manager()
        with self.assertRaises(ModelManagerAlreadyOpenError):
            ModelManager(self.root)
        # 不同写法解析到同一绝对路径时也会被拒绝。
        aliased_root = self.root / "." / ".." / self.root.name
        with self.assertRaises(ModelManagerAlreadyOpenError):
            ModelManager(aliased_root)

        first.process(self.signature, self.normal[:3])
        first.close()
        first.close()  # 幂等
        with self.assertRaises(ModelManagerClosedError):
            first.get_model(self.signature)
        with self.assertRaises(ModelManagerClosedError):
            first.process(self.signature, self.normal[:3])
        with self.assertRaises(ModelManagerClosedError):
            first.list_models()

        # 关闭并释放路径占用后，同一进程可重新打开同一目录并从磁盘恢复。
        second = self.manager()
        self.assertEqual(second.get_model(self.signature).training_samples, 3)
        second.close()
        third = self.manager()
        self.assertEqual(third.get_model(self.signature).training_samples, 3)

    def test_failed_registry_write_rolls_back_new_and_existing_training_batch(self) -> None:
        manager = self.manager()
        with patch.object(
            manager, "_write_registry", side_effect=StorageError("disk full")
        ):
            with self.assertRaises(StorageError):
                manager.process(self.signature, self.normal[:5])
        self.assertEqual(manager.list_models(), ())
        manager.close()
        manager = self.manager()
        self.assertEqual(manager.list_models(), ())

        manager.process(self.signature, self.normal[:5])
        with patch.object(
            manager, "_write_registry", side_effect=StorageError("disk full")
        ):
            with self.assertRaises(StorageError):
                manager.observe(self.signature, self.normal[5:8])
        self.assertEqual(manager.get_model(self.signature).training_samples, 5)
        restarted = self.restart(manager)
        self.assertEqual(restarted.get_model(self.signature).training_samples, 5)
        accepted = restarted.observe(self.signature, self.normal[5:8])
        self.assertEqual(accepted.total_samples, 8)

    def test_signature_is_an_opaque_nonempty_utf8_string(self) -> None:
        manager = self.manager()
        for bad in ("", "   ", "\t\n", 123, None):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(InvalidSignatureError):
                    manager.process(bad, [[1.0, 2.0]])  # type: ignore[arg-type]
        self.assertEqual(manager.list_models(), ())

        signature = "  ../CON/离心机:*?  "
        accepted = manager.process(signature, [[1.0, 2.0], [1.1, 2.1]])
        self.assertEqual(accepted.signature, signature)
        result = manager.promote(signature)
        self.assertEqual(result.artifact_id, f"{signature}_v1")
        info = manager.list_artifacts(signature)[0]
        # 物理路径使用 SHA-256，不直接拼接签名，因此路径穿越/Windows 保留名均安全。
        self.assertNotIn("CON", Path(info.path).parent.name)
        self.assertNotIn("..", Path(info.path).parts)
        self.assertTrue(Path(info.path).is_file())
        manager2 = self.restart(manager)
        self.assertEqual(manager2.get_model(signature).active_version, 1)

    # ------------------------------------------------------------------
    # 转正、阈值和预测
    # ------------------------------------------------------------------
    def test_promote_fits_sklearn_isolation_forest_and_saves_v1(self) -> None:
        self.assertEqual(sklearn.__version__, "1.9.1")
        self.assertEqual(REQUIRED_SKLEARN_VERSION, "1.9.1")

        manager = self.manager()
        manager.process(self.signature, self.normal)
        result = manager.promote(self.signature)

        self.assertIsInstance(result, ActivationResult)
        self.assertEqual(result.signature, self.signature)
        self.assertEqual(result.version, 1)
        self.assertIsNone(result.previous_version)
        self.assertIsNone(result.requested_version)
        self.assertEqual(result.artifact_id, f"{self.signature}_v1")
        self.assertAlmostEqual(result.contamination, 0.05)
        self.assertTrue(np.isfinite(result.threshold))

        info = manager.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.ACTIVE)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertEqual(info.training_samples, 0)
        self.assertAlmostEqual(info.threshold or 0.0, result.threshold)
        self.assertAlmostEqual(info.contamination or 0.0, 0.05)
        self.assertEqual(
            [item.signature for item in manager.list_models(status="active")],
            [self.signature],
        )
        self.assertEqual(manager.list_training_models(), ())

        artifacts = manager.list_artifacts(self.signature)
        self.assertEqual(len(artifacts), 1)
        artifact = artifacts[0]
        self.assertEqual(artifact.artifact_id, f"{self.signature}_v1")
        self.assertEqual(artifact.training_samples, 160)
        self.assertEqual(artifact.feature_dim, 4)
        self.assertTrue(Path(artifact.path).is_file())

        saved = joblib.load(artifact.path)
        self.assertIsInstance(saved["model"], IsolationForest)
        self.assertEqual(saved["model"].n_features_in_, 4)
        self.assertEqual(saved["sklearn_version"], "1.9.1")
        self.assertEqual(saved["history"].shape, self.normal.shape)
        np.testing.assert_allclose(saved["history"], self.normal)
        self.assertAlmostEqual(float(saved["threshold"]), result.threshold)

        with self.assertRaises(ModelAlreadyActiveError):
            manager.promote(self.signature)
        with self.assertRaises(ModelNotTrainingError):
            manager.observe(self.signature, self.normal[:1])

    def test_prediction_scores_and_threshold_have_documented_orientation(self) -> None:
        manager = self.make_active()
        artifact = manager.list_artifacts(self.signature)[0]
        saved = joblib.load(artifact.path)
        model = saved["model"]
        history: np.ndarray = saved["history"]

        expected_scores = -model.score_samples(history)
        # 未报告训练异常：训练例视为纯正常值，阈值严格高于所有训练样本分数。
        expected_threshold = float(
            np.nextafter(np.max(expected_scores), np.inf)
        )
        self.assertAlmostEqual(artifact.threshold, expected_threshold, places=12)

        batch = manager.predict(self.signature, self.normal)
        self.assertIsInstance(batch, PredictionBatch)
        self.assertEqual(batch.sample_count, 160)
        self.assertEqual(batch.model_version, 1)
        self.assertEqual(batch.artifact_id, f"{self.signature}_v1")
        self.assertAlmostEqual(batch.threshold, expected_threshold, places=12)
        self.assertAlmostEqual(batch.contamination, 0.05)
        scores = np.array([item.anomaly_score for item in batch.predictions])
        np.testing.assert_allclose(scores, expected_scores)
        flags = np.array([item.is_anomaly for item in batch.predictions])
        np.testing.assert_array_equal(flags, scores >= expected_threshold)
        # 纯正常假设下，全部训练样本都判为正常。
        self.assertEqual(int(flags.sum()), 0)

        outlier = manager.predict(self.signature, [[9.0, 9.0, 9.0, 9.0]])
        self.assertEqual(outlier.sample_count, 1)
        self.assertTrue(outlier.predictions[0].is_anomaly)
        self.assertGreater(outlier.predictions[0].anomaly_score, outlier.threshold)

        # 把分数转换为字典时所有值都应为普通 Python 类型，便于上层 JSON 序列化。
        serialized = batch.to_dict()
        json.dumps(serialized)
        self.assertEqual(serialized["kind"], "prediction")
        self.assertEqual(len(serialized["predictions"]), 160)
        self.assertIsInstance(serialized["predictions"][0]["is_anomaly"], bool)

    def test_process_routes_active_model_to_prediction_without_changing_history(self) -> None:
        manager = self.make_active()
        before = manager.get_model(self.signature)
        result = manager.process(self.signature, self.normal[:3])
        self.assertIsInstance(result, PredictionBatch)
        self.assertEqual(result.sample_count, 3)
        self.assertEqual(result.model_version, 1)
        after = manager.get_model(self.signature)
        self.assertEqual(after.next_version, before.next_version)
        self.assertEqual(after.active_version, before.active_version)
        self.assertEqual(after.available_versions, before.available_versions)
        self.assertEqual(
            manager.list_artifacts(self.signature)[0].training_samples, 160
        )

    def test_predict_requires_matching_feature_dimension(self) -> None:
        manager = self.make_active()
        for bad in (np.ones((2, 3)), np.ones((2, 5))):
            with self.subTest(shape=bad.shape):
                with self.assertRaises(InvalidFeatureError):
                    manager.predict(self.signature, bad)
        self.assertEqual(manager.get_model(self.signature).active_version, 1)

    # ------------------------------------------------------------------
    # 再适应与版本
    # ------------------------------------------------------------------
    def test_readapt_retrains_on_latest_dataset_and_increments_versions(self) -> None:
        manager = self.make_active()
        v1_path = self.artifact_path(manager, 1)
        v1_bytes = v1_path.read_bytes()
        v1_payload = joblib.load(v1_path)

        # 激活后的运行时输入先进入滑动训练集，再在 readapt 时用于重新拟合。
        runtime = self.rng.normal(loc=3.0, scale=0.5, size=(25, 4))
        batch = manager.predict(self.signature, runtime)
        self.assertTrue(batch.training_saved)
        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_capacity, 4096)
        self.assertEqual(info.dataset_samples, 185)
        self.assertEqual(info.dataset_evicted, 0)
        self.assertEqual(info.pending_training_samples, 25)

        fit_calls: list[tuple[int, ...]] = []
        original_fit = IsolationForest.fit

        def counting_fit(
            model: IsolationForest,
            X: np.ndarray,
            y: np.ndarray | None = None,
            sample_weight: np.ndarray | None = None,
        ) -> IsolationForest:
            fit_calls.append(tuple(np.asarray(X).shape))
            return original_fit(model, X, y=y, sample_weight=sample_weight)

        with patch.object(IsolationForest, "fit", new=counting_fit):
            second = manager.readapt(self.signature)
        self.assertEqual(fit_calls, [(185, 4)])

        self.assertEqual(second.version, 2)
        self.assertEqual(second.previous_version, 1)
        self.assertIsNone(second.requested_version)
        self.assertEqual(second.artifact_id, f"{self.signature}_v2")
        self.assertAlmostEqual(second.contamination, 0.05)
        self.assertEqual(v1_path.read_bytes(), v1_bytes)

        v2_payload = joblib.load(self.artifact_path(manager, 2))
        self.assertEqual(v2_payload["format_version"], 4)
        self.assertEqual(v2_payload["training_samples"], 185)
        self.assertEqual(v2_payload["history_base_index"], 0)
        self.assertEqual(v2_payload["history"].shape, (185, 4))
        np.testing.assert_allclose(v2_payload["history"][:160], self.normal)
        np.testing.assert_allclose(v2_payload["history"][160:], runtime)
        # 新森林确实基于扩充后的数据集重新训练，而不是复用 v1 的树。
        changed = any(
            not np.array_equal(after.tree_.threshold, before.tree_.threshold)
            for after, before in zip(
                v2_payload["model"].estimators_, v1_payload["model"].estimators_
            )
        )
        self.assertTrue(changed)
        self.assertEqual(manager.get_model(self.signature).pending_training_samples, 0)

        third = manager.readapt(self.signature, contamination=0.2)
        self.assertEqual(third.version, 3)
        self.assertEqual(third.previous_version, 2)
        self.assertAlmostEqual(third.contamination, 0.2)
        # 污染率越高，分位点越低（阈值下降）。
        third_payload = joblib.load(self.artifact_path(manager, 3))
        self.assertEqual(third_payload["fit_mode"], "contains_anomalies")
        self.assertEqual(third_payload["model"].contamination, 0.2)
        self.assertEqual(third_payload["history"].shape, (185, 4))
        self.assertAlmostEqual(
            third_payload["threshold"],
            float(
                np.quantile(
                    -third_payload["model"].score_samples(
                        third_payload["history"]
                    ),
                    0.8,
                    method="linear",
                )
            ),
            places=12,
        )
        self.assertEqual(manager.get_model(self.signature).active_version, 3)
        self.assertEqual(manager.get_model(self.signature).next_version, 4)
        self.assertAlmostEqual(
            manager.get_model(self.signature).contamination or 0.0, 0.2
        )
        v2_again = joblib.load(self.artifact_path(manager, 2))
        self.assertAlmostEqual(v2_again["contamination"], 0.05)

        # 不传参数时沿用当前激活成果的 contamination。
        fourth = manager.readapt(self.signature)
        self.assertEqual(fourth.version, 4)
        self.assertAlmostEqual(fourth.contamination, 0.2)
        fourth_payload = joblib.load(self.artifact_path(manager, 4))
        self.assertEqual(fourth_payload["fit_mode"], "contains_anomalies")
        self.assertEqual(fourth_payload["model"].contamination, 0.2)
        self.assertAlmostEqual(fourth.threshold, third.threshold, places=12)
        self.assertEqual(
            [item.version for item in manager.list_artifacts(self.signature)],
            [1, 2, 3, 4],
        )

    def test_invalid_contamination_does_not_consume_version(self) -> None:
        manager = self.make_active()
        for bad in (0, -0.01, 0.5001, 1.0, True, "0.1", float("nan"), None):
            if bad is None:
                continue
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(InvalidContaminationError):
                    manager.readapt(self.signature, contamination=bad)  # type: ignore[arg-type]
        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)

    def test_failed_readapt_registry_write_cleans_new_artifact_and_keeps_counter(self) -> None:
        manager = self.make_active()
        with patch.object(
            manager, "_write_registry", side_effect=StorageError("disk full")
        ):
            with self.assertRaises(StorageError):
                manager.readapt(self.signature)
        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertEqual(manager.predict(self.signature, self.normal[:1]).model_version, 1)
        retried = manager.readapt(self.signature)
        self.assertEqual(retried.version, 2)
        self.assertEqual(manager.get_model(self.signature).available_versions, (1, 2))

    def test_uncommitted_artifact_is_invisible_when_cleanup_fails_and_version_is_reused(
        self,
    ) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:80])
        real_unlink = Path.unlink

        def deny_joblib_unlink(path: Path, *args: object, **kwargs: object) -> None:
            if path.suffix == ".joblib":
                raise PermissionError("artifact is locked")
            real_unlink(path, *args, **kwargs)  # type: ignore[arg-type]

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with (
                patch.object(
                    manager, "_write_registry", side_effect=StorageError("disk full")
                ),
                patch.object(Path, "unlink", new=deny_joblib_unlink),
            ):
                with self.assertRaises(StorageError):
                    manager.promote(self.signature)

        self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))
        info = manager.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.TRAINING)
        self.assertIsNone(info.active_version)
        self.assertEqual(info.next_version, 1)
        self.assertEqual(info.available_versions, ())
        self.assertEqual(manager.list_artifacts(self.signature), ())
        self.assertEqual(len(list((self.root / "artifacts").rglob("*.joblib"))), 1)

        # 残留的 v1 没有提交标记：重启看不到、列不出，也不能被回退选中。
        restarted_training = self.restart(manager)
        self.assertEqual(restarted_training.list_models()[0].status, ModelStatus.TRAINING)
        self.assertEqual(restarted_training.list_artifacts(self.signature), ())
        # 再次转正复用 v1（覆盖未提交文件），计数器不产生无谓的永久缺口。
        promoted = restarted_training.promote(self.signature)
        self.assertEqual(promoted.version, 1)
        self.assertEqual(restarted_training.get_model(self.signature).available_versions, (1,))
        self.assertEqual(
            [item.version for item in restarted_training.list_artifacts(self.signature)],
            [1],
        )

        # 再适应的新成果提交失败且清理失败时，同样不可见、不消费版本号。
        with warnings.catch_warnings(record=True) as caught_readapt:
            warnings.simplefilter("always")
            with (
                patch.object(
                    restarted_training,
                    "_write_registry",
                    side_effect=StorageError("disk full"),
                ),
                patch.object(Path, "unlink", new=deny_joblib_unlink),
            ):
                with self.assertRaises(StorageError):
                    restarted_training.readapt(self.signature)
        self.assertTrue(
            any(issubclass(w.category, RuntimeWarning) for w in caught_readapt)
        )
        info = restarted_training.get_model(self.signature)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertEqual(
            [item.version for item in restarted_training.list_artifacts(self.signature)],
            [1],
        )
        fresh = self.restart(restarted_training)
        self.assertEqual(fresh.get_model(self.signature).active_version, 1)
        self.assertEqual(fresh.get_model(self.signature).available_versions, (1,))
        self.assertEqual(fresh.predict(self.signature, self.normal[:1]).model_version, 1)
        retried = fresh.readapt(self.signature)
        self.assertEqual(retried.version, 2)
        self.assertEqual(fresh.get_model(self.signature).available_versions, (1, 2))

    def test_config_validation(self) -> None:
        self.assertEqual(DEFAULT_DATASET_CAPACITY, 4096)
        with self.assertRaises(InvalidConfigError):
            ModelConfig(n_estimators=0)
        with self.assertRaises(InvalidConfigError):
            ModelConfig(n_estimators=True)
        with self.assertRaises(InvalidContaminationError):
            ModelConfig(contamination=0.6)
        with self.assertRaises(InvalidConfigError):
            ModelConfig(random_state=-1)
        for bad_capacity in (0, -1, True, 1.5, "10"):
            with self.subTest(dataset_capacity=bad_capacity):
                with self.assertRaises(InvalidConfigError):
                    ModelConfig(dataset_capacity=bad_capacity)  # type: ignore[arg-type]

    def test_counters_are_independent_per_model(self) -> None:
        manager = self.manager(config=ModelConfig(n_estimators=30, random_state=7))
        a = "设备A"
        b = "设备B"
        manager.process(a, self.normal)
        manager.process(b, self.normal + 0.2)
        self.assertEqual(manager.promote(a).version, 1)
        self.assertEqual(manager.promote(b).version, 1)

        self.assertEqual(manager.readapt(a).version, 2)
        self.assertEqual(manager.readapt(a).version, 3)
        self.assertEqual(manager.readapt(b).version, 2)
        info_a = manager.get_model(a)
        info_b = manager.get_model(b)
        self.assertEqual((info_a.active_version, info_a.next_version), (3, 4))
        self.assertEqual((info_b.active_version, info_b.next_version), (2, 3))
        self.assertEqual(info_a.config.n_estimators, 30)
        self.assertEqual(info_a.config.random_state, 7)
        self.assertEqual(
            [item.artifact_id for item in manager.list_artifacts(a)],
            [f"{a}_v1", f"{a}_v2", f"{a}_v3"],
        )
        self.assertEqual(
            [item.artifact_id for item in manager.list_artifacts(b)],
            [f"{b}_v1", f"{b}_v2"],
        )

    # ------------------------------------------------------------------
    # 回退、重启与手动删除
    # ------------------------------------------------------------------
    def test_fallback_switches_artifact_and_restart_keeps_that_version(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature, contamination=0.2)  # v2
        v3 = manager.readapt(self.signature)  # v3, c=0.2
        v1_threshold = manager.list_artifacts(self.signature)[0].threshold

        fallback = manager.fallback(self.signature, 1)
        self.assertEqual(fallback.version, 1)
        self.assertEqual(fallback.previous_version, 3)
        self.assertEqual(fallback.requested_version, 1)
        self.assertEqual(fallback.artifact_id, f"{self.signature}_v1")
        self.assertAlmostEqual(fallback.threshold, v1_threshold, places=12)
        self.assertAlmostEqual(fallback.contamination, 0.05)
        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 4)
        self.assertEqual(info.available_versions, (1, 2, 3))
        self.assertAlmostEqual(info.contamination or 0.0, 0.05)

        restarted = self.restart(manager)
        restarted_info = restarted.get_model(self.signature)
        self.assertEqual(restarted_info.active_version, 1)
        self.assertEqual(restarted_info.next_version, 4)
        self.assertEqual(restarted_info.available_versions, (1, 2, 3))
        prediction = restarted.predict(self.signature, self.normal[:2])
        self.assertEqual(prediction.model_version, 1)
        self.assertAlmostEqual(prediction.threshold, v1_threshold, places=12)

        # 回退恢复 v1 的训练集快照；之后那次预测的 2 条输入进入滑动训练集，
        # 再适应以这 162 条重新训练，但继续使用更大的独立版本号。
        after_fallback_readapt = restarted.readapt(self.signature)
        self.assertEqual(after_fallback_readapt.version, 4)
        self.assertEqual(after_fallback_readapt.previous_version, 1)
        self.assertAlmostEqual(after_fallback_readapt.contamination, 0.05)
        v4_payload = joblib.load(self.artifact_path(restarted, 4))
        self.assertEqual(v4_payload["training_samples"], 162)
        self.assertEqual(v4_payload["history_base_index"], 0)
        np.testing.assert_allclose(v4_payload["history"][:160], self.normal)
        np.testing.assert_allclose(v4_payload["history"][160:], self.normal[:2])
        expected_v4 = float(
            np.nextafter(
                np.max(-v4_payload["model"].score_samples(v4_payload["history"])),
                np.inf,
            )
        )
        self.assertAlmostEqual(
            after_fallback_readapt.threshold, expected_v4, places=12
        )
        self.assertEqual(restarted.get_model(self.signature).next_version, 5)

    def test_fallback_to_missing_version_prefers_nearest_lower_existing(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        manager.readapt(self.signature)  # v3
        path_v2 = self.artifact_path(manager, 2)
        path_v2.unlink()

        self.assertEqual(
            [item.version for item in manager.list_artifacts(self.signature)], [1, 3]
        )
        result = manager.fallback(self.signature, 2)
        self.assertEqual(result.requested_version, 2)
        self.assertEqual(result.version, 1)
        self.assertEqual(result.artifact_id, f"{self.signature}_v1")
        self.assertEqual(manager.get_model(self.signature).active_version, 1)
        self.assertEqual(manager.get_model(self.signature).next_version, 4)

    def test_fallback_uses_nearest_higher_only_when_no_lower_survives(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        v3 = manager.readapt(self.signature)  # v3
        self.artifact_path(manager, 1).unlink()
        self.artifact_path(manager, 2).unlink()

        result = manager.fallback(self.signature, 1)
        self.assertEqual(result.requested_version, 1)
        self.assertEqual(result.version, 3)
        self.assertAlmostEqual(result.threshold, v3.threshold, places=12)
        self.assertEqual(manager.get_model(self.signature).active_version, 3)

    def test_restart_relocates_missing_active_and_persists_resolved_pointer(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        manager.readapt(self.signature)  # v3
        self.artifact_path(manager, 3).unlink()

        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.active_version, 2)
        self.assertEqual(info.next_version, 4)
        self.assertEqual(info.available_versions, (1, 2))
        prediction = restarted.predict(self.signature, self.normal[:1])
        self.assertEqual(prediction.model_version, 2)
        # 解析结果确已写回注册表，下一次重启也读 v2。
        reloaded = self.restart(restarted)
        self.assertEqual(reloaded.get_model(self.signature).active_version, 2)

    def test_runtime_detects_deleted_active_and_switches_to_nearest_existing(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        manager.readapt(self.signature)  # v3
        self.artifact_path(manager, 3).unlink()

        prediction = manager.predict(self.signature, self.normal[:1])
        self.assertEqual(prediction.model_version, 2)
        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 2)
        self.assertEqual(info.next_version, 4)
        reloaded = self.restart(manager)
        self.assertEqual(reloaded.get_model(self.signature).active_version, 2)

    def test_queries_reconcile_deleted_active_before_returning_info(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        manager.readapt(self.signature)  # v3
        v2_threshold = next(
            item.threshold
            for item in manager.list_artifacts(self.signature)
            if item.version == 2
        )
        self.artifact_path(manager, 3).unlink()

        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 2)
        self.assertEqual(info.available_versions, (1, 2))
        self.assertAlmostEqual(info.threshold or 0.0, v2_threshold, places=12)
        persisted = json.loads((self.root / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(persisted["models"][0]["active_version"], 2)

        manager.readapt(self.signature)  # next_version=4 -> v4
        self.artifact_path(manager, 4).unlink()
        listed = manager.list_models()
        self.assertEqual(listed[0].active_version, 2)
        self.assertEqual(listed[0].available_versions, (1, 2))
        self.assertAlmostEqual(listed[0].threshold or 0.0, v2_threshold, places=12)

        # 全部成果不存在时查询仍可安全返回元数据，但阈值字段不再冒充可用状态。
        self.artifact_path(manager, 1).unlink()
        self.artifact_path(manager, 2).unlink()
        gone = manager.get_model(self.signature)
        self.assertEqual(gone.available_versions, ())
        self.assertIsNone(gone.threshold)
        self.assertIsNone(gone.contamination)
        with self.assertRaises(NoArtifactsError):
            manager.predict(self.signature, self.normal[:1])

    def test_restart_with_only_higher_versions_surviving_uses_nearest_higher(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        manager.readapt(self.signature)  # v3
        manager.fallback(self.signature, 1)
        self.artifact_path(manager, 1).unlink()
        self.artifact_path(manager, 2).unlink()

        restarted = self.restart(manager)
        self.assertEqual(restarted.get_model(self.signature).active_version, 3)
        self.assertEqual(restarted.get_model(self.signature).next_version, 4)
        self.assertEqual(
            restarted.predict(self.signature, self.normal[:1]).model_version, 3
        )

    def test_all_artifacts_deleted_raises_NoArtifactsError(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        for version in (1, 2):
            self.artifact_path(manager, version).unlink()

        self.assertEqual(manager.list_artifacts(self.signature), ())
        self.assertEqual(manager.get_model(self.signature).available_versions, ())
        with self.assertRaises(NoArtifactsError) as raw:
            manager.predict(self.signature, self.normal[:1])
        self.assertEqual(raw.exception.signature, self.signature)
        with self.assertRaises(NoArtifactsError):
            manager.process(self.signature, self.normal[:1])
        with self.assertRaises(NoArtifactsError):
            manager.readapt(self.signature)
        with self.assertRaises(NoArtifactsError):
            manager.fallback(self.signature, 1)
        manager.close()
        with self.assertRaises(NoArtifactsError):
            self.manager()
        # 注册表及独立计数器仍保留，不能把“成果全没”误解为可以重置版本号。
        document = json.loads((self.root / "registry.json").read_text(encoding="utf-8"))
        entry = document["models"][0]
        self.assertEqual(entry["next_version"], 3)

    def test_delete_old_only_does_not_affect_active_or_next_counter(self) -> None:
        manager = self.make_active()
        manager.readapt(self.signature)  # v2
        manager.readapt(self.signature)  # v3
        self.artifact_path(manager, 1).unlink()

        prediction = manager.predict(self.signature, self.normal[:1])
        self.assertEqual(prediction.model_version, 3)
        self.assertEqual(manager.get_model(self.signature).active_version, 3)
        self.assertEqual(manager.get_model(self.signature).available_versions, (2, 3))
        new_version = manager.readapt(self.signature)
        self.assertEqual(new_version.version, 4)
        self.assertEqual(manager.get_model(self.signature).next_version, 5)

    # ------------------------------------------------------------------
    # 重启恢复训练态与异常输入
    # ------------------------------------------------------------------
    def test_training_buffer_survives_restart_and_can_be_promoted_later(self) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:80])
        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.TRAINING)
        self.assertEqual(info.training_samples, 80)
        self.assertEqual(info.feature_dim, 4)
        with self.assertRaises(ModelNotActiveError):
            restarted.predict(self.signature, self.normal[:1])

        accepted = restarted.observe(self.signature, self.normal[80:])
        self.assertEqual(accepted.total_samples, 160)
        result = restarted.promote(self.signature)
        self.assertEqual(result.version, 1)
        self.assertEqual(
            restarted.list_artifacts(self.signature)[0].training_samples, 160
        )
        # 训练缓冲区在转正后不再保留，历史已随成果持久化。
        self.assertEqual(restarted.get_model(self.signature).training_samples, 0)
        self.assertEqual(list((self.root / "training").glob("*.npy")), [])

    def test_restart_does_not_retrain_active_model(self) -> None:
        manager = self.make_active()
        restarted = self.restart(manager)
        result = restarted.process(self.signature, self.normal[:5])
        self.assertIsInstance(result, PredictionBatch)
        info = restarted.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.ACTIVE)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertEqual(len(restarted.list_training_models()), 0)

    def test_missing_committed_training_buffer_is_reported_and_empty_entry_is_not_promotable(
        self,
    ) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:10])
        training_file = next((self.root / "training").glob("*.npy"))
        training_file.unlink()
        manager.close()

        # 注册表说已提交 10 条，但内部缓冲区不见了：显式报错，不静默丢训练历史。
        with self.assertRaises(StorageError):
            self.manager()
        np.save(training_file, self.normal[:5])
        with self.assertRaises(StorageError):
            self.manager()

        # 若登记项本来就没有已提交样本（training_samples=0），则允许加载，
        # 但此时不能转正，必须重新积累数据。这里用注册表夹具构造该状态。
        registry_path = self.root / "registry.json"
        document = json.loads(registry_path.read_text(encoding="utf-8"))
        document["models"][0]["training_samples"] = 0
        registry_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        restarted = self.manager()
        info = restarted.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.TRAINING)
        self.assertEqual(info.training_samples, 0)
        self.assertEqual(info.feature_dim, 4)
        with self.assertRaises(InsufficientTrainingDataError):
            restarted.promote(self.signature)
        self.assertEqual(restarted.get_model(self.signature).active_version, None)
        # 缓冲区丢失后仍可用正确维度重新积累。
        restarted.observe(self.signature, self.normal[:10])
        self.assertEqual(restarted.promote(self.signature).version, 1)

    def test_invalid_fallback_version_values(self) -> None:
        manager = self.make_active()
        for bad in (0, -1, True, 1.5, "1"):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(InvalidVersionError):
                    manager.fallback(self.signature, bad)  # type: ignore[arg-type]
        self.assertEqual(manager.get_model(self.signature).active_version, 1)

    def test_list_models_rejects_unknown_status_filter(self) -> None:
        manager = self.manager()
        with self.assertRaises(ValueError):
            manager.list_models(status="unknown")
        self.assertEqual(manager.list_models(), ())

    def test_corrupt_artifact_raises_ArtifactLoadError_not_silent_skip(self) -> None:
        manager = self.make_active()
        path = self.artifact_path(manager, 1)
        path.write_bytes(b"not a joblib file")
        with self.assertRaises(ArtifactLoadError):
            manager.list_artifacts(self.signature)
        manager.close()
        with self.assertRaises(ArtifactLoadError):
            self.manager()

    def test_corrupt_registry_encoding_is_wrapped_as_RegistryError(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "registry.json").write_bytes(b"\xff\xfe{")
        with self.assertRaises(RegistryError):
            self.manager()

    def test_registry_roundtrip_is_human_readable_utf8_json(self) -> None:
        manager = self.make_active()
        text = (self.root / "registry.json").read_text(encoding="utf-8")
        self.assertIn(self.signature, text)
        document = json.loads(text)
        self.assertEqual(document["schema_version"], 4)
        entry = document["models"][0]
        self.assertEqual(entry["status"], "active")
        self.assertEqual(entry["next_version"], 2)
        self.assertEqual(entry["active_version"], 1)
        self.assertEqual(entry["training_samples"], 0)
        self.assertEqual(entry["committed_versions"], [1])
        self.assertNotIn("training_anomaly_indices", entry)

        manager.process("训练中设备", self.normal[:3])
        document = json.loads(
            (self.root / "registry.json").read_text(encoding="utf-8")
        )
        training_entry = next(
            item for item in document["models"] if item["signature"] == "训练中设备"
        )
        self.assertEqual(training_entry["training_samples"], 3)
        self.assertEqual(training_entry["committed_versions"], [])

    # ------------------------------------------------------------------
    # 24 小时自动转正、训练期手动异常标签
    # ------------------------------------------------------------------
    def test_auto_promotes_after_24_hours_as_clean_dataset_without_manual_promote(self) -> None:
        self.assertEqual(AUTO_PROMOTE_AFTER_SECONDS, 24 * 60 * 60)
        manager = self.manager()
        accepted = manager.process(self.signature, self.normal)
        self.assertIsInstance(accepted, TrainingAccepted)
        expected_deadline = (
            self.clock.value + timedelta(seconds=AUTO_PROMOTE_AFTER_SECONDS)
        ).isoformat(timespec="microseconds")
        self.assertEqual(accepted.auto_promote_at, expected_deadline)
        self.assertFalse(accepted.dataset_has_anomalies)
        self.assertEqual(len(accepted.sample_ids), 160)
        self.assertTrue(accepted.sample_ids[0].startswith("train:"))

        info = manager.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.TRAINING)
        self.assertEqual(info.auto_promote_at, expected_deadline)
        self.assertAlmostEqual(info.auto_promote_remaining_seconds or 0.0, 86400.0)
        self.assertFalse(info.dataset_has_anomalies)
        self.assertEqual(info.training_anomaly_count, 0)
        self.assertIsNone(info.promotion_mode)

        self.clock.advance(hours=23, minutes=59, seconds=59)
        self.assertAlmostEqual(
            manager.get_model(self.signature).auto_promote_remaining_seconds or 0.0,
            1.0,
        )
        with self.assertRaises(ModelNotActiveError):
            manager.predict(self.signature, self.normal[:1])
        self.assertIs(manager.get_model(self.signature).status, ModelStatus.TRAINING)

        self.clock.advance(seconds=1)
        outcome = manager.process(self.signature, self.normal[:1])
        self.assertIsInstance(outcome, PredictionBatch)
        self.assertEqual(outcome.model_version, 1)

        info = manager.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.ACTIVE)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertIsNone(info.auto_promote_remaining_seconds)
        self.assertEqual(info.promotion_mode, "auto_24h")
        self.assertFalse(info.dataset_has_anomalies)
        self.assertEqual(info.training_anomaly_count, 0)
        self.assertEqual(info.feedback_count, 0)

        artifact = manager.list_artifacts(self.signature)[0]
        self.assertEqual(artifact.promotion_mode, "auto_24h")
        self.assertEqual(artifact.training_anomaly_count, 0)
        self.assertEqual(artifact.feedback_count, 0)
        payload = joblib.load(artifact.path)
        self.assertEqual(payload["format_version"], 4)
        self.assertFalse(payload["history_anomaly_mask"].any())
        self.assertEqual(payload["feedback_events"], [])
        self.assertEqual(payload["promotion_mode"], "auto_24h")
        self.assertEqual(payload["fit_mode"], "pure_normal")
        self.assertEqual(payload["model"].contamination, "auto")

    def test_auto_promotion_is_lazy_triggered_by_queries_and_startup(self) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:20])
        self.clock.advance(hours=24)

        # list_training_models 触发到期模型自动转正后，结果中不应再有该模型。
        self.assertEqual(manager.list_training_models(), ())
        self.assertIs(manager.get_model(self.signature).status, ModelStatus.ACTIVE)
        self.assertEqual(manager.get_model(self.signature).promotion_mode, "auto_24h")

        other = "自动转正重启设备"
        manager.process(other, self.normal[:20])
        self.clock.advance(hours=24)
        restarted = self.restart(manager)
        info = restarted.get_model(other)
        self.assertIs(info.status, ModelStatus.ACTIVE)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.promotion_mode, "auto_24h")

    def test_clean_training_fit_assumes_pure_normal_values(self) -> None:
        manager = self.manager()
        accepted = manager.observe(self.signature, self.normal[:80])
        self.assertFalse(accepted.dataset_has_anomalies)
        info = manager.get_model(self.signature)
        self.assertEqual(info.fit_mode, "pure_normal")
        self.assertEqual(info.training_anomaly_count, 0)

        manager.promote(self.signature)
        payload = joblib.load(self.artifact_path(manager, 1))
        self.assertEqual(payload["format_version"], 4)
        self.assertEqual(payload["fit_mode"], "pure_normal")
        self.assertEqual(payload["model"].contamination, "auto")
        self.assertFalse(payload["history_anomaly_mask"].any())
        self.assertEqual(payload["history"].shape, (80, 4))
        scores = -payload["model"].score_samples(payload["history"])
        expected = float(np.nextafter(np.max(scores), np.inf))
        self.assertAlmostEqual(payload["threshold"], expected, places=12)

        batch = manager.predict(self.signature, self.normal[:80])
        self.assertFalse(any(item.is_anomaly for item in batch.predictions))
        outlier = np.array([[15.0, 15.0, 15.0, 15.0]])
        probe = manager.predict(self.signature, outlier)
        self.assertTrue(probe.predictions[0].is_anomaly)

    def test_training_error_report_switches_fit_to_contains_anomalies_without_labels(
        self,
    ) -> None:
        manager = self.manager()
        accepted = manager.observe(self.signature, self.normal[:80])

        first = manager.declare_training_error(self.signature)
        self.assertIsInstance(first, TrainingAnomalyResult)
        self.assertTrue(first.reported)
        self.assertTrue(first.newly_reported)
        self.assertEqual(first.total_samples, 80)
        self.assertTrue(first.dataset_has_anomalies)
        self.assertEqual(first.fit_mode, "contains_anomalies")
        self.assertEqual(first.auto_promote_at, accepted.auto_promote_at)
        self.assertIsNone(first.sample_id)
        self.assertFalse(first.newly_labeled)
        self.assertEqual(first.training_anomaly_count, 0)

        duplicate = manager.declare_training_error(self.signature)
        self.assertTrue(duplicate.reported)
        self.assertFalse(duplicate.newly_reported)
        self.assertEqual(duplicate.total_samples, 80)

        # 旧的样本选择器参数不再参与任何标记或追加；即使原样回传也不改变样本集。
        ignored = manager.declare_training_error(
            self.signature,
            sample_id=accepted.sample_ids[5],
            features=np.array([[15.0, 15.0, 15.0, 15.0]]),
        )
        self.assertFalse(ignored.newly_reported)
        self.assertEqual(ignored.total_samples, 80)
        self.assertIsNone(ignored.sample_id)
        self.assertEqual(ignored.training_anomaly_count, 0)

        before = manager.get_model(self.signature)
        self.assertIs(before.status, ModelStatus.TRAINING)
        self.assertEqual(before.training_samples, 80)
        self.assertTrue(before.dataset_has_anomalies)
        self.assertEqual(before.training_anomaly_count, 0)
        self.assertEqual(before.fit_mode, "contains_anomalies")
        self.assertEqual(before.auto_promote_at, accepted.auto_promote_at)

        # 手动报错不暂停/重置 24h：到期照常自动转正，按“训练例含异常值”拟合。
        self.clock.advance(hours=24)
        info = manager.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.ACTIVE)
        self.assertEqual(info.promotion_mode, "auto_24h")
        self.assertEqual(info.active_version, 1)
        self.assertTrue(info.dataset_has_anomalies)
        self.assertEqual(info.training_anomaly_count, 0)
        self.assertEqual(info.fit_mode, "contains_anomalies")

        payload = joblib.load(self.artifact_path(manager, 1))
        self.assertEqual(payload["format_version"], 4)
        self.assertFalse(payload["history_anomaly_mask"].any())
        self.assertEqual(payload["history"].shape, (80, 4))
        self.assertEqual(payload["fit_mode"], "contains_anomalies")
        self.assertEqual(payload["model"].contamination, 0.05)
        scores = -payload["model"].score_samples(payload["history"])
        expected = float(
            np.quantile(scores, 1.0 - payload["contamination"], method="linear")
        )
        self.assertAlmostEqual(payload["threshold"], expected, places=12)
        self.assertEqual(payload["promotion_mode"], "auto_24h")

        probe = manager.predict(
            self.signature,
            np.vstack([self.normal[:80], [[15.0, 15.0, 15.0, 15.0]]]),
        )
        self.assertGreater(
            sum(1 for item in probe.predictions[:80] if item.is_anomaly), 0
        )
        self.assertTrue(probe.predictions[80].is_anomaly)
        self.assertEqual(manager.get_model(self.signature).feedback_count, 0)

    # ------------------------------------------------------------------
    # 前端反馈微调 / 阈值校正
    # ------------------------------------------------------------------
    def test_false_positive_raises_threshold_above_sample_score_and_persists(self) -> None:
        manager = self.make_active(report_error=True)
        initial = manager.predict(self.signature, self.normal)
        index = next(
            idx for idx, record in enumerate(initial.predictions) if record.is_anomaly
        )
        record = initial.predictions[index]
        self.assertIsNotNone(record.sample_id)
        before = manager.get_model(self.signature)

        result = manager.fine_tune(
            self.signature, "正常值报错", sample_id=record.sample_id
        )
        self.assertIsInstance(result, FineTuneResult)
        self.assertIs(result.feedback_type, FeedbackType.FALSE_POSITIVE)
        self.assertEqual(result.version, 2)
        self.assertEqual(result.previous_version, 1)
        self.assertEqual(result.sample_id, record.sample_id)
        self.assertAlmostEqual(result.old_threshold, before.threshold or 0.0)
        self.assertAlmostEqual(result.anomaly_score, record.anomaly_score)
        self.assertGreater(result.new_threshold, result.anomaly_score)
        self.assertTrue(result.applied)
        self.assertEqual(result.feedback_count, 1)
        self.assertTrue(result.dataset_has_anomalies)
        self.assertEqual(result.artifact_id, f"{self.signature}_v2")

        after = manager.predict(self.signature, self.normal[index : index + 1])
        self.assertEqual(after.model_version, 2)
        self.assertAlmostEqual(after.threshold, result.new_threshold)
        self.assertFalse(after.predictions[0].is_anomaly)

        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 2)
        self.assertEqual(info.feedback_count, 1)
        self.assertTrue(info.dataset_has_anomalies)
        v1_payload = joblib.load(self.artifact_path(manager, 1))
        self.assertEqual(v1_payload["feedback_events"], [])
        self.assertAlmostEqual(v1_payload["threshold"], result.old_threshold)
        self.assertEqual(
            [(a.version, a.feedback_count) for a in manager.list_artifacts(self.signature)],
            [(1, 0), (2, 1)],
        )

        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.active_version, 2)
        self.assertEqual(info.feedback_count, 1)
        self.assertAlmostEqual(info.threshold or 0.0, result.new_threshold)
        self.assertAlmostEqual(
            restarted.predict(self.signature, self.normal[index : index + 1]).threshold,
            result.new_threshold,
        )

    def test_false_negative_lowers_threshold_to_score_without_marking_training_dataset(
        self,
    ) -> None:
        manager = self.make_active()
        initial = manager.predict(self.signature, self.normal)
        index = next(
            idx
            for idx, record in enumerate(initial.predictions)
            if not record.is_anomaly
        )
        record = initial.predictions[index]
        self.assertIsNotNone(record.sample_id)

        result = manager.fine_tune(
            self.signature, FeedbackType.FALSE_NEGATIVE, sample_id=record.sample_id
        )
        self.assertIs(result.feedback_type, FeedbackType.FALSE_NEGATIVE)
        self.assertEqual(result.version, 2)
        self.assertAlmostEqual(result.new_threshold, result.anomaly_score, places=15)
        self.assertLess(result.new_threshold, result.old_threshold)
        self.assertTrue(result.applied)
        self.assertEqual(result.feedback_count, 1)
        self.assertFalse(result.dataset_has_anomalies)

        after = manager.predict(self.signature, self.normal[index : index + 1])
        self.assertEqual(after.model_version, 2)
        self.assertTrue(after.predictions[0].is_anomaly)
        info = manager.get_model(self.signature)
        self.assertFalse(info.dataset_has_anomalies)
        self.assertEqual(info.training_anomaly_count, 0)
        self.assertEqual(info.feedback_count, 1)
        payload = joblib.load(self.artifact_path(manager, 2))
        self.assertEqual(len(payload["feedback_events"]), 1)
        self.assertEqual(
            payload["feedback_events"][0]["feedback_type"], "false_negative"
        )

    def test_raw_feature_feedback_and_training_sample_ids_after_promotion(self) -> None:
        manager = self.make_active(report_error=True)
        initial = manager.predict(self.signature, self.normal)
        index = next(
            idx for idx, record in enumerate(initial.predictions) if record.is_anomaly
        )
        vector = self.normal[index].copy()
        raw_result = manager.fine_tune(
            self.signature, "false_positive", features=vector
        )
        self.assertIsNone(raw_result.sample_id)
        self.assertGreater(raw_result.new_threshold, raw_result.anomaly_score)
        self.assertEqual(raw_result.version, 2)

        after = manager.predict(self.signature, vector.reshape(1, -1))
        prediction_id = after.predictions[0].sample_id
        both = manager.fine_tune(
            self.signature,
            "异常漏报",
            sample_id=prediction_id,
            features=vector,
        )
        self.assertEqual(both.version, 3)
        self.assertEqual(both.sample_id, prediction_id)
        self.assertTrue(both.applied)
        before_error = manager.get_model(self.signature)
        with self.assertRaises(FeedbackRequestError):
            manager.fine_tune(
                self.signature,
                "false_positive",
                sample_id=prediction_id,
                features=vector + 1.0,
            )
        self.assertEqual(manager.get_model(self.signature).active_version, 3)
        self.assertEqual(manager.get_model(self.signature).next_version, 4)
        self.assertEqual(manager.get_model(self.signature).feedback_count, 2)
        self.assertEqual(before_error.feedback_count, 2)

        # 训练期回执中的 sample_id 在转正后仍可用于反馈（对应成果 history 行）。
        # 上一个 manager 仍占用原路径：使用独立临时根专测训练样本 ID。
        other_root = Path(self._temporary.name) / "trainer_store"
        trainer = ModelManager(other_root, clock=self.clock)
        self.addCleanup(trainer.close)
        accepted = trainer.process(self.signature, self.normal)
        trainer.promote(self.signature)
        training_id = accepted.sample_ids[0]
        res = trainer.fine_tune(
            self.signature, "异常漏报", sample_id=training_id
        )
        self.assertEqual(res.version, 2)
        self.assertEqual(res.sample_id, training_id)
        self.assertFalse(res.dataset_has_anomalies)
        v1_path = next(
            item.path
            for item in trainer.list_artifacts(self.signature)
            if item.version == 1
        )
        payload = joblib.load(v1_path)
        expected_score = float(
            -payload["model"].score_samples(self.normal[:1])[0]
        )
        self.assertAlmostEqual(res.anomaly_score, expected_score, places=12)
        self.assertLessEqual(res.new_threshold, expected_score + 1e-15)

    def test_conflicting_feedback_latest_wins_and_readapt_and_fallback_keep_snapshots(self) -> None:
        manager = self.make_active(report_error=True)
        initial = manager.predict(self.signature, self.normal)
        high_index = next(
            idx for idx, record in enumerate(initial.predictions) if record.is_anomaly
        )
        low_index = next(
            idx
            for idx, record in enumerate(initial.predictions)
            if not record.is_anomaly
        )
        high = initial.predictions[high_index]
        low = initial.predictions[low_index]
        self.assertGreater(high.anomaly_score, low.anomaly_score)

        v2 = manager.fine_tune(
            self.signature, "正常值报错", sample_id=high.sample_id
        )
        self.assertGreater(v2.new_threshold, high.anomaly_score)
        v3 = manager.fine_tune(
            self.signature, "异常漏报", sample_id=low.sample_id
        )
        self.assertLessEqual(v3.new_threshold, low.anomaly_score + 1e-15)
        self.assertGreater(high.anomaly_score, v3.new_threshold)
        probe = manager.predict(
            self.signature,
            np.vstack([self.normal[high_index], self.normal[low_index]]),
        )
        self.assertTrue(probe.predictions[0].is_anomaly)  # 后来的漏报约束覆盖先前假阳性
        self.assertTrue(probe.predictions[1].is_anomaly)

        v4 = manager.readapt(self.signature)
        self.assertEqual(v4.version, 4)
        # 运行时预测的 160 + 2 条样本已进入训练集；重训后反馈事件按新森林重评分。
        v4_payload = joblib.load(self.artifact_path(manager, 4))
        self.assertEqual(v4_payload["training_samples"], 322)
        self.assertEqual(len(v4_payload["feedback_events"]), 2)
        for event in v4_payload["feedback_events"]:
            rescored = float(
                -v4_payload["model"].score_samples(
                    event["features"].reshape(1, -1)
                )[0]
            )
            self.assertAlmostEqual(event["anomaly_score"], rescored, places=12)
        expected = float(
            np.quantile(
                -v4_payload["model"].score_samples(v4_payload["history"]),
                1.0 - v4_payload["contamination"],
                method="linear",
            )
        )
        for event in v4_payload["feedback_events"]:
            event_score = float(event["anomaly_score"])
            if event["feedback_type"] == "false_negative":
                expected = min(expected, event_score)
            else:
                expected = max(expected, float(np.nextafter(event_score, np.inf)))
        self.assertAlmostEqual(v4.threshold, expected, places=12)
        self.assertEqual(manager.get_model(self.signature).feedback_count, 2)
        self.assertEqual(
            [(a.version, a.feedback_count) for a in manager.list_artifacts(self.signature)],
            [(1, 0), (2, 1), (3, 2), (4, 2)],
        )

        fallback = manager.fallback(self.signature, 2)
        self.assertEqual(fallback.version, 2)
        self.assertAlmostEqual(fallback.threshold, v2.new_threshold, places=15)
        info = manager.get_model(self.signature)
        self.assertEqual(info.feedback_count, 1)
        self.assertTrue(info.dataset_has_anomalies)
        self.assertFalse(
            manager.predict(
                self.signature, self.normal[high_index : high_index + 1]
            ).predictions[0].is_anomaly
        )

        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.active_version, 2)
        self.assertEqual(info.feedback_count, 1)
        self.assertAlmostEqual(info.threshold or 0.0, v2.new_threshold, places=15)

    def test_fine_tune_validation_and_registry_failure_rollback(self) -> None:
        manager = self.make_active()
        other = "另一训练中设备"
        manager.process(other, self.normal[:2])
        before = manager.get_model(self.signature)

        with self.assertRaises(InvalidFeedbackTypeError):
            manager.fine_tune(self.signature, "bad-kind", features=self.normal[0])
        with self.assertRaises(ModelNotActiveError):
            manager.fine_tune(other, "异常漏报", features=self.normal[0])
        with self.assertRaises(ModelNotTrainingError):
            manager.declare_training_error(self.signature, features=self.normal[0])
        with self.assertRaises(ModelNotFoundError):
            manager.declare_training_error(
                "从未登记的设备", features=self.normal[0]
            )
        with self.assertRaises(FeedbackRequestError):
            manager.fine_tune(self.signature, "false_positive")
        with self.assertRaises(FeedbackRequestError):
            manager.fine_tune(self.signature, "false_positive", features=self.normal[:2])
        with self.assertRaises(UnknownSampleError):
            manager.fine_tune(
                self.signature, "false_positive", sample_id="pred:missing:1"
            )
        with self.assertRaises(InvalidFeatureError):
            manager.fine_tune(
                self.signature, "false_positive", features=np.ones(3)
            )
        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, before.active_version)
        self.assertEqual(info.next_version, before.next_version)
        self.assertEqual(info.feedback_count, 0)

        prediction = manager.predict(self.signature, self.normal[:1])
        sample_id = prediction.predictions[0].sample_id
        self.assertIsNotNone(sample_id)
        with self.assertRaises(FeedbackRequestError):
            manager.fine_tune(
                self.signature,
                "false_positive",
                sample_id=sample_id,
                features=np.ones(3),
            )
        self.assertEqual(manager.get_model(self.signature).feedback_count, 0)
        with patch.object(
            manager, "_write_registry", side_effect=StorageError("disk full")
        ):
            with self.assertRaises(StorageError):
                manager.fine_tune(
                    self.signature, "false_positive", sample_id=sample_id
                )
        info = manager.get_model(self.signature)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertEqual(info.threshold, before.threshold)
        self.assertEqual(info.feedback_count, 0)
        retried = manager.fine_tune(
            self.signature, "false_positive", sample_id=sample_id
        )
        self.assertEqual(retried.version, 2)
        self.assertEqual(info.available_versions, (1,))
        self.assertEqual(manager.get_model(self.signature).available_versions, (1, 2))

    def test_feedback_sample_table_keeps_current_batch_then_applies_capacity(self) -> None:
        self.assertEqual(DEFAULT_FEEDBACK_CAPACITY, 512)
        manager = self.manager(feedback_capacity=3)
        self.make_active(manager)
        batch = manager.predict(self.signature, self.normal[:5])
        ids = [item.sample_id for item in batch.predictions]
        self.assertTrue(batch.feedback_available)
        self.assertEqual(len(ids), 5)
        self.assertTrue(all(ids))
        store_path = next((self.root / "feedback").glob("*.joblib"))
        stored = joblib.load(store_path)
        self.assertEqual(stored["next_seq"], 6)
        self.assertTrue(isinstance(stored["generation"], str) and stored["generation"])
        self.assertIn(stored["generation"], ids[0])
        # 当前批 5 行超过配置容量 3：同批所有回执仍必须可立即反馈。
        self.assertEqual([item["sample_id"] for item in stored["records"]], ids)
        first = batch.predictions[0]
        first_kind = "false_positive" if first.is_anomaly else "false_negative"
        immediate = manager.fine_tune(
            self.signature, first_kind, sample_id=ids[0]
        )
        self.assertEqual(immediate.version, 2)

        # 下一批只有 1 行；此时裁剪回容量 3，保留最后 3 条。
        follow = manager.predict(self.signature, self.normal[5:6])
        new_id = follow.predictions[0].sample_id
        self.assertTrue(follow.feedback_available)
        stored = joblib.load(store_path)
        self.assertEqual(stored["next_seq"], 7)
        self.assertEqual(
            [item["sample_id"] for item in stored["records"]],
            [ids[3], ids[4], new_id],
        )
        for stale in ids[:3]:
            with self.assertRaises(UnknownSampleError):
                manager.fine_tune(
                    self.signature, "false_positive", sample_id=stale
                )
        self.assertEqual(manager.get_model(self.signature).active_version, 2)

        restarted = self.restart(manager, feedback_capacity=3)
        with self.assertRaises(UnknownSampleError):
            restarted.fine_tune(
                self.signature, "false_positive", sample_id=ids[1]
            )
        last = batch.predictions[4]
        kind = "false_positive" if last.is_anomaly else "false_negative"
        result = restarted.fine_tune(self.signature, kind, sample_id=ids[-1])
        self.assertEqual(result.version, 3)
        self.assertEqual(result.sample_id, ids[-1])

    def test_deleting_feedback_store_never_reuses_old_sample_ids(self) -> None:
        manager = self.manager(feedback_capacity=4)
        self.make_active(manager)
        first = manager.predict(self.signature, self.normal[:1])
        old_id = first.predictions[0].sample_id
        self.assertIsNotNone(old_id)
        store_path = next((self.root / "feedback").glob("*.joblib"))
        old_generation = joblib.load(store_path)["generation"]
        manager.close()
        store_path.unlink()

        # 删除辅助查找表并重启：新表必须有新 generation，旧 ID 绝不复用。
        restarted = self.manager(feedback_capacity=4)
        second = restarted.predict(self.signature, self.normal[1:2])
        new_id = second.predictions[0].sample_id
        self.assertNotEqual(old_id, new_id)
        new_store = joblib.load(store_path)
        self.assertNotEqual(new_store["generation"], old_generation)
        self.assertIn(new_store["generation"], new_id)
        with self.assertRaises(UnknownSampleError):
            restarted.fine_tune(
                self.signature, "false_positive", sample_id=old_id
            )
        self.assertEqual(restarted.get_model(self.signature).active_version, 1)
        kind = "false_positive" if second.predictions[0].is_anomaly else "false_negative"
        result = restarted.fine_tune(self.signature, kind, sample_id=new_id)
        self.assertEqual(result.version, 2)

    def test_corrupt_feedback_store_degrades_prediction_without_blocking_core_result(self) -> None:
        manager = self.manager()
        accepted = manager.process(self.signature, self.normal)
        training_id = accepted.sample_ids[0]
        manager.promote(self.signature)
        first = manager.predict(self.signature, self.normal[:1])
        old_id = first.predictions[0].sample_id
        self.assertIsNotNone(old_id)
        store_path = next((self.root / "feedback").glob("*.joblib"))
        corrupt = joblib.load(store_path)
        corrupt["records"] = "broken"
        joblib.dump(corrupt, store_path)

        restarted = self.restart(manager)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            predicted = restarted.predict(self.signature, self.normal[:2])
            processed = restarted.process(self.signature, self.normal[:1])
        self.assertIsInstance(predicted, PredictionBatch)
        self.assertIsInstance(processed, PredictionBatch)
        self.assertFalse(predicted.feedback_available)
        self.assertFalse(processed.feedback_available)
        self.assertTrue(all(item.sample_id is None for item in predicted.predictions))
        self.assertIsNone(processed.predictions[0].sample_id)
        self.assertTrue(all(np.isfinite(item.anomaly_score) for item in predicted.predictions))
        self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))

        with self.assertRaises(FeedbackStoreError):
            restarted.fine_tune(
                self.signature, "false_positive", sample_id=old_id
            )
        # 训练样本 ID 查成果 history，不依赖损坏的辅助查找表；仍能完成真实阈值校正。
        labelled = restarted.fine_tune(
            self.signature, "false_positive", sample_id=training_id
        )
        self.assertEqual(labelled.version, 2)
        self.assertEqual(labelled.new_threshold, max(
            labelled.old_threshold,
            float(np.nextafter(labelled.anomaly_score, np.inf)),
        ))
        # 直接传 features 同样不依赖该表。
        raw = restarted.fine_tune(
            self.signature, "false_positive", features=self.normal[0]
        )
        self.assertEqual(raw.version, 3)

    def test_redundant_feedback_still_versions_and_readapt_replays_constraints(self) -> None:
        manager = self.make_active(report_error=True)
        initial = manager.predict(self.signature, self.normal)
        high_index = next(i for i, r in enumerate(initial.predictions) if r.is_anomaly)
        low_index = next(i for i, r in enumerate(initial.predictions) if not r.is_anomaly)
        high = initial.predictions[high_index]
        low = initial.predictions[low_index]

        # 对一个本来就判正常的样本再次报“正常值报错”：无阈值变化，但仍生成版本。
        noop = manager.fine_tune(
            self.signature, "false_positive", sample_id=low.sample_id
        )
        self.assertFalse(noop.applied)
        self.assertEqual(noop.old_threshold, noop.new_threshold)
        self.assertEqual(noop.version, 2)
        self.assertEqual(noop.feedback_count, 1)

        raised = manager.fine_tune(
            self.signature, "false_positive", sample_id=high.sample_id
        )
        self.assertTrue(raised.applied)
        self.assertEqual(raised.version, 3)
        self.assertEqual(raised.feedback_count, 2)
        # 以新污染率再适应：重算 c=0.2 的基线后仍重放两条反馈约束。
        readapted = manager.readapt(self.signature, contamination=0.2)
        self.assertEqual(readapted.version, 4)
        payload = joblib.load(self.artifact_path(manager, 4))
        self.assertAlmostEqual(payload["contamination"], 0.2)
        scores = -payload["model"].score_samples(payload["history"])
        expected = float(np.quantile(scores, 1.0 - 0.2, method="linear"))
        for event in payload["feedback_events"]:
            event_score = float(event["anomaly_score"])
            if event["feedback_type"] == "false_negative":
                expected = min(expected, event_score)
            else:
                expected = max(expected, float(np.nextafter(event_score, np.inf)))
        self.assertAlmostEqual(payload["threshold"], expected, places=12)
        self.assertGreater(payload["threshold"], high.anomaly_score)
        self.assertFalse(
            manager.predict(
                self.signature, self.normal[high_index : high_index + 1]
            ).predictions[0].is_anomaly
        )

    def test_legacy_v1_registry_and_artifact_still_load_and_can_readapt(self) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:20])
        manager.promote(self.signature)
        artifact_path = self.artifact_path(manager, 1)
        manager.close()

        raw_payload = joblib.load(artifact_path)
        raw_payload["format_version"] = 1
        for key in ("history_anomaly_mask", "feedback_events", "promotion_mode"):
            raw_payload.pop(key, None)
        joblib.dump(raw_payload, artifact_path)
        registry_path = self.root / "registry.json"
        document = json.loads(registry_path.read_text(encoding="utf-8"))
        document["schema_version"] = 1
        for key in (
            "training_anomaly_indices",
            "dataset_has_anomalies",
            "auto_promote_at",
        ):
            document["models"][0].pop(key, None)
        registry_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        legacy = self.manager()
        info = legacy.get_model(self.signature)
        self.assertIs(info.status, ModelStatus.ACTIVE)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.feedback_count, 0)
        self.assertEqual(info.training_anomaly_count, 0)
        self.assertEqual(info.promotion_mode, "legacy")
        self.assertFalse(info.dataset_has_anomalies)
        created = datetime.fromisoformat(info.created_at)
        self.assertEqual(
            info.auto_promote_at,
            (created + timedelta(seconds=AUTO_PROMOTE_AFTER_SECONDS)).isoformat(
                timespec="microseconds"
            ),
        )
        self.assertEqual(legacy.list_artifacts(self.signature)[0].promotion_mode, "legacy")
        readapted = legacy.readapt(self.signature)
        self.assertEqual(readapted.version, 2)
        self.assertEqual(legacy.get_model(self.signature).promotion_mode, "manual")
        self.assertEqual(legacy.get_model(self.signature).feedback_count, 0)
        new_payload = joblib.load(self.artifact_path(legacy, 2))
        self.assertEqual(new_payload["format_version"], 4)
        self.assertFalse(new_payload["history_anomaly_mask"].any())
        self.assertEqual(new_payload["fit_mode"], "contains_anomalies")

    def test_schema2_sample_indices_and_format2_mask_migrate_to_model_level_flag(
        self,
    ) -> None:
        manager = self.manager()
        manager.process(self.signature, self.normal[:20])
        manager.promote(self.signature)
        artifact_path = self.artifact_path(manager, 1)
        manager.close()

        # 旧 format 2 带有逐样本掩码：加载时只折算为模型级含异常假设，掩码归零。
        raw_payload = joblib.load(artifact_path)
        raw_payload["format_version"] = 2
        raw_payload.pop("fit_mode", None)
        mask = np.zeros((20,), dtype=bool)
        mask[3] = True
        raw_payload["history_anomaly_mask"] = mask
        joblib.dump(raw_payload, artifact_path)

        # 旧 schema 2 训练条目带逐样本异常下标：折算为 dataset_has_anomalies。
        registry_path = self.root / "registry.json"
        document = json.loads(registry_path.read_text(encoding="utf-8"))
        document["schema_version"] = 2
        document["models"][0]["dataset_has_anomalies"] = True
        document["models"][0]["training_anomaly_indices"] = [3]
        registry_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        legacy = self.manager()
        info = legacy.get_model(self.signature)
        self.assertEqual(info.fit_mode, "contains_anomalies")
        self.assertTrue(info.dataset_has_anomalies)
        self.assertEqual(info.training_anomaly_count, 0)
        readapted = legacy.readapt(self.signature)
        self.assertEqual(readapted.version, 2)
        payload = joblib.load(self.artifact_path(legacy, 2))
        self.assertEqual(payload["format_version"], 4)
        self.assertEqual(payload["fit_mode"], "contains_anomalies")
        self.assertFalse(payload["history_anomaly_mask"].any())
        persisted = json.loads(registry_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["schema_version"], 4)
        self.assertNotIn("training_anomaly_indices", persisted["models"][0])

    # ------------------------------------------------------------------
    # 运行时样本进入滑动训练集 / readapt 重新训练
    # ------------------------------------------------------------------
    def test_runtime_samples_persist_and_readapt_retrains_after_restart(self) -> None:
        manager = self.make_active()
        runtime = self.rng.normal(loc=2.0, scale=0.3, size=(30, 4))
        batch = manager.predict(self.signature, runtime)
        self.assertTrue(batch.training_saved)
        dataset_files = list((self.root / "datasets").glob("*.npz"))
        self.assertEqual(len(dataset_files), 1)
        with np.load(dataset_files[0], allow_pickle=False) as archive:
            self.assertEqual(archive["samples"].shape, (190, 4))
            self.assertEqual(int(archive["base_index"]), 0)

        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_capacity, 4096)
        self.assertEqual(info.dataset_samples, 190)
        self.assertEqual(info.dataset_evicted, 0)
        self.assertEqual(info.pending_training_samples, 30)

        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.dataset_samples, 190)
        self.assertEqual(info.dataset_evicted, 0)
        self.assertEqual(info.pending_training_samples, 30)
        # 重启不会因为训练集持久化而自动重训。
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.next_version, 2)

        v2 = restarted.readapt(self.signature)
        self.assertEqual(v2.version, 2)
        payload = joblib.load(self.artifact_path(restarted, 2))
        self.assertEqual(payload["format_version"], 4)
        self.assertEqual(payload["training_samples"], 190)
        self.assertEqual(payload["history_base_index"], 0)
        np.testing.assert_allclose(payload["history"][:160], self.normal)
        np.testing.assert_allclose(payload["history"][160:], runtime)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.dataset_samples, 190)
        self.assertEqual(info.pending_training_samples, 0)

    def test_dataset_capacity_bounds_runtime_dataset_and_preserves_sample_indices(
        self,
    ) -> None:
        manager = self.manager(
            config=ModelConfig(dataset_capacity=10, random_state=7)
        )
        receipt = manager.observe(self.signature, self.normal[:8])
        manager.promote(self.signature)
        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_capacity, 10)
        self.assertEqual(info.dataset_samples, 8)
        self.assertEqual(info.dataset_evicted, 0)

        manager.predict(self.signature, self.normal[8:13])
        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_samples, 10)
        self.assertEqual(info.dataset_evicted, 3)
        self.assertEqual(info.pending_training_samples, 5)
        # 最旧的 3 条（id 0..2）被淘汰，id 3 仍在窗口内。
        with self.assertRaises(UnknownSampleError):
            manager.fine_tune(
                self.signature, "false_positive", sample_id=receipt.sample_ids[2]
            )

        v2 = manager.readapt(self.signature)
        self.assertEqual(v2.version, 2)
        payload = joblib.load(self.artifact_path(manager, 2))
        self.assertEqual(payload["training_samples"], 10)
        self.assertEqual(payload["history_base_index"], 3)
        np.testing.assert_allclose(payload["history"], self.normal[3:13])
        with self.assertRaises(UnknownSampleError):
            manager.fine_tune(
                self.signature, "false_positive", sample_id=receipt.sample_ids[2]
            )
        kept = manager.fine_tune(
            self.signature, "false_positive", sample_id=receipt.sample_ids[7]
        )
        self.assertEqual(kept.version, 3)

        manager.predict(self.signature, self.normal[13:17])
        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_samples, 10)
        self.assertEqual(info.dataset_evicted, 7)
        self.assertEqual(info.pending_training_samples, 4)
        v4 = manager.readapt(self.signature)
        self.assertEqual(v4.version, 4)
        payload = joblib.load(self.artifact_path(manager, 4))
        self.assertEqual(payload["training_samples"], 10)
        self.assertEqual(payload["history_base_index"], 7)
        np.testing.assert_allclose(payload["history"], self.normal[7:17])

    def test_training_phase_capacity_persists_base_index_across_restart(self) -> None:
        manager = self.manager(
            config=ModelConfig(dataset_capacity=6, random_state=7)
        )
        first = manager.observe(self.signature, self.normal[:4])
        second = manager.observe(self.signature, self.normal[4:8])
        self.assertEqual(
            second.sample_ids,
            tuple(
                f"train:{second.sample_ids[0].split(':')[1]}:{index}"
                for index in range(4, 8)
            ),
        )
        info = manager.get_model(self.signature)
        self.assertEqual(info.training_samples, 6)
        self.assertEqual(info.dataset_samples, 6)
        self.assertEqual(info.dataset_evicted, 2)

        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.training_samples, 6)
        self.assertEqual(info.dataset_evicted, 2)
        third = restarted.observe(self.signature, self.normal[8:9])
        self.assertTrue(third.sample_ids[0].endswith(":8"))
        info = restarted.get_model(self.signature)
        self.assertEqual(info.training_samples, 6)
        self.assertEqual(info.dataset_evicted, 3)

        restarted.promote(self.signature)
        payload = joblib.load(self.artifact_path(restarted, 1))
        self.assertEqual(payload["training_samples"], 6)
        self.assertEqual(payload["history_base_index"], 3)
        np.testing.assert_allclose(payload["history"], self.normal[3:9])
        with self.assertRaises(UnknownSampleError):
            restarted.fine_tune(
                self.signature, "false_positive", sample_id=first.sample_ids[0]
            )
        kept = restarted.fine_tune(
            self.signature, "false_positive", sample_id=third.sample_ids[0]
        )
        self.assertEqual(kept.version, 2)

    def test_failed_append_after_capacity_trim_keeps_old_training_buffer(self) -> None:
        manager = self.manager(
            config=ModelConfig(dataset_capacity=6, random_state=7)
        )
        manager.observe(self.signature, self.normal[:4])
        old_file = next((self.root / "training").glob("*.npy"))
        with patch.object(
            manager, "_write_registry", side_effect=StorageError("disk full")
        ):
            with self.assertRaises(StorageError):
                manager.observe(self.signature, self.normal[4:8])
        info = manager.get_model(self.signature)
        self.assertEqual(info.training_samples, 4)
        self.assertEqual(info.dataset_evicted, 0)
        self.assertEqual(
            [path.name for path in (self.root / "training").glob("*.npy")],
            [old_file.name],
        )

        restarted = self.restart(manager)
        info = restarted.get_model(self.signature)
        self.assertEqual(info.training_samples, 4)
        self.assertEqual(info.dataset_evicted, 0)
        accepted = restarted.observe(self.signature, self.normal[4:8])
        self.assertEqual(accepted.total_samples, 6)
        self.assertEqual(restarted.get_model(self.signature).dataset_evicted, 2)
        restarted.promote(self.signature)
        payload = joblib.load(self.artifact_path(restarted, 1))
        np.testing.assert_allclose(payload["history"], self.normal[2:8])
        self.assertEqual(payload["history_base_index"], 2)

    def test_fallback_restores_training_dataset_snapshot_before_readapt(self) -> None:
        manager = self.make_active()
        v1_threshold = manager.get_model(self.signature).threshold
        runtime = self.rng.normal(loc=2.0, scale=0.3, size=(12, 4))
        manager.predict(self.signature, runtime)
        v2 = manager.readapt(self.signature)
        self.assertEqual(v2.version, 2)
        self.assertEqual(
            joblib.load(self.artifact_path(manager, 2))["training_samples"], 172
        )

        manager.fallback(self.signature, 1)
        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_samples, 160)
        self.assertEqual(info.dataset_evicted, 0)
        self.assertEqual(info.pending_training_samples, 0)
        v3 = manager.readapt(self.signature)
        self.assertEqual(v3.version, 3)
        payload = joblib.load(self.artifact_path(manager, 3))
        self.assertEqual(payload["training_samples"], 160)
        self.assertEqual(payload["history_base_index"], 0)
        # 同配置、同数据、同随机种子的重训得到与 v1 相同的阈值。
        self.assertAlmostEqual(v3.threshold, v1_threshold or 0.0, places=12)

    def test_corrupt_dataset_file_falls_back_to_active_artifact_history(self) -> None:
        manager = self.make_active()
        manager.predict(self.signature, self.rng.normal(size=(5, 4)))
        dataset_path = next((self.root / "datasets").glob("*.npz"))
        self.assertEqual(manager.get_model(self.signature).dataset_samples, 165)
        manager.close()
        dataset_path.write_bytes(b"not a valid npz file")

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            restarted = self.manager()
        self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))
        info = restarted.get_model(self.signature)
        self.assertEqual(info.active_version, 1)
        self.assertEqual(info.dataset_samples, 160)
        self.assertEqual(info.pending_training_samples, 0)
        v2 = restarted.readapt(self.signature)
        self.assertEqual(v2.version, 2)
        self.assertEqual(
            joblib.load(self.artifact_path(restarted, 2))["training_samples"], 160
        )

    def test_prediction_survives_dataset_write_failure_with_flag(self) -> None:
        manager = self.make_active()
        with patch.object(
            manager,
            "_write_dataset_locked",
            side_effect=OSError("disk full"),
        ):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                batch = manager.predict(self.signature, self.normal[:3])
        self.assertIsInstance(batch, PredictionBatch)
        self.assertFalse(batch.training_saved)
        self.assertEqual(batch.sample_count, 3)
        self.assertTrue(all(np.isfinite(item.anomaly_score) for item in batch.predictions))
        self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))
        info = manager.get_model(self.signature)
        self.assertEqual(info.dataset_samples, 160)
        self.assertEqual(info.pending_training_samples, 0)

        retried = manager.predict(self.signature, self.normal[:1])
        self.assertTrue(retried.training_saved)
        self.assertEqual(manager.get_model(self.signature).dataset_samples, 161)

    def test_readapt_rescores_legacy_feedback_events_without_features(self) -> None:
        manager = self.make_active(report_error=True)
        batch = manager.predict(self.signature, self.normal[:2])
        record = batch.predictions[0]
        kind = "false_positive" if record.is_anomaly else "false_negative"
        manager.fine_tune(self.signature, kind, sample_id=record.sample_id)
        v2_path = self.artifact_path(manager, 2)
        manager.close()

        raw_payload = joblib.load(v2_path)
        self.assertIn("features", raw_payload["feedback_events"][0])
        raw_payload["feedback_events"][0].pop("features")
        joblib.dump(raw_payload, v2_path)

        restarted = self.manager()
        v3 = restarted.readapt(self.signature)
        self.assertEqual(v3.version, 3)
        payload = joblib.load(self.artifact_path(restarted, 3))
        event = payload["feedback_events"][0]
        self.assertIn("features", event)
        rescored = float(
            -payload["model"].score_samples(event["features"].reshape(1, -1))[0]
        )
        self.assertAlmostEqual(event["anomaly_score"], rescored, places=12)


if __name__ == "__main__":
    unittest.main()
