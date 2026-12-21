# 0.1.0 source-preview readiness / 源码预览发布准备

The supported release is a macOS 14+ source installation with Python 3.9–3.12. It is a local academic library with optional integrations explicitly labeled experimental. No signed/notarized binary, model, rclone binary, real course/account data or development evidence is distributed.

支持 macOS 14+、Python 3.9–3.12 源码安装；可选集成明确标为实验功能。不分发签名/公证二进制、模型、rclone、真实课程/账户数据或开发证据。

## Prepared / 已准备

- Stable local credential lookup uses OS identity rather than inherited USER/LOGNAME/HOME. The existing credential is reusable without exposing or migrating secret bytes. `doctor` is metadata-only and does not contact Canvas.
- Profile, aggregate account discovery and isolated metadata paths have synthetic boundary coverage; live acceptance evidence stays outside Git. Metadata intentionally downloads zero files, uses separate history/lock/checkpoints, preserves canonical freshness and resumes completed scopes after a budget pause.
- Permissions (403/404) are separated from unexpected faults; diagnostic output allows only fixed codes. Account discovery stops after failed profile authentication. The workbench displays source-generation age and an explicit first-run state rather than inventing freshness from an absent/recent failed run.
- The installer preserves app rollback copies/config/data and guards legacy scheduled writers. Manual installation does not register jobs. Core operation has no optional package/provider dependency. Optional native source compilation is tested separately from granting system permissions.
- Source tests cover pagination, redirects/auth isolation, failed-list retention, raw-observation transactions, file version/checksum preservation, source freshness, schema protection, backup, loopback access control and local install rollback. Optional provider tests use fake binaries/responses rather than depending on a personal installation.
- MITNC-1.0 license, third-party notices, bilingual core setup/privacy/recovery guidance and security reporting instructions are present.

已准备稳定凭证查找、脱敏诊断、分阶段只读验收、metadata 隔离/恢复、权限限制分类、真实来源时间 UI、可回滚安装、合成回归测试、MITNC-1.0 与第三方说明、双语核心使用/隐私/故障指南。真实验收内容不进入 Git。

## Prepare a public tree / 准备公开树

Do not push the development repository directly: the migration baseline contains a private absolute path in history. Preserve that history locally. After committing a stable product revision, create a NEW publication candidate using:

```sh
python3 tools/prepare_public_source.py --destination dist/campuskeep-public-source
python3 tools/release_audit.py --root dist/campuskeep-public-source
```

The preparation tool refuses existing destinations and uncommitted source changes. It exports only committed tracked public source, excludes `docs/migration/`, creates a fresh local main history with non-personal author metadata and audits that full history. It does not set a remote or publish. Use a new destination on each candidate; inspect it manually and run tests/clean-install smoke from that candidate before requesting publication. Keep runtime data, live acceptance reports and build outputs outside it. A GitHub push must originate from the reviewed candidate, not the private development history.

不能直接 push 开发仓库：初始迁移历史含私人绝对路径，需本地保留。工具只导出已提交且经过扫描的公开源码，排除开发溯源目录，建立全新本地历史并扫描；拒绝覆盖或打包未提交状态。不配置 remote、不发布。每版候选使用新目录，人工复核后从该候选运行测试与安装验收。

## Publication gates / 发布门禁

- [x] Bounded profile/discovery/metadata live acceptance completed. Metadata permission limits are expected, file-body transfers are zero and canonical full-sync state stays unchanged. Raw responses/counts/identifiers remain private.
- [ ] Test the exact clean candidate's install, CLI, local server and source distribution. Audit its complete history and manually review every selected file.
- [ ] Keep the CityUHK name-use-policy question explicitly unresolved until a user-authorized determination exists. The disclaimer/free-source status is not evidence of permission. No inquiry is sent by release preparation.
- [ ] Obtain explicit GitHub push/publication authorization, choose the destination/visibility and verify namespace availability at that time.
- [ ] Set up private vulnerability reporting and inspect repository visibility/tree, CI and downloadable source after authorized publication.

Remaining optional acceptance: real cloud/assistant connector readback, Gmail OAuth, real AI providers, ASR engines/models, native reminder permissions/readback, and clean-device notarized distribution. These must remain disabled/experimental; publishing source is not a claim that the optional end-to-end workflows passed. Full-course live downloading is a separate, potentially large operation and is not repeated just to make a preview checklist green.

剩余可选验收包括真实云盘/助手连接器、Gmail、AI、ASR、系统提醒权限/回读及公证分发。源码发布不代表这些端到端功能已验收；仍需关闭或标为实验。完整课程下载是独立且可能很大的操作，不为清单好看而重跑。

## Local verification record / 本地验证记录

On 2026-09-30, bounded live profile/discovery passed and isolated metadata completed with `success_with_limits`, zero unexpected endpoint faults, zero file downloads, a valid SQLite database and no false missing/deleted conclusions. An earlier metadata attempt hit its time budget; this exposed the missing isolated resume support, which was fixed and covered by an interruption/resume regression before the successful acceptance. Completed metadata does not imply full-backup completion.

2026-09-30 已完成真实 profile/discovery 与隔离 metadata 验收；metadata 为权限受限的成功，非预期失败和文件下载为零，数据库完整，无错误缺失/删除结论。较早的一次运行达到预算边界，发现并修复了隔离恢复能力缺口；成功验收前已用中断/恢复回归验证。metadata 成功不代表完整备份。

Local regressions passed on Python 3.9.6 and 3.12.14. Five separate loopback tests passed. The disposable browser smoke verified first-run messaging, synthetic task persistence and health rendering without JavaScript errors; an optional native helper compiled and passed local ad-hoc signature verification. These are local checks on macOS 27, not clean-device macOS 14 validation, GitHub CI, native permission/readback or notarization evidence.

本机 Python 3.9.6/3.12.14 回归与五项 loopback 测试通过；一次性浏览器验证了首次运行提示、合成待办保存与健康页，无 JS 错误。可选原生助手编译及本地 ad-hoc 签名验证通过。这些是 macOS 27 本地证据，不是干净 macOS 14、公开 CI、系统权限回读或公证验收。

A separate, tightly bounded live check downloaded one small course file into private isolated storage and verified its declared size and stored checksum. No canonical history/freshness was written and no Canvas Authorization header reached another origin. This validates the product's real transfer path without running the large full sync; it does not prove an entire course-file library has been backed up.

另一次独立且严格限制的真实检查只下载一个小课程文件到私人隔离目录，核对大小与保存的校验和；未写入 canonical 历史或新鲜度，跨域请求没有携带 Canvas Authorization。它验证真实传输路径，不等同于完整课程库已备份。
