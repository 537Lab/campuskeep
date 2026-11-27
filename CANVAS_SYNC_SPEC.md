# CampusKeep Canvas Connector specification

CampusKeep is currently designed for students who use CityUHK Canvas. This is a factual description of the intended users and current data source, not a statement of University sponsorship, endorsement, or official certification. The Canvas URL belongs in configuration; core records must not depend on a fixed course ID, semester, hostname, or email domain. This specification is for the actual Canvas Connector, not a promise to support another LMS. For current course requirements, students should rely on official CityUHK Canvas pages and University notices.

## Access and collection

- Only call the configured HTTPS Canvas origin with a Canvas bearer token. Cross-origin file download redirects must never receive that header. Never log or persist bearer tokens, signed download URLs, OAuth state, or credentials from API bodies.
- Follow Canvas `Link` pagination as an opaque next URL. A failed later page makes the entire list incomplete; it must not be committed as an empty or complete source list.
- Bound request time, retries, and run time. Respect 429/`Retry-After`, transient 5xx, and network interruptions. Report 401 separately as a credential problem. Treat 403/404 as unavailable/unknown rather than deletion proof.
- Discover active, future, concluded, and later changed enrollment/course states through the current user's accessible APIs. Do not hard-code the student's current courses.
- Collect accessible modules/items, announcements, assignments, pages, discussions, files, quizzes, rubrics, calendar/syllabus, teachers/TAs, the user's groups/members/resources, grades/submissions, and enough raw API evidence to support future reinterpretation. An inaccessible endpoint is recorded as inaccessible, not silently absent.
- Download new or changed course files with version identity and checksums. Preserve prior downloads and user-owned folders. Do not automatically delete material because Canvas stops exposing it.

## Assignments and dates

Keep the raw assignment and any `all_dates`/override information. A course default `due_at` is not automatically the user's effective deadline. Evaluate student, section, and group applicability against the current user's identity/enrollment/group evidence; if that evidence is unavailable, label applicability unknown and link to Canvas for confirmation. Do not merge due, unlock, and lock timestamps. Preserve source timezone offsets and render the configured local timezone with daylight-saving rules.

The RC5.2 desktop path explicitly requests `override_assignment_dates=true` and the current user's nested submission. Canvas selects the requester-applicable dates. A complete course response, stable pre/post principal, request contract and immutable object/snapshot binding establish that observation without a second local override resolver. Missing fields remain unknown; explicit null due dates mean no deadline. This scope does not retroactively certify older snapshots or unobserved override scenarios. / RC5.2 桌面路径使用 Canvas 为请求学生选择的日期；同轮账户、完整响应与原始快照绑定共同构成证据，不追认旧缓存。

Group submissions, external-tool/LTI assignments, resubmissions, submission attempts, and unpublished/inaccessible resources can have distinct behavior. Record what the API actually returned; do not invent a submission or lack thereof. Positive Canvas points place an item in the highest attention tier, while whether it contributes to the final grade remains a separate question.

## Change and absence semantics

An item is newly observed by CampusKeep when first seen; that does not prove the instructor just published it. A changed field requires two comparable observations. `first_missing` requires a complete successful list for the same scope and endpoint. 403/404, failed course discovery, stale cache, and partial pagination retain the prior record with an explicit unknown reason. Unpublished/hidden/deleted states must be based on direct API evidence when available; otherwise state the uncertainty.

Actionable notifications, reminders, dashboards, summaries, and GPT exports follow [DATA_INVARIANTS.md](DATA_INVARIANTS.md). They must not turn an old `unsubmitted` state or stale date into a current strong assertion. A failed attempt and a successful cloud mirror have separate clocks.

## Foreground automatic checks / 前台生命周期自动检查

The existing `daily_automation.Scheduler` remains the single automatic-check
planner. The app-owned service polls every 30 seconds while the App is running,
including with its window closed. A due launch/periodic check and a missed interval
after sleep produce at most one persisted claim, not a queue of catch-up jobs.
There is no launch agent, sleep prevention, Canvas push subscription, or realtime
submission guarantee. A network recovery is picked up on an eligible subsequent
poll; a retry's backoff is not bypassed by a focus/online event.
/ 复用既有 Scheduler；运行时每 30 秒检查是否到期，关闭窗口不退出 App 时继续。
休眠后补一次，不积压多轮；完全退出或合盖休眠时不计算，不承诺提交后即时刷新。

New opt-in suggests periodic **60 minutes**, only for the currently enabled
course scope. It requires an unchecked-by-default persistent read-only consent and
an explicit save. Opening settings, rebuilding, manual sync consent, connection
metadata or historical authorization cannot enable it. The existing channel-bound
permission and identity/transport gates remain unchanged. Disabling prevents
future checks; a read already dispatched may finish and retain its observation.
/ 推荐每小时；用户一次选择课程、勾选同意并保存。查看设置或升级不会代开权限；
关闭后不再发起后续检查，已发出的只读请求可能完成。

Only a fresh explicit `recovery_consent` saves `recovery_policy=bounded_v1`.
Transient network failures and observed HTTP 5xx can then start new bounded runs
at 5, 15, 60 minutes, and subsequently no more frequently than the longer of one
hour and the selected interval. This backoff persists across app restarts and
resets after success. Older automatic authorizations keep their original cadence.
There is still **no within-run HTTP retry**. Authentication failure, 429, identity
change and terminal response/boundary failures stop automatic execution for user
recovery; incomplete/failed reads never clear a prior receipt or personal plan.
/ 新同意才启用退避恢复，不追认旧授权。短暂网络/5xx 失败按 5、15、60 分钟重试，
随后至少每小时一次，重启保留等待时刻、成功后重置。认证、限流、身份和安全边界异常
继续停机，不做单轮内重试。失败保留旧回执与个人计划。

The interface separates latest outcome from last complete live success. A failed
attempt's finish time is not a successful source time. An incoming local sync
observation may refresh visible Canvas facts without replacing or saving the
live dirty personal form; historical/unconfirmed status remains historical.
/ 界面分开“本次结果”和“最近成功”，失败时间不冒充成功；状态更新不替用户保存草稿。

## Synthetic acceptance cases

Before claiming a behavior for a public release, use synthetic tests for opaque pagination, incomplete later pages, 429/`Retry-After`, 401, 403/404, 5xx, redirects and cross-origin authorization, malformed JSON, empty successful versus empty failed lists, course lifecycle, and interrupted downloads. Test student-, section-, and group-specific due dates, unlock/lock, DST/timezones, group submission, LTI, and resubmission against a fixture with explicit expected effective status. Real CityUHK endpoint checks are separate and must not leak course data into the public repository.

Current tests cover only part of this matrix. Uncovered effective-deadline cases remain **unverified**; the public UI must retain source details and an applicability warning rather than present an exact personal DDL as confirmed.
