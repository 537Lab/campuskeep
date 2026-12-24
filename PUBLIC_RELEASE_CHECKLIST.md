# CampusKeep public-release security gate

This is a P0 gate for the **public** `campuskeep` repository. A passing test suite alone does not satisfy it. The [execution contract](PROJECT_EXECUTION_CONTRACT.md) governs scope and authority; [release acceptance](docs/release-acceptance.md) covers functionality.

## Build the public tree

- [ ] Start from a new, separately initialized Git repository. Never push the private working tree or inherit its history.
- [ ] Enumerate the exact staged tree and review every file, symlink, binary, and unusually large file. Only deliberately selected source, synthetic tests, configuration examples, and documentation belong here.
- [ ] Exclude real Canvas responses, course material, assignments, notices, group/member names, user IDs, enrollment data, grades, email, audio, transcripts, SQLite and WAL/SHM files, logs, backups, OAuth/rclone configuration, cloud file IDs, and personal absolute paths.
- [ ] Scan staged content **and the full new Git history** for credentials and private academic data. A later deletion does not remove a secret from history. Rotate/revoke any credential found to have been published.
- [ ] Confirm `.gitignore` is defense in depth, not the only filter; inspect what is actually staged.
- [ ] Use solely synthetic fixtures. Do not put a real student/course export in an issue, pull request, CI artifact, release asset, or example.

## Output and runtime privacy

- [ ] Keep secrets in local secure storage; never commit, log, render, upload, or put them in an exception containing raw API URLs. Confirm bearer headers stay on the configured HTTPS Canvas origin.
- [ ] Confirm default cloud, mail, and AI integrations are disabled, and first run works in local-only mode.
- [ ] Review *each* cloud export source. Exclude raw snapshots, SQLite, raw summaries, complete machine index, group-member API records, mail bodies, original recordings, credentials, and local paths from automatic mirroring.
- [ ] Warn that course files, announcement/assignment reading pages, and explicitly exported classroom packets may still contain names or licensed content. Require a new dedicated empty target and user review; do not claim automatic anonymization.
- [ ] Verify an old mirror containing now-forbidden files fails closed and requires an explicit cleanup/migration; never silently delete user files or mark it safe.
- [ ] Keep AI optional. Show what text may leave the Mac and to which provider. Do not configure a personal provider or credential as the public default.
- [ ] Ensure local HTTP UI binds loopback, validates Host/Origin and request tokens, and cannot read arbitrary filesystem paths.

## Brand, rights, and publication

- [ ] Use **CampusKeep** as the only formal product brand, `campuskeep` as repository/CLI/target package, and describe it factually as a universal Canvas university learning workbench（通用 Canvas 高校学习工作台，内置 36 所高校官方域名，支持任意 Canvas 院校链接自动识别）. Do not put any specific university name in the brand, repository name, or project graphics; do not imply institutional affiliation, endorsement, sponsorship, certification, or a broader support promise. Keep a prominent first-screen disclaimer, and direct users to their own institution's official Canvas pages and notices for current academic requirements.
- [ ] **Third-party name & trademark policy review:** university names, "Canvas", and associated marks belong to their respective owners. CampusKeep has not sought or received official recognition, certification, endorsement, or written permission from any university or Instructure. Before adding any institution name, logo, or visual asset to public branding or promotional materials, review the relevant owner's trademark and name-use guidelines separately. The disclaimer is a status disclosure, not proof of permission or a policy exemption.
- [ ] Check GitHub `campuskeep` availability and target package namespace immediately before publication. A target name in this repository is not proof of package registration.
- [ ] Register and review durable bundle, launchd, Keychain, URL scheme, schema, and data-root identifiers separately; do not derive them automatically from the brand. Protect existing local installations during migration.
- [ ] Publish a license and third-party notices. Do not bundle a personally signed `.app`, rclone binary, model weights, copyrighted course files, or user data. Describe the first release honestly as a macOS source install until signing/notarization and clean-device validation exist.
- [ ] Before announcing success, read the public repository tree back, confirm its visibility/description/topics, inspect CI, and identify features not yet validated end to end. Suggested GitHub description: `CampusKeep: a free, open-source, local-first universal Canvas learning workbench (36 built-in university domains, auto-detection for any Canvas URL). Sync courses, preserve files and history, and track deadlines and changes. Independent and unofficial.` Suggested topics: `canvas`, `canvas-lms`, `lms`, `student-tools`, `local-first`, `academic`, `macos`, `university`, `study-workbench`. Cloud upload does not prove ChatGPT connector read access.

## Current preparation record

Current preparation is recorded in [release readiness](docs/release-readiness.md). The product development repository retains the private migration history and must not be pushed directly. `tools/prepare_public_source.py` produces a separately initialized, whitelisted candidate with migration evidence excluded and a fully audited new history. Local preparation does not publish a repository, establish institutional permission, or accept optional integrations.

当前准备见发布记录。开发仓库保留私人迁移历史，不可直接 push。工具生成独立公开候选，排除迁移证据并扫描新历史。准备过程不发布、不代表获得学校许可，也不等同于可选集成验收。
