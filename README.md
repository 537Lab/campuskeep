# CampusKeep

**Own your academic history. · 掌控你自己的学业历史。**

An open-source, local-first academic workspace for **macOS & Windows** students using Canvas LMS — completely redesigned in **v6.3 (Atelier Edition)** to solve real daily study pain points without cloud lock-in or AI subscriptions.

一款专为 Canvas 高校学习者打造的免费开源、本地优先（Local-First）跨平台学习工作台，原生支持 **macOS 与 Windows 双端**。

![Studio Frost Today Command Deck](docs/assets/today-light.png)

> **Independent student project — not official. / 独立开源项目声明**：CampusKeep is not affiliated with, endorsed by, sponsored by, or officially certified by any university (including CityUHK) or Instructure / Canvas. Official course pages and Canvas notifications always remain the authoritative source of record. Preserving authorized local copies grants no redistribution rights.

---

## Why CampusKeep 6.3? / 彻底解决了什么真实痛点？

1. **DDL 刺客无所遁形（7-Day Workload Pulse + Diff Tracking）**
   - Home **7-Day Workload Pulse Strip** separates official Canvas due dates from your personal study targets day-by-day — click any day card to focus instantly.
   - Automatic before/after deadline change comparison (`11/27 → 11/29`) so silent instructor due-date edits never catch you off guard.
2. **官方提交义务 vs 个人学习节奏严格双轨隔离（Two-Track Safety）**
   - Marking a personal step done **never fakes a Canvas submission** and **never strikes out an unsubmitted Canvas assignment**.
   - Already submitted on Canvas, still polishing your lab notes? Clearly displays `Canvas 已提交 · 继续复盘`.
3. **双视图任务工作台 + 内置专注番茄钟（Board + Pomodoro）**
   - Seamlessly switch between a dual-track task table and a **4-column Kanban Board** (`待处理 / 进行中 / 待核对 / 个人已完成`).
   - Built-in floating **Focus Study Timer (15m / 25m / 45m)** lets you launch deep focus directly from any assignment and switch pages uninterrupted.
4. **一键打包离线学期档案 & 标准日历 `.ics`（Own Your History）**
   - Export selected courses into a self-contained zero-external-link HTML museum + SHA-256 `MANIFEST.json` + honest `COVERAGE.md` gap report + verified local course files + portable `.zip` — **never embeds credentials or tokens**.
   - Export standard RFC 5545 **`.ics` Academic Calendar** (`official` / `personal` / `both`) into Apple Calendar, Outlook, or Google Calendar.
5. **macOS + Windows 双端原生级体验**
   - **macOS**: Native Swift desktop host (`CampusKeep.app`) + macOS Keychain + Finder integration + `⌘K` global command palette.
   - **Windows**: Native desktop launcher (`windows/CampusKeep.bat` / `build_windows.py`) + Windows DPAPI encrypted credential store (`CryptProtectData`) + Explorer integration + `Ctrl+K` command palette.

![Midnight Obsidian & Board with Focus Timer](docs/assets/today-dark.png)

| 四列看板 + 悬浮番茄专注钟 | 零外链自包含离线学期档案 |
|---|---|
| ![Kanban Board & Pomodoro](docs/assets/board-focus.png) | ![Offline Semester Archive](docs/assets/offline-archive.png) |

---

## Quick Start / 快速上手

### Run Instant Synthetic Demo (macOS & Windows) / 秒启离线演示版
No Canvas token or personal account required:

```sh
git clone https://github.com/537Lab/campuskeep.git
cd campuskeep
python3 tools/build_demo.py --output-root ./demo-out --runtime-resources /path/to/optional-resources --port 18603
```

Or run the cross-platform unit test suite (macOS / Windows / Linux Python 3.9+):

```sh
# macOS / Linux (set TMPDIR to a non-symlink directory on macOS for O_NOFOLLOW history checks)
PYTHONPATH=src:tests python3 -m unittest discover -s tests -p "test_windows_compat.py"
PYTHONPATH=src:tests python3 -m unittest test_calendar_export test_semester_archive test_demo_semester test_astra_state test_astra_store test_astra_requirements
```

### Windows Native Launcher / Windows 使用与构建

```powershell
# Launch local workbench GUI / Edge App Window
windows\CampusKeep.bat

# Or package standalone Windows distribution
python build_windows.py
```

### macOS Native Desktop Build / macOS 打包

```sh
python3 tools/develop.py build-beta
python3 tools/develop.py build-stable
```

---

## Security & Data Invariants / 安全与核心铁律

- **Zero Inline CSP**: Strict `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'`.
- **OS-Native Secret Storage**: Tokens live strictly in **macOS Keychain** or **Windows DPAPI** (`%LOCALAPPDATA%\CampusKeep\credentials`), never committed to git or written to exported HTML/ICS/JSON bundles.
- **Honest Offline Boundaries**: Cached snapshots never pretend to be live submission receipts; unverified items remain clearly grouped under **待核对**.
- **Public Release Audit**: Every release commit passes `tools/release_audit.py` and `tools/prepare_public_source.py` to verify zero credentials, personal paths, or private course artifacts.

See [`DATA_INVARIANTS.md`](DATA_INVARIANTS.md), [`PROJECT_EXECUTION_CONTRACT.md`](PROJECT_EXECUTION_CONTRACT.md), and [`docs/privacy.md`](docs/privacy.md) for engineering contracts.
