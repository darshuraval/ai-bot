"""Provider, memory, and local usage settings for the desktop interface."""
import os
import threading
import tkinter as tk
from tkinter import ttk

import provider_api
from data_store import DataStoreError, DATA_DIR
from ui_theme import (
    ACCENT, ACCENT_HOVER, BG, BORDER, DISPLAY_FONT, GREEN, HOVER, MUTED,
    PANEL, PANEL_LIGHT, RED, SUBTLE, TEXT, WHITE,
)


PROVIDER_OPTIONS = tuple(provider_api.PROVIDER_LABELS.values())
PROVIDER_CODES = {
    label: code for code, label in provider_api.PROVIDER_LABELS.items()
}
SUMMARY_LABELS = {
    "manual": "Manual only",
    "automatic": "Automatic at threshold",
    "both": "Manual and automatic",
}
SUMMARY_VALUES = {label: value for value, label in SUMMARY_LABELS.items()}


class SettingsPanel(tk.Frame):
    def __init__(self, parent, store, on_saved, on_back, on_summarize):
        super().__init__(parent, bg=BG)
        self.store = store
        self.on_saved = on_saved
        self.window = self
        self.on_back = on_back
        self.on_summarize = on_summarize

        self.settings = self.store.get_settings()
        self.provider_var = tk.StringVar()
        self.model_var = tk.StringVar()
        self.base_url_var = tk.StringVar()
        self.enabled_var = tk.BooleanVar()
        self.summary_mode_var = tk.StringVar()
        self.cross_chat_summaries_var = tk.BooleanVar()
        self.threshold_var = tk.IntVar()
        self.context_budget_var = tk.IntVar()
        self.tracking_var = tk.BooleanVar()
        self.daily_cap_var = tk.IntVar()
        self.weekly_cap_var = tk.IntVar()

        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure(
            "TCombobox", fieldbackground=PANEL, background=PANEL_LIGHT,
            foreground=TEXT, arrowcolor=SUBTLE, borderwidth=0,
            padding=8)
        style.map(
            "TCombobox", fieldbackground=[("readonly", PANEL)],
            foreground=[("readonly", TEXT)])
        style.configure("Treeview", background=PANEL, foreground=TEXT,
                        fieldbackground=PANEL, rowheight=31, borderwidth=0)
        style.configure("Treeview.Heading", background=PANEL_LIGHT,
                        foreground=TEXT, relief="flat", padding=(8, 8))
        style.map(
            "Treeview", background=[("selected", ACCENT)],
            foreground=[("selected", WHITE)])

        self._build()
        self._load_provider()
        self._load_memory()
        self._load_usage()
        self.bind_all("<MouseWheel>", self._on_mousewheel)

    def _label(self, parent, text, row, column=0, **kwargs):
        tk.Label(parent, text=text, bg=BG, fg=MUTED,
                 font=("Segoe UI", 9), **kwargs).grid(
                     row=row, column=column, sticky="w", pady=6)

    def _entry(self, parent, variable, row, column=1, **kwargs):
        entry = tk.Entry(
            parent, textvariable=variable, bg=PANEL, fg=TEXT,
            insertbackground=TEXT, relief="flat", font=("Segoe UI", 10),
            **kwargs)
        entry.grid(row=row, column=column, sticky="ew", padx=(12, 0), pady=5, ipady=7)
        return entry

    def refresh(self):
        self.settings = self.store.get_settings()
        provider = self.settings["active_provider"]
        self.provider_var.set(provider_api.PROVIDER_LABELS[provider])
        self._load_provider()
        self._load_memory()
        self._load_usage()
        self._set_status("")

    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        heading = tk.Frame(self, bg=BG)
        heading.grid(row=0, column=0, sticky="ew", padx=26, pady=(0, 10))
        heading.columnconfigure(1, weight=1)
        self._button(heading, "←  Back to chat", self.on_back).grid(
            row=0, column=0, sticky="w", padx=(0, 16))
        tk.Label(
            heading, text="Settings", bg=BG, fg=TEXT,
            font=(DISPLAY_FONT, 20, "bold")).grid(row=0, column=1, sticky="w")

        self.tab_bar = tk.Frame(self, bg=BG)
        self.tab_bar.grid(row=1, column=0, sticky="ew", padx=26, pady=(0, 10))
        self.page_host = tk.Frame(self, bg=BG)
        self.page_host.grid(row=2, column=0, sticky="nsew", padx=14)
        self.page_host.columnconfigure(0, weight=1)
        self.page_host.rowconfigure(0, weight=1)

        self.provider_tab = self._scrollable_tab(self.page_host)
        self.provider_canvas = self._last_canvas
        self.provider_page = self._last_page
        self.memory_tab = self._scrollable_tab(self.page_host)
        self.memory_canvas = self._last_canvas
        self.memory_page = self._last_page
        self.usage_tab = self._scrollable_tab(self.page_host)
        self.usage_canvas = self._last_canvas
        self.usage_page = self._last_page
        self.pages = {
            "Connection": self.provider_page,
            "Memory": self.memory_page,
            "Usage": self.usage_page,
        }
        self.canvases = {
            "Connection": self.provider_canvas,
            "Memory": self.memory_canvas,
            "Usage": self.usage_canvas,
        }
        self.tab_buttons = {}
        for title in self.pages:
            button = self._button(
                self.tab_bar, title, lambda name=title: self._select_tab(name))
            button.pack(side="left", padx=(0, 8))
            self.tab_buttons[title] = button
        self._build_provider_tab()
        self._build_memory_tab()
        self._build_usage_tab()

        footer = tk.Frame(
            self, bg=BG, highlightthickness=1,
            highlightbackground=BORDER)
        footer.grid(row=3, column=0, sticky="ew", padx=26, pady=(8, 0))
        footer.columnconfigure(0, weight=1)
        self.status = tk.Label(
            footer, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9),
            anchor="w", justify="left", wraplength=700)
        self.status.grid(row=0, column=0, sticky="ew", padx=12, pady=8)
        self.action_button = self._button(
            footer, "Save connection", self._save_connection, primary=True)
        self.action_button.grid(row=0, column=1, sticky="e", padx=10, pady=5)
        self._select_tab("Connection")

    def _scrollable_tab(self, host):
        tab = tk.Frame(host, bg=BG)
        tab.rowconfigure(0, weight=1)
        tab.columnconfigure(0, weight=1)
        tab.grid(row=0, column=0, sticky="nsew")
        canvas = tk.Canvas(
            tab, bg=BG, highlightthickness=0, borderwidth=0)
        scrollbar = tk.Scrollbar(tab, command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        content = tk.Frame(canvas, bg=BG, padx=12, pady=10)
        window_id = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(window_id, width=event.width))
        self._last_page = tab
        self._last_canvas = canvas
        return content

    def _select_tab(self, title):
        self.pages[title].tkraise()
        self.active_canvas = self.canvases[title]
        actions = {
            "Connection": ("Save connection", self._save_connection),
            "Memory": ("Save memory settings", self._save_memory),
            "Usage": ("Save usage caps", self._save_caps),
        }
        label, command = actions[title]
        self.action_button.configure(text=label, command=command)
        for name, button in self.tab_buttons.items():
            selected = name == title
            button._selected = selected
            button.configure(
                bg=ACCENT if selected else PANEL,
                fg=WHITE if selected else MUTED)

    def _build_provider_tab(self):
        frame = self.provider_tab
        frame.columnconfigure(1, weight=1)
        self._label(frame, "Active provider", 0)
        provider_combo = ttk.Combobox(
            frame, textvariable=self.provider_var, values=PROVIDER_OPTIONS,
            state="readonly")
        provider_combo.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=5)
        provider_combo.bind("<<ComboboxSelected>>", self._provider_changed)

        self.enabled_check = tk.Checkbutton(
            frame, text="Enable this connection", variable=self.enabled_var,
            bg=BG, fg=TEXT, selectcolor=PANEL,
            activebackground=BG, activeforeground=TEXT,
            font=("Segoe UI", 9))
        self.enabled_check.grid(row=1, column=1, sticky="w", padx=12, pady=4)

        self._label(frame, "API key", 2)
        self.key_entry = self._entry(frame, tk.StringVar(), 2, show="*")
        self.key_status = tk.Label(
            frame, text="", bg=BG, fg=GREEN,
            font=("Segoe UI", 8), anchor="w")
        self.key_status.grid(row=3, column=1, sticky="w", padx=(12, 0))
        tk.Label(
            frame, text="Leave blank to keep the saved key. Keys are encrypted with "
            "Windows DPAPI in the local data folder.",
            bg=BG, fg=SUBTLE, wraplength=540, justify="left",
            font=("Segoe UI", 8)).grid(
                row=4, column=1, sticky="w", padx=(12, 0), pady=(0, 5))

        self._label(frame, "API base URL", 5)
        self.base_url_entry = self._entry(frame, self.base_url_var, 5)
        tk.Label(
            frame, text="OpenAI-compatible endpoints and Ollama use their /v1 API URL.",
            bg=BG, fg=SUBTLE, wraplength=540, justify="left",
            font=("Segoe UI", 8)).grid(
                row=6, column=1, sticky="w", padx=(12, 0), pady=(0, 5))

        self._label(frame, "Model", 7)
        self.model_combo = ttk.Combobox(
            frame, textvariable=self.model_var, state="normal")
        self.model_combo.grid(row=7, column=1, sticky="ew", padx=(12, 0), pady=5)
        self.model_combo.bind("<<ComboboxSelected>>", self._load_budget)

        buttons = tk.Frame(frame, bg=BG)
        buttons.grid(row=8, column=1, sticky="w", padx=(12, 0), pady=(10, 4))
        self._button(buttons, "Refresh model list", self._fetch_models).pack(
            side="left", padx=(0, 8))
        self.clear_key_button = self._button(
            buttons, "Clear saved key", self._clear_key)
        self.clear_key_button.pack(side="left")
        tk.Label(
            frame, text=f"Settings and chat data are stored locally in: {DATA_DIR}",
            bg=BG, fg=SUBTLE, wraplength=570, justify="left",
            font=("Segoe UI", 8)).grid(
                row=10, column=0, columnspan=2, sticky="w", pady=(17, 0))

    def _build_memory_tab(self):
        frame = self.memory_tab
        frame.columnconfigure(1, weight=1)
        self._label(frame, "Summary mode", 0)
        combo = ttk.Combobox(
            frame, textvariable=self.summary_mode_var,
            values=tuple(SUMMARY_VALUES), state="readonly")
        combo.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=5)
        tk.Label(
            frame, text="Automatic summaries preserve important facts and decisions "
            "while condensing older turns.",
            bg=BG, fg=MUTED, wraplength=540, justify="left",
            font=("Segoe UI", 9)).grid(
                row=1, column=0, columnspan=2, sticky="w", pady=(8, 15))

        self._label(frame, "Summarize at (%)", 2)
        tk.Spinbox(
            frame, from_=30, to=95, increment=5, textvariable=self.threshold_var,
            bg=PANEL, fg=TEXT, buttonbackground=PANEL_LIGHT,
            insertbackground=TEXT, relief="flat", width=8).grid(
                row=2, column=1, sticky="w", padx=(12, 0), pady=5)
        self._label(frame, "Context budget (tokens)", 3)
        tk.Spinbox(
            frame, from_=1000, to=2000000, increment=1000,
            textvariable=self.context_budget_var, bg=PANEL, fg=TEXT,
            buttonbackground=PANEL_LIGHT, insertbackground=TEXT,
            relief="flat", width=12).grid(
                row=3, column=1, sticky="w", padx=(12, 0), pady=5)
        tk.Label(
            frame, text="The app estimates context size from saved chat text; provider "
            "tokenizers and context windows differ.",
            bg=BG, fg=SUBTLE, wraplength=540, justify="left",
            font=("Segoe UI", 8)).grid(
                row=4, column=0, columnspan=2, sticky="w", pady=(6, 12))

        tk.Checkbutton(
            frame, text="Include saved summaries from other conversations",
            variable=self.cross_chat_summaries_var, bg=BG, fg=TEXT,
            selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
            font=("Segoe UI", 9)).grid(
                row=5, column=0, columnspan=2, sticky="w", pady=(2, 4))
        tk.Label(
            frame, text="Only saved summaries are shared with your selected provider; "
            "full transcripts from other chats are not included.",
            bg=BG, fg=MUTED, wraplength=540, justify="left",
            font=("Segoe UI", 9)).grid(
                row=6, column=0, columnspan=2, sticky="w", pady=(0, 12))

        self._button(frame, "Summarize current conversation now",
                     self.on_summarize).grid(
                         row=7, column=1, sticky="e", pady=4)

    def _build_usage_tab(self):
        frame = self.usage_tab
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        tk.Label(
            frame, text="Local request and token totals by provider and model",
            bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).grid(
                row=0, column=0, sticky="w", pady=(4, 8))
        tk.Checkbutton(
            frame, text="Track usage locally", variable=self.tracking_var,
            command=self._save_tracking, bg=BG, fg=TEXT,
            selectcolor=PANEL, activebackground=BG,
            activeforeground=TEXT, font=("Segoe UI", 8)).grid(
                row=0, column=1, sticky="e", padx=4)
        self._button(frame, "Refresh", self._load_usage).grid(
            row=0, column=2, sticky="e", padx=4)
        columns = ("provider", "model", "day_calls", "day_tokens",
                   "week_calls", "week_tokens")
        self.usage_tree = ttk.Treeview(
            frame, columns=columns, show="headings", height=11)
        for column, heading, width in (
                ("provider", "Provider", 90), ("model", "Model", 160),
                ("day_calls", "Today calls / cap", 105),
                ("day_tokens", "Today tokens", 95),
                ("week_calls", "Week calls / cap", 110),
                ("week_tokens", "Week tokens", 95)):
            self.usage_tree.heading(column, text=heading)
            self.usage_tree.column(column, width=width, anchor="w")
        self.usage_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            frame, orient="vertical", command=self.usage_tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.usage_tree.configure(yscrollcommand=scrollbar.set)
        horizontal = ttk.Scrollbar(
            frame, orient="horizontal", command=self.usage_tree.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.usage_tree.configure(xscrollcommand=horizontal.set)

        budget = tk.LabelFrame(
            frame, text="Warn at request caps for the selected provider/model",
            bg=BG, fg=MUTED, font=("Segoe UI", 9), padx=10, pady=7)
        budget.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(14, 6))
        tk.Label(budget, text="Daily calls (0 = no cap)", bg=BG,
                 fg=MUTED, font=("Segoe UI", 8)).grid(row=0, column=0, sticky="w")
        tk.Spinbox(
            budget, from_=0, to=1000000, textvariable=self.daily_cap_var,
            bg=PANEL, fg=TEXT, buttonbackground=PANEL_LIGHT,
            insertbackground=TEXT, relief="flat", width=10).grid(
                row=0, column=1, padx=(8, 20), pady=3)
        tk.Label(budget, text="Weekly calls (0 = no cap)", bg=BG,
                 fg=MUTED, font=("Segoe UI", 8)).grid(row=0, column=2, sticky="w")
        tk.Spinbox(
            budget, from_=0, to=1000000, textvariable=self.weekly_cap_var,
            bg=PANEL, fg=TEXT, buttonbackground=PANEL_LIGHT,
            insertbackground=TEXT, relief="flat", width=10).grid(
                row=0, column=3, padx=(8, 0), pady=3)
        tk.Label(
            frame, text="Requests continue after a cap and display a warning. "
            "Provider account quotas are not fetched; this view shows locally "
            "recorded usage. Token counts are shown when returned by the provider.",
            bg=BG, fg=SUBTLE, wraplength=650, justify="left",
            font=("Segoe UI", 8)).grid(
                row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _button(self, parent, text, command, primary=False):
        button = tk.Button(
            parent, text=text, command=command,
            bg=ACCENT if primary else PANEL_LIGHT,
            fg="white" if primary else TEXT,
            activebackground=ACCENT_HOVER if primary else HOVER,
            activeforeground="white", relief="flat", borderwidth=0,
            cursor="hand2", padx=14, pady=9, font=("Segoe UI", 9, "bold"))
        normal = ACCENT if primary else PANEL_LIGHT
        hover = ACCENT_HOVER if primary else HOVER
        button._selected = False
        button.bind("<Enter>", lambda _event: button.configure(bg=hover))
        button.bind(
            "<Leave>",
            lambda _event: button.configure(
                bg=ACCENT if button._selected else normal))
        return button

    def _on_mousewheel(self, event):
        if not self.winfo_ismapped():
            return None
        steps = -int(event.delta / 120)
        if not steps:
            steps = -1 if event.delta > 0 else 1
        self.active_canvas.yview_scroll(steps, "units")
        return "break"

    def _provider_changed(self, _event=None):
        self._load_provider()

    def _provider(self):
        return PROVIDER_CODES.get(
            self.provider_var.get(), self.settings["active_provider"])

    def _load_provider(self):
        provider = self._provider()
        if provider not in self.settings["providers"]:
            provider = self.settings["active_provider"]
        self.provider_var.set(provider_api.PROVIDER_LABELS[provider])
        config = self.settings["providers"][provider]
        self._clear_key_confirmation = None
        if hasattr(self, "clear_key_button"):
            self.clear_key_button.configure(text="Clear saved key")
        self.enabled_var.set(bool(config.get("enabled")))
        self.model_var.set(config.get("model", ""))
        self.base_url_var.set(config.get("base_url", ""))
        self.model_combo.configure(values=config.get("models", []))
        self.key_entry.delete(0, "end")
        try:
            has_key = bool(
                os.getenv(provider_api.ENV_KEYS.get(provider, ""), "")
                or self.store.get_credential(provider))
        except DataStoreError as exc:
            has_key = False
            self._set_status(str(exc), error=True)
        self.key_status.configure(
            text=("Saved key available; entry is hidden." if has_key
                  else "No saved API key. Ollama can run without one."),
            fg=GREEN if has_key else MUTED)
        self._load_budget()

    def _form_config(self, persist):
        provider = self._provider()
        config = dict(self.settings["providers"][provider])
        config["enabled"] = bool(self.enabled_var.get())
        config["model"] = self.model_var.get().strip()
        config["base_url"] = self.base_url_var.get().strip()
        config["models"] = list(self.model_combo.cget("values"))
        api_key = self.key_entry.get().strip()
        if api_key:
            self.store.set_credential(provider, api_key)
            self.key_entry.delete(0, "end")
        self.settings["providers"][provider] = config
        self.settings["active_provider"] = provider
        if persist:
            self.store.save_settings(self.settings)
            self.on_saved()
        return config, api_key or self._existing_key(provider)

    def _existing_key(self, provider):
        env_name = provider_api.ENV_KEYS.get(provider)
        value = os.getenv(env_name, "") if env_name else ""
        if provider == "gemini":
            value = value or os.getenv("GOOGLE_API_KEY", "")
        return value or self.store.get_credential(provider)

    def _save_connection(self):
        try:
            config, _ = self._form_config(persist=True)
            self._set_status(
                f"Saved {provider_api.PROVIDER_LABELS[self._provider()]} "
                f"with model {config['model'] or '(choose a model)'}.")
        except (DataStoreError, ValueError) as exc:
            self._set_status(str(exc), error=True)

    def _clear_key(self):
        provider = self._provider()
        if getattr(self, "_clear_key_confirmation", None) != provider:
            self._clear_key_confirmation = provider
            self.clear_key_button.configure(text="Confirm remove")
            self._set_status(
                f"Click Confirm remove to erase the saved "
                f"{provider_api.PROVIDER_LABELS[provider]} key.")
            return
        try:
            self.store.set_credential(provider, "")
            self._clear_key_confirmation = None
            self.clear_key_button.configure(text="Clear saved key")
            self._load_provider()
            self._set_status("Saved API key removed. Environment keys are unchanged.")
        except DataStoreError as exc:
            self._set_status(str(exc), error=True)

    def _fetch_models(self):
        try:
            config, api_key = self._form_config(persist=True)
        except (DataStoreError, ValueError) as exc:
            self._set_status(str(exc), error=True)
            return
        provider = self._provider()
        self._set_status(f"Loading {provider_api.PROVIDER_LABELS[provider]} models...")

        def fetch():
            try:
                models = provider_api.discover_models(provider, config, api_key)
                result = (models, None)
            except Exception as exc:
                result = (None, str(exc))
            try:
                self.window.after(0, lambda: self._models_loaded(provider, *result))
            except tk.TclError:
                pass

        threading.Thread(target=fetch, daemon=True).start()

    def _models_loaded(self, provider, models, error):
        if not self.window.winfo_exists() or provider != self._provider():
            return
        if error:
            self._set_status(error, error=True)
            return
        if not models:
            self._set_status("The provider returned no available models.", error=True)
            return
        self.model_combo.configure(values=models)
        if self.model_var.get() not in models:
            self.model_var.set(models[0])
        self.settings["providers"][provider]["models"] = models
        self.settings["providers"][provider]["model"] = self.model_var.get()
        try:
            self.store.save_settings(self.settings)
            self._load_budget()
            self.on_saved()
            self._set_status(f"Loaded {len(models)} models.")
        except DataStoreError as exc:
            self._set_status(str(exc), error=True)

    def _load_memory(self):
        memory = self.settings["memory"]
        self.summary_mode_var.set(
            SUMMARY_LABELS.get(memory.get("summary_mode", "both"), "Manual and automatic"))
        self.threshold_var.set(round(memory.get("summary_threshold", 0.7) * 100))
        self.context_budget_var.set(memory.get("context_budget_tokens", 100000))
        self.cross_chat_summaries_var.set(
            bool(memory.get("cross_chat_summaries", True)))

    def _save_memory(self):
        try:
            threshold = self.threshold_var.get()
            budget = self.context_budget_var.get()
            if not 30 <= threshold <= 95 or budget < 1000:
                raise ValueError("Choose a summary threshold from 30% to 95% and "
                                 "a context budget of at least 1,000 tokens.")
            self.settings["memory"].update({
                "summary_mode": SUMMARY_VALUES[self.summary_mode_var.get()],
                "summary_threshold": threshold / 100,
                "context_budget_tokens": budget,
                "cross_chat_summaries": self.cross_chat_summaries_var.get(),
            })
            self.store.save_settings(self.settings)
            self.on_saved()
            self._set_status("Memory settings saved.")
        except (DataStoreError, ValueError, tk.TclError) as exc:
            self._set_status(str(exc), error=True)

    def _load_usage(self):
        self.tracking_var.set(
            bool(self.settings["usage"].get("tracking_enabled", True)))
        for item in self.usage_tree.get_children():
            self.usage_tree.delete(item)
        try:
            usage_rows = {
                (row["provider"], row["model"]): row
                for row in self.store.get_usage_report()
            }
            configured_models = set(usage_rows)
            for provider, config in self.settings["providers"].items():
                for model in set(config.get("models", [])) | {
                        config.get("model", "")}:
                    if model:
                        configured_models.add((provider, model))
            for provider, model in sorted(configured_models):
                row = usage_rows.get((provider, model))
                if row is None:
                    row = {
                        "daily_calls": 0, "weekly_calls": 0,
                        "daily_input": 0, "daily_output": 0,
                        "weekly_input": 0, "weekly_output": 0,
                        "daily_reported": 0, "weekly_reported": 0,
                    }
                daily_tokens = row["daily_input"] + row["daily_output"]
                weekly_tokens = row["weekly_input"] + row["weekly_output"]
                daily_display = (str(daily_tokens)
                                 if row["daily_reported"] == row["daily_calls"]
                                 else f"{daily_tokens}*")
                weekly_display = (str(weekly_tokens)
                                  if row["weekly_reported"] == row["weekly_calls"]
                                  else f"{weekly_tokens}*")
                budget = self.settings["usage"].get("budgets", {}).get(
                    provider + "|" + model, {})
                daily_calls = f"{row['daily_calls']} / {budget.get('daily_calls', '-')}"
                weekly_calls = f"{row['weekly_calls']} / {budget.get('weekly_calls', '-')}"
                self.usage_tree.insert("", "end", values=(
                    provider, model, daily_calls, daily_display,
                    weekly_calls, weekly_display))
        except DataStoreError as exc:
            self._set_status(str(exc), error=True)

    def _save_tracking(self):
        self.settings["usage"]["tracking_enabled"] = self.tracking_var.get()
        try:
            self.store.save_settings(self.settings)
            self._set_status(
                "Local usage tracking enabled." if self.tracking_var.get()
                else "Local usage tracking disabled; prior records were kept.")
        except DataStoreError as exc:
            self._set_status(str(exc), error=True)

    def _load_budget(self, _event=None):
        key = self._budget_key()
        budget = self.settings["usage"].get("budgets", {}).get(key, {})
        self.daily_cap_var.set(budget.get("daily_calls", 0))
        self.weekly_cap_var.set(budget.get("weekly_calls", 0))

    def _budget_key(self):
        return self._provider() + "|" + self.model_var.get().strip()

    def _save_caps(self):
        try:
            self._form_config(persist=False)
            daily = self.daily_cap_var.get()
            weekly = self.weekly_cap_var.get()
            if daily < 0 or weekly < 0:
                raise ValueError("Usage caps cannot be negative.")
            budgets = self.settings["usage"].setdefault("budgets", {})
            key = self._budget_key()
            if not self.model_var.get().strip():
                raise ValueError("Choose a model before setting its usage caps.")
            if daily or weekly:
                budgets[key] = {"daily_calls": daily, "weekly_calls": weekly}
            else:
                budgets.pop(key, None)
            self.store.save_settings(self.settings)
            self._set_status(f"Saved daily/weekly warning caps for {key}.")
        except (DataStoreError, ValueError, tk.TclError) as exc:
            self._set_status(str(exc), error=True)

    def _set_status(self, text, error=False):
        self.status.configure(text=text, fg=RED if error else MUTED)
