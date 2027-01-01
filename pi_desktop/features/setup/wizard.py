"""First-run Windows setup. Credentials are entered only in Pi's terminal."""
from __future__ import annotations

import queue
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

from pi_desktop.features.setup import profile
from pi_desktop.integrations.pi import cli
from pi_desktop.paths import WORKSPACE_DIR


class SetupWizard:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.completed = False
        self.login_process = None
        self.models = {}
        self.results = queue.Queue()
        self.previous = profile.load_settings()
        self.window = tk.Toplevel(root)
        self.window.title("Set up Pi Desktop")
        self.window.minsize(630, 0)
        self.window.protocol("WM_DELETE_WINDOW", self.cancel)
        self.name = tk.StringVar(self.window, value=self.previous["address_as"])
        self.provider = tk.StringVar(self.window)
        self.api_key = tk.BooleanVar(self.window)
        self.selected = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window)

        body = ttk.Frame(self.window, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        address = ttk.LabelFrame(body, text="1. How should Pi address you?", padding=10)
        address.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        name_entry = ttk.Entry(address, textvariable=self.name)
        name_entry.pack(fill="x")
        ttk.Label(address, text="Optional. This name is sent to the model with your conversations.").pack(anchor="w", pady=(4, 0))

        auth = ttk.LabelFrame(body, text="2. Connect a provider", padding=10)
        auth.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        auth.columnconfigure(0, weight=1)
        ttk.Label(auth, text="Pi provider ID (for example: anthropic, openai, or openai-codex)").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Entry(auth, textvariable=self.provider).grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.login = ttk.Button(auth, text="Open Pi sign-in", command=self.sign_in)
        self.login.grid(row=1, column=1, sticky="ew")
        ttk.Checkbutton(auth, text="Use an API key rather than account sign-in", variable=self.api_key).grid(row=2, column=0, sticky="w", pady=4)
        self.router = ttk.Button(auth, text="Add custom router…", command=self.add_router)
        self.router.grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Label(auth, text="Pi stores credentials in the separate Pi Desktop profile.").grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))

        choose = ttk.LabelFrame(body, text="3. Choose the assistant model", padding=10)
        choose.grid(row=2, column=0, sticky="ew")
        choose.columnconfigure(0, weight=1)
        self.model = ttk.Combobox(choose, textvariable=self.selected, state="readonly")
        self.model.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.model.bind("<<ComboboxSelected>>", lambda _: self.update_finish())
        self.refresh = ttk.Button(choose, text="Refresh models", command=self.refresh_models)
        self.refresh.grid(row=0, column=1, sticky="ew")

        ttk.Label(body, textvariable=self.status, wraplength=565).grid(row=3, column=0, sticky="w", pady=10)
        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, sticky="e")
        ttk.Button(buttons, text="Cancel", command=self.cancel).pack(side="left", padx=(0, 8))
        self.finish_button = ttk.Button(buttons, text="Save and start", command=self.finish)
        self.finish_button.pack(side="left")
        name_entry.focus_set()
        self.refresh_models()

    def cancel(self):
        if self.login_process is not None:
            self.status.set("Close or finish the Pi sign-in terminal before closing setup.")
            return
        self.window.destroy()

    def update_finish(self):
        self.finish_button.configure(state="normal" if self.selected.get() in self.models else "disabled")

    def set_busy(self, busy: bool):
        for button in (self.refresh, self.router, self.login):
            button.configure(state="disabled" if busy else "normal")
        self.model.configure(state="disabled" if busy else "readonly")
        if busy:
            self.finish_button.configure(state="disabled")
        else:
            self.update_finish()

    def refresh_models(self):
        wanted = self.selected.get() or self.label(self.previous["provider"], self.previous["model"])
        self.set_busy(True)
        self.status.set("Checking the local Pi profile for available models…")

        def load():
            try:
                self.results.put((cli.available_models(), ""))
            except FileNotFoundError as exc:
                self.results.put(([], str(exc)))
            except Exception:
                self.results.put(([], "Could not list models. Check the Pi installation and try again."))

        def poll():
            try:
                pairs, error = self.results.get_nowait()
            except queue.Empty:
                self.window.after(80, poll)
                return
            self.models = {self.label(*pair): pair for pair in pairs}
            self.selected.set(wanted if wanted in self.models else "")
            self.model.configure(values=tuple(self.models))
            self.set_busy(False)
            self.status.set(error or ("Choose a model. No chat request has been sent." if pairs else
                                     "No available models yet. Sign in with Pi, then refresh this list."))

        threading.Thread(target=load, daemon=True).start()
        self.window.after(80, poll)

    @staticmethod
    def label(provider: str, model: str) -> str:
        return f"{provider}  /  {model}"

    def sign_in(self):
        try:
            command = cli.auth_command(self.provider.get().strip().lower(), self.api_key.get())
            cli.prepare_dirs()
            self.login_process = subprocess.Popen(command, cwd=WORKSPACE_DIR, env=cli.desktop_env(),
                                                  creationflags=subprocess.CREATE_NEW_CONSOLE)
        except (ValueError, FileNotFoundError) as exc:
            self.status.set(str(exc))
            return
        except OSError:
            self.status.set("Could not open the Pi sign-in terminal.")
            return
        self.set_busy(True)
        self.status.set("Complete sign-in in the Pi terminal. Never paste an API key into this wizard.")

        def poll():
            code = self.login_process.poll()
            if code is None:
                self.window.after(150, poll)
                return
            self.login_process = None
            if code == 0:
                self.refresh_models()
            else:
                self.set_busy(False)
                self.status.set("Sign-in did not finish. Check the provider ID and sign-in method, then try again.")

        self.window.after(150, poll)

    def add_router(self):
        dialog = tk.Toplevel(self.window)
        dialog.title("Add a custom router")
        dialog.transient(self.window)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        fields = [tk.StringVar(dialog) for _ in range(4)]
        fields[2].set(profile.ROUTER_APIS[0])
        entries = []
        for i, label in enumerate(("Router label (no spaces)", "API base URL (e.g. https://router.example/v1)",
                                   "API protocol", "Exact model ID from your router")):
            ttk.Label(frame, text=label).grid(row=2 * i, column=0, sticky="w", pady=(5, 0))
            if i == 2:
                entry = ttk.Combobox(frame, textvariable=fields[i], state="readonly", values=profile.ROUTER_APIS, width=54)
            else:
                entry = ttk.Entry(frame, textvariable=fields[i], width=56)
            entry.grid(row=2 * i + 1, column=0, sticky="ew")
            entries.append(entry)
        error = tk.StringVar(dialog)
        ttk.Label(frame, textvariable=error, wraplength=420).grid(row=8, column=0, sticky="w", pady=5)

        def save():
            try:
                provider = profile.add_router(*(field.get() for field in fields))
            except ValueError as exc:
                error.set(str(exc))
                return
            except OSError:
                error.set("Could not save this router in the Pi Desktop profile.")
                return
            self.provider.set(provider)
            self.api_key.set(True)
            dialog.destroy()
            self.status.set("Router saved. Click Open Pi sign-in to enter its API key, then choose a model.")

        ttk.Button(frame, text="Save router", command=save).grid(row=9, column=0, sticky="e")
        entries[0].focus_set()
        self.window.wait_window(dialog)

    def finish(self):
        pair = self.models.get(self.selected.get())
        if pair is None:
            return
        try:
            profile.save_profile(self.name.get(), *pair, thinking=self.previous["thinking"])
        except ValueError as exc:
            self.status.set(str(exc))
            return
        except OSError:
            self.status.set("Could not save setup. Check access to the Pi Desktop data folder.")
            return
        self.completed = True
        self.window.destroy()


def run_setup(root: tk.Tk) -> bool:
    # The mascot and its microphone do not start until setup completes.
    root.withdraw()
    wizard = SetupWizard(root)
    root.wait_window(wizard.window)
    return wizard.completed
