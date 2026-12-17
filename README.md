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
5. Review the proposed file list and confirm before the bot types changes into VS Code.

OpenAI uses `gpt-4o-mini` by default. NVIDIA NIM uses `meta/llama-3.1-70b-instruct` by default. Model names are editable. API keys are held only in the running app and sent to the selected provider.

## Safety and controls

- The bot changes only files named in the AI plan and rejects absolute paths, `..` traversal, and `.git` paths.
- File changes require confirmation. AI-suggested terminal commands are separate, individually approved, and run visibly in the VS Code terminal.
- Use **Pause**, **Resume**, or **Stop** in the app. **Ctrl+Alt+Q** is the global emergency stop. PyAutoGUI's corner fail-safe is also enabled.
- The app does not inspect terminal output automatically. Review it in VS Code, paste build/test errors into the error box, and select **Ask AI to fix errors** for another proposed patch.
- Keep VS Code focused while typing. The bot uses the integrated PowerShell terminal to create required folders and opens files with VS Code shortcuts.

This is a minimal, single-pass coding helper: inspect the diff and run your project's tests before relying on generated changes.
