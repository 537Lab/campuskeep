# CampusKeep

[简体中文](README.md) | **English** | [Changelog](CHANGELOG.md)

A free, open-source, local-first academic workspace built for university students using **Canvas LMS**, distributed as **separate standalone packages for macOS and Windows**.  
CampusKeep automatically organizes your Canvas assignments, grades & weights, announcements, and complete course files locally and to your personal cloud drive — with both built-in AI summary/translation and one-click integration with **ChatGPT, Claude, Gemini, WorkBuddy, and NotebookLM**.

> **📖 3-Minute Visual Setup Guide (Canvas Token, One-Click Cloud Sync & External AI Connectors)**  
> 👉 **[Read `docs/SETUP_GUIDE.en.md`](docs/SETUP_GUIDE.en.md)**

> **Independent Open-Source Project Notice**: CampusKeep is an independent student project not affiliated with any university or Instructure / Canvas. All Canvas sync is strictly read-only and never submits or modifies coursework. Official Canvas pages always remain the authoritative record.

---

## Core Capabilities

### 1. Assignments, Course Grades & Visual Weekly Timetable
- **Clear Deadline & Submission Tracking**: View upcoming, submitted, and graded coursework across all courses in one place, jump directly to linked attachments, and detect silent due-date changes. Official Canvas submission status and personal progress are always kept strictly separate.
- **Course Grades & Weight Breakdown**: Dedicated per-course Grades tab pulling official Canvas assignment groups and weights to display your current score and breakdown.
- **Visual Weekly Timetable**: Import your university's `.ics` timetable or add weekly class slots manually (automatically merged with any Canvas calendar events), color-matched to your chosen course colors.
- **Native Desktop Reminders & System Calendar**: Set personal reminder times on any task to receive native OS notifications (macOS Notification Center / Windows Toast), or add individual reminders directly to Apple / System Calendar in one click.

### 2. Official Folder Library & Incremental Offline Cache
- **Exact Canvas Folder Hierarchy**: Browse and search thousands of course files in milliseconds by course, official folder tree, or category (Lectures / Assignments / Exams), with one-click native preview or file reveal.
- **Incremental Auto-Sync**: Sync on launch and on schedule (30 min – 4 hr), downloading only missing course files without duplicating existing local copies.

### 3. One-Click Cloud Sync for External AI Assistants
- **4 Cloud Drives Built In**: Authorize **Google Drive**, **OneDrive**, **Dropbox**, or **Box** directly inside CampusKeep — no desktop sync app or command line required.
- **Works with Every Major AI Tool**: Quick shortcuts for **ChatGPT, Claude, Gemini, NotebookLM, Perplexity, Grok, and Notion AI** plus one-click study prompts; for local AI tools (**WorkBuddy, Claude Desktop, Cursor, Obsidian**), open your organized local course folder directly without needing cloud storage.

### 4. Built-In AI Summary & Translation (OAuth, API Key, or Local Ollama)
- **Keyless OAuth Sign-In & OpenAI-Compatible APIs**: Sign in directly with **ChatGPT, OpenRouter, xAI Grok, MiniMax, or Qwen**, or connect any OpenAI-compatible endpoint (DeepSeek, Gemini, etc.) or local Ollama.
- **Fine-Grained Control**: Configure reasoning effort and Fast mode globally or override per item via the card options menu (Summary + Translation / Summary Only / Translation Only / Model / Effort / Fast), with smart local PDF attachment pre-selection for short assignment descriptions.

### 5. Minimalist Design, Custom Themes & Safe In-App Updates
- **Light / Dark / System** appearance with **12 calm preset colors + custom color picker** per course.
- **Optional In-App Updates**: Verified with SHA-256 and code signatures, preserving all local data and settings across versions.

---

## 3-Minute Quick Start (No Command Line Required)

### Step 1: Download the Standalone Package for Your OS
Download the latest release from **[GitHub Releases](https://github.com/537Lab/campuskeep/releases/latest)** (self-contained runtime — no Python required):

- **macOS (Apple Silicon M1/M2/M3/M4)**: Download `CampusKeep-macOS-arm64.zip`, unzip, and drag `CampusKeep.app` into `/Applications`. *(If macOS prompts on first launch, right-click `CampusKeep.app` → **Open**, or click **Open Anyway** in **System Settings → Privacy & Security**.)*
- **Windows (x64)**: Download `CampusKeep-Windows-x64.zip`, unzip, and run `CampusKeep.exe`.

### Step 2: Connect Your School Canvas (30 Seconds)
Open CampusKeep → **Settings → Canvas Credentials**:
1. Paste your school Canvas URL (any course page link works);
2. Click **"Open School Canvas Token Page ↗"**, scroll to **Approved Integrations → `+ New Access Token`**, set Purpose to `CampusKeep`, and paste the token back into CampusKeep.

![Canvas Setup](docs/assets/guide/01-canvas-setup.png)

### Step 3: Connect Cloud Storage or Built-In AI (Optional)
- **External AI Connectors**: Go to **Settings → Cloud & External AI** and authorize Google Drive, OneDrive, Dropbox, or Box — or open your local course folder directly for WorkBuddy / local AI.
- **Built-In AI**: Go to **Settings → Built-In AI**, sign in with your AI account or enter an API Key / local Ollama endpoint.

👉 See **[docs/SETUP_GUIDE.en.md](docs/SETUP_GUIDE.en.md)** for illustrated instructions and **[CHANGELOG.md](CHANGELOG.md)** for release history.

---

## Security & Privacy Boundaries

- **OS-Native Credential Storage**: Canvas tokens and AI credentials live strictly in **macOS Keychain**, **Windows DPAPI**, or `0600` private storage — never in exports or git.
- **Strictly Read-Only Canvas Sync**: Never modifies or submits anything on Canvas.
- **Non-Destructive Cloud Mirroring**: Additive-only uploads; never deletes your existing cloud files.
- **Zero Inline CSP**: Strict `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'`.

See [`DATA_INVARIANTS.md`](DATA_INVARIANTS.md) and [`docs/privacy.md`](docs/privacy.md) for full invariants.

---

<details>
<summary>Developers: Running Tests & Building from Source</summary>

```sh
git clone https://github.com/537Lab/campuskeep.git
cd campuskeep

cd tests && PYTHONPATH=../src python3 -m unittest \
  test_windows_compat test_calendar_export test_semester_archive test_demo_semester \
  test_astra_state test_astra_store test_astra_requirements test_backup \
  test_batch_download_and_import test_macos_release_packaging test_new_user_e2e_flow \
  test_desktop_sync test_beta57_ai test_v68_upgrades
cd .. && python3 tools/release_audit.py --tree-only --public-files-only

python3 tools/develop.py build-stable
python build_windows.py
```

</details>
