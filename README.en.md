# CampusKeep

[简体中文](README.md) | **English**

A free, open-source, local-first academic workspace for university students using Canvas LMS — built natively for **macOS and Windows**. CampusKeep automatically organizes your Canvas assignments, announcements, and complete course files locally and to your cloud drive, so you can connect **ChatGPT, Gemini, WorkBuddy, or NotebookLM** to read an entire course with source citations.

> **📖 3-Minute Visual Setup Guide (Canvas API Token, One-Click Cloud Sync, and ChatGPT / Gemini / WorkBuddy / NotebookLM Connectors)**
> 👉 **[Read the Step-by-Step Illustrated Guide `docs/SETUP_GUIDE.en.md`](docs/SETUP_GUIDE.en.md)**

> **Independent Open-Source Project Notice**: CampusKeep is an independent student project and is not affiliated with, endorsed by, or certified by any university or Instructure / Canvas. Official Canvas pages and notifications always remain the authoritative source of record. CampusKeep performs strictly read-only sync against Canvas and never submits or modifies coursework on your behalf.

---

## Key Features

1. **Due Dates, Course Grades & Visual Weekly Timetable**
   - Consolidates upcoming Canvas deadlines, submission states, and **graded items** in one view, surfacing silent instructor due-date changes.
   - Built-in **Course Grades** tab pulls official Canvas assignment groups & weights to show your current weighted score and grade breakdown.
   - **Visual Weekly Timetable** merges Canvas calendar events with school `.ics` timetable imports and manual slots, color-matched to your course colors.
   - Includes **native desktop due reminders** and **one-click add to Apple / System Calendar**, strictly separating official Canvas status from personal progress.
2. **Official Folder Library & Incremental Local Downloads**
   - Preserves the exact Canvas multi-level folder structure with fast debounced search by course, folder, or category, and one-click local reveal/preview.
   - Automatically downloads missing course files incrementally by default without re-downloading existing files.
3. **Key Activity Digest & Built-In AI Summary / Translation (OAuth Supported)**
   - Distills course announcements and assignment updates; supports **one-click OAuth sign-in for ChatGPT, OpenRouter, xAI Grok, MiniMax, and Qwen**, plus any OpenAI-compatible API or local Ollama.
   - Supports **Reasoning Effort** and **Fast Mode** both globally and via a **per-call override menu** on every assignment or announcement card (Summary + Translation / Summary Only / Translation Only / Model / Effort / Fast).
4. **4 AI-Ready Cloud Drives (One-Click Sign-In) & Major External AI Tools**
   - One-click sign-in for **Google Drive**, **OneDrive**, **Dropbox**, and **Box**, with clear authorization status and one-click disable anytime.
   - Direct connector shortcuts for **ChatGPT, Claude, Gemini, NotebookLM, Perplexity, Grok, and Notion AI**, plus one-click local folder reveal for **WorkBuddy / Claude Desktop / Cursor / Obsidian**.
5. **Auto-Sync, In-App One-Click Updates & Minimalist Design**
   - Defaults to **On Launch + Every 2 Hours** (customizable), plus offline semester archives and native `.ics` calendar export with automatic file reveal.
   - **Non-intrusive In-App Updates**: Choose between *Auto-Check & Notify*, *Auto-Download & Prompt to Restart*, or *Manual Check Only*, verified with SHA-256 + code signature and automatic rollback.
   - **Light / Dark / System** appearance with **12 calm preset colors + custom color picker** for every course.

---

## 3-Minute Quick Start (No Command Line Required)

### Step 1: Download the Installer
Download the prebuilt package for your OS from **[GitHub Releases](https://github.com/537Lab/campuskeep/releases/latest)** (self-contained runtime — no Python installation required):

- **macOS (Apple Silicon M1/M2/M3/M4)**: Download `CampusKeep-macOS-arm64.zip`, unzip, and drag `CampusKeep.app` into `/Applications`. *(On first launch, if macOS shows an unverified developer prompt, right-click `CampusKeep.app` → **Open**, or go to **System Settings → Privacy & Security** and click **Open Anyway**.)*
- **Windows (x64)**: Download `CampusKeep-Windows-x64.zip`, unzip, and run `CampusKeep.exe`.

### Step 2: Connect Your School Canvas (30 Seconds)
Open CampusKeep → **Settings → Configure Credentials**:
1. Paste your school Canvas URL (pasting any course page link works — CampusKeep extracts the base origin automatically);
2. Click **"Open School Canvas Token Page ↗"**, sign in, scroll to **Approved Integrations → `+ New Access Token`**, set Purpose to `CampusKeep`, leave Expiration empty, and paste the generated token back into CampusKeep.

![Canvas Setup Modal](docs/assets/guide/01-canvas-setup.png)

### Step 3: Connect Google Drive / OneDrive in One Click (No Desktop Cloud App Needed)
Open **Settings → Local File Sync & Cloud** and click **"⚡ Sign in with Google (ChatGPT / Gemini / NotebookLM)"** (or Microsoft OneDrive). Approve once in your browser — CampusKeep automatically creates a `CampusKeep` folder in your cloud drive and syncs all course files incrementally with zero command line and zero desktop sync client required (and can be disabled anytime in one click; for WorkBuddy or local AI, simply click **"Open Local Folder"** with no cloud needed).

![One-Click Google Drive Sign-In](docs/assets/guide/03-cloud-oneclick.png)

👉 **For complete step-by-step screenshots covering Canvas, Cloud Sync, ChatGPT, Gemini, WorkBuddy, NotebookLM, Prompts, and FAQ**, see **[docs/SETUP_GUIDE.en.md](docs/SETUP_GUIDE.en.md)**.

---

## Security & Privacy Boundaries

- **OS-Native Credential Storage**: Canvas Access Tokens and optional AI API keys are stored strictly in **macOS Keychain** or **Windows DPAPI** — never written to plaintext exports, archives, or git.
- **Read-Only Canvas Sync**: Never writes to or submits anything on Canvas.
- **Non-Destructive Cloud Mirroring**: Additive-only uploads; never deletes your existing personal cloud files.
- **Zero Inline CSP**: Strict `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'`.

See [`DATA_INVARIANTS.md`](DATA_INVARIANTS.md) and [`docs/privacy.md`](docs/privacy.md) for full engineering contracts.

---

<details>
<summary>Developers: Running Tests & Building from Source</summary>

```sh
# Clone repository
git clone https://github.com/537Lab/campuskeep.git
cd campuskeep

# Run cross-platform unit tests & public release audit
cd tests && PYTHONPATH=../src python3 -m unittest \
  test_windows_compat test_calendar_export test_semester_archive test_demo_semester \
  test_astra_state test_astra_store test_astra_requirements test_backup \
  test_batch_download_and_import test_macos_release_packaging test_new_user_e2e_flow
cd .. && python3 tools/release_audit.py --tree-only --public-files-only

# Build self-contained macOS Stable .app
python3 tools/develop.py build-stable

# Build standalone Windows bundle
python build_windows.py
```

</details>
