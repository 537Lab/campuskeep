# CampusKeep

[简体中文](README.md) | **English** | **[Live Website ↗](https://537lab.github.io/campuskeep/)** | **[Download Latest (macOS / Windows) ↗](https://github.com/537Lab/campuskeep/releases/latest)**

A free, open-source, local-first academic workspace for university students using Canvas LMS — built natively for **macOS and Windows**. Explore the full UI immediately with **zero-login Demo Mode**, then connect your own courses with strictly read-only sync and optional local + cloud organization for **ChatGPT, Gemini, WorkBuddy, or NotebookLM**.

![537Lab CampusKeep Tonight Priority Dashboard (real capture from synthetic demo semester, no real student data)](site/assets/ck-home-tonight.png)

*Screenshot captured at 2x from the built-in synthetic demo semester (no real student account data). Visit the live website: **[https://537lab.github.io/campuskeep/](https://537lab.github.io/campuskeep/)**.*

> **✨ Latest Highlights (`v6.12.0`)**
> - **Exam Countdown Strip + Interactive Target-Grade Calculator**: See every upcoming exam across the semester in a clean top strip, and drag the target-grade slider on Grades to compute the exact final exam score needed (with honest warnings whenever weights are incomplete).
> - **Trustworthy Exam Authority (Syllabus + Updates vs Conflicts)**: Parses synced `syllabus_body` alongside announcements and calendar events, distinguishing proven rule updates from true equal-time conflicts with full citations, plus fixed local-timezone and cross-year date handling.
> - **Calm Minimal Home Screen**: Top countdown → Tonight Top-3 (resubmission-required items automatically hoisted) → single-line slide/rule change alerts → due list, with technical evidence tucked under expandable details.
> - **Zero-Login Demo Mode & Pre-Exam Brief**: Explore the full workspace with realistic synthetic data (computed by the real exam-authority engine) and export a clean printable Pre-Exam Brief or `.md` draft.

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
6. **Exam Rule Conflict Check, Submission Guard & 2-Column A4 Printable Cheatsheet**
   - **Official Exam & Grading Rules**: Aggregates exam schedules, open/closed-book policies, calculator/A4 rules, and weights from course sources, automatically surfacing conflicting versions with source citations.
   - **Pre-Submission Guard**: Flags paired main vs. backup portals alongside allowed file extensions and naming rules to prevent wrong-portal uploads.
   - **Material Ledger Diff**: On-demand audit per course for suspected silent replacements, local hash drift, and missing local copies without slowing startup.
   - **2-Column A4 Printable HTML Cheatsheet & `.md` Export**: Generates a compact two-column printable HTML view (`Cmd+P` / `Ctrl+P` to save as PDF under an isolated `default-src 'none'` + nonce CSP) alongside the structured Markdown cheat sheet draft.

---

## 3-Minute Quick Start (No Command Line Required)

### Step 1: Download the Installer
Download the prebuilt package for your OS from **[GitHub Releases](https://github.com/537Lab/campuskeep/releases/latest)** (self-contained runtime — no Python installation required):

- **macOS (Apple Silicon M1/M2/M3/M4, macOS 13.0+)**: Download `CampusKeep-macOS-arm64.zip`, unzip, and drag `CampusKeep.app` into `/Applications`. *(On first launch, if macOS shows an unverified developer prompt, right-click `CampusKeep.app` → **Open**, or go to **System Settings → Privacy & Security** and click **Open Anyway**, or run `xattr -dr com.apple.quarantine /Applications/CampusKeep.app`.)*
- **Windows (64-bit x64)**: Download `CampusKeep-Windows-x64.zip`, unzip, and run `CampusKeep.exe`. *(On first launch, if Windows SmartScreen appears after verifying the official Releases source, click **More info → Run anyway**.)*

### Step 2: Connect Your School Canvas (or Try Zero-Login Demo Mode First)
On first launch you can click **"先看示例学期（免登录）" (Explore Demo Semester)** to inspect the entire app without signing in. When ready to connect your real courses, open **Settings → Configure Credentials**:
1. Paste your school Canvas URL (pasting any course page link works — CampusKeep extracts the base origin automatically);
2. Click **"Open School Canvas Token Page ↗"**, sign in, scroll to **Approved Integrations → `+ New Access Token`**, set Purpose to `CampusKeep`, leave Expiration empty, and paste the generated token back into CampusKeep.

> **Honest Note on University Restrictions**: Some universities disable student-created **`+ New Access Token`** access in Canvas. If your Canvas Settings page does not show an **Approved Integrations** or **`+ New Access Token`** button, direct token sync is currently unavailable for your institution — you can still explore the full UI anytime via zero-login Demo Mode (`先看示例学期（免登录）`), or ask your school IT whether personal read-only API tokens can be enabled. CampusKeep never asks for your campus password.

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
