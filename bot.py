import json
import os
import random
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from tkinter import END, Tk, filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import pyautogui
import pyperclip
from pynput import keyboard


PROVIDERS = {
    "OpenAI": {
        "url": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4o-mini",
    },
    "NVIDIA NIM": {
        "url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "model": "meta/llama-3.1-70b-instruct",
    },
}
MAX_FILES = 12
MAX_COMMANDS = 10
MAX_COMMAND_LENGTH = 500
MAX_RESPONSE_BYTES = 2_000_000


class BotError(Exception):
    pass


def _extract_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise BotError("The AI response did not contain a JSON plan.")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise BotError("The AI returned an invalid JSON plan: " + str(exc)) from exc


def request_plan(provider, api_key, model, task, workspace):
    endpoint = PROVIDERS[provider]["url"]
    system_prompt = (
        "You are a coding assistant. Return only a JSON object with this shape: "
        '{"summary":"short summary","files":[{"path":"relative/path","content":"complete UTF-8 file content"}],'
        '"commands":["optional project-local shell command"]}. '
        "Include complete file contents for every file to create or modify. "
        "Do not include markdown fences. Use paths relative to the project root. "
        "Do not request secrets or include unrelated files. Prefer a small, focused change. "
        "Commands are suggestions only and will require user approval."
    )
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": "Project folder: " + str(workspace) + "\nTask:\n" + task,
            },
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=data,
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            response_data = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        detail = exc.read(4000).decode("utf-8", errors="replace")
        raise BotError("AI provider returned HTTP " + str(exc.code) + ": " + detail) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise BotError("Could not reach the AI provider: " + str(exc)) from exc

    if len(response_data) > MAX_RESPONSE_BYTES:
        raise BotError("The AI response exceeded the 2 MB safety limit.")
    try:
        api_response = json.loads(response_data.decode("utf-8"))
        content = api_response["choices"][0]["message"]["content"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise BotError("The AI provider returned an unexpected response.") from exc

    plan = _extract_json(content)
    return validate_plan(plan, workspace)


def validate_plan(plan, workspace):
    if not isinstance(plan, dict):
        raise BotError("The AI plan must be a JSON object.")
    raw_files = plan.get("files")
    raw_commands = plan.get("commands", [])
    if not isinstance(raw_files, list) or not raw_files:
        raise BotError("The AI plan did not include any files.")
    if len(raw_files) > MAX_FILES:
        raise BotError("The plan contains more than " + str(MAX_FILES) + " files.")
    if (
        not isinstance(raw_commands, list)
        or len(raw_commands) > MAX_COMMANDS
        or not all(
            isinstance(command, str)
            and command.strip()
            and len(command) <= MAX_COMMAND_LENGTH
            and "\n" not in command
            and "\r" not in command
            for command in raw_commands
        )
    ):
        raise BotError("The plan contains an invalid terminal command.")

    root = Path(workspace).resolve()
    files = []
    seen = set()
    for entry in raw_files:
        if not isinstance(entry, dict):
            raise BotError("A file entry in the AI plan is invalid.")
        name = entry.get("path")
        content = entry.get("content")
        if not isinstance(name, str) or not name.strip() or not isinstance(content, str):
            raise BotError("Every planned file needs a relative path and string content.")
        relative = Path(name.replace("\\", "/"))
        if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
            raise BotError("Unsafe file path in AI plan: " + name)
        if any(
            any(character in part for character in '<>:"|?*')
            or part.endswith((" ", "."))
            for part in relative.parts
        ):
            raise BotError("Invalid Windows file path in AI plan: " + name)
        if relative.parts[0].lower() == ".git":
            raise BotError("The AI plan cannot modify the .git directory.")
        target = (root / relative).resolve()
        try:
            if os.path.commonpath((str(root), str(target))) != str(root):
                raise BotError("Unsafe file path in AI plan: " + name)
        except ValueError as exc:
            raise BotError("Unsafe file path in AI plan: " + name) from exc
        if target.exists() and not target.is_file():
            raise BotError("A planned file path is already a directory: " + name)
        key = str(target).casefold()
        if key in seen:
            raise BotError("The AI plan contains a duplicate file path.")
        seen.add(key)
        files.append({"path": relative.as_posix(), "target": target, "content": content})

    return {
        "summary": str(plan.get("summary", "Generated code changes")),
        "files": files,
        "commands": raw_commands,
    }


class CodingBot:
    def __init__(self, root):
        self.root = root
        self.root.title("Visible AI Coding Bot")
        self.root.geometry("760x800")
        self.root.minsize(650, 650)

        self.pause_event = threading.Event()
        self.pause_event.set()
        self.stop_event = threading.Event()
        self.busy = False
        self.current_plan = None
        self.hotkey_listener = None

        self.provider = ttk.Combobox(root, values=list(PROVIDERS), state="readonly")
        self.provider.set("OpenAI")
        self.provider.bind("<<ComboboxSelected>>", self._provider_changed)
        self.api_key = ttk.Entry(root, show="*")
        self.model = ttk.Entry(root)
        self.workspace = ttk.Entry(root)
        self.workspace.insert(0, str(Path.cwd()))
        self.task = ScrolledText(root, height=7, wrap="word")
        self.errors = ScrolledText(root, height=4, wrap="word")
        self.status = ttk.Label(root, text="Ready. Emergency stop: Ctrl+Alt+Q")
        self.activity = ScrolledText(root, height=9, wrap="word", state="disabled")
        self.run_commands_button = ttk.Button(
            root, text="Review / run suggested commands", command=self.run_commands, state="disabled"
        )
        self.pause_button = ttk.Button(root, text="Pause", command=self.toggle_pause, state="disabled")
        self.stop_button = ttk.Button(root, text="Stop", command=self.stop, state="disabled")
        self.start_button = ttk.Button(root, text="Start coding", command=self.start)
        self.fix_button = ttk.Button(root, text="Ask AI to fix errors", command=self.fix_errors)

        self._layout()
        self._provider_changed()
        try:
            self.hotkey_listener = keyboard.GlobalHotKeys({"<ctrl>+<alt>+q": self._emergency_stop})
            self.hotkey_listener.start()
        except OSError as exc:
            self._log("Global emergency shortcut unavailable: " + str(exc))
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _layout(self):
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        row = 0

        ttk.Label(frame, text="AI provider").grid(row=row, column=0, sticky="w", pady=4)
        self.provider.grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        ttk.Label(frame, text="API key (used for this session only)").grid(row=row, column=0, sticky="w", pady=4)
        self.api_key.grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        ttk.Label(frame, text="Model").grid(row=row, column=0, sticky="w", pady=4)
        self.model.grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        ttk.Label(frame, text="Project folder").grid(row=row, column=0, sticky="w", pady=4)
        workspace_frame = ttk.Frame(frame)
        workspace_frame.grid(row=row, column=1, sticky="ew", pady=4)
        workspace_frame.columnconfigure(0, weight=1)
        self.workspace.grid(in_=workspace_frame, row=0, column=0, sticky="ew")
        ttk.Button(workspace_frame, text="Browse...", command=self.browse).grid(row=0, column=1, padx=(6, 0))
        row += 1
        ttk.Label(frame, text="Coding task").grid(row=row, column=0, sticky="nw", pady=4)
        self.task.grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        ttk.Label(frame, text="Build/test errors to fix (optional)").grid(row=row, column=0, sticky="nw", pady=4)
        self.errors.grid(row=row, column=1, sticky="ew", pady=4)
        row += 1
        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew", pady=8)
        self.start_button.pack(in_=buttons, side="left")
        self.fix_button.pack(in_=buttons, side="left", padx=6)
        self.pause_button.pack(in_=buttons, side="left", padx=6)
        self.stop_button.pack(in_=buttons, side="left")
        self.run_commands_button.pack(in_=buttons, side="right")
        row += 1
        self.status.grid(row=row, column=0, columnspan=2, sticky="w", pady=(3, 5))
        row += 1
        ttk.Label(frame, text="Live activity").grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1
        self.activity.grid(row=row, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
        frame.rowconfigure(row, weight=1)

    def _provider_changed(self, _event=None):
        self.model.delete(0, END)
        self.model.insert(0, PROVIDERS[self.provider.get()]["model"])

    def browse(self):
        selected = filedialog.askdirectory(initialdir=self.workspace.get() or str(Path.cwd()))
        if selected:
            self.workspace.delete(0, END)
            self.workspace.insert(0, selected)

    def _log(self, text):
        self.activity.configure(state="normal")
        self.activity.insert(END, text + "\n")
        self.activity.see(END)
        self.activity.configure(state="disabled")

    def _set_status(self, text):
        self.status.configure(text=text)

    def _get_inputs(self):
        provider = self.provider.get()
        key = self.api_key.get().strip()
        model = self.model.get().strip()
        task = self.task.get("1.0", END).strip()
        workspace_text = self.workspace.get().strip()
        if provider not in PROVIDERS or not key or not model or not task or not workspace_text:
            raise BotError("Choose a provider, enter its API key and model, task, and project folder.")
        workspace = Path(workspace_text).expanduser().resolve()
        if not workspace.is_dir():
            raise BotError("The selected project folder does not exist.")
        return provider, key, model, task, workspace

    def start(self):
        self._begin(fix=False)

    def fix_errors(self):
        if not self.errors.get("1.0", END).strip():
            messagebox.showinfo("No error output", "Paste build or test output in the error box first.")
            return
        self._begin(fix=True)

    def _begin(self, fix):
        if self.busy:
            return
        try:
            provider, key, model, task, workspace = self._get_inputs()
        except BotError as exc:
            messagebox.showerror("Cannot start", str(exc))
            return
        if fix:
            task += "\n\nFix this reported build/test output without unrelated changes:\n"
            task += self.errors.get("1.0", END).strip()
        if os.name != "nt":
            messagebox.showerror("Windows required", "Visible VS Code automation is supported on Windows.")
            return
        if not shutil.which("code"):
            messagebox.showerror(
                "VS Code command not found",
                "Install VS Code and enable its 'code' command in PATH, then restart this app.",
            )
            return
        self.busy = True
        self.pause_event.set()
        self.stop_event.clear()
        self.start_button.configure(state="disabled")
        self.fix_button.configure(state="disabled")
        self.pause_button.configure(state="normal", text="Pause")
        self.stop_button.configure(state="normal")
        self._set_status("Requesting a plan...")
        self._log("Sending task to " + provider + "...")
        threading.Thread(
            target=self._generate,
            args=(provider, key, model, task, workspace),
            daemon=True,
        ).start()

    def _generate(self, provider, key, model, task, workspace):
        try:
            plan = request_plan(provider, key, model, task, workspace)
            self.root.after(0, self._confirm_plan, plan, workspace)
        except BotError as exc:
            message = "Stopped." if self.stop_event.is_set() else "Request failed: " + str(exc)
            self.root.after(0, self._finish, message)

    def _confirm_plan(self, plan, workspace):
        if self.stop_event.is_set():
            self._finish("Stopped before applying changes.")
            return
        self.current_plan = plan
        self.run_commands_button.configure(state="disabled")
        descriptions = "\n".join("  " + item["path"] for item in plan["files"])
        self._log("Plan: " + plan["summary"])
        self._log("Files:\n" + descriptions)
        if plan["commands"]:
            self._log(str(len(plan["commands"])) + " suggested terminal command(s) require separate approval.")
            self.run_commands_button.configure(state="normal")
        question = (
            plan["summary"] + "\n\n"
            + "\n".join(item["path"] for item in plan["files"])
            + "\n\nApply these changes visibly in VS Code?"
        )
        if messagebox.askyesno("Review proposed changes", question) and not self.stop_event.is_set():
            threading.Thread(target=self._apply_plan, args=(plan, workspace), daemon=True).start()
        elif self.stop_event.is_set():
            self._finish("Stopped before applying changes.")
        else:
            self._finish("Changes were not applied.")

    def _wait(self, duration):
        end = time.monotonic() + duration
        while time.monotonic() < end:
            if self.stop_event.is_set():
                return False
            if not self.pause_event.is_set():
                self.root.after(0, self._set_status, "Paused. Press Resume to continue.")
                self.pause_event.wait()
                if self.stop_event.is_set():
                    return False
            self.stop_event.wait(min(0.1, max(0, end - time.monotonic())))
        return not self.stop_event.is_set()

    def _type_text(self, text):
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        index = 0
        while index < len(text):
            if self.stop_event.is_set():
                return False
            if not self.pause_event.is_set():
                self.root.after(0, self._set_status, "Paused. Press Resume to continue.")
                self.pause_event.wait()
                if self.stop_event.is_set():
                    return False
            chunk_size = random.randint(24, 58)
            chunk = text[index:index + chunk_size]
            if chunk.isascii() and "\n" not in chunk and "\t" not in chunk:
                pyautogui.write(chunk, interval=random.uniform(0.018, 0.045))
            else:
                pyperclip.copy(chunk)
                pyautogui.hotkey("ctrl", "v")
            index += len(chunk)
            if not self._wait(random.uniform(0.12, 0.5)):
                return False
        return True

    def _apply_plan(self, plan, workspace):
        try:
            self.root.after(0, self._set_status, "Opening the selected project in VS Code...")
            subprocess.Popen(["code", "--reuse-window", str(workspace)])
            if not self._wait(3.0):
                self.root.after(0, self._finish, "Stopped.")
                return
            pyautogui.hotkey("win", "up")
            if not self._wait(0.6):
                self.root.after(0, self._finish, "Stopped.")
                return
            self._move_to_editor()

            directories = sorted(
                {item["target"].parent for item in plan["files"] if item["target"].parent != workspace},
                key=str,
            )
            for directory in directories:
                if not self._wait(0.25):
                    self.root.after(0, self._finish, "Stopped.")
                    return
                relative_dir = directory.relative_to(workspace).as_posix()
                escaped_path = str(directory).replace("'", "''")
                self.root.after(0, self._set_status, "Creating folder " + relative_dir + " in VS Code...")
                pyautogui.hotkey("ctrl", "grave")
                if not self._wait(0.7):
                    self.root.after(0, self._finish, "Stopped.")
                    return
                command = "New-Item -ItemType Directory -Force -Path '" + escaped_path + "' | Out-Null"
                if not self._type_text(command):
                    self.root.after(0, self._finish, "Stopped.")
                    return
                pyautogui.press("enter")
                if not self._wait(0.8):
                    self.root.after(0, self._finish, "Stopped.")
                    return
                pyautogui.hotkey("ctrl", "grave")
                if not self._wait(0.3):
                    self.root.after(0, self._finish, "Stopped.")
                    return

            for item in plan["files"]:
                if self.stop_event.is_set():
                    break
                relative = item["path"]
                target = item["target"]
                self.root.after(0, self._set_status, "Editing " + relative + "...")
                self.root.after(0, self._log, "Opening " + relative)
                pyautogui.moveTo(
                    int(pyautogui.size().width * 0.65),
                    int(pyautogui.size().height * 0.42),
                    duration=random.uniform(0.25, 0.6),
                )
                if target.is_file():
                    pyautogui.hotkey("ctrl", "p")
                    if not self._wait(0.35) or not self._type_text(relative.replace("\\", "/")):
                        break
                    pyautogui.press("enter")
                    if not self._wait(random.uniform(1.0, 1.8)):
                        break
                else:
                    pyautogui.hotkey("ctrl", "n")
                    if not self._wait(0.6):
                        break

                pyautogui.click()
                pyautogui.hotkey("ctrl", "a")
                if not self._type_text(item["content"]):
                    break
                self.root.after(0, self._set_status, "Saving " + relative + "...")
                if target.is_file():
                    pyautogui.hotkey("ctrl", "s")
                else:
                    pyautogui.hotkey("ctrl", "shift", "s")
                    if not self._wait(1.0) or not self._type_text(str(target)):
                        break
                    pyautogui.press("enter")
                    if not self._wait(1.0):
                        break
                if not self._wait(random.uniform(0.8, 1.5)):
                    break
                pyautogui.moveTo(
                    int(pyautogui.size().width * random.uniform(0.58, 0.75)),
                    int(pyautogui.size().height * random.uniform(0.38, 0.6)),
                    duration=random.uniform(0.3, 0.7),
                )
                pyautogui.scroll(-2)
                if not self._wait(random.uniform(0.6, 1.2)):
                    break
                pyautogui.hotkey("ctrl", "home")
                if not self._wait(random.uniform(0.5, 1.1)):
                    break

            if self.stop_event.is_set():
                self.root.after(0, self._finish, "Stopped. Any unsaved partial edit is visible in VS Code.")
            else:
                self.root.after(0, self._finish, "All planned files were typed and saved in VS Code.")
        except (OSError, RuntimeError, ValueError, TypeError,
                pyautogui.PyAutoGUIException, pyperclip.PyperclipException) as exc:
            self.root.after(0, self._finish, "Automation failed: " + str(exc))

    def _move_to_editor(self):
        size = pyautogui.size()
        pyautogui.moveTo(
            int(size.width * 0.65),
            int(size.height * 0.42),
            duration=random.uniform(0.3, 0.7),
        )
        self._wait(0.4)

    def run_commands(self):
        plan = self.current_plan
        if not plan or not plan["commands"]:
            return
        if self.busy:
            messagebox.showinfo("Still working", "Wait for file editing to finish before running commands.")
            return
        if not messagebox.askyesno(
            "Review terminal commands",
            "Each command will be shown for separate approval and typed into the VS Code terminal.\n\nContinue?",
        ):
            return
        self.busy = True
        self.stop_event.clear()
        self.pause_event.set()
        self.pause_button.configure(state="normal", text="Pause")
        self.stop_button.configure(state="normal")
        self.run_commands_button.configure(state="disabled")
        threading.Thread(target=self._run_commands, args=(plan["commands"],), daemon=True).start()

    def _run_commands(self, commands):
        try:
            pyautogui.hotkey("ctrl", "grave")
            if not self._wait(0.7):
                self.root.after(0, self._finish, "Stopped.")
                return
            for command in commands:
                if self.stop_event.is_set():
                    break
                answer = threading.Event()
                approved = []

                def ask():
                    approved.append(
                        messagebox.askyesno("Approve terminal command", command + "\n\nType and run this command?")
                    )
                    answer.set()

                self.root.after(0, ask)
                while not answer.wait(0.1):
                    if self.stop_event.is_set():
                        self.root.after(0, self._finish, "Stopped.")
                        return
                if self.stop_event.is_set():
                    self.root.after(0, self._finish, "Stopped.")
                    return
                if not approved[0]:
                    continue
                if not self._type_text(command):
                    break
                pyautogui.press("enter")
                self.root.after(0, self._log, "Ran approved command. Review its output in the VS Code terminal.")
                if not self._wait(1.2):
                    break
            self.root.after(0, self._finish, "Command review complete. Inspect terminal output and paste errors to request a fix.")
        except (OSError, RuntimeError, ValueError, TypeError,
                pyautogui.PyAutoGUIException, pyperclip.PyperclipException) as exc:
            self.root.after(0, self._finish, "Terminal automation failed: " + str(exc))

    def toggle_pause(self):
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_button.configure(text="Resume")
            self._set_status("Pausing after the current typing chunk...")
        else:
            self.pause_event.set()
            self.pause_button.configure(text="Pause")
            self._set_status("Resuming...")

    def stop(self):
        self.stop_event.set()
        self.pause_event.set()
        self._set_status("Emergency stop requested...")
        self._log("Stop requested.")

    def _emergency_stop(self):
        self.stop_event.set()
        self.pause_event.set()
        self.root.after(0, self._set_status, "Emergency stop requested (Ctrl+Alt+Q).")

    def _finish(self, message):
        self.busy = False
        self.start_button.configure(state="normal")
        self.fix_button.configure(state="normal")
        self.pause_button.configure(state="disabled", text="Pause")
        self.stop_button.configure(state="disabled")
        self._set_status(message)
        self._log(message)

    def close(self):
        if self.busy and not messagebox.askyesno("Stop and exit?", "Stop the current operation and close the app?"):
            return
        self.stop_event.set()
        self.pause_event.set()
        if self.hotkey_listener:
            self.hotkey_listener.stop()
        self.root.destroy()


if __name__ == "__main__":
    pyautogui.FAILSAFE = True
    app_root = Tk()
    CodingBot(app_root)
    app_root.mainloop()
