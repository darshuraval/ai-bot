"""Native Windows interface for the AI desktop assistant."""
import contextlib
import io
import os
import queue
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import bot
import provider_api
from data_store import DataStore, DataStoreError
from settings_dialog import SettingsPanel
from ui_theme import (
    ACCENT, ACCENT_HOVER, BG, BORDER, DISPLAY_FONT, FONT, GREEN, HOVER,
    MUTED, PANEL, PANEL_LIGHT, RED, SELECTED, SIDEBAR, SUBTLE, TEXT,
    WARNING, WHITE,
)

PROMPT_PLACEHOLDER = "Ask anything, or describe what you need..."


def format_assistant_output(output):
    """Keep internal action/provider diagnostics out of the chat transcript."""
    visible = []
    suppressed_block = False
    for line in output.splitlines():
        stripped = line.strip()
        if suppressed_block:
            if (stripped.startswith(("AI: ", "Usage warning:", "Error:",
                                     "Cancelled.", "Stopped:"))):
                suppressed_block = False
            else:
                continue
        if not stripped:
            if visible and visible[-1] != "":
                visible.append("")
            continue
        if (stripped.startswith("->")
                or stripped.startswith("AI: ")
                or stripped.startswith("AI replied in ")
                or stripped.startswith("Summarizing memory")
                or stripped == "Conversation memory summary saved."
                or stripped.startswith("listing ")):
            continue
        if stripped == "Command:" or stripped.startswith("New content for "):
            suppressed_block = True
            continue
        visible.append(line.rstrip())
    return "\n".join(visible).strip()


def conversation_text(messages):
    parts = []
    for message in messages:
        content = (message["content"] if message["role"] == "user"
                   else format_assistant_output(message["content"]))
        if content:
            speaker = "You" if message["role"] == "user" else "Assistant"
            parts.append(f"{speaker}:\n{content}")
    return "\n\n".join(parts)


def normalize_prompt_text(value, placeholder=PROMPT_PLACEHOLDER):
    text = value.strip()
    if placeholder and text.startswith(placeholder):
        text = text[len(placeholder):].lstrip()
    return text


