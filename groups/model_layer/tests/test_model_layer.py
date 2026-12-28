from __future__ import annotations

import json
import sys
import tempfile
import unittest
import warnings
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
    ArtifactLoadError,
    InsufficientTrainingDataError,
    InvalidConfigError,
    InvalidContaminationError,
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
)


class ModelManagerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="model-layer-test-")
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name) / "model_store"
        self.signature = "离心机-达康D80"
        self.rng = np.random.default_rng(2026)
        self.normal = self.rng.normal(size=(160, 4))

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def manager(self, **kwargs: object) -> ModelManager:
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

    def make_active(self, manager: ModelManager | None = None) -> ModelManager:
        if manager is None:
            manager = self.manager()
        manager.process(self.signature, self.normal)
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
        expected_threshold = float(
            np.quantile(expected_scores, 1.0 - 0.05, method="linear")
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
        # 默认 5% 污染率下，样本内会被分位点标记出的异常数量应大于 0 且远小于全量。
        self.assertGreater(int(flags.sum()), 0)
        self.assertLess(int(flags.sum()), 160)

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
    def test_readapt_recomputes_threshold_only_and_increments_versions(self) -> None:
        manager = self.make_active()
        v1_path = self.artifact_path(manager, 1)
        v1_bytes = v1_path.read_bytes()
        v1_payload = joblib.load(v1_path)

        # 用 spy 替换 fit：只要再适应尝试重新拟合森林，测试就会失败。
        # 这比“用相同 seed 重训后的分数相近”更强，因为同 seed 重训可能得到
        # 一模一样的树，单靠分数无法证明没有重训。
        with patch.object(
            IsolationForest,
            "fit",
            side_effect=AssertionError("readapt() 不允许重新拟合孤立森林"),
        ):
            second = manager.readapt(self.signature)
            third = manager.readapt(self.signature, contamination=0.2)

        self.assertEqual(second.version, 2)
        self.assertEqual(second.previous_version, 1)
        self.assertIsNone(second.requested_version)
        self.assertEqual(second.artifact_id, f"{self.signature}_v2")
        self.assertAlmostEqual(second.threshold, v1_payload["threshold"], places=12)
        self.assertAlmostEqual(second.contamination, 0.05)
        self.assertEqual(v1_path.read_bytes(), v1_bytes)

        v2_payload = joblib.load(self.artifact_path(manager, 2))
        # 校准历史与分裂森林保持原样；只重新计算阈值并保存新成果。
        np.testing.assert_allclose(v2_payload["history"], v1_payload["history"])
        np.testing.assert_allclose(
            -v2_payload["model"].score_samples(v1_payload["history"]),
            -v1_payload["model"].score_samples(v1_payload["history"]),
        )
        for tree_after, tree_before in zip(
            v2_payload["model"].estimators_, v1_payload["model"].estimators_
        ):
            np.testing.assert_array_equal(
                tree_after.tree_.threshold, tree_before.tree_.threshold
            )
            np.testing.assert_array_equal(
                tree_after.tree_.children_left, tree_before.tree_.children_left
            )
            np.testing.assert_array_equal(
                tree_after.tree_.children_right, tree_before.tree_.children_right
            )

        self.assertEqual(third.version, 3)
        self.assertEqual(third.previous_version, 2)
        self.assertAlmostEqual(third.contamination, 0.2)
        # 污染率越高，分位点越低（阈值下降）。
        self.assertLess(third.threshold, second.threshold)
        self.assertEqual(manager.get_model(self.signature).active_version, 3)
        self.assertEqual(manager.get_model(self.signature).next_version, 4)
        self.assertAlmostEqual(
            manager.get_model(self.signature).contamination or 0.0, 0.2
        )
        v2_again = joblib.load(self.artifact_path(manager, 2))
        self.assertAlmostEqual(v2_again["contamination"], 0.05)

        # 不传参数时沿用当前激活成果的 contamination。
        with patch.object(
            IsolationForest,
            "fit",
            side_effect=AssertionError("readapt() 不允许重新拟合孤立森林"),
        ):
            fourth = manager.readapt(self.signature)
        self.assertEqual(fourth.version, 4)
        self.assertAlmostEqual(fourth.contamination, 0.2)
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
        with self.assertRaises(InvalidConfigError):
            ModelConfig(n_estimators=0)
        with self.assertRaises(InvalidConfigError):
            ModelConfig(n_estimators=True)
        with self.assertRaises(InvalidContaminationError):
            ModelConfig(contamination=0.6)
        with self.assertRaises(InvalidConfigError):
            ModelConfig(random_state=-1)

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

        # 回退到旧成果后再适应：以旧成果的森林和历史为准，但继续使用更大的独立版本号。
        after_fallback_readapt = restarted.readapt(self.signature)
        self.assertEqual(after_fallback_readapt.version, 4)
        self.assertEqual(after_fallback_readapt.previous_version, 1)
        self.assertAlmostEqual(after_fallback_readapt.contamination, 0.05)
        self.assertAlmostEqual(
            after_fallback_readapt.threshold, v1_threshold, places=12
        )
        self.assertEqual(restarted.get_model(self.signature).next_version, 5)
        self.assertGreater(after_fallback_readapt.threshold, v3.threshold)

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
        self.assertEqual(document["schema_version"], 1)
        entry = document["models"][0]
        self.assertEqual(entry["status"], "active")
        self.assertEqual(entry["next_version"], 2)
        self.assertEqual(entry["active_version"], 1)
        self.assertEqual(entry["training_samples"], 0)
        self.assertEqual(entry["committed_versions"], [1])

        manager.process("训练中设备", self.normal[:3])
        document = json.loads(
            (self.root / "registry.json").read_text(encoding="utf-8")
        )
        training_entry = next(
            item for item in document["models"] if item["signature"] == "训练中设备"
        )
        self.assertEqual(training_entry["training_samples"], 3)
        self.assertEqual(training_entry["committed_versions"], [])


if __name__ == "__main__":
    unittest.main()
