# CampusKeep data invariants

This specification applies to Canvas sync, the local database, dashboard, reminders, exports, backups, and migrations. The [execution contract](PROJECT_EXECUTION_CONTRACT.md) defines the cross-module authority rule; this file defines what must be proven before an implementation can claim current facts.

## Authority and ownership

| Layer | Examples | Authority |
| --- | --- | --- |
| Source evidence | Raw Canvas responses, original downloaded files, source metadata, original audio | Evidence of what was accessible and observed at a particular time |
| Canonical active state | Normalized history, current metadata, user notes, acknowledgment state, active configuration | One coordinated writable authority per data class |
| Derived output | Markdown, UI indexes, GPT bundles, search caches, cloud mirrors | Rebuildable consumption copy, never a second automatic writer to canonical state |

Do not delete canonical user state on the assumption that raw snapshots can reproduce it. Preserve downloaded originals and historical observations after source disappearance. Never treat a cloud upload or AI-generated text as evidence that Canvas itself refreshed successfully.

## Observation and conclusion

An observation should carry the source, endpoint, scope, object ID, request/result time, result status, sync run or generation identity, and completeness where possible. A conclusion must retain which observations support it. Distinguish:

- source timestamp, such as notice publication or assignment due time;
- last successful source observation;
- current attempt time and outcome;
- index/summary generation time;
- cloud publication time;
- current time used for freshness calculations.

For a strong actionable statement (“new assignment”, “deadline changed”, “you have not submitted”), require a completed relevant source observation for the current run, a complete relevant endpoint response, the correct object/identity, and data within the configured freshness policy. A partially failed run may preserve successful endpoint evidence but must not be presented as an entirely current successful scan. If any proof is missing, show the historical value and explicitly say it was not reconfirmed. A `source_generation_id` can tie outputs to source runs; it is not by itself proof that every endpoint succeeded.

Never infer deletion, hidden state, withdrawal, or “no updates” from an endpoint failure, incomplete pagination, an empty failed response, expired token, 403/404, or a course missing in an incomplete discovery run. Record `last_seen`, `first_missing` only when its prerequisite complete list was observed, known state, and a reason supported by evidence; use `unknown` otherwise. Retain local copies and change history.

### Deadlines and submissions

Do not call course `due_at` a student's effective deadline without proving applicable section, student, or group overrides. Keep `unlock_at`, `lock_at`, due time, and submission state separate. Unknown applicability is a first-class state. An old `unsubmitted` value is “last observed unsubmitted”, not a current accusation. A task checked off by the user is separate from a Canvas-confirmed submission.
A personal `done` value cannot resolve an unsubmitted, unknown or explicit redo source state. Requester-bound desktop task views consume the additive `task_view.v1` projection; it never migrates or overwrites saved personal fields. An explicit archive remains archived, with unresolved source obligations exposed separately. Completed personal targets remain stored but do not reactivate personal urgency. Reminder creation or escalation follows the same evidence constraints as the dashboard.

个人完成不解除未交、未知或重交义务；视图统一投影，不重写个人数据。显式归档保留，同时另示未解除义务；已完个人目标不重新产生紧迫性。

Expired negative submission observations must be labeled as historical and enter a verification lane rather than current submission urgency. They cannot schedule source-derived reminders. Explicit personal targets and custom reminders remain independent. A verified no-online-submission type does not complete personal work; without requester proof even that type remains unknown. Conflicting unsubmitted workflow and submitted timestamp remain unknown. / 过期未交记录进入待核对安排，不形成当前未交结论或来源提醒；个人目标与自定义提醒独立。无需在线提交不等于个人完成；缺少账户证明或状态与提交时间冲突时保留未知。

Requester-adjusted Canvas responses may supply the applicability proof under the desktop contract in `CANVAS_SYNC_SPEC.md`; retain the observed value and timestamp. Personal progress never derives from submitted/graded, and grade workflow never by itself proves a visible or published score. A notebook used to export a PDF is not an extra required output. / 请求学生适用日期、个人进度、提交事实与成绩可见性分别保存；来源输入材料不自动成为交付物。

### Failure behavior

Canvas, cloud, AI, mail, transcription, and native-reminder results have independent health and timestamps. A cloud or model failure cannot erase successful Canvas data; a cloud success cannot turn stale Canvas data fresh. Failed/partial sync must be visible, with a retry path and the last known good source time. Sleep, closed lid, offline time, and shutdown delay collection rather than imply no changes.

## Writers, migration, and recovery

Each authoritative data class has one canonical writable location. Coordinate all writers through a documented lock or transaction discipline; atomic file replacement is appropriate for standalone status files. Before a data migration: identify and quiesce/cooperate with writers, back up, migrate, run integrity and content checks, switch one active writer, verify scheduled and UI behavior, and retain the old store as a read-only rollback source. Never run old and new writable databases as peers.

A useful backup must cover the canonical database and user-generated state plus source evidence and user-selected academic library files; a database-only backup is incomplete. Use SQLite backup APIs and `integrity_check`; keep credentials outside backup artifacts. Restore into a disposable location and verify both history and user state before describing backup as proven recovery. Generated summaries and cloud mirrors can be rebuilt but are not substitutes for source or canonical backups.

Do not remove old data for capacity management without a separate retention policy, provenance review, recoverable backup, and explicit user control. Deduplication and cache cleanup may reduce space but must preserve evidence and user annotations.

## Current public-source limitations

The first source package records a run/generation identity and endpoint observations and downgrades old submission/deadline claims. It does **not** yet prove all Canvas-specific effective deadlines or all restore paths. The UI and release notes must keep those cases marked as needing source verification until the acceptance tests in [CANVAS_SYNC_SPEC.md](CANVAS_SYNC_SPEC.md) pass.
