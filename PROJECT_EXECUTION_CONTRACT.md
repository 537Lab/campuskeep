# CampusKeep — Project Execution Contract

This contract governs future code, migrations, documentation, UI, issues, roadmap, and public releases. It records cross-module invariants; implementation rules live in the linked specifications. Brand and scope are settled decisions unless a concrete legal or namespace conflict makes them impossible.

## Identity and scope

| Role | Decision |
| --- | --- |
| Brand | **CampusKeep** |
| Repository | `campuskeep` |
| CLI | `campuskeep` |
| Target package | `campuskeep` (namespace availability must be checked before package publication) |
| Tagline | **Own your academic history.** |
| Audience | CityUHK students |
| Current LMS | CityUHK Canvas |

CampusKeep is an independent, local-first academic system built **for students who use CityUHK Canvas**. This is a factual audience/data-source description, not part of the product name, repository/package name, or visual identity. It is not a general university platform or a promise to support other universities or LMSs. Keep external systems behind useful boundaries, but do not build speculative connectors. New features should first solve a real CityUHK student need. The project is free and open-source, independent, and unofficial; it must not use CityUHK official marks or visual identity or imply affiliation, endorsement, sponsorship, or official certification.

The project has not sought CityUHK official recognition, certification, or endorsement. The disclaimer reports that status; it does not establish permission under University name-use policies or settle their application to this factual wording. The CityUHK name-use policy identifies CityUHK as part of the University's Name and Section G addresses other uses and prior written permission. This wording has not received a specific CityUHK determination. Do not mark the question as resolved because another student project is listed by a directory or uses a similar disclaimer. For academic rules, deadlines, and course requirements, direct users to current official CityUHK Canvas pages and University notices.

CityUHK scope does not require an identity lock. Do not require a CityUHK email address or place CityUHK hostnames or identity assumptions in the core domain model. Put the current Canvas endpoint and any school-specific behavior in configuration or a school-specific boundary.

## Meaning of “Own”

“Own” means custody, control, portability, and durable access to a student's academic-record copy. It does **not** transfer copyright in university, instructor, or third-party material. Keep copies lawfully obtained while access was granted, including courses, files, notices, assignments, submissions, deadlines, groups, history, recordings, transcripts, and student annotations. A later course conclusion, deletion, lost permission, or account expiry must not automatically erase an existing local copy. Never bypass current access controls to acquire material after access has ended. Prefer “long-term”, “durable”, and “student-controlled” to an unqualified technical promise of permanence.

## Boundaries and authority

- A **Connector** imports domain data from an external source. The current one is the Canvas Connector. Do not advertise or build another LMS connector without a real requirement.
- An **Adapter** is a replaceable implementation of an internal capability or output, such as Cloud Adapter or Local Folder Adapter. The same service could someday be both a source connector and a storage adapter; name by data-flow role.
- Persistent domain state uses **Store**, changes use **Tracker**, and other services use precise roles such as Notifier, Scheduler, Transcriber, and Context Exporter. AI is an optional integration; basic sync, history, state detection, and rule-based notifications must work without an LLM.

Keep three data layers distinct:

1. **Source evidence:** raw external snapshots, downloaded originals, original recordings, and source metadata.
2. **Canonical active state:** the authoritative normalized database, history, user annotations and acknowledgments, and active local configuration/state.
3. **Derived outputs:** summaries, Markdown indexes, GPT bundles, search indexes, caches, exports, and cloud mirrors.

Canonical state may contain user-created information; it cannot necessarily be rebuilt from raw API snapshots. Derived output is non-authoritative by default and must not become the only copy of evidence or silently write back into canonical state. A cloud mirror and AI answer are one-way consumption products unless a future bidirectional design explicitly defines provenance, conflicts, and authority.

Each class of authoritative data has exactly **one writable canonical store**. Backups, read-only historical copies, migration copies, mirrors, and caches may exist but must not independently evolve as a second authority. Coordinate scheduler, UI, CLI, background, and migration writers using appropriate locks, transactions, queues, or atomic replacement. A migration must identify the canonical store, coordinate writers, back up, migrate, verify, switch to one writable location, test normal operation, and retain the old copy read-only for rollback until stability is proven. Never delete old data before verified migration.

The target default canonical **application-state** root is `~/Library/Application Support/CampusKeep/`. Large academic files, recordings, transcripts, or a user-managed library may use a separately configured library root. This does not authorize two writable locations for the same data class. Do not establish `~/.config/campuskeep/` as a second canonical configuration root without a separate migration design.

## Freshness and provenance

Every actionable status, notification, deadline judgment, summary, dashboard result, and AI context must expose or retain its source, sync outcome, freshness, and completeness. **Absence of fresh evidence is not evidence of absence.** A failed endpoint is not “no changes”; a 403/404 does not prove deletion; an old cache without a submission does not prove current non-submission. Downgrade wording to “last successful sync showed…” when current evidence is missing. `DATA_INVARIANTS.md` defines generation and consistency mechanics; this contract freezes the principle, not a particular implementation.

## Brand and system identifiers

Brand, repository, CLI, and target package names do **not** automatically determine bundle IDs, launchd labels, Keychain services, URL schemes, schema IDs, or migration namespaces. Record and check each system-level identifier before freezing it. Existing identifiers holding data, credentials, or jobs must migrate gradually, with continuity and rollback. Do not rename stable private infrastructure merely to make old paths look branded.

Historical names such as `CityU-Study` and `Super Canvas`, along with generic-university narratives, are legacy material to update as touched. They do not reopen the brand or product-scope decision.

## Public release gate

Public-release safety is an independent P0 requirement. Never publish the private working tree, credentials, real course data, recordings, transcripts, SQLite files, logs, real fixtures, or sensitive Git history. Perform an independent review of a clean public tree before creating the public repository. `PUBLIC_RELEASE_CHECKLIST.md` owns the detailed gate. `DATA_INVARIANTS.md` and `CANVAS_SYNC_SPEC.md` own domain-specific mechanics; do not expand this contract with every endpoint, retry, schema, or cleanup detail.

README first-screen positioning: **CampusKeep · Own your academic history. · A free, open-source, local-first academic system for students who use CityUHK Canvas.** Mention Canvas sync, preserved files/history, deadlines/changes, and a prominent independent/unofficial/no-endorsement disclaimer. CityUHK/Canvas provide factual scope and discovery; CampusKeep is the identity. Do not use official marks, logo, or official visual identity. Keep the name-use policy question recorded as unresolved; neither a disclaimer nor another project's use is evidence of permission. Check GitHub namespace and package namespace immediately before formal release.

## Interface clarity / 界面清晰度

Avoid unnecessary secondary labels and descriptions. Let the layout do the explaining. Use position, hierarchy, spacing, grouping, clear primary actions, progressive disclosure and short statuses before adding explanatory copy. Keep Canvas facts and personal progress in separate visual regions. Never hide actual deadlines, submission status or instructor requirements to reduce visual noise.

避免不必要的次级标签和说明，让布局表达关系。优先用位置、视觉层级、留白、分组、明确主操作、渐进展开和简短状态；Canvas 事实与个人进度分区呈现。不能为了极简隐藏真实截止时间、提交状态或老师要求。
