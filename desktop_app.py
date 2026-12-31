"""Native Windows interface for the AI desktop assistant."""
import contextlib
import io
import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox

import bot


BG = "#0b1020"
SIDEBAR = "#10172a"
PANEL = "#151e33"
PANEL_LIGHT = "#1c2740"
TEXT = "#eef2ff"
MUTED = "#96a2bd"
ACCENT = "#8b7cff"
ACCENT_HOVER = "#a398ff"
GREEN = "#47d7ac"
RED = "#ff8290"
FONT = "Segoe UI"


class QueueWriter:
    def __init__(self, events, output):
        self.events = events
        self.output = output

    def write(self, text):
        if text:
            self.output.write(text)
            self.events.put(("output", text))
        return len(text)

    def flush(self):
        self.output.flush()


class DesktopApp:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.busy = False
        self.access_approved = bot.access_granted
        self.placeholder = "Ask a question or tell your PC what to do..."
        self.compact_layout = None

        root.title("AI Desktop Assistant")
        root.geometry("1160x780")
        root.minsize(580, 430)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.bind("<Control-l>", self._focus_input)
        root.bind("<Configure>", self._on_root_resize)

        bot.confirmation_handler = self._confirm_from_worker
        self._build()
        self._welcome()
        self._set_access_status()
        self._set_api_status()
        root.after_idle(lambda: self._apply_responsive_layout(root.winfo_width()))
        root.after(40, self._poll_events)

    def _build(self):
        self.root.columnconfigure(0, weight=0, minsize=238)
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.sidebar = tk.Frame(self.root, bg=SIDEBAR, width=238)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        brand = tk.Frame(self.sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=20, pady=(23, 24))
        tk.Label(brand, text="A", bg=ACCENT, fg="white",
                 font=(FONT, 15, "bold"), width=2, height=1).pack(side="left")
        brand_text = tk.Frame(brand, bg=SIDEBAR)
        brand_text.pack(side="left", padx=10)
        tk.Label(brand_text, text="DESKTOP AI", bg=SIDEBAR, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        tk.Label(brand_text, text="Your assistant", bg=SIDEBAR, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(2, 0))

        self.new_chat_button = self._button(
            self.sidebar, "+   New conversation", self._new_chat,
            bg=PANEL_LIGHT, fg=TEXT, hover="#293653")
        self.new_chat_button.pack(fill="x", padx=15, pady=(0, 25), ipady=9)

        self._section_label(self.sidebar, "QUICK ACTIONS")
        self._button(self.sidebar, "See what's on screen", lambda: self._prefill("see ")).pack(
            fill="x", padx=15, pady=3, ipady=7)
        self._button(self.sidebar, "Open Notepad", lambda: self._prefill("open notepad")).pack(
            fill="x", padx=15, pady=3, ipady=7)
        self._button(self.sidebar, "Search the web", lambda: self._prefill("search ")).pack(
            fill="x", padx=15, pady=3, ipady=7)

        tk.Frame(self.sidebar, bg="#25304a", height=1).pack(fill="x", padx=16, pady=20)
        self._section_label(self.sidebar, "SESSION ACCESS")
        self.access_label = tk.Label(
            self.sidebar, text="", bg=SIDEBAR, fg=MUTED,
            font=(FONT, 9), justify="left", wraplength=190)
        self.access_label.pack(anchor="w", padx=19, pady=(0, 8))
        tk.Label(
            self.sidebar,
            text="The AI asks before its first action. Approval lasts until you exit.",
            bg=SIDEBAR, fg="#72809d", font=(FONT, 8), justify="left",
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
            self.header, "MENU", self._show_mobile_menu,
            bg=PANEL_LIGHT, fg=TEXT, hover="#293653", bold=True)
        self.title_block = tk.Frame(self.header, bg=BG)
        tk.Label(self.title_block, text="AI DESKTOP ASSISTANT", bg=BG, fg=ACCENT,
                 font=(FONT, 9, "bold")).pack(anchor="w")
        self.title_label = tk.Label(
            self.title_block, text="What can I help you do?", bg=BG, fg=TEXT,
            font=(FONT, 21, "bold"))
        self.title_label.pack(anchor="w", pady=(4, 0))
        self.title_block.pack(side="left")
        self.state_label = tk.Label(
            self.header, text="READY", bg=PANEL, fg=GREEN, font=(FONT, 9, "bold"),
            padx=12, pady=7)
        self.state_label.pack(side="right", anchor="n", pady=6)

        self.transcript_frame = tk.Frame(self.main, bg=PANEL)
        self.transcript_frame.pack(fill="both", expand=True, padx=26, pady=(0, 16))
        self.transcript = tk.Text(
            self.transcript_frame, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            selectbackground=ACCENT, relief="flat", borderwidth=0,
            wrap="word", padx=23, pady=19, font=(FONT, 10),
            state="disabled", spacing1=2, spacing3=3)
        scrollbar = tk.Scrollbar(
            self.transcript_frame, command=self.transcript.yview,
            bg=PANEL, troughcolor=PANEL, activebackground=PANEL_LIGHT,
            relief="flat", borderwidth=0)
        self.transcript.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", padx=(0, 4), pady=8)
        self.transcript.pack(side="left", fill="both", expand=True)
        self.transcript.tag_configure("welcome", foreground=TEXT,
                                      font=(FONT, 17, "bold"), spacing3=8)
        self.transcript.tag_configure("welcome_body", foreground=MUTED,
                                      font=(FONT, 10), lmargin1=1)
        self.transcript.tag_configure("user_label", foreground=ACCENT_HOVER,
                                      font=(FONT, 9, "bold"), spacing1=12,
                                      spacing3=4)
        self.transcript.tag_configure("user_body", foreground=TEXT,
                                      font=(FONT, 10), lmargin1=1, spacing3=5)
        self.transcript.tag_configure("assistant_label", foreground=GREEN,
                                      font=(FONT, 9, "bold"), spacing1=13,
                                      spacing3=4)
        self.transcript.tag_configure("assistant_body", foreground="#c9d2e8",
                                      font=(FONT, 9), lmargin1=1, spacing3=9)

        self.composer = tk.Frame(self.main, bg=BG)
        self.composer.pack(fill="x", padx=26, pady=(0, 22))
        tk.Label(self.composer, text="MESSAGE", bg=BG, fg=MUTED,
                 font=(FONT, 8, "bold")).pack(anchor="w", pady=(0, 7))
        entry_row = tk.Frame(self.composer, bg=PANEL_LIGHT, padx=12, pady=10)
        entry_row.pack(fill="x")
        self.prompt = tk.Text(
            entry_row, height=2, bg=PANEL_LIGHT, fg=MUTED,
            insertbackground=TEXT, selectbackground=ACCENT, relief="flat",
            borderwidth=0, wrap="word", font=(FONT, 10))
        self.prompt.pack(side="left", fill="both", expand=True, padx=(2, 10))
        self.prompt.insert("1.0", self.placeholder)
        self.prompt.bind("<FocusIn>", self._clear_placeholder)
        self.prompt.bind("<FocusOut>", self._restore_placeholder)
        self.prompt.bind("<Return>", self._send_on_enter)
        self.send_button = self._button(
            entry_row, "Send", self._send, bg=ACCENT, fg="white",
            hover=ACCENT_HOVER, bold=True)
        self.send_button.pack(side="right", padx=(4, 0), ipadx=14, ipady=8)
        tk.Label(
            self.composer,
            text="Enter to send  ·  Shift+Enter for a new line  ·  Ctrl+L to focus",
            bg=BG, fg="#72809d", font=(FONT, 8)).pack(anchor="w", pady=(8, 0))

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
            self.transcript_frame.pack_configure(padx=12, pady=(0, 10))
            self.composer.pack_configure(padx=12, pady=(0, 12))
            self.title_label.configure(font=(FONT, 16, "bold"))
            self.transcript.tag_configure("welcome", font=(FONT, 15, "bold"))
            self.transcript.tag_configure("welcome_body", font=(FONT, 9))
        else:
            self.sidebar.grid()
            self.main.grid_configure(row=0, column=1)
            self.root.columnconfigure(0, weight=0, minsize=238)
            self.root.columnconfigure(1, weight=1, minsize=0)
            self.menu_button.pack_forget()
            self.header.pack_configure(padx=30, pady=(25, 16))
            self.transcript_frame.pack_configure(padx=26, pady=(0, 16))
            self.composer.pack_configure(padx=26, pady=(0, 22))
            self.title_label.configure(font=(FONT, 21, "bold"))
            self.transcript.tag_configure("welcome", font=(FONT, 17, "bold"))
            self.transcript.tag_configure("welcome_body", font=(FONT, 10))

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
        menu.add_command(
            label=("Session access approved" if self.access_approved
                   else "Session approval needed"),
            state="disabled")
        self.mobile_menu = menu
        menu.tk_popup(self.menu_button.winfo_rootx(),
                      self.menu_button.winfo_rooty() + self.menu_button.winfo_height())

    def _section_label(self, parent, text):
        tk.Label(parent, text=text, bg=SIDEBAR, fg="#72809d",
                 font=(FONT, 8, "bold")).pack(anchor="w", padx=19, pady=(0, 7))

    def _button(self, parent, text, command, bg=SIDEBAR, fg=MUTED,
                hover=PANEL_LIGHT, bold=False):
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            activebackground=hover, activeforeground=TEXT,
            relief="flat", borderwidth=0, cursor="hand2",
            anchor="w", padx=12, font=(FONT, 9, "bold" if bold else "normal"))

    def _insert(self, text, tag):
        self.transcript.configure(state="normal")
        self.transcript.insert("end", text, tag)
        self.transcript.see("end")
        self.transcript.configure(state="disabled")

    def _welcome(self):
        self._insert("A capable assistant for your PC\n", "welcome")
        self._insert(
            "Ask a question, launch an app, search the web, or describe a "
            "multi-step task. The assistant works one step at a time and "
            "shows its activity here.\n\n"
            "Try:  \"Open Notepad and type a short greeting\"\n"
            "Or:  \"See what's on my screen and explain the error\"\n\n"
            "AI actions require your session approval. Requests, results, "
            "file contents and screenshots may be sent to Google.",
            "welcome_body")

    def _append_user(self, text):
        self._insert("YOU\n", "user_label")
        self._insert(text.strip() + "\n", "user_body")

    def _append_assistant_label(self):
        self._insert("ASSISTANT\n", "assistant_label")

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
            self.prompt.insert("1.0", "Ask a question or tell your PC what to do...")
            self.prompt.configure(fg=MUTED)
            self.placeholder = "Ask a question or tell your PC what to do..."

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
        text = self.prompt.get("1.0", "end-1c").strip()
        if not text or text == self.placeholder:
            return
        self.prompt.delete("1.0", "end")
        self._restore_placeholder()
        self._append_user(text)
        self._append_assistant_label()
        self.busy = True
        self.send_button.configure(state="disabled", text="Working...")
        self.state_label.configure(text="WORKING", fg="#ffd27d")
        threading.Thread(target=self._run_request, args=(text,), daemon=True).start()

    def _run_request(self, text):
        output = io.StringIO()
        writer = QueueWriter(self.events, output)
        try:
            with contextlib.redirect_stdout(writer):
                bot.handle(text)
        except bot.BotError as exc:
            writer.write(f"Error: {exc}\n")
        except bot.pyautogui.FailSafeException:
            writer.write("Stopped: mouse moved to a screen corner.\n")
        except Exception as exc:
            writer.write(f"Error: {type(exc).__name__}: {exc}\n")
        finally:
            self.events.put(("done", None))

    def _confirm_from_worker(self, question):
        request = {"question": question, "ready": threading.Event(),
                   "answer": False}
        self.events.put(("confirm", request))
        request["ready"].wait()
        return request["answer"]

    def _show_confirmation(self, question):
        dialog = tk.Toplevel(self.root)
        dialog.title("Session access")
        dialog.configure(bg=BG)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.geometry("440x310")
        dialog.grab_set()

        tk.Label(dialog, text="FULL PC ACCESS", bg=BG, fg=ACCENT,
                 font=(FONT, 9, "bold")).pack(anchor="w", padx=25, pady=(24, 5))
        tk.Label(dialog, text="Allow access for this session?", bg=BG, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(anchor="w", padx=25, pady=(0, 13))
        details = (
            "The assistant can run commands, read and change files, control "
            "apps, mouse and keyboard, and send file contents or screenshots "
            "to Google. Approval stays active until you exit."
        )
        tk.Label(dialog, text=details, bg=BG, fg=MUTED, justify="left",
                 wraplength=385, font=(FONT, 10)).pack(anchor="w", padx=25)
        tk.Label(dialog, text=question, bg=BG, fg="#71809d", justify="left",
                 wraplength=385, font=(FONT, 8)).pack(anchor="w", padx=25, pady=(12, 0))

        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(side="bottom", fill="x", padx=25, pady=22)
        answer = {"yes": False}

        def finish(value):
            answer["yes"] = value
            dialog.destroy()

        tk.Button(buttons, text="Not now", command=lambda: finish(False),
                  bg=PANEL_LIGHT, fg=TEXT, activebackground="#293653",
                  activeforeground=TEXT, relief="flat", borderwidth=0,
                  padx=16, pady=9, cursor="hand2",
                  font=(FONT, 9)).pack(side="left")
        tk.Button(buttons, text="Allow this session",
                  command=lambda: finish(True), bg=ACCENT, fg="white",
                  activebackground=ACCENT_HOVER, activeforeground="white",
                  relief="flat", borderwidth=0, padx=16, pady=9,
                  cursor="hand2", font=(FONT, 9, "bold")).pack(side="right")
        self.root.wait_window(dialog)
        return answer["yes"]

    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "output":
                    self._insert(payload, "assistant_body")
                elif kind == "confirm":
                    payload["answer"] = self._show_confirmation(payload["question"])
                    payload["ready"].set()
                    if payload["answer"]:
                        self.access_approved = True
                        self._set_access_status()
                elif kind == "done":
                    self.busy = False
                    self.send_button.configure(state="normal", text="Send")
                    self.state_label.configure(text="READY", fg=GREEN)
                    self._insert("\n", "assistant_body")
        except queue.Empty:
            pass
        self.root.after(40, self._poll_events)

    def _set_access_status(self):
        if self.access_approved or bot.access_granted:
            self.access_label.configure(text="●  Approved until exit", fg=GREEN)
        else:
            self.access_label.configure(text="○  Approval needed for AI actions", fg=MUTED)

    def _set_api_status(self):
        has_key = bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
        self.api_dot.configure(fg=GREEN if has_key else RED)
        self.api_label.configure(
            text="Gemini key found" if has_key else "Gemini API key missing",
            fg=MUTED if has_key else RED)

    def _new_chat(self):
        if self.busy:
            return
        bot.history.clear()
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        self._welcome()

    def _close(self):
        if self.busy and not messagebox.askyesno(
                "Task still running",
                "The current action may not stop immediately if you close the app. Close anyway?",
                parent=self.root):
            return
        self.root.destroy()


def main():
    root = tk.Tk()
    DesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
