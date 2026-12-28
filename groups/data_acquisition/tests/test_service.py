from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from data_acquisition import (  # noqa: E402
    AcquisitionEngine,
    ControlClient,
    DatasetCatalog,
    RemoteCommandError,
    ServiceUnavailableError,
    launch_background,
    read_service_state,
    stop_background,
)
from data_acquisition import debug_tool  # noqa: E402
from data_acquisition.service import create_control_server  # noqa: E402


def wait_for(predicate, *, timeout: float = 5.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"condition not met within {timeout}s; last={last!r}")


class ControlClientValidationTests(unittest.TestCase):
    def test_client_rejects_non_loopback_url(self) -> None:
        for url in (
            "http://example.com:8765",
            "https://127.0.0.1:8765",
            "ftp://127.0.0.1:1",
            "http://127.0.0.1:8765@example.com",
            "http://127.0.0.1",
        ):
            with self.assertRaises(ValueError):
                ControlClient(url)

    def test_launch_rejects_non_loopback_host_and_bad_port(self) -> None:
        with self.assertRaises(ValueError):
            launch_background(host="0.0.0.0", port=0)
        with self.assertRaises(ValueError):
            launch_background(port=70000)


class _EchoTrainingPort:
    def process(self, signature, features):
        return {
            "kind": "training",
            "signature": signature,
            "accepted_count": int(features.shape[0]),
            "total_samples": int(features.shape[0]),
            "feature_dim": int(features.shape[1]),
        }


class EmbeddedControlServerTests(unittest.TestCase):
    def test_embedded_server_defaults_to_no_dev_controls_and_does_not_tick(self) -> None:
        engine = AcquisitionEngine(DatasetCatalog(), _EchoTrainingPort(), interval_seconds=2.0)
        stop_watch = threading.Event()
        server = create_control_server(engine, port=0, stop_event=stop_watch)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = ControlClient(f"http://127.0.0.1:{server.server_address[1]}")
        try:
            self.assertEqual(client.health()["service"], "data_acquisition")
            self.assertEqual(client.status()["interval_seconds"], 2.0)
            started = client.start_device("lab_batch_distillation")
            self.assertEqual(started["event"]["outcome_kind"], "training")
            time.sleep(0.15)
            # HTTP control alone never drives the engine; the host owns tick().
            self.assertEqual(client.status()["counters"]["events"], 1)
            with self.assertRaises(RemoteCommandError) as caught:
                client.promote_for_debug(started["event"]["signature"])
            self.assertEqual(caught.exception.status_code, 404)
            self.assertEqual(client.shutdown()["stopping"], True)
            self.assertTrue(stop_watch.is_set())
        finally:
            thread.join(timeout=3.0)
            server.server_close()
        self.assertFalse(thread.is_alive())


