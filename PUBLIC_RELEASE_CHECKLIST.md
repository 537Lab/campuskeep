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

- [ ] Use **CampusKeep** as the only formal product brand, `campuskeep` as repository/CLI/target package, and “students who use CityUHK Canvas” as a factual description of the current audience/data source. Do not put CityUHK in the brand, repository name, or project graphics; do not imply University affiliation, endorsement, sponsorship, certification, or a broader support promise. Keep a prominent first-screen disclaimer, and direct users to official CityUHK Canvas pages and University notices for current academic requirements.
- [ ] **Unresolved CityUHK name-use policy question:** the official [University Policy and Guidelines for the Use of the University's Name, Artistic-related Intangible and Tangible Assets, Visual Identity and Trade Marks](https://www.cityu.edu.hk/policies/corpid/university-policy-and-guidelines-for-the-use-of-the-universitys-name-artistic-related-intangible-and-tangible-assets-visual-identity-and-trade-marks.htm) (2025, v2.10) lists CityUHK as part of the University's Name. Section E addresses apparent endorsement of non-CityUHK products/activities; Section G says prior written permission is required for other uses, including connection with an outside organisation/institution. The project has not sought or received CityUHK official recognition, certification, endorsement, written permission for this wording, or a specific interpretation of this factual descriptive use. The current disclaimer is a status disclosure, not proof of permission or a policy exemption. No inquiry has been sent. Keep this issue explicitly unresolved; do not mark it cleared based on the disclaimer, free/open-source status, or another project's wording/listing. A listing by a third-party project directory is categorization, not University endorsement or permission. The [CIRO corporate identity page](https://www.cityu.edu.hk/ciro/corporate-identity-approval/index.htm) is a source for the University's approval process if a later decision requires it.
- [ ] Check GitHub `campuskeep` availability and target package namespace immediately before publication. A target name in this repository is not proof of package registration.
- [ ] Register and review durable bundle, launchd, Keychain, URL scheme, schema, and data-root identifiers separately; do not derive them automatically from the brand. Protect existing local installations during migration.
- [ ] Publish a license and third-party notices. Do not bundle a personally signed `.app`, rclone binary, model weights, copyrighted course files, or user data. Describe the first release honestly as a macOS source install until signing/notarization and clean-device validation exist.
- [ ] Before announcing success, read the public repository tree back, confirm its visibility/description/topics, inspect CI, and identify features not yet validated end to end. Suggested GitHub description: `CampusKeep: a free, open-source, local-first academic system for students who use CityUHK Canvas. Sync courses, preserve files and history, and track deadlines and changes. Independent and unofficial.` Suggested topics: `cityu`, `cityuhk`, `city-university-of-hong-kong`, `canvas`, `canvas-lms`, `lms`, `student-tools`, `local-first`, `academic`, `macos`. Cloud upload does not prove ChatGPT connector read access.

## Current preparation record

Current preparation is recorded in [release readiness](docs/release-readiness.md). The product development repository retains the private migration history and must not be pushed directly. `tools/prepare_public_source.py` produces a separately initialized, whitelisted candidate with migration evidence excluded and a fully audited new history. Local preparation does not publish a repository, establish institutional permission, or accept optional integrations.

当前准备见发布记录。开发仓库保留私人迁移历史，不可直接 push。工具生成独立公开候选，排除迁移证据并扫描新历史。准备过程不发布、不代表获得学校许可，也不等同于可选集成验收。
