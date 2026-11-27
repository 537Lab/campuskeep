# CampusKeep identifier registry

Brand, repository, CLI, target package, audience, and product scope are defined in [PROJECT_EXECUTION_CONTRACT.md](PROJECT_EXECUTION_CONTRACT.md). This registry records the stable identifiers used by the **new public installation only**. A matching name does not mean an existing private installation, local dataset, Keychain item, reminder list, or cloud folder has been migrated.

| Role | New public installation identifier | Compatibility / behavior | Status |
| --- | --- | --- | --- |
| Canonical application-state root | `~/Library/Application Support/CampusKeep/` | Contains `config.json`, `app/`, and `data/`; the existing CityU Study private root is not moved or migrated | Frozen for new installs |
| Large academic library root | `data/courses/`; recordings at configured `recordings_root` (default `~/Documents/Class Recordings`) | User may configure the recordings root; keep one writable canonical location for each data class | Current default implemented |
| macOS app bundle identifier | `io.github.537lab.campuskeep.app` | Build script writes this exact bundle identifier | Frozen for new builds; native release acceptance pending |
| Native app bundle and executable | `~/Applications/CampusKeep.app/Contents/MacOS/CampusKeep` | Application display name is CampusKeep | Frozen for new builds; build/sign/readback acceptance pending |
| launchd label prefix | `io.github.537lab.campuskeep` | Installer registers `.sync` and `.web`; adds `.mail` only when Gmail polling is enabled | Frozen for new installs |
| Canvas token Keychain service | `io.github.537lab.campuskeep.canvas-token` | Only the new public app writes this service | Frozen for new installs; old credentials are not copied |
| Gmail OAuth Keychain services | `io.github.537lab.campuskeep.gmail-client`, `io.github.537lab.campuskeep.gmail-readonly` | Client credentials and read-only tokens remain local | Frozen for new installs; Gmail is optional and disabled by default |
| rclone config password Keychain service | `io.github.537lab.campuskeep.rclone-config` | Used only if the user enables encrypted rclone config | Frozen for new installs |
| Native URL scheme | `campuskeep://` | Used to open local task details from managed reminders | Frozen for new builds; native release acceptance pending |
| Reminder list and record marker | `CampusKeep 学习事项`; `CampusKeepKey:` | Bridge manages only the dedicated list and records with the marker; it does not migrate/rename a previous list | Frozen for new builds; reminder bridge acceptance pending |
| Local UI port | `127.0.0.1:18474` | Loopback-only interface | Implemented; clean-machine port conflict test remains a release check |
| Config environment override | `CAMPUSKEEP_CONFIG` | Takes precedence over the legacy `CANVAS_STUDY_CONFIG` alias | Frozen for new installs; alias retained for compatible callers |
| Transcription output schema | `canvas-study-transcript`, `schema_version: 1` | Current public payload keeps this legacy-worded schema ID; consumers must continue to recognize it | Current output contract; do not rename without migration |
| Cloud mirror directory | Local-folder adapter creates `CampusKeep/`; rclone remote points directly to a dedicated folder such as `mydrive:CampusKeep` | In either mode use a newly created, dedicated empty location; cloud data is derived, not canonical | Frozen for new installs; cloud provider and GPT readback remain separately gated |

## Legacy-install protection

This source tree does **not** migrate or rename any user's private CityU Study installation. The installer checks for these known old launch-agent labels before registering scheduled public writers:

- `hk.cityu.study-sync`
- `hk.cityu.study-workbench`
- `org.canvas-study-library.sync`
- `org.canvas-study-library.web`
- `org.canvas-study-library.mail`

If one of those launch-agent files is present, scheduled installation is refused. Do not bypass that preflight with repeated installs or use `--no-launchd` as a migration workaround. A future migration must inventory jobs and credentials, back up the canonical state and academic files, coordinate writers, migrate and verify data, switch to exactly one active writer, and retain the prior copy read-only until rollback is no longer needed. The legacy environment variable alias above is supported only for configuration-path compatibility; it does not migrate data or credentials.

Repository namespace and account ownership must be checked immediately before publication. Passing local identifier tests proves internal consistency only; it does not prove that the GitHub namespace is available or that the optional native app has passed real-machine authorization and reminder readback.

Check repository and package namespace availability again immediately before publication or package registration. A local absence check is not a namespace reservation.
