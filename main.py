# main.py
# Tkinter UI with:
# - centered "now" anchor (stays visually centered)
# - left-growing history
# - time-scale slider (controls px/min) that widens timeline horizontally
# - bar-height slider (controls vertical thickness)
# - adaptive update frequency when px/min is large
# - OS notifications via plyer

import os
import sys
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime
import math
import threading
from typing import Optional

from session import SessionManager
from plyer import notification

# initial px per minute (time scale). Larger => events spread further horizontally.
DEFAULT_PX_PER_MIN = 12

# initial bar height (vertical thickness)
DEFAULT_BAR_HEIGHT = 80

# initial canvas scrollregion width (large)
INITIAL_CANVAS_WIDTH = 200_000
CANVAS_HEIGHT = 300

TIMESTAMP_FONT = ("Segoe UI", 8)
LABEL_FONT = ("Segoe UI", 10)


def os_notify(title: str, message: str, timeout: int = 5):
    def _send():
        try:
            notification.notify(title=title, message=message, timeout=timeout, app_name="Pomodoro Manager")
        except Exception:
            pass
    threading.Thread(target=_send, daemon=True).start()


class TimelineCanvas(tk.Canvas):
    """
    Canvas mapping datetimes to absolute x using the *visible midpoint* as 'now' anchor.
    px_per_minute is adjustable in real-time to stretch/compress the timeline horizontally.
    """
    def __init__(self, parent, session_manager: SessionManager, width=1000, height=CANVAS_HEIGHT, **kwargs):
        super().__init__(parent, width=width, height=height, bg="#f7f7f7", **kwargs)
        self.session = session_manager

        # internal scroll region
        self._region_width = INITIAL_CANVAS_WIDTH
        self.configure(scrollregion=(0, 0, self._region_width, height))
        self.center_y = height // 2

        # adjustable parameters
        self.px_per_minute = DEFAULT_PX_PER_MIN
        self.bar_thickness = DEFAULT_BAR_HEIGHT

        # view interaction state
        self.user_scrolled = False
        self.auto_scroll_margin = 40



    def set_px_per_minute(self, pxpm: float):
        self.px_per_minute = max(0.5, float(pxpm))
        self.redraw()

    def set_bar_thickness(self, thickness: int):
        self.bar_thickness = max(6, int(thickness))
        self.redraw()

    def _expand_region_if_needed(self, x: int):
        margin = 200
        if x < margin or x > (self._region_width - margin):
            old_width = self._region_width
            expand_by = max(old_width, 40_000)
            self._region_width = old_width + expand_by
            self.configure(scrollregion=(0, 0, self._region_width, self.winfo_height()))
            try:
                viewport_w = max(1, self.winfo_width())
                left = int(self.canvasx(0))
                visible_center = left + viewport_w // 2
                new_left = visible_center - viewport_w // 2
                new_left = max(0, min(new_left, max(0, self._region_width - viewport_w)))
                frac = new_left / max(1, (self._region_width - viewport_w))
                frac = min(max(frac, 0.0), 1.0)
                self.xview_moveto(frac)
            except Exception:
                pass

    def time_to_x(self, dt: datetime, now: Optional[datetime] = None) -> int:
        if now is None:
            now = datetime.now()
        viewport_w = max(1, self.winfo_width())
        visible_center_canvas_x = int(self.canvasx(viewport_w // 2))
        minutes = (now - dt).total_seconds() / 60.0
        x = int(visible_center_canvas_x - (minutes * self.px_per_minute))
        return x

    def redraw(self):
        self.delete("all")
        now = datetime.now()
        self.configure(scrollregion=(0, 0, self._region_width, self.winfo_height()))

        # baseline
        self.create_line(0, self.center_y, self._region_width, self.center_y, fill="#e0e0e0")

        segments = self.session.get_segments_snapshot()
        if not segments:
            viewport_w = max(1, self.winfo_width())
            visible_center = int(self.canvasx(viewport_w // 2))
            self.create_line(visible_center, 10, visible_center, self.winfo_height() - 30, fill="#E53935", width=2)
            self.create_text(visible_center + 6, 6, anchor="nw", text=now.strftime("%H:%M:%S"), font=TIMESTAMP_FONT, fill="#E53935")
            self.create_text(10, self.center_y - 6, anchor="w", text="No session started. Click Start Session.", font=LABEL_FONT, fill="#666")
            return

        for s in segments:
            st = s["start"]
            en = s["end"] or now
            x1 = self.time_to_x(st, now)
            x2 = self.time_to_x(en, now)
            if x2 == x1:
                x2 = x1 + 2

            # expand region if necessary
            self._expand_region_if_needed(x1)
            self._expand_region_if_needed(x2)

            # colors
            if s["type"] == "pomodoro":
                fill = "#4CAF50"
            elif s["type"] == "paused":
                fill = "#F0C419"
            else:
                fill = "#e9ecef"

            y1 = self.center_y - self.bar_thickness / 2
            y2 = self.center_y + self.bar_thickness / 2

            self.create_rectangle(x1, y1, x2, y2, fill=fill, outline="#bbb")

            if s.get("restarted"):
                self.create_line(x1, y1, x2, y2, fill="#222", dash=(4, 2))

            # timestamp ticks & labels
            self.create_line(x1, y2 + 6, x1, y2 + 18, fill="#666")
            self.create_text(x1, y2 + 20, anchor="n", text=st.strftime("%H:%M"), font=TIMESTAMP_FONT, fill="#333")
            if s["end"] is not None:
                self.create_line(x2, y2 + 6, x2, y2 + 18, fill="#666")
                self.create_text(x2, y2 + 20, anchor="n", text=s["end"].strftime("%H:%M"), font=TIMESTAMP_FONT, fill="#333")

        # draw now marker at visible center
        viewport_w = max(1, self.winfo_width())
        visible_center = int(self.canvasx(viewport_w // 2))
        self.create_line(visible_center, 8, visible_center, self.winfo_height() - 8, fill="#E53935", width=2)
        self.create_text(visible_center + 6, 6, anchor="nw", text=now.strftime("%H:%M:%S"), font=TIMESTAMP_FONT, fill="#E53935")


class PomodoroApp(tk.Tk):
    def __init__(self):
        super().__init__()
        def resource_path(relative_path):
            """ Get absolute path to resource, works for dev and PyInstaller """
            if hasattr(sys, "_MEIPASS"):
                return os.path.join(sys._MEIPASS, relative_path)
            return os.path.join(os.path.abspath("."), relative_path)

        self.iconbitmap(resource_path("favicon.ico"))

        self.title("Pomodoro Session Manager")
        self.geometry("1300x700")
        self.minsize(900, 520)

        self.session = SessionManager(self._notify)

        self._build_ui()

        # next-tick interval dynamic based on px_per_minute
        self._tick_job = None
        self._schedule_next_tick(initial=True)

    # ---------- notifications ----------
    def _notify(self, message: str):
        os_notify("Pomodoro Session", message, timeout=5)

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=10, pady=8)

        self.btn_start = ttk.Button(top, text="Start Session", command=self._on_start)
        self.btn_start.pack(side="left", padx=4)

        self.btn_pause = ttk.Button(top, text="Pause", command=self._on_pause, state="disabled")
        self.btn_pause.pack(side="left", padx=4)

        self.btn_resume = ttk.Button(top, text="Resume", command=self._on_resume, state="disabled")
        self.btn_resume.pack(side="left", padx=4)

        self.btn_restart = ttk.Button(top, text="Restart Pomodoro", command=self._on_restart, state="disabled")
        self.btn_restart.pack(side="left", padx=4)

        self.btn_stop = ttk.Button(top, text="Stop Session", command=self._on_stop, state="disabled")
        self.btn_stop.pack(side="left", padx=4)

        canvas_frame = ttk.Frame(self)
        canvas_frame.pack(fill="both", expand=True, padx=10, pady=(4, 8))

        # timeline canvas
        self.canvas = TimelineCanvas(canvas_frame, self.session, width=1100, height=CANVAS_HEIGHT)
        self.canvas.pack(side="top", fill="both", expand=True)

        # horizontal scrollbar
        self.h_scroll = ttk.Scrollbar(canvas_frame, orient="horizontal", command=self.canvas.xview)
        self.h_scroll.pack(side="bottom", fill="x")
        self.canvas.configure(xscrollcommand=self.h_scroll.set)

        # user scrolling bindings
        self.h_scroll.bind("<ButtonPress-1>", lambda e: setattr(self.canvas, "user_scrolled", True))
        self.h_scroll.bind("<ButtonRelease-1>", self._on_user_scroll_end)
        self.canvas.bind("<ButtonPress-1>", lambda e: setattr(self.canvas, "user_scrolled", True))
        self.canvas.bind("<ButtonRelease-1>", self._on_user_scroll_end)
        self.canvas.bind("<Enter>", lambda e: self.canvas.focus_set())
        self.canvas.bind_all("<MouseWheel>", self._on_mouse_wheel)

        # Time-scale slider (controls px per minute — i.e., horizontal spread)
        slider_frame = ttk.Frame(self)
        slider_frame.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Label(slider_frame, text="Time Scale (px / min):").pack(side="left", padx=(0, 8))
        self.px_var = tk.DoubleVar(value=self.canvas.px_per_minute)
        self.px_slider = ttk.Scale(slider_frame, from_=2, to=80, variable=self.px_var, command=self._on_px_change)
        self.px_slider.pack(fill="x", expand=True, side="left")
        self.px_label = ttk.Label(slider_frame, text=str(int(self.canvas.px_per_minute)))
        self.px_label.pack(side="left", padx=8)

        # Bar height slider (vertical thickness)
        height_frame = ttk.Frame(self)
        height_frame.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Label(height_frame, text="Bar Height (px):").pack(side="left", padx=(0, 8))
        self.height_var = tk.DoubleVar(value=self.canvas.bar_thickness)
        self.height_slider = ttk.Scale(height_frame, from_=20, to=180, variable=self.height_var, command=self._on_height_change)
        self.height_slider.pack(fill="x", expand=True, side="left")
        self.height_label = ttk.Label(height_frame, text=str(int(self.canvas.bar_thickness)))
        self.height_label.pack(side="left", padx=8)

        # Settings fieldset
        settings = ttk.LabelFrame(self, text="Session Settings")
        settings.pack(fill="x", padx=10, pady=(0, 8))

        ttk.Label(settings, text="Pomodoro (min):").grid(row=0, column=0, padx=6, pady=6, sticky="e")
        self.spin_pomodoro = tk.Spinbox(settings, from_=1, to=180, width=6, justify="center")
        self.spin_pomodoro.delete(0, "end"); self.spin_pomodoro.insert(0, "25")
        self.spin_pomodoro.grid(row=0, column=1, padx=6, pady=6)

        ttk.Label(settings, text="Short Break (min):").grid(row=0, column=2, padx=6, pady=6, sticky="e")
        self.spin_short_break = tk.Spinbox(settings, from_=1, to=60, width=6, justify="center")
        self.spin_short_break.delete(0, "end"); self.spin_short_break.insert(0, "5")
        self.spin_short_break.grid(row=0, column=3, padx=6, pady=6)

        ttk.Label(settings, text="Long Break (min):").grid(row=0, column=4, padx=6, pady=6, sticky="e")
        self.spin_long_break = tk.Spinbox(settings, from_=1, to=240, width=6, justify="center")
        self.spin_long_break.delete(0, "end"); self.spin_long_break.insert(0, "15")
        self.spin_long_break.grid(row=0, column=5, padx=6, pady=6)

        ttk.Label(settings, text="Pomodoros before long break:").grid(row=0, column=6, padx=6, pady=6, sticky="e")
        self.spin_cycles = tk.Spinbox(settings, from_=1, to=10, width=4, justify="center")
        self.spin_cycles.delete(0, "end"); self.spin_cycles.insert(0, "4")
        self.spin_cycles.grid(row=0, column=7, padx=6, pady=6)

        # Bind spinboxes to call settings apply on change
        for sb in (self.spin_pomodoro, self.spin_short_break, self.spin_long_break, self.spin_cycles):
            sb.configure(command=self._on_settings_changed)
            sb.bind("<FocusOut>", lambda e: self._on_settings_changed())
            sb.bind("<Return>", lambda e: self._on_settings_changed())

        # Event log
        log_frame = ttk.LabelFrame(self, text="Event Log (timestamps)")
        log_frame.pack(fill="both", expand=False, padx=10, pady=(0, 10))
        self.log_text = tk.Text(log_frame, height=8, wrap="none", state="disabled", font=("Segoe UI", 9))
        self.log_text.pack(fill="both", expand=True)

    # ---------- callbacks ----------
    def _on_px_change(self, value):
        px = float(value)
        self.px_label.config(text=str(int(px)))
        self.canvas.set_px_per_minute(px)
        # reschedule tick frequency to keep motion smooth
        self._schedule_next_tick()

    def _on_height_change(self, value):
        h = int(float(value))
        self.height_label.config(text=str(h))
        self.canvas.set_bar_thickness(h)

    def _on_user_scroll_end(self, event=None):
        viewport_w = max(1, self.canvas.winfo_width())
        left = int(self.canvas.canvasx(0))
        center_visible = left + viewport_w // 2
        if abs(center_visible - (self.canvas._region_width // 2)) <= self.canvas.auto_scroll_margin:
            self.canvas.user_scrolled = False
        else:
            self.canvas.user_scrolled = True

    def _on_mouse_wheel(self, event):
        if event.state & 0x0001 or event.state & 0x0004:
            steps = -1 * int(event.delta / 120)
            self.canvas.xview_scroll(steps, "units")
            self.canvas.user_scrolled = True

    def _on_start(self):
        if self.session.running:
            return
        self.session.start_session()
        self.btn_start.config(state="disabled")
        self.btn_pause.config(state="normal")
        self.btn_restart.config(state="normal")
        self.btn_stop.config(state="normal")
        self._append_log("Session started")

    def _on_pause(self):
        if not self.session.running or self.session.paused:
            return
        self.session.pause()
        self.btn_pause.config(state="disabled")
        self.btn_resume.config(state="normal")
        self._append_log("Paused")

    def _on_resume(self):
        if not self.session.running or not self.session.paused:
            return
        self.session.resume()
        self.btn_pause.config(state="normal")
        self.btn_resume.config(state="disabled")
        self._append_log("Resumed")

    def _on_restart(self):
        if not self.session.running or self.session.paused or self.session.current_mode != "pomodoro":
            return
        self.session.restart_pomodoro()
        self._append_log("Pomodoro restarted")

    def _on_stop(self):
        if not self.session.running:
            return
        if not messagebox.askyesno("End Session", "Are you sure you want to end session?"):
            return
        self.session.stop_session()
        self.btn_start.config(state="normal")
        self.btn_pause.config(state="disabled")
        self.btn_resume.config(state="disabled")
        self.btn_restart.config(state="disabled")
        self.btn_stop.config(state="disabled")
        self._append_log("Session stopped")

    def _on_settings_changed(self):
        try:
            p = int(self.spin_pomodoro.get())
            s = int(self.spin_short_break.get())
            l = int(self.spin_long_break.get())
            c = int(self.spin_cycles.get())
        except Exception:
            return
        self.session.update_settings(pomodoro_minutes=p,
                                     short_break_minutes=s,
                                     long_break_minutes=l,
                                     cycles_before_long_break=c)
        msg = f"Session Settings Updated\nPomodoro: {p} min\nShort Break: {s} min\nLong Break: {l} min\nCycles before long break: {c}"
        self._notify(msg)
        self._append_log("Settings updated: " + f"P={p} S={s} L={l} C={c}")

    # ---------- event log ----------
    def _append_log(self, text: str):
        t = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{t}] {text}\n"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", entry)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ---------- adaptive tick scheduling ----------
    def _schedule_next_tick(self, initial: bool = False):
        # compute interval in ms — higher px_per_minute => lower interval (smoother)
        px = getattr(self.canvas, "px_per_minute", DEFAULT_PX_PER_MIN)
        # baseline mapping: px=6 -> interval=1000 ms. scale inversely.
        interval = int(max(100, (1000 * 6) / max(0.5, px)))
        # if initial and px equals default, use 1000
        if initial:
            interval = 1000
        # cancel pending job
        if self._tick_job is not None:
            try:
                self.after_cancel(self._tick_job)
            except Exception:
                pass
        # schedule
        self._tick_job = self.after(interval, self._tick_and_reschedule)

    def _tick_and_reschedule(self):
        # advance session and redraw
        now = datetime.now()
        if hasattr(self.session, "tick"):
            self.session.tick(now)
        # append new events to log
        if not hasattr(self, "_last_logged_events_count"):
            self._last_logged_events_count = 0
        events = self.session.get_events()
        for ev in events[self._last_logged_events_count:]:
            typ = ev.get("type", "event")
            tstamp = ev.get("t", now)
            text = f"{typ.replace('_', ' ').capitalize()}"
            self._append_log(f"{text} ({tstamp.strftime('%H:%M:%S')})")
        self._last_logged_events_count = len(events)

        # redraw
        try:
            self.canvas.redraw()
        except Exception:
            pass

        # auto-center logic
        if not self.canvas.user_scrolled:
            try:
                viewport_w = max(1, self.canvas.winfo_width())
                left = self.canvas._region_width // 2 - viewport_w // 2
                left = max(0, min(left, max(0, self.canvas._region_width - viewport_w)))
                frac = left / max(1, (self.canvas._region_width - viewport_w))
                frac = min(max(frac, 0.0), 1.0)
                self.canvas.xview_moveto(frac)
            except Exception:
                pass

        # update control states
        if self.session.running:
            self.btn_start.config(state="disabled")
            self.btn_stop.config(state="normal")
            if self.session.paused:
                self.btn_pause.config(state="disabled")
                self.btn_resume.config(state="normal")
                self.btn_restart.config(state="disabled")
            else:
                self.btn_pause.config(state="normal")
                self.btn_resume.config(state="disabled")
                self.btn_restart.config(state="normal" if self.session.current_mode == "pomodoro" else "disabled")
        else:
            self.btn_start.config(state="normal")
            self.btn_pause.config(state="disabled")
            self.btn_resume.config(state="disabled")
            self.btn_restart.config(state="disabled")
            self.btn_stop.config(state="disabled")

        # schedule next tick dynamically based on current px/min
        self._schedule_next_tick()

    # ---------- run ----------
if __name__ == "__main__":
    app = PomodoroApp()
    app.mainloop()