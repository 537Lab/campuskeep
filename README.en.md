# CampusKeep

[简体中文](README.md) | **English**

A free, open-source, local-first academic workspace for university students using Canvas LMS — built natively for **macOS and Windows**. CampusKeep automatically organizes your Canvas assignments, announcements, and complete course files locally and to your cloud drive, so you can connect **ChatGPT, Gemini, WorkBuddy, or NotebookLM** to read an entire course with source citations.

> **📖 3-Minute Visual Setup Guide (Canvas API Token, One-Click Cloud Sync, and ChatGPT / Gemini / WorkBuddy / NotebookLM Connectors)**
> 👉 **[Read the Step-by-Step Illustrated Guide `docs/SETUP_GUIDE.en.md`](docs/SETUP_GUIDE.en.md)**

> **Independent Open-Source Project Notice**: CampusKeep is an independent student project and is not affiliated with, endorsed by, or certified by any university or Instructure / Canvas. Official Canvas pages and notifications always remain the authoritative source of record. CampusKeep performs strictly read-only sync against Canvas and never submits or modifies coursework on your behalf.

---

## Key Features

1. **Due Dates & Assignment Tracking**
   - Consolidates upcoming Canvas deadlines, submission states, and linked course materials in one view, surfacing silent instructor due-date changes.
   - Strictly separates official Canvas submission status from your personal study progress — checking off a personal task never fakes an official submission.
2. **Official Folder Library & Incremental Local Downloads**
   - Preserves the exact Canvas multi-level folder structure with fast filtering by course, folder, or category, and one-click local reveal/preview.
   - Automatically downloads missing course files incrementally by default without re-downloading existing files.
3. **Key Activity Digest & Optional Built-In AI Summary / Translation**
   - Distills course announcements and assignment updates; optionally connect any OpenAI-compatible model (OpenAI / DeepSeek / Gemini / OpenRouter) or local Ollama (no key required) with 3 content modes (**Summary + Translation**, **Summary Only**, **Translation Only**) and 4 trigger policies (single manual / batch manual / auto announcements / auto all).
4. **4 AI-Ready Cloud Drives (One-Click Sign-In) & Major External AI Tools**
   - **No desktop sync app or command line — authorize once, sync silently on schedule**: One-click sign-in for **Google Drive**, **OneDrive**, **Dropbox**, and **Box**, with one-click disable anytime.
   - Direct connector shortcuts for **ChatGPT, Claude, Gemini, NotebookLM, Perplexity, Grok, and Notion AI**, plus one-click local folder reveal for **WorkBuddy / Claude Desktop / Cursor / Obsidian** (no cloud required).
5. **Auto-Sync, In-App One-Click Updates & Refined Visuals**
   - Defaults to **On Launch + Every 2 Hours** (customizable to 30 / 60 / 120 / 240 min, On Launch, or Manual), plus offline semester archives and `.ics` calendar export.
   - **Non-intrusive In-App Updates**: Choose between *Auto-Check & Notify (Recommended)*, *Auto-Download & Prompt to Restart*, or *Manual Check Only*, verified with SHA-256 + code signature and automatic rollback.
   - **True Neutral Obsidian Dark Mode & Customizable Calm Course Colors** — zero harsh warning-red defaults, all settings preserved across upgrades.
6. **Exam Rule Authority, Submission Guard & One-Click A4 Cheat Sheet**
   - **Official Exam & Grading Rules**: Aggregates exam schedules, open/closed-book policies, calculator/A4 rules, and weights from course sources, surfacing conflicting versions explicitly.
   - **Pre-Submission Guard**: Flags paired main vs. backup portals alongside allowed file extensions and naming rules to prevent wrong-portal uploads.
   - **Material Change & Local Drift Ledger**: On-demand audit per course for suspected silent replacements, local hash drift, and missing local copies without slowing startup.
   - **One-Click A4 Cheat Sheet Export (`.md`)**: Exports official exam rules, submission guards, recent announcements, and material drift into a structured Markdown cheat sheet draft.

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

> 💡 **Tip: Want AI to also read professor emails & school notices without sharing your campus password?** Follow our 3-step school-email-to-Gmail forwarding guide → **[`docs/school-email-to-ai.md`](docs/school-email-to-ai.md)**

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

---

## License

This project is licensed under the [`MITNC-1.0` (MIT + NO CLAUDE License)](LICENSE).
