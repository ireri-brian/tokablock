# Visible AI Coding Bot

A lightweight Windows desktop app that asks OpenAI or NVIDIA NIM for a small code plan, then types the proposed changes into the selected VS Code project using visible keyboard and mouse automation.

## Run

1. Install Python 3.10+ and Visual Studio Code.
2. Make sure the VS Code `code` command is available in `PATH`.
3. In PowerShell, from this folder:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   py -m pip install -r requirements.txt
   py bot.py
   ```

4. Choose a provider, enter its API key and model, select a project folder, and describe the task.
5. Select **Start autonomous**. After that, the bot applies plans without confirmation, runs only allowlisted test commands, and asks the AI to correct failures.

OpenAI uses `gpt-4o-mini` by default. NVIDIA NIM uses `meta/llama-3.1-70b-instruct` by default. Model names are editable. API keys are held only in the running app. The selected task (and any error text you explicitly enter) is sent to the provider; project files and automatically captured test output are not uploaded.

## Autonomous mode and controls

- A session runs until the AI reports completion (and any selected tests pass), you stop it, it reaches 20 iterations, or it reaches a **10-hour maximum**. It does not idle or keep editing after completion just to fill ten hours.
- The bot changes only files named in the AI plan and rejects absolute paths, `..` traversal, and `.git` paths.
- There are no per-change or per-command confirmations. To limit unattended execution, terminal commands must exactly match a built-in test-command allowlist; arbitrary shell commands are rejected. Test output is visible in the VS Code terminal and captured temporarily on this machine; only its command and exit status are sent for an automatic correction request.
- Use **Pause**, **Resume**, or **Stop** in the app. **Ctrl+Alt+Q** is the global emergency stop. PyAutoGUI's corner fail-safe is also enabled.
- The optional error box starts an autonomous correction session using the supplied diagnostics.
- Keep VS Code focused while typing. The bot uses the integrated PowerShell terminal to create required folders and opens files with VS Code shortcuts.

The bot needs an API key, project folder, and task to start. Review its final changes and test results before relying on generated code.