class DetachedServiceIntegrationTests(unittest.TestCase):
    def test_full_detached_debug_flow_with_real_model_and_cli(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="da_service_test_", ignore_cleanup_errors=True
        ) as temporary:
            state_dir = Path(temporary)
            state = launch_background(
                state_dir=state_dir,
                port=0,
                interval_seconds=10.0,
                seed=42,
                startup_timeout=25.0,
            )
            url = str(state["url"])
            client = ControlClient(url)
            pid = state["pid"]
            try:
                self.assertFalse(state["already_running"])
                self.assertEqual(state["model_layer_version"], "0.1.1")
                self.assertTrue(state_dir.joinpath("service.json").is_file())
                self.assertEqual(Path(state["storage_dir"]).parent, state_dir)
                health = client.health()
                self.assertEqual(health["service"], "data_acquisition")
                self.assertEqual(health["pid"], pid)
                status = client.status()
                self.assertEqual(status["interval_seconds"], 10.0)
                self.assertEqual(status["streams"], [])
                self.assertEqual(len(status["profiles"]), 3)
                self.assertEqual(status["counters"]["events"], 0)

                # Bad control input is a structured error, not a silent default.
                with self.assertRaises(RemoteCommandError) as caught:
                    client.set_interval(0)
                self.assertEqual(caught.exception.status_code, 400)
                self.assertEqual(caught.exception.error_type, "InvalidIntervalError")
                with self.assertRaises(RemoteCommandError) as caught:
                    client.start_device("no_such_profile")
                self.assertEqual(caught.exception.error_type, "UnknownProfileError")
                with self.assertRaises(RemoteCommandError) as caught:
                    client.inject_anomaly()
                self.assertEqual(caught.exception.error_type, "NoActiveStreamError")

                # Launching again discovers the healthy running service instead
                # of opening a second writer for the same state directory.
                again = launch_background(
                    state_dir=state_dir, port=0, interval_seconds=1.0, startup_timeout=5.0
                )
                self.assertTrue(again["already_running"])
                self.assertEqual(again["pid"], pid)
                self.assertEqual(again["url"], url)

                # Use the actual debug-tool CLI to change and display interval.
                output = io.StringIO()
                with redirect_stdout(output):
                    code = debug_tool.main(
                        ["--state-dir", str(state_dir), "interval", "0.25"]
                    )
                self.assertEqual(code, 0)
                self.assertIn("0.25", output.getvalue())
                output = io.StringIO()
                with redirect_stdout(output):
                    code = debug_tool.main(["--state-dir", str(state_dir), "status"])
                self.assertEqual(code, 0)
                self.assertIn("输入间隔: 0.25 秒", output.getvalue())

                # "start new device data" through the CLI.
                output = io.StringIO()
                with redirect_stdout(output):
                    code = debug_tool.main(
                        [
                            "--state-dir",
                            str(state_dir),
                            "start-device",
                            "--profile",
                            "lab_batch_distillation",
                        ]
                    )
                self.assertEqual(code, 0)
                self.assertIn("training:", output.getvalue())
                status = client.status()
                self.assertEqual(len(status["streams"]), 1)
                stream = status["streams"][0]
                signature = stream["signature"]
                self.assertEqual(stream["feature_dim"], 72)
                self.assertEqual(stream["events_sent"], 1)
                self.assertEqual(status["counters"]["normal_samples_sent"], 1)

                # Background timer must deliver further normal samples without
                # any further manual command.
                wait_for(lambda: client.status()["counters"]["events"] >= 2, timeout=5.0)
                before_inject = client.status()["counters"]["events"]

                # This command bypasses only the timer, never the model API.
                output = io.StringIO()
                with redirect_stdout(output):
                    code = debug_tool.main(
                        ["--state-dir", str(state_dir), "inject-anomaly"]
                    )
                self.assertEqual(code, 0)
                self.assertIn("source_anomaly", output.getvalue())
                injected_events = client.history(limit=1)["events"]
                self.assertEqual(injected_events[0]["trigger"], "immediate_anomaly")
                self.assertEqual(injected_events[0]["provenance"], "source_anomaly")
                self.assertEqual(injected_events[0]["input_kind"], "anomaly")
                self.assertTrue(injected_events[0]["ok"])
                self.assertGreaterEqual(
                    client.status()["counters"]["events"], before_inject + 1
                )

                # Developer-only promotion is forwarded to model_layer's public
                # promote; normal scheduled input then returns raw predictions.
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    code = debug_tool.main(
                        ["--state-dir", str(state_dir), "dev-promote", signature]
                    )
                self.assertEqual(code, 0)
                self.assertIn("仅开发验收", stderr.getvalue())
                self.assertIn('"version": 1', stdout.getvalue())

                predicted = wait_for(
                    lambda: next(
                        (
                            event
                            for event in client.history(limit=100)["events"]
                            if event["outcome_kind"] == "prediction"
                            and event["trigger"] == "scheduled"
                        ),
                        None,
                    ),
                    timeout=5.0,
                )
                self.assertEqual(predicted["input_kind"], "normal")
                self.assertEqual(predicted["outcome"]["model_version"], 1)
                self.assertEqual(len(predicted["outcome"]["predictions"]), 1)
                self.assertIsInstance(predicted["outcome"]["predictions"][0]["is_anomaly"], bool)

                # Immediate anomaly during active stage returns a PredictionBatch.
                active_inject = client.inject_anomaly(stream_id=stream["stream_id"])
                event = active_inject["event"]
                self.assertEqual(event["trigger"], "immediate_anomaly")
                self.assertEqual(event["provenance"], "source_anomaly")
                self.assertEqual(event["outcome_kind"], "prediction")
                self.assertEqual(event["outcome"]["model_version"], 1)
                self.assertEqual(len(event["outcome"]["predictions"]), 1)
                self.assertIsInstance(event["outcome"]["predictions"][0]["is_anomaly"], bool)
                self.assertEqual(client.status()["counters"]["model_errors"], 0)

                self.assertEqual(client.pause()["paused"], True)
                paused_status = client.status()
                self.assertTrue(paused_status["paused"])
                self.assertIsNone(paused_status["streams"][0]["next_due_in_seconds"])
                frozen = paused_status["counters"]["events"]
                time.sleep(0.4)
                self.assertEqual(client.status()["counters"]["events"], frozen)
                self.assertEqual(client.resume()["paused"], False)
                wait_for(lambda: client.status()["counters"]["events"] > frozen, timeout=5.0)

                # History CLI returns formatted records; JSON mode stays machine-readable.
                output = io.StringIO()
                with redirect_stdout(output):
                    code = debug_tool.main(
                        ["--state-dir", str(state_dir), "history", "--limit", "3", "--json"]
                    )
                self.assertEqual(code, 0)
                self.assertIn('"events"', output.getvalue())
            finally:
                stopped = stop_background(state_dir, timeout=10.0)
            self.assertTrue(stopped["stopped"])
            self.assertIsNone(read_service_state(state_dir))
            with self.assertRaises(ServiceUnavailableError):
                client.health()
            time.sleep(0.1)

    def test_stop_when_no_service_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="da_no_service_") as temporary:
            result = stop_background(temporary)
            self.assertTrue(result["already_stopped"])


if __name__ == "__main__":
    unittest.main()
