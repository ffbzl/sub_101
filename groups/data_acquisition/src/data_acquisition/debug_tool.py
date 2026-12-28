"""开发阶段调试工具：调整/展示输入间隔、开始新设备、立刻注入异常。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Sequence

from . import __version__
from .client import ControlClient, client_from_state, launch_background, stop_background
from .engine import DEFAULT_INTERVAL_SECONDS
from .errors import DataAcquisitionError
from .runtime import DEFAULT_HOST, DEFAULT_PORT
from .service import run_service


def _dump(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _format_event(event: dict[str, Any]) -> str:
    head = (
        f"#{event.get('event_id')} {event.get('occurred_at')} "
        f"trigger={event.get('trigger')} stream={event.get('stream_id')} "
        f"signature={event.get('signature')!r} "
        f"input={event.get('input_kind')}/{event.get('provenance')}"
    )
    if not event.get("ok"):
        return head + f"\n    -> ERROR {event.get('error')}"
    outcome = event.get("outcome") or {}
    kind = event.get("outcome_kind")
    if kind == "training":
        detail = (
            f"accepted={outcome.get('accepted_count')} "
            f"total={outcome.get('total_samples')} "
            f"dim={outcome.get('feature_dim')}"
        )
    elif kind == "prediction":
        predictions = outcome.get("predictions") or []
        if predictions:
            first = predictions[0]
            detail = (
                f"v{outcome.get('model_version')} is_anomaly={first.get('is_anomaly')} "
                f"anomaly_score={first.get('anomaly_score'):.6g} "
                f"threshold={outcome.get('threshold'):.6g} "
                f"rows={len(predictions)}"
            )
        else:
            detail = f"v{outcome.get('model_version')} predictions=[]"
    else:
        detail = str({k: v for k, v in outcome.items() if k != "predictions"})[:400]
    return head + f"\n    -> {kind}: {detail}"


def _print_status(status: dict[str, Any]) -> None:
    print(
        f"数据获取服务 | 输入间隔: {status['interval_seconds']} 秒 | "
        f"暂停自动输入: {'是' if status['paused'] else '否'} | "
        f"当前目标流: {status['target_stream_id']}"
    )
    print(f"模型端口: {json.dumps(status.get('model_port', {}), ensure_ascii=False)}")
    counters = status.get("counters", {})
    print(
        "已发送事件: {events} | 正常样本: {normal_samples_sent} | 异常注入: {anomaly_injections} | "
        "模型调用错误: {model_errors}".format(**counters)
    )
    print("活动设备输入流:")
    if not status["streams"]:
        print("  （无。使用 start-device --profile <profile_id> 开始输入新设备数据）")
    for stream in status["streams"]:
        print(
            f"  - {stream['stream_id']} | {stream['signature']} | {stream['profile_id']} | "
            f"特征维数 {stream['feature_dim']} | 基线窗口 {stream['baseline_windows']} / "
            f"异常窗口 {stream['anomaly_windows']} | 异常注入源 {stream['anomaly_injection_source']}"
        )
        print(
            f"    距下次自动输入 {stream['next_due_in_seconds']} 秒 | 已发送 {stream['events_sent']} | "
            f"最近事件 {stream['last_event_id']} / {stream['last_outcome_kind']}"
        )
    print("预保存数据配置:")
    for profile in status["profiles"]:
        counts = (
            f"基线窗口 {profile['baseline_windows']} / 异常窗口 {profile['anomaly_windows']}"
            if profile.get("prepared")
            else "窗口池尚未载入"
        )
        print(
            f"  - {profile['profile_id']} | {profile['equipment_class_label']} | "
            f"{profile['display_name']} | {profile['feature_dim']} 维 | {counts}"
        )
    print(f"历史缓存: {status['history_size']}/{status['history_capacity']}（详见 history 命令）")


def _client(args: argparse.Namespace) -> ControlClient:
    if getattr(args, "url", None):
        return ControlClient(args.url)
    client, _state = client_from_state(args.state_dir)
    return client


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_acquisition.debug_tool",
        description=(
            "数据获取模块开发调试工具。全局 --state-dir/--url 写在子命令前。"
            "控制接口只绑定回环地址，不含生产鉴权。"
        ),
    )
    parser.add_argument("--state-dir", type=Path, default=None, help="运行时状态目录（仓库外）")
    parser.add_argument("--url", default=None, help="显式指定回环控制地址")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="在当前进程前台运行后台服务（Ctrl+C 结束）")
    serve.add_argument("--storage-dir", type=Path, default=None)
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    serve.add_argument("--seed", type=int, default=0)
    serve.add_argument("--max-history", type=int, default=200)
    serve.add_argument("--no-dev-controls", action="store_true")
    serve.add_argument("--model-src", type=Path, default=None)
    serve.add_argument("--dataset-dir", type=Path, default=None)

    start = sub.add_parser("start", help="启动脱离终端的后台服务并等待健康检查")
    start.add_argument("--storage-dir", type=Path, default=None)
    start.add_argument("--port", type=int, default=DEFAULT_PORT)
    start.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    start.add_argument("--seed", type=int, default=0)
    start.add_argument("--timeout", type=float, default=20.0)

    sub.add_parser("stop", help="优雅停止后台服务（关闭模型端口并清理状态文件）")

    status = sub.add_parser("status", help="展示 interval、流、窗口池、计数")
    status.add_argument("--json", action="store_true", help="输出完整 JSON")

    interval = sub.add_parser("interval", help="调整正常样本输入间隔（秒）")
    interval.add_argument("seconds", type=float)

    start_device = sub.add_parser("start-device", help="开始输入新设备数据（立即发首条正常样本）")
    start_device.add_argument("--profile", required=True, help="数据 profile_id")
    start_device.add_argument("--signature", default=None, help="设备签名；省略时用 profile 默认签名")
    start_device.add_argument("--stream-id", default=None)

    inject = sub.add_parser("inject-anomaly", help="立刻输入一份异常数据（不等待 interval）")
    inject.add_argument("--stream-id", default=None)
    inject.add_argument("--signature", default=None)

    history = sub.add_parser("history", help="查看最近输入/预测事件")
    history.add_argument("--limit", type=int, default=20)
    history.add_argument("--after-event-id", type=int, default=None)
    history.add_argument("--json", action="store_true")

    sub.add_parser("pause", help="暂停自动定时输入（显式 start-device/inject-anomaly 仍生效）")
    sub.add_parser("resume", help="恢复自动定时输入")

    stop_device = sub.add_parser("stop-device", help="停止一个设备输入流")
    stop_device.add_argument("stream_id")

    profiles = sub.add_parser("profiles", help="展示预保存数据配置摘要")
    profiles.add_argument("--json", action="store_true")

    promote = sub.add_parser(
        "dev-promote",
        help="[仅开发验收] 跳过权限层，直接调用模型层公开 promote 以观察后续预测",
    )
    promote.add_argument("signature")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            return run_service(
                state_dir=args.state_dir,
                storage_dir=args.storage_dir,
                port=args.port,
                interval_seconds=args.interval,
                seed=args.seed,
                max_history=args.max_history,
                enable_dev_controls=not args.no_dev_controls,
                model_src=args.model_src,
                dataset_dir=args.dataset_dir,
            )
        if args.command == "start":
            state = launch_background(
                state_dir=args.state_dir,
                storage_dir=args.storage_dir,
                interval_seconds=args.interval,
                port=args.port,
                seed=args.seed,
                startup_timeout=args.timeout,
            )
            _dump(state)
            return 0
        if args.command == "stop":
            result = stop_background(args.state_dir)
            _dump(result)
            return 0

        client = _client(args)
        if args.command == "status":
            status = client.status()
            if args.json:
                _dump(status)
            else:
                _print_status(status)
            return 0
        if args.command == "interval":
            result = client.set_interval(args.seconds)
            print(
                f"输入间隔已从 {result['previous_interval_seconds']} 秒调整为 "
                f"{result['interval_seconds']} 秒；各活动流的下次输入时间已顺延。"
            )
            return 0
        if args.command == "start-device":
            result = client.start_device(
                args.profile, signature=args.signature, stream_id=args.stream_id
            )
            print(_format_event(result["event"]))
            return 0
        if args.command == "inject-anomaly":
            result = client.inject_anomaly(stream_id=args.stream_id, signature=args.signature)
            print("已立刻注入一份异常数据：")
            print(_format_event(result["event"]))
            return 0
        if args.command == "history":
            result = client.history(limit=args.limit, after_event_id=args.after_event_id)
            if args.json:
                _dump(result)
            else:
                for event in result["events"]:
                    print(_format_event(event))
            return 0
        if args.command == "pause":
            _dump(client.pause())
            return 0
        if args.command == "resume":
            _dump(client.resume())
            return 0
        if args.command == "stop-device":
            _dump(client.stop_device(args.stream_id))
            return 0
        if args.command == "profiles":
            payload = client.status()["profiles"]
            if args.json:
                _dump(payload)
            else:
                for item in payload:
                    counts = (
                        f"基线窗口 {item['baseline_windows']} / 异常窗口 {item['anomaly_windows']} "
                        f"/ {item['feature_dim']} 维"
                        if item.get("prepared")
                        else f"{item['feature_dim']} 维（尚未载入）"
                    )
                    print(
                        f"{item['profile_id']} | {item['equipment_class_label']} | "
                        f"{item['signature']} | {counts}"
                    )
            return 0
        if args.command == "dev-promote":
            print(
                "[仅开发验收] 本命令绕过权限层，直接把模型层公开的 promote 转发给内置 "
                "ModelManager；生产环境的转正授权由模型管理/上层负责。",
                file=sys.stderr,
            )
            _dump(client.promote_for_debug(args.signature))
            return 0
        parser.error(f"unknown command {args.command!r}")
        return 2
    except DataAcquisitionError as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
