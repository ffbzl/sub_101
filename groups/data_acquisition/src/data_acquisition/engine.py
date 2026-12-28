"""Thread-safe sampling engine for deterministic normal flow and anomaly injects."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, asdict, is_dataclass
from datetime import datetime, timezone
import json
import logging
import math
import numbers
import random
import threading
import time
from typing import Any, Callable, Mapping

import numpy as np

from .catalog import DatasetCatalog
from .errors import (
    DuplicateStreamError,
    InvalidDeviceSignatureError,
    InvalidIntervalError,
    NoActiveStreamError,
    SamplingPoolEmptyError,
    UnknownStreamError,
)
from .features import PreparedProfile
from .types import PreciseSample, SampleEvent

logger = logging.getLogger("data_acquisition.engine")

DEFAULT_INTERVAL_SECONDS = 2.0
MIN_INTERVAL_SECONDS = 0.05
MAX_INTERVAL_SECONDS = 86400.0
DEFAULT_SYNTHETIC_SIGMA = 8.0


def validate_interval(seconds: Any) -> float:
    """Validate an input interval in seconds and return a finite float."""

    if isinstance(seconds, bool) or not isinstance(seconds, numbers.Real):
        raise InvalidIntervalError("输入间隔必须是数值（秒）")
    value = float(seconds)
    if not math.isfinite(value):
        raise InvalidIntervalError("输入间隔必须是有限数值")
    if value < MIN_INTERVAL_SECONDS or value > MAX_INTERVAL_SECONDS:
        raise InvalidIntervalError(
            f"输入间隔必须在 [{MIN_INTERVAL_SECONDS}, {MAX_INTERVAL_SECONDS}] 秒内，"
            f"收到 {value!r}"
        )
    return value


def _validate_signature(signature: Any) -> str:
    if not isinstance(signature, str) or not signature.strip():
        raise InvalidDeviceSignatureError("设备签名必须是非空字符串（UTF-8，原样使用）")
    return signature


@dataclass
class _StreamState:
    stream_id: str
    signature: str
    profile_id: str
    prepared: PreparedProfile
    next_due: float
    events_sent: int = 0
    normal_samples_sent: int = 0
    anomaly_injections: int = 0
    model_errors: int = 0
    last_event_id: int | None = None
    last_outcome_kind: str | None = None


class AcquisitionEngine:
    """Schedule pre-saved samples to a model port and record every outcome.

    Normal scheduled input is drawn only from the baseline (normal) pool.
    ``inject_anomaly`` prefers fully labeled source-anomaly windows and falls
    back to a clearly marked synthetic feature-space perturbation when the
    source profile has no anomaly labels.
    """

    def __init__(
        self,
        catalog: DatasetCatalog,
        model_port: Any,
        *,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        seed: int | None = 0,
        max_history: int = 200,
        synthetic_sigma: float = DEFAULT_SYNTHETIC_SIGMA,
        clock: Callable[[], float] | None = None,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not callable(getattr(model_port, "process", None)):
            raise TypeError("model_port must expose a public process(signature, features) method")
        if isinstance(max_history, bool) or not isinstance(max_history, int) or max_history < 1:
            raise ValueError("max_history must be a positive integer")
        if isinstance(synthetic_sigma, bool) or not isinstance(synthetic_sigma, numbers.Real):
            raise ValueError("synthetic_sigma must be a positive number")
        if not math.isfinite(float(synthetic_sigma)) or float(synthetic_sigma) <= 0:
            raise ValueError("synthetic_sigma must be a positive finite number")
        self._catalog = catalog
        self._model_port = model_port
        self._interval = validate_interval(interval_seconds)
        self._rng = random.Random(seed)
        self._clock = clock or time.monotonic
        self._wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
        self._synthetic_sigma = float(synthetic_sigma)
        self._max_history = max_history
        self._history: deque[SampleEvent] = deque(maxlen=max_history)
        self._lock = threading.RLock()
        self._streams: dict[str, _StreamState] = {}
        self._target_stream_id: str | None = None
        self._next_stream_number = 1
        self._next_event_id = 1
        self._paused = False
        self._counters: dict[str, int] = {
            "events": 0,
            "normal_samples_sent": 0,
            "anomaly_injections": 0,
            "model_errors": 0,
        }

    # ------------------------------------------------------------------ config
    def set_interval(self, seconds: float) -> dict[str, float]:
        """Change the per-stream time between scheduled normal samples."""

        value = validate_interval(seconds)
        with self._lock:
            old = self._interval
            self._interval = value
            now = float(self._clock())
            for stream in self._streams.values():
                stream.next_due = now + value
            return {"previous_interval_seconds": old, "interval_seconds": value}

    @property
    def interval_seconds(self) -> float:
        with self._lock:
            return self._interval

    @property
    def model_port(self) -> Any:
        """The injected model port (host-owned; not cloned or replaced)."""

        return self._model_port

    # ---------------------------------------------------------------- streams
    def start_device(
        self,
        profile_id: str,
        *,
        signature: str | None = None,
        stream_id: str | None = None,
    ) -> SampleEvent:
        """Start a new device stream and immediately send its first normal sample.

        A single engine accepts one live stream per device signature and one
        stream per stream id.  A new physical device of the same type should
        normally reuse the same signature (and therefore the same model); the
        debug tool starts a separate stream for each chosen signature.
        """

        profile = self._catalog.get(profile_id)
        prepared = self._catalog.prepare(profile_id)
        chosen_signature = profile.signature if signature is None else signature
        chosen_signature = _validate_signature(chosen_signature)
        with self._lock:
            chosen_id = stream_id
            if chosen_id is not None:
                if not isinstance(chosen_id, str) or not chosen_id.strip():
                    raise ValueError("stream_id must be a non-empty string")
                if chosen_id in self._streams:
                    raise DuplicateStreamError(f"stream_id {chosen_id!r} 已存在")
            else:
                while True:
                    candidate = f"stream-{self._next_stream_number}"
                    self._next_stream_number += 1
                    if candidate not in self._streams:
                        chosen_id = candidate
                        break
            for existing in self._streams.values():
                if existing.signature == chosen_signature:
                    raise DuplicateStreamError(
                        f"设备签名 {chosen_signature!r} 已有输入流；请换一个签名或先停止原流"
                    )
            now = float(self._clock())
            stream = _StreamState(
                stream_id=chosen_id,
                signature=chosen_signature,
                profile_id=profile_id,
                prepared=prepared,
                next_due=now + self._interval,
            )
            self._streams[chosen_id] = stream
            self._target_stream_id = chosen_id
            # Explicit start is visible immediately, even while automatic ticks
            # are paused; pause only suppresses periodic sampling.
            sample = prepared.choose_normal(self._rng)
            event = self._send_locked(
                stream=stream,
                trigger="start_device",
                input_kind="normal",
                provenance="normal_pool",
                sample=sample,
            )
            return event

    def stop_device(self, stream_id: str) -> dict[str, Any]:
        with self._lock:
            if stream_id not in self._streams:
                raise UnknownStreamError(f"未知 stream_id {stream_id!r}")
            self._streams.pop(stream_id)
            if self._target_stream_id == stream_id:
                self._target_stream_id = next(reversed(self._streams), None)
            return {"stopped_stream_id": stream_id, "target_stream_id": self._target_stream_id}

    # --------------------------------------------------------------- sampling
    def tick(self, now: float | None = None) -> list[SampleEvent]:
        """Send at most one normal sample for each due stream at monotonic ``now``.

        This pure scheduling step is deterministic under an injected clock and
        is what the background service loop calls repeatedly.
        """

        with self._lock:
            if self._paused:
                return []
            current = float(self._clock() if now is None else now)
            events: list[SampleEvent] = []
            for stream in list(self._streams.values()):
                if current + 1e-9 < stream.next_due:
                    continue
                sample = stream.prepared.choose_normal(self._rng)
                stream.next_due = current + self._interval
                events.append(
                    self._send_locked(
                        stream=stream,
                        trigger="scheduled",
                        input_kind="normal",
                        provenance="normal_pool",
                        sample=sample,
                    )
                )
            return events

    def inject_anomaly(
        self, *, stream_id: str | None = None, signature: str | None = None
    ) -> SampleEvent:
        """Immediately send exactly one anomaly-tagged sample, outside the timer."""

        with self._lock:
            stream = self._resolve_stream_locked(stream_id=stream_id, signature=signature)
            prepared = stream.prepared
            if prepared.anomaly_samples:
                sample = prepared.choose_anomaly(self._rng)
                provenance = "source_anomaly"
            else:
                base = prepared.choose_normal(self._rng)
                sample = self._synthetic_anomaly(base, prepared)
                provenance = "synthetic_feature_shift"
            return self._send_locked(
                stream=stream,
                trigger="immediate_anomaly",
                input_kind="anomaly",
                provenance=provenance,
                sample=sample,
            )

    def _synthetic_anomaly(
        self, base: PreciseSample, prepared: PreparedProfile
    ) -> PreciseSample:
        vector = np.asarray(base.features, dtype=np.float64)
        n = vector.size
        mask = np.fromiter((self._rng.random() < 0.5 for _ in range(n)), dtype=bool, count=n)
        if not mask.any():
            mask[self._rng.randrange(n)] = True
        magnitudes = self._synthetic_sigma * np.fromiter(
            (0.85 + 0.3 * self._rng.random() for _ in range(n)),
            dtype=np.float64,
            count=n,
        )
        signs = np.where(mask, 1.0, -1.0)
        perturbed = vector + signs * magnitudes
        if not np.isfinite(perturbed).all():
            raise FloatingPointError("synthetic anomaly vector is not finite")
        return PreciseSample(
            profile_id=prepared.profile.profile_id,
            signature=base.signature,
            features=tuple(float(v) for v in perturbed),
            source_run=base.source_run,
            window_start=base.window_start,
            window_end=base.window_end,
            timestamp=base.timestamp,
            source_label=None,
            pool="anomaly",
        )

    def pause(self) -> dict[str, Any]:
        with self._lock:
            self._paused = True
            return {"paused": True}

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self._paused = False
            now = float(self._clock())
            for stream in self._streams.values():
                stream.next_due = now + self._interval
            return {"paused": False, "interval_seconds": self._interval}

    # ---------------------------------------------------------------- lookups
    def _resolve_stream_locked(
        self, *, stream_id: str | None, signature: str | None
    ) -> _StreamState:
        if stream_id is not None and signature is not None:
            stream = self._streams.get(stream_id)
            if stream is None or stream.signature != signature:
                raise UnknownStreamError(
                    f"stream_id {stream_id!r} 与 signature {signature!r} 不匹配或不存在"
                )
            return stream
        if stream_id is not None:
            stream = self._streams.get(stream_id)
            if stream is None:
                raise UnknownStreamError(f"未知 stream_id {stream_id!r}")
            return stream
        if signature is not None:
            for stream in self._streams.values():
                if stream.signature == signature:
                    return stream
            raise UnknownStreamError(f"尚未为设备签名 {signature!r} 启动输入流")
        if self._target_stream_id is None:
            raise NoActiveStreamError("尚无活动设备输入流；请先执行 start-device")
        stream = self._streams.get(self._target_stream_id)
        if stream is None:
            raise NoActiveStreamError("目标设备输入流已停止；请重新 start-device")
        return stream

    # --------------------------------------------------------------- dispatch
    def _send_locked(
        self,
        *,
        stream: _StreamState,
        trigger: str,
        input_kind: str,
        provenance: str,
        sample: PreciseSample,
    ) -> SampleEvent:
        event_id = self._next_event_id
        self._next_event_id += 1
        features = np.asarray([sample.features], dtype=np.float64)
        if features.ndim != 2 or features.shape != (1, sample.feature_dim):
            raise AssertionError("prepared feature vector has an unexpected shape")
        occurred_at = self._now_text()
        ok = True
        error: str | None = None
        outcome_kind = "error"
        outcome_dict: dict[str, Any] | None = None
        try:
            raw_outcome = self._model_port.process(stream.signature, features)
            outcome_kind = str(getattr(raw_outcome, "kind", "unknown"))
            outcome_dict = self._serialize_outcome(raw_outcome)
            if isinstance(outcome_dict.get("kind"), str):
                outcome_kind = outcome_dict["kind"]
        except Exception as exc:  # noqa: BLE001 - recorded as an explicit failed event
            ok = False
            error = f"{type(exc).__name__}: {exc}"[:1000]
            outcome_kind = "error"
            outcome_dict = None
            logger.exception(
                "model process failed: signature=%r profile=%s trigger=%s shape=%s",
                stream.signature,
                stream.profile_id,
                trigger,
                features.shape,
            )
        event = SampleEvent(
            event_id=event_id,
            occurred_at=occurred_at,
            trigger=trigger,
            stream_id=stream.stream_id,
            signature=stream.signature,
            profile_id=stream.profile_id,
            source_run=sample.source_run,
            window_start=sample.window_start,
            window_end=sample.window_end,
            window_timestamp=sample.timestamp,
            input_kind=input_kind,
            provenance=provenance,
            source_label=sample.source_label,
            outcome_kind=outcome_kind,
            outcome=outcome_dict,
            ok=ok,
            error=error,
            feature_dim=sample.feature_dim,
        )
        stream.events_sent += 1
        stream.last_event_id = event_id
        stream.last_outcome_kind = outcome_kind
        self._counters["events"] += 1
        if input_kind == "anomaly":
            stream.anomaly_injections += 1
            self._counters["anomaly_injections"] += 1
        else:
            stream.normal_samples_sent += 1
            self._counters["normal_samples_sent"] += 1
        if not ok:
            stream.model_errors += 1
            self._counters["model_errors"] += 1
        self._history.append(event)
        logger.info(
            "sample event_id=%s trigger=%s stream=%s signature=%r profile=%s "
            "kind=%s outcome=%s ok=%s shape=(1,%s)",
            event_id,
            trigger,
            stream.stream_id,
            stream.signature,
            stream.profile_id,
            input_kind,
            outcome_kind,
            ok,
            sample.feature_dim,
        )
        return event

    def _now_text(self) -> str:
        value = self._wall_clock()
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.isoformat(timespec="milliseconds")
        return str(value)

    @staticmethod
    def _serialize_outcome(outcome: Any) -> dict[str, Any]:
        if hasattr(outcome, "to_dict") and callable(outcome.to_dict):
            raw = outcome.to_dict()
        elif isinstance(outcome, Mapping):
            raw = dict(outcome)
        elif is_dataclass(outcome):
            raw = asdict(outcome)
        else:
            raw = {"value": repr(outcome)}
        try:
            normalized = json.loads(json.dumps(raw, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError) as exc:
            return {
                "value": repr(outcome)[:500],
                "serialization_warning": f"{type(exc).__name__}: {exc}",
            }
        if not isinstance(normalized, dict):
            return {"value": normalized}
        return normalized

    # --------------------------------------------------------------- reporting
    def status(self) -> dict[str, Any]:
        with self._lock:
            now = float(self._clock())
            streams: list[dict[str, Any]] = []
            for stream in self._streams.values():
                streams.append(
                    {
                        "stream_id": stream.stream_id,
                        "signature": stream.signature,
                        "profile_id": stream.profile_id,
                        "display_name": stream.prepared.profile.display_name,
                        "equipment_class": stream.prepared.profile.equipment_class,
                        "window_size": stream.prepared.schema.window_size,
                        "stride": stream.prepared.schema.stride,
                        "feature_dim": stream.prepared.schema.feature_dim,
                        "baseline_windows": stream.prepared.schema.baseline_windows,
                        "anomaly_windows": stream.prepared.schema.anomaly_windows,
                        "anomaly_injection_source": (
                            "source_anomaly"
                            if stream.prepared.anomaly_samples
                            else "synthetic_feature_shift"
                        ),
                        "next_due_in_seconds": None
                        if self._paused
                        else round(max(0.0, stream.next_due - now), 3),
                        "events_sent": stream.events_sent,
                        "normal_samples_sent": stream.normal_samples_sent,
                        "anomaly_injections": stream.anomaly_injections,
                        "model_errors": stream.model_errors,
                        "last_event_id": stream.last_event_id,
                        "last_outcome_kind": stream.last_outcome_kind,
                    }
                )
            port_desc: dict[str, Any]
            describe = getattr(self._model_port, "describe", None)
            if callable(describe):
                try:
                    port_desc = dict(describe())
                except Exception as exc:  # noqa: BLE001 - status must remain available
                    port_desc = {"kind": type(self._model_port).__name__, "error": str(exc)}
            else:
                port_desc = {"kind": type(self._model_port).__name__}
            return {
                "ok": True,
                "paused": self._paused,
                "interval_seconds": self._interval,
                "interval_range_seconds": [MIN_INTERVAL_SECONDS, MAX_INTERVAL_SECONDS],
                "target_stream_id": self._target_stream_id,
                "streams": streams,
                "counters": dict(self._counters),
                "history_size": len(self._history),
                "history_capacity": self._max_history,
                "model_port": port_desc,
                "profiles": self._catalog.profile_summaries(brief=True),
            }

    def history(
        self, *, limit: int = 20, after_event_id: int | None = None
    ) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        with self._lock:
            events = list(self._history)
        if after_event_id is not None:
            events = [event for event in events if event.event_id > after_event_id]
        return [event.to_dict() for event in events[-limit:]]
