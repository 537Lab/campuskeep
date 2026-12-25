# CampusKeep 3-Minute Illustrated Setup Guide

[简体中文](SETUP_GUIDE.md) | **English** | [Back to README](../README.en.md)

> A complete, zero-command-line walkthrough covering installation, generating your Canvas Access Token, one-click cloud drive sync, and connecting **ChatGPT, Gemini, WorkBuddy, and NotebookLM** to read your entire course. Configure once in 3 minutes — every future update preserves all settings automatically.

---

## Table of Contents

1. [Step 0: Download & Install (macOS / Windows)](#step-0-download--install-macos--windows)
2. [Step 1: Generate & Connect Your Canvas Access Token (30s)](#step-1-generate--connect-your-canvas-access-token-30s)
3. [Step 2: One-Click Cloud Drive Sync Setup (10s)](#step-2-one-click-cloud-drive-sync-setup-10s)
4. [Step 3: Customize Auto-Sync Schedule](#step-3-customize-auto-sync-schedule)
5. [Step 4: Connect ChatGPT, Gemini, WorkBuddy, or NotebookLM](#step-4-connect-chatgpt-gemini-workbuddy-or-notebooklm)
6. [Ready-to-Use Study & Assignment Prompts](#ready-to-use-study--assignment-prompts)
7. [FAQ](#faq)

---

## Step 0: Download & Install (macOS / Windows)

Download the latest self-contained installer from **[GitHub Releases](https://github.com/537Lab/campuskeep/releases/latest)** (no Python installation needed):

| Platform | Asset | How to Install |
|---|---|---|
| **macOS (Apple Silicon M1/M2/M3/M4)** | `CampusKeep-macOS-arm64.zip` | Unzip, drag `CampusKeep.app` into `/Applications`, and double-click to launch |
| **Windows (x64)** | `CampusKeep-Windows-x64.zip` | Unzip anywhere and double-click `CampusKeep.exe` |

### First-Launch Gatekeeper Prompt on macOS
Because CampusKeep is a free independent open-source app without a paid Apple notarization certificate, macOS may show a warning on first launch (one-time only):
1. **Via UI (Recommended)**: Right-click `CampusKeep.app` in `/Applications` → **Open** → **Open**; or open **System Settings → Privacy & Security**, scroll to the bottom, and click **Open Anyway**.
2. **Via Terminal**:
   ```sh
   xattr -dr com.apple.quarantine /Applications/CampusKeep.app
   ```

### First-Launch Windows SmartScreen Prompt
Because CampusKeep is an independent open-source app without a commercial code-signing certificate, Windows Defender SmartScreen may display a prompt on first launch (one-time only). After confirming you downloaded the archive from **537Lab/campuskeep official Releases**:
1. Click **More info** in the SmartScreen dialog;
2. Click **Run anyway** to launch CampusKeep (no need to disable Windows Security).

> **Upgrading Later**: Simply replace `CampusKeep.app` (or the Windows folder) with the newer release. Your Canvas token, selected courses, sync schedule, and cloud configuration are stored separately and **inherited 100% automatically**.

---

## Step 1: Generate & Connect Your Canvas Access Token (30s)

> **Why isn't Token creation fully silent?** Every university Canvas uses institutional SSO and 2FA, and Canvas intentionally requires the student to click `+ New Access Token` once in their signed-in browser. CampusKeep provides a one-click jump link straight to the exact settings page.

### 1.1 Enter Your School Canvas URL & Jump to the Token Page
Open CampusKeep → bottom-left **Settings → Configure Credentials**:
1. Paste your school Canvas URL (pasting any course URL works — CampusKeep extracts `https://<your-school-canvas>` automatically);
2. Click **"Open School Canvas Token Page ↗"** to open `https://<your-school-canvas>/profile/settings` in your default browser.

![CampusKeep Canvas Setup Modal](assets/guide/01-canvas-setup.png)

### 1.2 Create the Access Token in Canvas
After signing in to your university Canvas:
1. Confirm you are in **Account → Settings** on the left navigation bar;
2. Scroll all the way down to **Approved Integrations** and click **`+ New Access Token`**;
3. In the popup form:
   - **Purpose**: enter `CampusKeep`
   - **Expiration Date**: **leave blank** (so it doesn't expire mid-semester)
   - Click **`Generate Token`**;
4. **Copy the token immediately** (Canvas shows it only once), switch back to CampusKeep, paste it into field #3, and click **"Save & Fetch Courses"**.

![Canvas Official Token Generation Steps](assets/guide/02-canvas-token-steps.png)

> **Security**: Your token is encrypted in **macOS Keychain** or **Windows DPAPI** and never written into any exported archive or uploaded to third-party servers.
>
> Once you select your courses, CampusKeep automatically enables the recommended default schedule (**On Launch + Every 2 Hours**) and starts syncing assignments, announcements, and course files.

---

## Step 2: Connect Google Drive / OneDrive in One Click (No Desktop Cloud App Needed)

> **Which cloud drives actually work with AI connectors?**
> - **Google Drive (Best Overall)**: **ChatGPT ✅ · Gemini ✅ · NotebookLM ✅ · WorkBuddy ✅**
> - **OneDrive (Microsoft / University)**: **ChatGPT ✅ · WorkBuddy ✅**
> - **iCloud Drive**: **Not supported** by ChatGPT, Gemini, or NotebookLM connectors — excluded from one-click sync so it never wastes your iCloud storage.
> - **No Cloud Needed**: Use **"Open Local Folder"** to connect directly with **WorkBuddy** or local desktop AI tools.

### Option 1: Direct Browser Sign-In with Your Google / Microsoft Account (Recommended for 95% of Students)
If you already have a **Google account (Gmail)** or **Microsoft / University OneDrive account**, you **do not need Google Drive for Desktop, any command line, or double disk space**:

1. Open CampusKeep **Settings → Local File Sync & Cloud**:
   - **①** Keep **"Auto-download missing course files locally"** enabled (incremental — never re-downloads existing files);
   - **②** Click **"⚡ Sign in with Google (ChatGPT / Gemini / NotebookLM)"** (or **"⚡ Sign in with Microsoft (OneDrive)"**);
2. On first run, CampusKeep automatically downloads and SHA-256 verifies the official transfer engine (~18 MB, one-time only), then opens the official Google / Microsoft sign-in page in your browser;
3. Sign in and click **Allow** (requests minimal `drive.file` permission for the `CampusKeep` folder it creates — never touches your existing personal cloud files);
4. CampusKeep automatically creates `CampusKeep` in your cloud drive and begins incremental uploads of all course files and `assistant_shared/` AI indexes.

![CampusKeep One-Click Google Drive Sign-In](assets/guide/03-cloud-oneclick.png)

> **Disable Anytime**: Click **"Disable Cloud Sync"** at any time to switch back to local-only mode immediately.
> **Non-Destructive Guarantee**: Cloud uploads are strictly additive and never delete any existing files in your cloud drive.

### Option 2: Already Have Google Drive / OneDrive / Dropbox Desktop Installed
CampusKeep also automatically detects installed AI-compatible desktop sync folders (Google Drive / OneDrive / Dropbox). Power users can expand **Advanced Cloud Settings** below to configure a custom folder path or custom `rclone` remote.

---

## Step 3: Customize Auto-Sync Schedule

In **Settings → Canvas Auto-Sync & Upload Policy**, choose the cadence that fits your workflow (**Default Recommended: On Launch + Every 2 Hours**):

- **On Launch + Every 2 Hours (Recommended Default)**
- **Custom Periodic Interval**: Every **30 / 60 / 120 / 240 minutes**
- **On Launch Only**: Zero background polling while idle
- **Manual Only**: Connects only when you click **Sync Now**

Every sync automatically runs the complete 4-stage pipeline:
**`Assignments & Announcements → Official Folder Catalog → Incremental Missing-File Download → Automatic Cloud Upload`**.

---

## Step 4: Connect ChatGPT, Gemini, WorkBuddy, or NotebookLM

Open CampusKeep **Settings → External AI Assistants (Quick Links)** to jump directly to each AI platform's connector page or copy a ready-to-use prompt:

![CampusKeep External AI Connectors & Auto-Sync Policy](assets/guide/06-ai-connectors-and-sync.png)

> **Why does each AI connector ask you to confirm once?** Connecting Google Drive or OneDrive to ChatGPT or Gemini requires your explicit OAuth approval on the official platform. You only confirm once, and it stays connected afterward.

### 4.1 ChatGPT (Google Drive / OneDrive Connector)
1. Click **"Open ChatGPT Cloud Connectors ↗"** in CampusKeep (`https://chatgpt.com/settings/plugins-settings`);
2. On first setup, click **① Browse Directory** to add **Google Drive** (or OneDrive); if already added, click **② Google Drive** to open its settings;
3. Click **③ Connect Account** to authorize your Google account;
4. Verify that the **④ Google Drive** capability toggle is enabled (setting top-level permission to Allow All avoids repetitive confirmation popups).

![ChatGPT Google Drive Connector Steps](assets/guide/04-chatgpt-connector.png)

### 4.2 Gemini (Google Workspace Connected App)
1. Click **"Open Gemini Connected Apps (Google Workspace) ↗"** in CampusKeep (`https://gemini.google.com/customize/connectors`);
2. Ensure you are on the **① Connected Apps** tab;
3. Enable **② Google Workspace** (this grants Gemini direct read access to your Google Drive `CampusKeep` folder and `assistant_shared/` indexes);
4. Optionally enable **③ Gemini Notebook** as well.

![Gemini Google Workspace Connector Steps](assets/guide/05-gemini-connector.png)

### 4.3 WorkBuddy (and Local Desktop AI Tools like Claude Desktop / Cursor)
**Local desktop AI agents like WorkBuddy do not even need a cloud drive — reading the local course folder directly is fastest and most complete:**
1. Click **"Open Local Folder (for WorkBuddy)"** in CampusKeep Settings to reveal your organized course files directory (e.g., `.../CampusKeep/Stable/data/courses`);
2. **Long-Term Project Workspace (Recommended)**: Open **WorkBuddy** → **Projects / Workspace** → **Import Local Project / Add Folder** → select that course folder (or a single course subfolder);
3. **Quick Single-Turn Analysis**: Drag any course folder or PDF slides directly into the WorkBuddy chat window;
4. **Cross-Device Sync**: If you enabled Google Drive / OneDrive desktop sync in Step 2, you can also import the mounted cloud `CampusKeep` folder into WorkBuddy.

> Security tip: Only grant WorkBuddy access to your course folder — never your entire home directory.

### 4.4 NotebookLM (Study Guides, Mind Maps & Audio Overviews)
1. Click **"Open NotebookLM ↗"** (`https://notebooklm.google.com/`);
2. Click **New Notebook** → **Add Source → Google Drive**, select your course PDFs inside `CampusKeep` (or drag local PDFs directly);
3. Generate exam study guides, audio podcasts, and citation-backed Q&A across the whole course.

---

## Ready-to-Use Study & Assignment Prompts

Click **"Copy 'Read Whole Course' Prompt"** inside CampusKeep, or use these templates directly:

### Template 1: Complete Final Exam Review Outline
```text
Please open the "CampusKeep" folder in my cloud drive (or local workspace) and read assistant_shared/GPT_START_HERE.md and assistant_shared/FILE_INDEX.md first to understand my courses and file layout.
Then, for [Course Code / Name]:
1. Synthesize the complete syllabus knowledge map and key formulas/concepts across all Lecture Slides;
2. Cross-reference past Assignments and Tutorials to highlight high-probability exam topics and common pitfalls;
3. Cite the exact source filename and page/slide number for every claim, and explicitly state if something is not covered in the slides.
```

### Template 2: Assignment Breakdown & Rubric Check
```text
Please read the assignment brief, attachments, and relevant Lecture Slides for [Assignment Name] in [Course Name] inside my "CampusKeep" folder:
1. List all mandatory deliverables, formatting rules, constraints, and grading pitfalls;
2. Map each rubric criterion to concrete steps needed for full marks;
3. Give me an actionable checklist pointing back to the specific lecture slides I should review.
```

### Template 3: Upcoming Deadlines & Recent Course Changes
```text
Please read assistant_shared/USER_TASKS.md and assistant_shared/STUDY_NEWS.md inside my "CampusKeep" folder, list all deadlines due in the next 14 days along with any recent announcement or deadline changes, and propose a day-by-day study plan for this week.
```

---

## FAQ

**Q1: I don't see the `+ New Access Token` button at the bottom of my Canvas Settings page.**
- A small number of universities disable self-service Personal Access Tokens for students. Contact your school's IT / Canvas support desk to request API token access; meanwhile, CampusKeep can still organize local course files and export offline archives.

**Q2: Will updating CampusKeep erase my token, courses, or cloud settings?**
- **Never.** All credentials, course selections, sync schedules, downloaded files, and cloud targets live in an independent user data directory and OS keychain, and are preserved automatically across upgrades.

**Q3: Can CampusKeep modify or submit my Canvas assignments?**
- **No.** Canvas sync is strictly read-only. Marking a personal study task complete only updates your local tracker and never alters your official Canvas submission status.

**Q4: ChatGPT or Gemini says it can't find my `CampusKeep` folder in Google Drive.**
- First check in CampusKeep Settings that cloud sync status shows completed (the first upload of several gigabytes may take a few minutes; subsequent syncs are incremental). Also verify that ChatGPT/Gemini is connected to the exact same Google account used by your cloud sync, and mention the folder name `CampusKeep` explicitly in your prompt.
