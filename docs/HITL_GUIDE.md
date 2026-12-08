# TOWIU Human-in-the-Loop (HITL) Operator Guide

> How to steer, queue, review, and control autonomous TOWIU agent runs in real time using the Next.js console and backend control plane.

---

## 1. Overview

Autonomous agents frequently drift into dead ends or modify tangential files when left completely unattended. Standard harnesses force a binary choice: wait for the agent to finish all 25 iterations or kill the entire session.

TOWIU provides a high-velocity interactive operator surface where the human acts as an active copilot:
- **Steer Mid-Flight**: Change course without aborting or losing state.
- **Queue Follow-Ups**: Stack instructions asynchronously while watching the live stream.
- **Inspect Diffs**: Review touched files in a unified side-by-side diff pane.
- **Ship with One Click**: Generate validated GitHub pull requests directly from the console.

---

## 2. Interactive Operator Controls

### A. Mid-Run Steering (`Cmd + Enter` / `Ctrl + Enter`)
When you observe the agent reading or editing an unintended file:
1. Type your directive in the prompt box (e.g., *"Stop editing database.py, the issue is solely in schema_parser.py lines 45-50"*).
2. Press **`Cmd + Enter`** (Mac) or **`Ctrl + Enter`** (Windows/Linux), or click the purple **Steer** button.
3. **What happens**:
   - The frontend sends `{ "action": "steer", "content": "..." }` over the WebSocket.
   - The daemon deposits the directive into `steer_queue`.
   - At the beginning of the agent's next iteration, the harness extracts all pending directives and injects:
     ```
     [OPERATOR MID-FLIGHT STEER]: <directive>
     Immediately adjust course according to this directive.
     ```
   - The agent adjusts course immediately without resetting the workspace, wiping scratchpads, or restarting the Docker sandbox.

### B. Asynchronous Follow-Up Queue (`Enter` while running)
You no longer have to wait for an agent to finish before giving it the next task:
1. While the agent is running (`isRunning === true`), type your next task into the input box.
2. Press **`Enter`** or click the blue **Queue** button.
3. **What happens**:
   - The task is sent to the backend with `{ "action": "chat", ... }`.
   - Because a task is active, the server enqueues it in the session's `follow_up_queue`.
   - A **Follow-Up Queue Tray** appears above the input bar showing queued items (`#1`, `#2`, ...).
   - Once the active turn finishes, the backend automatically pops the next task and starts executing it.

### C. Keyboard Shortcuts Summary

| Key Combination | When Idle | When Agent Is Running |
|---|---|---|
| **`Enter`** | Execute prompt (`action: chat`) | Queue follow-up task (`action: chat`) |
| **`Cmd + Enter`** / **`Ctrl + Enter`** | Execute prompt | **Steer agent mid-flight** (`action: steer`) |
| **`Escape`** / Stop Button | None | Abort turn (`action: cancel`) |

---

## 3. Unified Diff & Review Tab

Switch to the **Review / Diff** tab in the main console header at any time:
- **Branch & File Metrics**: Displays the current Git branch and total number of modified files.
- **Touched Files Sidebar**:
  - Files are badged with Git status:
    - <span style="color:#f59e0b;font-weight:bold;">[M]</span> Modified
    - <span style="color:#10b981;font-weight:bold;">[A]</span> Added
    - <span style="color:#ef4444;font-weight:bold;">[D]</span> Deleted
  - Clicking any file filters the diff viewer to focus exclusively on that file.
- **Colorized Unified Diff**:
  - Line-by-line syntax highlighting: green additions (`+`), red deletions (`-`), and blue hunk headers (`@@`).
- **Refresh Diff**: Re-runs `git diff` against the active workspace without interrupting agent execution.

---

## 4. One-Click GitHub Pull Request Creation

When satisfied with the agent's synthesized code:
1. In the **Review / Diff** tab, click **"Create Pull Request"**.
2. An inline drawer opens with:
   - **PR Title**: Defaults to `TOWIU: Autonomous update on <branch>`.
   - **Summary & Verification Notes**: Pre-populated markdown detailing the touched files, EvidenceGraph grounding, and verification test status.
3. Click **"Submit Pull Request"**:
   - The backend runs `gh pr create` via the local GitHub CLI.
   - If successful, a clickable direct link to the live PR (`https://github.com/.../pull/...`) is displayed.
   - If GitHub CLI is not authenticated, a formatted PR draft and branch push instruction are generated.

---

## 5. Supervised Approval Gates & Policies

TOWIU provides fine-grained security policies selected in the prompt bar:
- **`Full Access`**: The agent has full access to the terminal and tools, but commands categorized as high-impact (e.g. destructive commands, deleting files, running broad scripts) trigger an **Approval Gate**.
  - An alert banner displays the command, tool arguments, impact level, and reasons.
  - The operator clicks **Approve** or **Deny** to proceed.
- **`Safe Coding`**: The terminal shell is disabled entirely. The agent can only read files and perform safe AST code edits.

---

## 6. Selective File-Level Discard (Plandex Pattern)

When reviewing touched files in the **Review / Diff** tab:
1. Inspect the list of modified files in the sidebar.
2. If the agent modified a file you do not want changed (e.g. an unintended configuration or test file), hover over the file item.
3. Click the red **"Discard File"** button.
4. **What happens**:
   - The frontend issues `POST /git/discard-file` with `{ "path": "<file>", "session_id": "..." }`.
   - The server selectively resets only that specific file using `git checkout HEAD -- <path>` or unlinks untracked files.
   - All other modified files and the active turn session remain intact.

---

## 7. Multi-Worktree Session Management & Time-Travel Forking

In the top header rail, the **Session Switcher** dropdown enables multi-tasking:
- **`+ New Session`**: Starts a clean conversation within the root repository.
- **`+ New Worktree`**: Allocates an isolated Git worktree branch (`session/<id>`), guaranteeing that experiments and file edits do not collide with your main working tree.
- **Dynamic Swapping**: Navigating to the Monaco IDE (`/ide`) or terminal (`/terminal`) automatically scopes file listings and shell commands to the active session's worktree.
- **Time-Travel Forking**: In the streaming chat feed, every assistant response includes a **"Fork from here"** button. Clicking it forks the conversation up to that exact step into a new child session, allowing you to explore alternative solutions without losing the original exploration branch.

---

## 8. Remote Control & Voice Dictation

- **Voice Input**: Click the microphone icon next to the prompt input to dictate instructions hands-free via the Web Speech API.
- **Desktop & Webhook Notifications**: When approval gates are pending or tasks finish, TOWIU alerts your desktop and dispatches outbound webhooks to Slack or Discord.
- **Remote Gateway Tunneling**: Run `towiu tunnel` to safely expose your local daemon through Cloudflare Tunnel or Tailscale, letting you steer and review runs from mobile or external laptops.
