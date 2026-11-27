"""Read isolated metadata diagnostics without opening the database or resuming work."""
import datetime as dt
import json
import re
import stat
from pathlib import Path


WINDOW_SECONDS = 7200
STATUSES = frozenset({
    "running", "success", "success_with_limits", "partial_failure",
    "paused", "deferred", "failed", "busy",
})
REASONS = frozenset({
    "run_budget_exceeded", "run_budget_exceeded_retry_scheduled",
    "deferred_power_state", "canvas_keychain_credential_missing_or_locked",
    "invalid_api_response", "invalid_json", "network_error",
    "network_unavailable_after_retries", "pagination_cross_origin",
    "pagination_loop", "pagination_shape_changed", "https_required",
    "unsafe_redirect", "unsafe_metadata_storage", "local_io_error",
    "unexpected_error",
})
COUNTERS = (
    "courses", "failed_requests", "limited_requests", "completed_endpoints",
    "files_downloaded", "resumed_scopes",
)


class InvalidRecord(ValueError):
    pass


def _read_record(path):
    # Match the metadata writer's isolation rule without traversing its store.
    try:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            return None, "unsafe_alias"
        if not stat.S_ISREG(info.st_mode):
            return None, "invalid"
        if info.st_nlink > 1:
            return None, "unsafe_alias"
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise InvalidRecord()
        return value, None
    except FileNotFoundError:
        return None, "missing"
    except (ValueError, RecursionError):
        return None, "invalid"
    except OSError:
        return None, "unreadable"


def _timestamp(value):
    if not isinstance(value, str):
        raise InvalidRecord()
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            raise InvalidRecord()
        return stamp.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError):
        raise InvalidRecord() from None


def _result_summary(record):
    if record.get("mode") != "metadata-only":
        raise InvalidRecord()
    status = record.get("status")
    if not isinstance(status, str):
        raise InvalidRecord()
    result = {"status": status if status in STATUSES else "unknown"}
    if "reason" in record:
        reason = record["reason"]
        if not isinstance(reason, str):
            raise InvalidRecord()
        result["reason"] = reason if reason in REASONS or re.fullmatch(r"HTTP_[0-9]{3}", reason) else "unknown"
    for key in COUNTERS:
        if key in record:
            value = record[key]
            if type(value) is not int or value < 0:
                raise InvalidRecord()
            result[key] = value
    for key in ("resumable", "full_sync_completed"):
        if key in record and type(record[key]) is not bool:
            raise InvalidRecord()
    if record.get("full_sync_completed", False) or record.get("files_downloaded", 0):
        raise InvalidRecord()
    if "file_transfers" in record and record["file_transfers"] != "intentionally_skipped":
        raise InvalidRecord()
    return result


def _checkpoint_summary(record, clock):
    if (type(record.get("schema")) is not int or record["schema"] != 1
            or record.get("state") not in ("collecting", "complete")
            or not isinstance(record.get("scopes"), dict)
            or not isinstance(record.get("runs"), list)
            or not all(isinstance(run, str) for run in record["runs"])):
        raise InvalidRecord()
    started = _timestamp(record.get("started_at"))
    expires = started + dt.timedelta(seconds=WINDOW_SECONDS)
    age = (clock - started).total_seconds()
    if record["state"] == "complete":
        state = "complete"
    elif age < 0:
        state = "future"
    elif age >= WINDOW_SECONDS:
        state = "expired"
    else:
        state = "available"
    return {
        "state": state,
        "saved_scopes": len(record["scopes"]),
        "started_at": started.isoformat(),
        "expires_at": expires.isoformat(),
        "remaining_seconds": int(max(0, WINDOW_SECONDS - age)) if state == "available" else 0,
    }


def inspect_metadata(config, clock=None):
    """Return a fixed-field stored observation, and the diagnostic exit code.

    A window is only a candidate for reuse. Sync still checks each scope's
    metadata, successful endpoint evidence and age; this reader promises none.
    """
    clock = clock or dt.datetime.now(dt.timezone.utc)
    root = Path(config["data_root"]).expanduser() / "metadata-only"
    summary = {
        "mode": "metadata-only", "observation": "saved_not_live",
        "canvas_contacted": False, "full_sync_completed": False,
        "file_transfers": "intentionally_skipped", "status": "not_started",
        "checkpoint": {"state": "missing"}, "next_action": "none",
        "diagnostics": [],
    }
    try:
        unsafe_root = root.is_symlink()
    except OSError:
        summary["status"] = "unavailable"
        summary["diagnostics"].append("metadata_storage_unreadable")
        return summary, 1
    if unsafe_root:
        summary["status"] = "unavailable"
        summary["diagnostics"].append("metadata_storage_unsafe_alias")
        return summary, 1
    record, error = _read_record(root / "METADATA_RESULT.json")
    if error and error != "missing":
        summary["status"] = "unavailable"
        summary["diagnostics"].append("metadata_result_" + error)
    elif record is not None:
        try:
            summary.update(_result_summary(record))
        except InvalidRecord:
            summary["status"] = "unavailable"
            summary["diagnostics"].append("metadata_result_invalid")
    checkpoint, error = _read_record(root / "SYNC_CHECKPOINT.json")
    if error:
        summary["checkpoint"] = {"state": error}
        if error != "missing":
            summary["diagnostics"].append("metadata_checkpoint_" + error)
    else:
        try:
            summary["checkpoint"] = _checkpoint_summary(checkpoint, clock)
        except (InvalidRecord, OverflowError):
            summary["checkpoint"] = {"state": "invalid"}
            summary["diagnostics"].append("metadata_checkpoint_invalid")
    if (not summary["diagnostics"]
            and summary["status"] in ("paused", "deferred", "failed", "partial_failure")
            and summary["checkpoint"]["state"] == "available"):
        summary["next_action"] = "review_then_rerun_metadata_sync"
    return summary, 1 if summary["diagnostics"] else 0


def show_metadata_status(config, as_json=False):
    summary, code = inspect_metadata(config)
    if as_json:
        print(json.dumps(summary, sort_keys=True))
        return code
    print("Saved metadata-only result (not a live Canvas check) / 已保存的仅元数据结果（非实时检查）:")
    print("Full file backup is not certified / 不代表完整文件备份已完成。")
    for key in ("status", "reason", *COUNTERS):
        if key in summary:
            print(key + ": " + str(summary[key]))
    checkpoint = summary["checkpoint"]
    print("checkpoint: " + checkpoint["state"])
    for key in ("saved_scopes", "started_at", "expires_at", "remaining_seconds"):
        if key in checkpoint:
            print(key + ": " + str(checkpoint[key]))
    if checkpoint["state"] == "available":
        print("Reuse window only; scope checks can require refetch / 仅表示续跑时间窗口，仍需逐范围核查，可能重新采集。")
    if summary["status"] == "not_started":
        print("No metadata result is stored / 尚无元数据运行结果。")
    if summary["next_action"] != "none":
        print("After review, rerun campuskeep sync --metadata-only; it contacts Canvas / 核查后可手动重跑此命令，它会访问 Canvas。")
    for diagnostic in summary["diagnostics"]:
        print("diagnostic: " + diagnostic)
    print("This command made no Canvas request and changed no files / 本命令未访问 Canvas，也未修改文件。")
    return code