class DesktopApp:
    def __init__(self, root, store=None):
        self.root = root
        self.events = queue.Queue()
        self.busy = False
        self.last_failed_request = None
        self.access_approved = bot.access_granted
        self.placeholder = PROMPT_PLACEHOLDER
        self.chat_title = "What can I help you do?"
        self.copy_action_counter = 0
        self.copy_action_tags = []
        self.compact_layout = None
        self.active_view = "chat"
        self.settings_panel = None
        self.history_view = None
        self.visible_history = []
        self.store = store or DataStore()
        conversations = self.store.list_conversations()
        self.current_conversation_id = (
            conversations[0]["id"] if conversations
            else self.store.new_conversation())
        bot.configure_persistence(
            self.store, self.current_conversation_id,
            self._context_for_conversation(self.current_conversation_id))

        root.title("AI Workspace")
        root.geometry("1160x780")
        root.minsize(580, 430)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.bind("<Control-l>", self._focus_input)
        root.bind("<Control-Shift-c>", self._copy_conversation)
        root.bind("<Control-Shift-s>", self._export_conversation)
        root.bind("<Configure>", self._on_root_resize)

        bot.confirmation_handler = self._confirm_from_worker
        self._build()
        self._show_view("chat")
        self._load_current_conversation()
        self._set_access_status()
        self._set_api_status()
        root.after_idle(lambda: self._apply_responsive_layout(root.winfo_width()))
        self.poll_after_id = root.after(40, self._poll_events)

    def _build(self):
        self.root.columnconfigure(0, weight=0, minsize=238)
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.sidebar = tk.Frame(self.root, bg=SIDEBAR, width=238)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        brand = tk.Frame(self.sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=20, pady=(23, 24))
        tk.Label(brand, text="A", bg=ACCENT, fg=WHITE,
                 font=(FONT, 15, "bold"), width=2, height=1).pack(side="left")
        brand_text = tk.Frame(brand, bg=SIDEBAR)
        brand_text.pack(side="left", padx=10)
        tk.Label(brand_text, text="AI WORKSPACE", bg=SIDEBAR, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        tk.Label(brand_text, text="Your assistant", bg=SIDEBAR, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(2, 0))

        self.new_chat_button = self._button(
            self.sidebar, "+   New conversation", self._new_chat,
            bg=WHITE, fg=TEXT, hover=PANEL_LIGHT)
        self.new_chat_button.pack(fill="x", padx=15, pady=(0, 25), ipady=9)

        self._section_label(self.sidebar, "QUICK ACTIONS")
        self._button(self.sidebar, "◉   See what's on screen", lambda: self._prefill("see ")).pack(
            fill="x", padx=15, pady=3, ipady=7)
        self._button(self.sidebar, "▣   Open Notepad", lambda: self._prefill("open notepad")).pack(
            fill="x", padx=15, pady=3, ipady=7)
        self._button(self.sidebar, "⌕   Search the web", lambda: self._prefill("search ")).pack(
            fill="x", padx=15, pady=3, ipady=7)
        self.nav_buttons = {}
        self.nav_buttons["history"] = self._button(
            self.sidebar, "◷   Chat history", self._open_history)
        self.nav_buttons["history"].pack(
            fill="x", padx=15, pady=3, ipady=7)
        self.nav_buttons["settings"] = self._button(
            self.sidebar, "⚙   Settings", self._open_settings)
        self.nav_buttons["settings"].pack(
            fill="x", padx=15, pady=3, ipady=7)

        tk.Frame(self.sidebar, bg=BORDER, height=1).pack(fill="x", padx=16, pady=20)
        self._section_label(self.sidebar, "SESSION ACCESS")
        self.access_label = tk.Label(
            self.sidebar, text="", bg=SIDEBAR, fg=MUTED,
            font=(FONT, 9), justify="left", wraplength=190)
        self.access_label.pack(anchor="w", padx=19, pady=(0, 8))
        tk.Label(
            self.sidebar,
            text="The AI asks before its first action. Approval lasts until you exit.",
            bg=SIDEBAR, fg=MUTED, font=(FONT, 8), justify="left",
            wraplength=190).pack(anchor="w", padx=19)

        bottom = tk.Frame(self.sidebar, bg=SIDEBAR)
        bottom.pack(side="bottom", fill="x", padx=19, pady=20)
        self.api_dot = tk.Label(bottom, text="●", bg=SIDEBAR, fg=GREEN,
                                font=(FONT, 9))
        self.api_dot.pack(side="left")
        self.api_label = tk.Label(bottom, text="", bg=SIDEBAR, fg=MUTED,
                                  font=(FONT, 9))
        self.api_label.pack(side="left", padx=7)

        self.main = tk.Frame(self.root, bg=BG)
        self.main.grid(row=0, column=1, sticky="nsew")

        self.header = tk.Frame(self.main, bg=BG)
        self.header.pack(fill="x", padx=30, pady=(25, 16))
        self.menu_button = self._button(
            self.header, "☰", self._show_mobile_menu,
            bg=WHITE, fg=TEXT, hover=PANEL_LIGHT, bold=True)
        self.title_block = tk.Frame(self.header, bg=BG)
        tk.Label(self.title_block, text="AI WORKSPACE", bg=BG, fg=ACCENT,
                 font=(FONT, 9, "bold")).pack(anchor="w")
        self.title_label = tk.Label(
            self.title_block, text="What can I help you do?", bg=BG, fg=TEXT,
            font=(DISPLAY_FONT, 23, "bold"))
        self.title_label.pack(anchor="w", pady=(3, 0))
        self.notice_label = tk.Label(
            self.title_block, text="", bg=BG, fg=MUTED,
            font=(FONT, 9), anchor="w", justify="left")
        self.title_block.pack(side="left")
        self.state_label = tk.Label(
            self.header, text="●  Ready", bg=BG, fg=GREEN,
            font=(FONT, 9), padx=12, pady=7)
        self.state_label.pack(side="right", anchor="n", pady=6)

        self.view_host = tk.Frame(self.main, bg=BG)
        self.view_host.pack(fill="both", expand=True)
        self.chat_view = tk.Frame(self.view_host, bg=BG)
        self.chat_view.pack(fill="both", expand=True)

        self.chat_tools = tk.Frame(self.chat_view, bg=BG)
        self.chat_tools.pack(
            side="top", fill="x", padx=26, pady=(0, 4))
        self.retry_button = self._button(
            self.chat_tools, "Retry", self._retry_last_request,
            bg=SELECTED, fg=ACCENT, hover=PANEL_LIGHT, bold=True)
        self.more_button = self._button(
            self.chat_tools, "More  ···", self._show_chat_tools_menu,
            bg=PANEL, fg=TEXT, hover=PANEL_LIGHT)
        self.more_button.pack(side="right", ipady=2)

        self.transcript_frame = tk.Frame(
            self.chat_view, bg=BG, highlightthickness=0)
        self.transcript = tk.Text(
            self.transcript_frame, bg=BG, fg=TEXT, insertbackground=TEXT,
            selectbackground=ACCENT, selectforeground=WHITE,
            relief="flat", borderwidth=0, wrap="word", padx=36, pady=12,
            font=(FONT, 11), state="disabled", spacing1=3, spacing3=5)
        self.transcript_scrollbar = tk.Scrollbar(
            self.transcript_frame, command=self.transcript.yview,
            bg=BG, troughcolor=BG, activebackground=PANEL_LIGHT,
            relief="flat", borderwidth=0)
        self.transcript.configure(yscrollcommand=self._sync_transcript_scrollbar)
        self.transcript.pack(side="left", fill="both", expand=True)
        self.transcript.tag_configure("welcome", foreground=TEXT,
                                      font=(DISPLAY_FONT, 25, "bold"),
                                      spacing3=14, justify="center")
        self.transcript.tag_configure("welcome_body", foreground=MUTED,
                                      font=(FONT, 11), justify="center")
        for tag in ("welcome_screen", "welcome_search", "welcome_notepad"):
            self.transcript.tag_configure(
                tag, foreground=ACCENT, font=(FONT, 10, "bold"),
                underline=True, justify="center", spacing1=5, spacing3=5)
        self.transcript.tag_bind(
            "welcome_screen", "<Button-1>",
            lambda _event: self._prefill("see "))
        self.transcript.tag_bind(
            "welcome_search", "<Button-1>",
            lambda _event: self._prefill("search "))
        self.transcript.tag_bind(
            "welcome_notepad", "<Button-1>",
            lambda _event: self._prefill("open notepad"))
        for tag in ("welcome_screen", "welcome_search", "welcome_notepad"):
            self.transcript.tag_bind(
                tag, "<Enter>",
                lambda _event: self.transcript.configure(cursor="hand2"))
            self.transcript.tag_bind(
                tag, "<Leave>",
                lambda _event: self.transcript.configure(cursor=""))
        self.transcript.tag_configure("user_label", foreground=ACCENT,
                                      font=(FONT, 9, "bold"), spacing1=20,
                                      spacing3=6, justify="right", rmargin=18)
        self.transcript.tag_configure(
            "user_body", foreground=TEXT, background=SELECTED,
            font=(FONT, 11), lmargin1=100, lmargin2=100, rmargin=18,
            borderwidth=7, relief="flat", spacing1=4, spacing3=8,
            justify="right")
        self.transcript.tag_configure("assistant_label", foreground=ACCENT,
                                      font=(FONT, 9, "bold"), spacing1=18,
                                      spacing3=6)
        self.transcript.tag_configure("assistant_body", foreground=TEXT,
                                      font=(FONT, 11), lmargin1=1, spacing3=7)
        self.transcript.tag_configure(
            "answer_heading", foreground=TEXT,
            font=(DISPLAY_FONT, 17, "bold"), spacing1=12, spacing3=5)
        self.transcript.tag_configure(
            "answer_subheading", foreground=TEXT,
            font=(FONT, 12, "bold"), spacing1=9, spacing3=4)
        self.transcript.tag_configure(
            "answer_list", foreground=TEXT, font=(FONT, 11),
            lmargin1=22, lmargin2=38, spacing3=4)
        self.transcript.tag_configure(
            "answer_quote", foreground=MUTED, font=(FONT, 11, "italic"),
            lmargin1=22, lmargin2=22, spacing1=3, spacing3=5)
        self.transcript.tag_configure(
            "answer_code", foreground=TEXT, background=PANEL_LIGHT,
            font=("Consolas", 10), lmargin1=14, lmargin2=14,
            rmargin=14, borderwidth=6, relief="flat",
            spacing1=5, spacing3=5)
        self.transcript.tag_configure(
            "inline_bold", foreground=TEXT, font=(FONT, 11, "bold"))
        self.transcript.tag_configure(
            "inline_italic", foreground=TEXT, font=(FONT, 11, "italic"))
        self.transcript.tag_configure(
            "inline_code", foreground=TEXT, background=PANEL_LIGHT,
            font=("Consolas", 10))

        self.composer = tk.Frame(self.chat_view, bg=BG)
        self.composer.pack(side="bottom", fill="x", padx=26, pady=(0, 22))
        tk.Label(self.composer, text="Your message", bg=BG, fg=MUTED,
                 font=(FONT, 9, "bold")).pack(anchor="w", pady=(0, 7))
        entry_row = tk.Frame(
            self.composer, bg=PANEL, padx=14, pady=10,
            highlightthickness=1, highlightbackground=BORDER)
        entry_row.pack(fill="x")
        self.prompt = tk.Text(
            entry_row, height=2, bg=PANEL, fg=MUTED,
            insertbackground=TEXT, selectbackground=ACCENT, relief="flat",
            borderwidth=0, wrap="word", font=(FONT, 10))
        self.prompt.insert("1.0", self.placeholder)
        self.prompt.bind("<FocusIn>", self._clear_placeholder)
        self.prompt.bind("<FocusOut>", self._restore_placeholder)
        self.prompt.bind("<Return>", self._send_on_enter)
        self.send_button = self._button(
            entry_row, "Send", self._send, bg=ACCENT, fg="white",
            hover=ACCENT_HOVER, bold=True)
        self.send_button.pack(side="right", padx=(4, 0), ipadx=14, ipady=8)
        self.prompt.pack(side="left", fill="both", expand=True, padx=(2, 10))
        tk.Label(
            self.composer,
            text="Enter to send  ·  Shift+Enter new line  ·  Ctrl+L focus"
                 "  ·  Ctrl+Shift+C copy chat",
            bg=BG, fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(8, 0))
        self.transcript_frame.pack(
            side="top", fill="both", expand=True, padx=26, pady=(0, 16))

    def _on_root_resize(self, event):
        if event.widget is self.root:
            self._apply_responsive_layout(event.width)

    def _apply_responsive_layout(self, width):
        compact = width < 820
        if compact == self.compact_layout:
            return
        self.compact_layout = compact
        if compact:
            self.sidebar.grid_remove()
            self.main.grid_configure(row=0, column=0)
            self.root.columnconfigure(0, weight=1, minsize=0)
            self.root.columnconfigure(1, weight=0, minsize=0)
            self.menu_button.pack(side="left", before=self.title_block,
                                  padx=(0, 12), pady=4)
            self.header.pack_configure(padx=16, pady=(13, 10))
            self.chat_tools.pack_configure(padx=12, pady=(0, 7))
            self.transcript_frame.pack_configure(padx=12, pady=(0, 10))
            self.composer.pack_configure(padx=12, pady=(0, 12))
            self.title_label.configure(font=(DISPLAY_FONT, 18, "bold"))
            self.transcript.configure(padx=16, pady=8)
            self.transcript.tag_configure("user_body", font=(FONT, 10),
                                          lmargin1=48, lmargin2=48)
            self.transcript.tag_configure("assistant_body", font=(FONT, 10))
            self.transcript.tag_configure("answer_list", font=(FONT, 10))
            self.transcript.tag_configure("welcome", font=(DISPLAY_FONT, 17, "bold"))
            self.transcript.tag_configure("welcome_body", font=(FONT, 9))
        else:
            self.sidebar.grid()
            self.main.grid_configure(row=0, column=1)
            self.root.columnconfigure(0, weight=0, minsize=238)
            self.root.columnconfigure(1, weight=1, minsize=0)
            self.menu_button.pack_forget()
            self.header.pack_configure(padx=30, pady=(25, 16))
            self.chat_tools.pack_configure(padx=26, pady=(0, 8))
            self.transcript_frame.pack_configure(padx=26, pady=(0, 16))
            self.composer.pack_configure(padx=26, pady=(0, 22))
            self.title_label.configure(font=(DISPLAY_FONT, 23, "bold"))
            self.transcript.configure(padx=36, pady=12)
            self.transcript.tag_configure("user_body", font=(FONT, 11),
                                          lmargin1=100, lmargin2=100)
            self.transcript.tag_configure("assistant_body", font=(FONT, 11))
            self.transcript.tag_configure("answer_list", font=(FONT, 11))
            self.transcript.tag_configure("welcome", font=(DISPLAY_FONT, 20, "bold"))
            self.transcript.tag_configure("welcome_body", font=(FONT, 10))

    def _current_messages(self):
        try:
            return self.store.get_messages(self.current_conversation_id)
        except DataStoreError as exc:
            self._set_view_status(str(exc), error=True)
            return None

    def _copy_text(self, text, success_message):
        if not text:
            self._set_view_status("There is nothing to copy yet.")
            return "break"
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError as exc:
            self._set_view_status(f"Could not copy to clipboard: {exc}", error=True)
            return "break"
        self._set_view_status(success_message)
        return "break"

    def _copy_latest_answer(self, _event=None):
        messages = self._current_messages()
        if messages is None:
            return "break"
        for message in reversed(messages):
            if message["role"] == "assistant":
                answer = format_assistant_output(message["content"])
                if answer:
                    return self._copy_text(answer, "Latest answer copied.")
        self._set_view_status("There is no assistant answer to copy yet.")
        return "break"

    def _clear_retry(self):
        self.last_failed_request = None
        self.retry_button.configure(state="disabled")
        self.retry_button.pack_forget()

    def _copy_conversation(self, _event=None):
        messages = self._current_messages()
        if messages is None:
            return "break"
        return self._copy_text(
            conversation_text(messages), "Conversation copied.")

    def _export_conversation(self, _event=None):
        messages = self._current_messages()
        if messages is None:
            return "break"
        text = conversation_text(messages)
        if not text:
            self._set_view_status("There is no conversation to export.")
            return "break"
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Export conversation",
            defaultextension=".txt",
            filetypes=(("Text files", "*.txt"), ("All files", "*")),
            initialfile="conversation.txt")
        if not path:
            return "break"
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as file:
                file.write(text + "\n")
        except OSError as exc:
            self._set_view_status(f"Could not export conversation: {exc}",
                                  error=True)
            return "break"
        self._set_view_status(f"Conversation exported to {path}")
        return "break"

    def _open_working_folder(self, _event=None):
        path = os.getcwd()
        try:
            os.startfile(path)
        except OSError as exc:
            self._set_view_status(f"Could not open working folder: {exc}",
                                  error=True)
            return "break"
        self._set_view_status(f"Opened working folder: {path}")
        return "break"

    def _show_chat_tools_menu(self):
        menu = tk.Menu(
            self.root, tearoff=False, bg=PANEL, fg=TEXT,
            activebackground=SELECTED, activeforeground=TEXT,
            borderwidth=0, font=(FONT, 10))
        menu.add_command(
            label="Copy latest answer", command=self._copy_latest_answer)
        menu.add_command(
            label="Copy full conversation", command=self._copy_conversation)
        menu.add_command(
            label="Export conversation…", command=self._export_conversation)
        menu.add_separator()
        menu.add_command(
            label="Open working folder", command=self._open_working_folder)
        self.chat_tools_menu = menu
        menu.update_idletasks()
        menu_width = max(menu.winfo_reqwidth(), 180)
        menu_height = menu.winfo_reqheight()
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        button_x = self.more_button.winfo_rootx()
        button_y = self.more_button.winfo_rooty()
        button_width = self.more_button.winfo_width()
        button_height = self.more_button.winfo_height()
        x = min(max(0, button_x + button_width - menu_width),
                max(0, screen_width - menu_width))
        y = button_y + button_height
        if y + menu_height > screen_height:
            y = max(0, button_y - menu_height)
        menu.tk_popup(x, y)

    def _show_mobile_menu(self):
        menu = tk.Menu(
            self.root, tearoff=False, bg=PANEL, fg=TEXT,
            activebackground=PANEL_LIGHT, activeforeground=TEXT,
            borderwidth=0, font=(FONT, 10))
        menu.add_command(label="New conversation", command=self._new_chat)
        menu.add_separator()
        menu.add_command(
            label="See what's on screen",
            command=lambda: self._prefill("see "))
        menu.add_command(
            label="Open Notepad",
            command=lambda: self._prefill("open notepad"))
        menu.add_command(
            label="Search the web",
            command=lambda: self._prefill("search "))
        menu.add_separator()
        menu.add_command(label="Chat history", command=self._open_history)
        menu.add_command(label="Settings", command=self._open_settings)
        menu.add_separator()
        menu.add_command(
            label=("Session access approved" if self.access_approved
                   else "Session approval needed"),
            state="disabled")
        self.mobile_menu = menu
        menu.tk_popup(self.menu_button.winfo_rootx(),
                      self.menu_button.winfo_rooty() + self.menu_button.winfo_height())

    def _section_label(self, parent, text):
        tk.Label(parent, text=text, bg=SIDEBAR, fg=SUBTLE,
                 font=(FONT, 8, "bold")).pack(anchor="w", padx=19, pady=(0, 7))

    def _button(self, parent, text, command, bg=SIDEBAR, fg=MUTED,
                hover=PANEL_LIGHT, bold=False):
        button = tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            activebackground=hover, activeforeground=TEXT,
            relief="flat", borderwidth=0, cursor="hand2",
            anchor="w", padx=14, pady=8,
            font=(FONT, 9, "bold" if bold else "normal"))
        button._base_bg = bg
        button.bind("<Enter>", lambda _event: button.configure(bg=hover))
        button.bind("<Leave>", lambda _event: button.configure(bg=button._base_bg))
        return button

    def _insert(self, text, tag):
        self.transcript.configure(state="normal")
        self.transcript.insert("end", text, tag)
        self.transcript.see("end")
        self.transcript.configure(state="disabled")

    def _clear_transcript(self):
        self.transcript.configure(state="normal")
        for tag in self.copy_action_tags:
            self.transcript.tag_delete(tag)
        self.copy_action_tags.clear()
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")

    def _sync_transcript_scrollbar(self, first, last):
        self.transcript_scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.transcript_scrollbar.pack_forget()
        elif not self.transcript_scrollbar.winfo_manager():
            self.transcript_scrollbar.pack(
                side="right", fill="y", padx=(0, 4), pady=8)

    def _welcome(self):
        self._insert("\nHow can I help today?\n", "welcome")
        self._insert(
            "Ask a question, explore an idea, or tell me what you would like "
            "to get done.\n\n"
            "Try one of these\n",
            "welcome_body")
        self._insert("See what's on my screen\n", "welcome_screen")
        self._insert("Search the web\n", "welcome_search")
        self._insert("Open Notepad and type a greeting\n\n", "welcome_notepad")
        self._insert(
            "Before the first AI action, you choose whether to grant access. "
            "Requests and shared screen or file contents go to your selected provider.",
            "welcome_body")

    def _append_user(self, text):
        self._insert("You\n", "user_label")
        self._insert(text.strip() + "\n", "user_body")

    def _append_assistant_label(self):
        self._insert("Assistant\n", "assistant_label")

    def _append_markdown(self, content):
        in_code = False
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                self._insert(line + "\n", "answer_code")
                continue
            heading = re.match(r"^(#{1,3})\s+(.+)$", line)
            if heading:
                tag = ("answer_heading" if len(heading.group(1)) == 1
                       else "answer_subheading")
                self._insert(heading.group(2) + "\n", tag)
                continue
            bullet = re.match(r"^\s*[-*+]\s+(.+)$", line)
            numbered = re.match(r"^(\s*)(\d+[.)])\s+(.+)$", line)
            quote = re.match(r"^\s*>\s?(.*)$", line)
            if bullet:
                self._insert("•  ", "answer_list")
                self._append_inline_markdown(bullet.group(1), "answer_list")
            elif numbered:
                self._insert(f"{numbered.group(1)}{numbered.group(2)}  ",
                             "answer_list")
                self._append_inline_markdown(numbered.group(3), "answer_list")
            elif quote:
                self._append_inline_markdown(quote.group(1), "answer_quote")
            else:
                self._append_inline_markdown(line, "assistant_body")
            self._insert("\n", "assistant_body")
        if in_code:
            self._insert("\n", "answer_code")

    def _append_inline_markdown(self, text, base_tag):
        pattern = re.compile(
            r"\*\*(.+?)\*\*|__(.+?)__|`(.+?)`|\*(.+?)\*|_(.+?)_")
        cursor = 0
        for match in pattern.finditer(text):
            self._insert(text[cursor:match.start()], base_tag)
            if match.group(3) is not None:
                self._insert(match.group(3), "inline_code")
            else:
                emphasis = next(value for value in match.groups()
                                if value is not None)
                tag = ("inline_bold" if match.group(1) or match.group(2)
                       else "inline_italic")
                self._insert(emphasis, tag)
            cursor = match.end()
        self._insert(text[cursor:], base_tag)

    def _append_assistant_response(self, content):
        content = format_assistant_output(content)
        if not content:
            return
        self._append_assistant_label()
        self._append_markdown(content)
        self._insert("\n", "assistant_body")
        self.copy_action_counter += 1
        tag = f"copy_answer_{self.copy_action_counter}"
        self.copy_action_tags.append(tag)
        self.transcript.tag_configure(
            tag, foreground=ACCENT, font=(FONT, 9, "bold"), underline=True)
        self.transcript.tag_bind(
            tag, "<Button-1>",
            lambda _event, answer=content: self._copy_text(
                answer, "Answer copied."))
        self.transcript.tag_bind(
            tag, "<Enter>",
            lambda _event: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind(
            tag, "<Leave>",
            lambda _event: self.transcript.configure(cursor=""))
        self._insert("Copy answer\n", tag)

    def _set_chat_title(self, messages):
        first_user = next(
            (message["content"] for message in messages
             if message["role"] == "user"), "")
        title = " ".join(first_user.split())
        if len(title) > 56:
            title = title[:53].rstrip() + "…"
        self.chat_title = title or "What can I help you do?"
        if self.active_view == "chat":
            self.title_label.configure(text=self.chat_title)

    def _set_header_notice(self, text, error=False):
        self.notice_label.configure(text=text, fg=RED if error else MUTED)
        if text and not self.notice_label.winfo_manager():
            self.notice_label.pack(anchor="w", pady=(5, 0))
        elif not text:
            self.notice_label.pack_forget()

    def _focus_input(self, _event=None):
        self.prompt.focus_set()
        return "break"

    def _clear_placeholder(self, _event=None):
        if self.placeholder and self.prompt.get("1.0", "end-1c") == self.placeholder:
            self.prompt.delete("1.0", "end")
            self.prompt.configure(fg=TEXT)
            self.placeholder = ""

    def _restore_placeholder(self, _event=None):
        if not self.prompt.get("1.0", "end-1c").strip():
            self.prompt.delete("1.0", "end")
            self.prompt.insert("1.0", PROMPT_PLACEHOLDER)
            self.prompt.configure(fg=MUTED)
            self.placeholder = PROMPT_PLACEHOLDER

    def _send_on_enter(self, event):
        if event.state & 0x0001:
            return None
        self._send()
        return "break"

    def _prefill(self, text):
        if self.busy:
            return
        self.prompt.focus_set()
        self._clear_placeholder()
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", text)
        if text == "see " or text == "search ":
            self.prompt.mark_set("insert", "end-1c")

    def _send(self):
        if self.busy:
            return
        text = normalize_prompt_text(
            self.prompt.get("1.0", "end-1c"), PROMPT_PLACEHOLDER)
        if not text:
            return
        if text.lower() == "new":
            self.prompt.delete("1.0", "end")
            self._restore_placeholder()
            self._new_chat()
            return
        try:
            self.store.add_message(self.current_conversation_id, "user", text)
        except DataStoreError as exc:
            self._append_assistant_label()
            self._insert(f"Could not save your message locally: {exc}\n",
                         "assistant_body")
            return
        if self.chat_title == "What can I help you do?":
            self._set_chat_title([{"role": "user", "content": text}])
        self.prompt.delete("1.0", "end")
        self._restore_placeholder()
        self._append_user(text)
        self._clear_retry()
        self._set_view_status("")
        self.busy = True
        self.send_button.configure(state="disabled", text="Working...")
        self.state_label.configure(text="●  Working", fg=WARNING)
        threading.Thread(target=self._run_request, args=(text,), daemon=True).start()

    def _retry_last_request(self):
        if self.busy or not self.last_failed_request:
            return "break"
        request = self.last_failed_request
        self._clear_retry()
        self._set_view_status("Retrying your last request…")
        self.busy = True
        self.send_button.configure(state="disabled", text="Working...")
        self.state_label.configure(text="●  Retrying", fg=WARNING)
        threading.Thread(
            target=self._run_request, args=(request,), daemon=True).start()
        return "break"

    def _run_request(self, text):
        output = io.StringIO()
        retry_available = False
        try:
            with contextlib.redirect_stdout(output):
                bot.handle(text)
                self._maybe_auto_summarize()
        except bot.BotError as exc:
            retry_available = True
            output.write(f"Error: {exc}\n")
        except bot.pyautogui.FailSafeException:
            output.write("Stopped: mouse moved to a screen corner.\n")
        except Exception as exc:
            retry_available = True
            output.write(f"Error: {type(exc).__name__}: {exc}\n")
        finally:
            response = format_assistant_output(output.getvalue())
            if response:
                try:
                    self.store.add_message(
                        self.current_conversation_id, "assistant", response)
                except DataStoreError as exc:
                    response += f"\n\nCould not save assistant response locally: {exc}"
                self.events.put(("output", response + "\n"))
            self.events.put((
                "retry_available",
                text if retry_available else None))
            self.events.put(("done", None))

    def _confirm_from_worker(self, question):
        request = {"question": question, "ready": threading.Event(),
                   "answer": False}
        self.events.put(("confirm", request))
        request["ready"].wait()
        return request["answer"]

    def _show_confirmation(self, _question):
        dialog = tk.Toplevel(self.root)
        dialog.title("Session access")
        dialog.configure(bg=BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)

        tk.Label(dialog, text="FULL PC ACCESS", bg=BG, fg=ACCENT,
                 font=(FONT, 9, "bold")).pack(anchor="w", padx=25, pady=(24, 5))
        tk.Label(dialog, text="Allow access for this session?", bg=BG, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(anchor="w", padx=25, pady=(0, 13))
        details = (
            "This lets the assistant run commands, access files, and control "
            "apps, mouse, and keyboard until you exit. It may send file contents "
            "or screenshots to your selected AI provider."
        )
        tk.Label(dialog, text=details, bg=BG, fg=MUTED, justify="left",
                 wraplength=385, font=(FONT, 10)).pack(anchor="w", padx=25)
        tk.Label(
            dialog,
            text="This does not set up an API key. Configure your provider in Settings.",
            bg=BG, fg=SUBTLE, justify="left", wraplength=385,
            font=(FONT, 9)).pack(anchor="w", padx=25, pady=(12, 0))

        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(side="bottom", fill="x", padx=25, pady=22)
        answer = {"yes": False}

        def finish(value):
            answer["yes"] = value
            dialog.destroy()

        deny_button = tk.Button(
            buttons, text="Not now  (N)", command=lambda: finish(False),
            bg=PANEL_LIGHT, fg=TEXT, activebackground=HOVER,
            activeforeground=TEXT, relief="flat", borderwidth=0,
            padx=16, pady=9, cursor="hand2", takefocus=True,
            font=(FONT, 9))
        deny_button.pack(side="left")
        allow_button = tk.Button(
            buttons, text="Allow this session  (Y)",
            command=lambda: finish(True), bg=ACCENT, fg="white",
            activebackground=ACCENT_HOVER, activeforeground="white",
            relief="flat", borderwidth=0, padx=16, pady=9,
            cursor="hand2", takefocus=True, font=(FONT, 9, "bold"))
        allow_button.pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        dialog.bind("<Escape>", lambda _event: finish(False))
        dialog.bind("<KeyPress-y>", lambda _event: finish(True))
        dialog.bind("<KeyPress-n>", lambda _event: finish(False))

        dialog.update_idletasks()
        width = max(440, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        owner_x, owner_y = self.root.winfo_rootx(), self.root.winfo_rooty()
        owner_width, owner_height = self.root.winfo_width(), self.root.winfo_height()
        x = owner_x + (owner_width - width) // 2
        y = owner_y + (owner_height - height) // 2
        x = min(max(0, x), max(0, dialog.winfo_screenwidth() - width))
        y = min(max(0, y), max(0, dialog.winfo_screenheight() - height))
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        dialog.grab_set()
        dialog.lift()
        dialog.focus_force()
        deny_button.focus_set()
        self.root.wait_window(dialog)
        return answer["yes"]

    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "output":
                    self._append_assistant_response(payload)
                elif kind == "confirm":
                    payload["answer"] = self._show_confirmation(payload["question"])
                    payload["ready"].set()
                    if payload["answer"]:
                        self.access_approved = True
                        self._set_access_status()
                elif kind == "retry_available":
                    self.last_failed_request = payload
                    if payload:
                        self.retry_button.configure(state="normal")
                        if not self.retry_button.winfo_manager():
                            self.retry_button.pack(
                                side="right", padx=(0, 7), ipady=2)
                        self._set_view_status(
                            "The request failed. Select Retry to try again.",
                            error=True)
                    else:
                        self.retry_button.pack_forget()
                elif kind == "done":
                    self.busy = False
                    self.send_button.configure(state="normal", text="Send")
                    self.state_label.configure(text="●  Ready", fg=GREEN)
        except queue.Empty:
            pass
        self.poll_after_id = self.root.after(40, self._poll_events)

    def _set_access_status(self):
        if self.access_approved or bot.access_granted:
            self.access_label.configure(text="●  Approved until exit", fg=GREEN)
        else:
            self.access_label.configure(text="○  Approval needed for AI actions", fg=MUTED)

    def _set_api_status(self):
        try:
            settings = self.store.get_settings()
            provider = settings["active_provider"]
            config = settings["providers"][provider]
            env_name = provider_api.ENV_KEYS.get(provider)
            has_key = bool(os.getenv(env_name, "") if env_name else "")
            if provider == "gemini":
                has_key = has_key or bool(os.getenv("GOOGLE_API_KEY"))
            has_key = has_key or bool(self.store.get_credential(provider))
            has_endpoint = provider not in ("openai_compatible", "ollama") or bool(
                config.get("base_url"))
            ready = bool(config.get("enabled") and config.get("model")
                         and has_endpoint) and (
                provider == "ollama"
                or provider == "openai_compatible"
                or has_key)
            label = (provider_api.PROVIDER_LABELS[provider] + " ready"
                     if ready else "Provider setup needed")
            self.api_dot.configure(fg=GREEN if ready else RED)
            self.api_label.configure(text=label, fg=MUTED if ready else RED)
        except (DataStoreError, KeyError) as exc:
            self.api_dot.configure(fg=RED)
            self.api_label.configure(text=f"Setup error: {exc}", fg=RED)

    def _new_chat(self):
        if self.busy:
            return
        try:
            self.current_conversation_id = self.store.new_conversation()
            bot.configure_persistence(
                self.store, self.current_conversation_id,
                self._context_for_conversation(self.current_conversation_id))
        except DataStoreError as exc:
            self._set_view_status(str(exc), error=True)
            return
        self._clear_retry()
        self._clear_transcript()
        self._set_chat_title([])
        self._set_view_status("")
        self._welcome()
        self._show_chat_view()

    def _load_current_conversation(self):
        messages = self.store.get_messages(self.current_conversation_id)
        self._render_messages(messages)

    def _context_for_conversation(self, conversation_id):
        context = self.store.get_context(conversation_id)
        settings = self.store.get_settings()
        memory = settings["memory"]
        if not memory.get("cross_chat_summaries", True):
            return context

        budget_tokens = max(1000, int(memory.get("context_budget_tokens", 100000)))
        remaining_chars = min(32000, budget_tokens * 4 // 5)
        summaries = []
        for summary in self.store.get_other_conversation_summaries(conversation_id):
            line = f"Previous conversation summary: {summary}"
            if len(line) > remaining_chars:
                continue
            summaries.append(line)
            remaining_chars -= len(line)
        return summaries + context

    def _render_messages(self, messages):
        self._clear_transcript()
        self._set_chat_title(messages)
        if not messages:
            self._welcome()
            return
        for message in messages:
            if message["role"] == "user":
                self._append_user(message["content"])
            else:
                content = format_assistant_output(message["content"])
                if not content:
                    continue
                self._append_assistant_response(content)
        self.transcript.see("end")

    def _open_history(self):
        if self.busy:
            return
        try:
            self.history_records = self.store.list_conversations()
        except DataStoreError as exc:
            self._set_view_status(str(exc), error=True)
            return
        if self.history_view is None:
            self.history_view = self._build_history_view()
        self._refresh_history()
        self._show_view("history")

    def _open_settings(self):
        if self.busy:
            return
        try:
            if self.settings_panel is None:
                self.settings_panel = SettingsPanel(
                    self.view_host, self.store, self._settings_saved,
                    self._show_chat_view, self.summarize_now)
            self.settings_panel.refresh()
            self._show_view("settings")
        except DataStoreError as exc:
            self._set_view_status(str(exc), error=True)

    def _show_chat_view(self):
        self._show_view("chat")

    def _show_view(self, view):
        self.active_view = view
        self.chat_view.pack_forget()
        if self.history_view is not None:
            self.history_view.pack_forget()
        if self.settings_panel is not None:
            self.settings_panel.pack_forget()
        target = {
            "chat": self.chat_view,
            "history": self.history_view,
            "settings": self.settings_panel,
        }[view]
        target.pack(fill="both", expand=True)
        titles = {
            "chat": self.chat_title,
            "history": "Your conversations",
            "settings": "Make it yours",
        }
        self.title_label.configure(text=titles[view])
        if view != "chat":
            self._set_header_notice("")
        for name, button in self.nav_buttons.items():
            selected = view == name
            button._base_bg = SELECTED if selected else SIDEBAR
            button.configure(
                bg=button._base_bg,
                fg=ACCENT_HOVER if selected else MUTED)

    def _set_view_status(self, text, error=False):
        if self.settings_panel is not None and self.active_view == "settings":
            self.settings_panel._set_status(text, error=error)
        elif self.history_view is not None and self.active_view == "history":
            self.history_status.configure(text=text, fg=RED if error else MUTED)
        else:
            self._set_header_notice(text, error=error)

    def _build_history_view(self):
        view = tk.Frame(self.view_host, bg=BG)
        view.columnconfigure(0, weight=1)
        view.rowconfigure(2, weight=1)
        actions = tk.Frame(view, bg=BG)
        actions.grid(row=0, column=0, sticky="ew", padx=26, pady=(0, 12))
        self._button(
            actions, "←  Back to chat", self._show_chat_view,
            bg=PANEL, fg=TEXT, hover=PANEL_LIGHT).pack(side="left")
        self._button(
            actions, "+  New conversation", self._new_chat,
            bg=ACCENT, fg="white", hover=ACCENT_HOVER, bold=True).pack(side="right")

        search_wrap = tk.Frame(
            view, bg=PANEL, highlightthickness=1,
            highlightbackground=BORDER)
        search_wrap.grid(row=1, column=0, sticky="ew", padx=26, pady=(0, 10))
        tk.Label(search_wrap, text="⌕", bg=PANEL, fg=MUTED,
                 font=(FONT, 15)).pack(side="left", padx=(12, 4))
        self.history_search = tk.Entry(
            search_wrap, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", borderwidth=0, font=(FONT, 10))
        self.history_search.pack(side="left", fill="x", expand=True, padx=6, ipady=11)
        self.history_search.insert(0, "Search conversations")
        self.history_search.configure(fg=MUTED)
        self.history_search.bind("<FocusIn>", self._clear_history_search)
        self.history_search.bind("<FocusOut>", self._restore_history_search)
        self.history_search.bind("<KeyRelease>", lambda _event: self._refresh_history())

        list_frame = tk.Frame(view, bg=BG)
        list_frame.grid(row=2, column=0, sticky="nsew", padx=26, pady=(0, 8))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.history_list = tk.Listbox(
            list_frame, bg=BG, fg=TEXT, selectbackground=HOVER,
            selectforeground=TEXT, relief="flat", borderwidth=0,
            highlightthickness=0, font=(FONT, 10), activestyle="none")
        scrollbar = tk.Scrollbar(list_frame, command=self.history_list.yview)
        self.history_list.configure(yscrollcommand=scrollbar.set)
        self.history_list.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.history_list.bind("<Double-Button-1>", self._open_selected_history)
        self.history_list.bind("<Return>", self._open_selected_history)

        buttons = tk.Frame(view, bg=BG)
        buttons.grid(row=3, column=0, sticky="ew", padx=26, pady=(0, 8))
        self._button(
            buttons, "Open conversation", self._open_selected_history,
            bg=ACCENT, fg="white", hover=ACCENT_HOVER, bold=True).pack(
                side="left", padx=(0, 8))
        self.delete_history_button = self._button(
            buttons, "Delete", self._delete_selected_history,
            bg=PANEL, fg=TEXT, hover=PANEL_LIGHT)
        self.delete_history_button.pack(side="left")
        self.history_status = tk.Label(
            view, text="", bg=BG, fg=MUTED, anchor="w",
            font=(FONT, 9), wraplength=600)
        self.history_status.grid(row=4, column=0, sticky="ew", padx=26, pady=(0, 12))
        return view

    def _clear_history_search(self, _event=None):
        if self.history_search.get() == "Search conversations":
            self.history_search.delete(0, "end")
            self.history_search.configure(fg=TEXT)

    def _restore_history_search(self, _event=None):
        if not self.history_search.get().strip():
            self.history_search.insert(0, "Search conversations")
            self.history_search.configure(fg=MUTED)

    def _refresh_history(self):
        if self.history_view is None:
            return
        query = self.history_search.get().strip().casefold()
        if query == "search conversations":
            query = ""
        previous = self.history_list.curselection()
        previous_id = (
            self.visible_history[previous[0]]["id"]
            if previous and previous[0] < len(self.visible_history) else None)
        self.visible_history = [
            item for item in self.history_records
            if query in item["title"].casefold()]
        self.history_list.delete(0, "end")
        self.history_status.configure(text="")
        for item in self.visible_history:
            count = item["message_count"]
            suffix = "message" if count == 1 else "messages"
            self.history_list.insert(
                "end", f"  {item['title']}    ·    {count} {suffix}")
        if previous_id:
            for index, item in enumerate(self.visible_history):
                if item["id"] == previous_id:
                    self.history_list.selection_set(index)
                    break
        if not self.visible_history:
            self.history_status.configure(text="No matching conversations.")

    def _open_selected_history(self, _event=None):
        selection = self.history_list.curselection()
        if not selection:
            self.history_status.configure(
                text="Choose a conversation to open.", fg=MUTED)
            return
        conversation_id = self.visible_history[selection[0]]["id"]
        try:
            context = self._context_for_conversation(conversation_id)
            messages = self.store.get_messages(conversation_id)
            bot.configure_persistence(self.store, conversation_id, context)
            self.current_conversation_id = conversation_id
            self._clear_retry()
            self._render_messages(messages)
            self._show_chat_view()
        except DataStoreError as exc:
            self.history_status.configure(text=str(exc), fg=RED)

    def _delete_selected_history(self):
        selection = self.history_list.curselection()
        if not selection:
            self.history_status.configure(
                text="Choose a conversation to delete.", fg=MUTED)
            return
        conversation = self.visible_history[selection[0]]
        if getattr(self, "_delete_confirmation_id", None) != conversation["id"]:
            self._delete_confirmation_id = conversation["id"]
            self.delete_history_button.configure(text="Confirm delete")
            self.history_status.configure(
                text=f"Click Confirm delete to permanently remove "
                     f"'{conversation['title']}' and its messages.",
                fg=WARNING)
            return
        try:
            self.store.delete_conversation(conversation["id"])
            self._delete_confirmation_id = None
            self.delete_history_button.configure(text="Delete")
            if conversation["id"] == self.current_conversation_id:
                self.current_conversation_id = self.store.new_conversation()
                bot.configure_persistence(
                    self.store, self.current_conversation_id,
                    self._context_for_conversation(self.current_conversation_id))
                self._load_current_conversation()
            self.history_records = self.store.list_conversations()
            self._refresh_history()
            self.history_status.configure(text="Conversation deleted.", fg=GREEN)
        except DataStoreError as exc:
            self.history_status.configure(text=str(exc), fg=RED)

    def _settings_saved(self):
        self._set_api_status()
        try:
            bot.configure_persistence(
                self.store, self.current_conversation_id,
                self._context_for_conversation(self.current_conversation_id))
        except DataStoreError as exc:
            self._set_view_status(str(exc), error=True)

    def _maybe_auto_summarize(self):
        settings = self.store.get_settings()
        memory = settings["memory"]
        if memory.get("summary_mode") not in ("automatic", "both"):
            return
        source, through_id, event_count = self.store.get_summary_source(
            self.current_conversation_id)
        if not event_count:
            return
        estimated_tokens = max(1, (len(source) + 3) // 4)
        context_budget = max(1000, int(memory.get("context_budget_tokens", 100000)))
        threshold = min(max(float(memory.get("summary_threshold", 0.7)), 0.3), 0.95)
        if estimated_tokens < context_budget * threshold:
            return
        print(f"  Summarizing memory ({estimated_tokens:,} estimated tokens)...",
              flush=True)
        summary = bot.summarize_context(source)
        self.store.save_summary(
            self.current_conversation_id, summary, through_id)
        bot.configure_persistence(
            self.store, self.current_conversation_id,
            self._context_for_conversation(self.current_conversation_id))
        print("  Conversation memory summary saved.", flush=True)

    def summarize_now(self):
        if self.busy:
            return
        try:
            source, through_id, event_count = self.store.get_summary_source(
                self.current_conversation_id)
        except DataStoreError as exc:
            self._set_view_status(str(exc), error=True)
            return
        if not event_count:
            self._set_view_status(
                "There is no conversation context to summarize yet.")
            return
        self.busy = True
        self.send_button.configure(state="disabled", text="Working...")
        self.state_label.configure(text="●  Summarizing", fg=WARNING)
        threading.Thread(
            target=self._run_manual_summary,
            args=(source, through_id), daemon=True).start()

    def _run_manual_summary(self, source, through_id):
        response = ""
        try:
            summary = bot.summarize_context(source)
            self.store.save_summary(
                self.current_conversation_id, summary, through_id)
            bot.configure_persistence(
                self.store, self.current_conversation_id,
                self._context_for_conversation(self.current_conversation_id))
            response = "Conversation memory summary saved."
        except (bot.BotError, DataStoreError) as exc:
            response = f"Could not summarize conversation: {exc}"
        except Exception as exc:
            response = f"Error: {type(exc).__name__}: {exc}"
        finally:
            if response:
                try:
                    self.store.add_message(
                        self.current_conversation_id, "assistant", response)
                except DataStoreError as exc:
                    response += f"\nCould not save summary message: {exc}"
                self.events.put(("output", response + "\n"))
            self.events.put(("done", None))

    def _close(self):
        if self.busy and not messagebox.askyesno(
                "Task still running",
                "The current action may not stop immediately if you close the app. Close anyway?",
                parent=self.root):
            return
        if self.poll_after_id is not None:
            self.root.after_cancel(self.poll_after_id)
            self.poll_after_id = None
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        DesktopApp(root)
    except DataStoreError as exc:
        messagebox.showerror("Could not start assistant", str(exc), parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
