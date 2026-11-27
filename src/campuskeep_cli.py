"""Small, explicit CLI for common CampusKeep operations."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from settings import load_config, VERSION


HERE = Path(__file__).resolve().parent


def _port(value):
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("port must be an integer")
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def _parser():
    parser = argparse.ArgumentParser(
        prog="campuskeep",
        description="Manage a local CampusKeep installation.",
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + VERSION
    )
    commands = parser.add_subparsers(dest="command")
    status = commands.add_parser(
        "status",
        help="show the last saved sync result without contacting Canvas",
        description="Read the saved sync result. This command does not contact Canvas.",
    )
    status.add_argument(
        "--metadata-only", action="store_true",
        help="读取隔离元数据结果和续跑窗口 / Read isolated metadata result and resume window",
    )
    status.add_argument(
        "--json", action="store_true",
        help="仅元数据诊断的脱敏 JSON / Sanitized JSON for metadata diagnostics only",
    )
    commands.add_parser('doctor', help='check local configuration and Keychain metadata; no Canvas requests')
    sync = commands.add_parser(
        "sync",
        help="run one Canvas sync and save its result",
        description="Run a sync now. This contacts Canvas and updates local state.",
    )
    modes = sync.add_mutually_exclusive_group()
    for flag, text in [("profile-only", "仅个人资料，不保存 / Profile only; no persistence"), ("account-discovery", "仅账户发现，不保存 / Account discovery; no persistence"), ("metadata-only", "隔离元数据，不下载 / Isolated metadata; no downloads")]:
        modes.add_argument("--" + flag, action="store_true", help=text)
    commands.add_parser(
        "publish",
        help="rebuild and publish configured derived outputs",
        description="Rebuild derived reading copies and check the configured cloud destination.",
    )
    serve = commands.add_parser(
        "serve",
        help="run the local workbench server",
        description="Run the workbench on loopback until stopped with Ctrl+C.",
    )
    serve.add_argument("--port", type=_port, default=18474)
    serve.add_argument(
        "--no-background",
        action="store_true",
        help="do not start background workbench tasks",
    )
    return parser


def _config_or_exit(parser):
    try:
        return load_config()
    except (OSError, ValueError) as error:
        parser.exit(2, "campuskeep: configuration unavailable: " + str(error) + "\n")


def _terminal_text(value):
    return "".join(character for character in str(value) if character.isprintable())


def _show_status(config):
    root = Path(config["data_root"]).expanduser()
    result_path = root / "RUN_RESULT.json"
    if not result_path.is_file():
        result_path = root / "LAST_COMPLETED_RUN.json"
    if not result_path.is_file():
        print("No sync result is stored yet. This command did not contact Canvas.")
        return 0
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if not isinstance(result, dict):
            raise ValueError("saved_sync_result_must_be_an_object")
    except (OSError, ValueError):
        print("The saved sync result could not be read.", file=sys.stderr)
        return 1
    print("Last recorded sync result (not a live Canvas check):")
    print("status: " + _terminal_text(result.get("status", "unknown")))
    recorded_at = result.get("at") or result.get("started_at")
    if recorded_at:
        print("recorded_at: " + _terminal_text(recorded_at))
    generation = result.get("source_generation_id")
    if generation:
        print("source_generation_id: " + _terminal_text(generation))
    return 0


def _run_script(parser, script, *arguments):
    path = HERE / script
    if not path.is_file():
        parser.exit(2, "campuskeep: runtime component is missing: " + script + "\n")
    try:
        return subprocess.run([sys.executable, str(path), *arguments], check=False).returncode
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        parser.exit(1, "campuskeep: could not start " + script + ": " + str(error) + "\n")


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "status" and args.json and not args.metadata_only:
        parser.error("status --json requires --metadata-only")
    if args.command is None:
        parser.print_help()
        return 0
    if args.command=='doctor':
        result={'canvas_contacted':False,'secret_read':False}
        try:
            load_config()
            result['config']='ready'
        except (OSError,ValueError):
            result['config']='missing_or_invalid'
        try:
            from keychain_setup import inspect_credential
            result['credential']=inspect_credential()
        except (OSError,RuntimeError,AttributeError):
            result['credential']={'status':'unavailable'}
        print(json.dumps(result,ensure_ascii=False,sort_keys=True))
        return 0 if result['config']=='ready' and result['credential']['status']=='present' else 1
    config = _config_or_exit(parser)
    if args.command == "status":
        if args.metadata_only:
            from metadata_status import show_metadata_status
            return show_metadata_status(config, args.json)
        return _show_status(config)
    if args.command == "sync":
        flags = ["--" + flag for flag in ("profile-only", "account-discovery", "metadata-only") if getattr(args, flag.replace("-", "_"))]
        return _run_script(parser, "sync.py", *flags)
    if args.command == "publish":
        return _run_script(parser, "sync.py", "--publish-only")
    if args.command == "serve":
        command = ["--port", str(args.port)]
        if args.no_background:
            command.append("--no-background")
        return _run_script(parser, "workbench_server.py", *command)
    parser.error("unknown command")


if __name__ == "__main__":
    raise SystemExit(main())
