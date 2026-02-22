# session.py
# Handles session state, segments, transitions, and notification scheduling.
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Callable


class Segment:
    """
    A contiguous timeline segment.
    type: 'pomodoro', 'short_break', 'long_break', 'paused'
    start: datetime
    end: Optional[datetime]  # None if ongoing
    restarted: bool -> True if this seg ended because of a restart (draw diagonal)
    """
    def __init__(self, seg_type: str, start: datetime):
        self.type = seg_type
        self.start = start
        self.end: Optional[datetime] = None
        self.restarted: bool = False

    def duration_seconds(self, now: Optional[datetime] = None) -> float:
        if self.end:
            delta = self.end - self.start
            return delta.total_seconds()
        if now is None:
            now = datetime.now()
        return (now - self.start).total_seconds()

    def to_dict(self):
        return {
            "type": self.type,
            "start": self.start,
            "end": self.end,
            "restarted": self.restarted
        }


class SessionManager:
    """
    Session engine.
    - notify_cb: callable(str) used to send notifications (OS-level via UI)
    - settings are live and immediately change behavior
    - tick(now) should be called frequently (e.g., every second) by UI to advance time and trigger transitions
    """
    def __init__(self,
                 notify_cb: Callable[[str], None],
                 pomodoro_minutes: int = 25,
                 short_break_minutes: int = 5,
                 long_break_minutes: int = 15,
                 cycles_before_long_break: int = 4):
        self.notify = notify_cb
        # settings
        self.pomodoro_minutes = int(pomodoro_minutes)
        self.short_break_minutes = int(short_break_minutes)
        self.long_break_minutes = int(long_break_minutes)
        self.cycles_before_long_break = int(cycles_before_long_break)

        # runtime state
        self.segments: List[Segment] = []
        self.events: List[Dict] = []  # simple chronological event log: {'type': str, 't': datetime, 'meta': optional}
        self.running = False
        self.paused = False
        self.current_mode: Optional[str] = None  # 'pomodoro'|'short_break'|'long_break'|None
        self.pomodoros_completed = 0

        # per-current-segment notification flags to avoid duplicates
        self._notified_pre5 = False
        self._notified_pre1 = False
        self._notified_start = False

    # ---------- Session & control methods ----------
    def update_settings(self,
                        pomodoro_minutes: Optional[int] = None,
                        short_break_minutes: Optional[int] = None,
                        long_break_minutes: Optional[int] = None,
                        cycles_before_long_break: Optional[int] = None):
        """
        Live update settings. This immediately affects ongoing timing calculations.
        Also clears per-segment notification flags so updated pre-end warnings will be recalculated.
        """
        if pomodoro_minutes is not None:
            self.pomodoro_minutes = int(pomodoro_minutes)
        if short_break_minutes is not None:
            self.short_break_minutes = int(short_break_minutes)
        if long_break_minutes is not None:
            self.long_break_minutes = int(long_break_minutes)
        if cycles_before_long_break is not None:
            self.cycles_before_long_break = int(cycles_before_long_break)

        # reset notification flags so new values take effect
        self._clear_notification_flags()

    def _clear_notification_flags(self):
        self._notified_pre5 = False
        self._notified_pre1 = False
        self._notified_start = False

    def start_session(self, start_time: Optional[datetime] = None):
        if start_time is None:
            start_time = datetime.now()
        if self.running:
            return
        self.running = True
        self.paused = False
        self.pomodoros_completed = 0
        self.segments = []
        self.events = []
        self.current_mode = "pomodoro"
        seg = Segment("pomodoro", start_time)
        self.segments.append(seg)
        self.events.append({"type": "pomodoro_start", "t": start_time})
        self._clear_notification_flags()
        self._notified_start = True
        self.notify(f"Pomodoro Started - {self.pomodoro_minutes} min")

    def stop_session(self, stop_time: Optional[datetime] = None):
        if not self.running:
            return
        if stop_time is None:
            stop_time = datetime.now()
        # close any open segment
        if self.segments and self.segments[-1].end is None:
            self.segments[-1].end = stop_time
        self.events.append({"type": "session_stopped", "t": stop_time})
        self.running = False
        self.paused = False
        self.current_mode = None
        self._clear_notification_flags()
        self.notify("Session Stopped")

    def pause(self, now: Optional[datetime] = None):
        if now is None:
            now = datetime.now()
        if not self.running or self.paused:
            return
        # close current active segment time slice and insert a paused segment
        if self.segments and self.segments[-1].end is None:
            # leave current segment open conceptually — we represent paused period as an intervening segment
            pass
        self.paused = True
        paused_seg = Segment("paused", now)
        self.segments.append(paused_seg)
        self.events.append({"type": "pause_start", "t": now})
        self.notify("Paused")
        # when paused, suppress pre-end notifications for current segment
        self._clear_notification_flags()

    def resume(self, now: Optional[datetime] = None):
        if now is None:
            now = datetime.now()
        if not self.running or not self.paused:
            return
        # close paused segment
        if self.segments and self.segments[-1].type == "paused" and self.segments[-1].end is None:
            self.segments[-1].end = now
        self.events.append({"type": "pause_end", "t": now})
        self.paused = False
        # continue with a fresh segment of the current_mode starting now
        seg = Segment(self.current_mode if self.current_mode else "pomodoro", now)
        # if there was a paused segment inserted between parts of pomodoro/break, we want to reflect resumed segment of same mode
        self.segments.append(seg)
        self._clear_notification_flags()
        self.notify("Resumed")

    def restart_pomodoro(self, now: Optional[datetime] = None):
        """
        End the current pomodoro mid-way (mark restarted), and start a new pomodoro at now.
        """
        if now is None:
            now = datetime.now()
        if not self.running or self.paused:
            return
        if self.current_mode != "pomodoro":
            return
        # find last open pomodoro and close it
        for s in reversed(self.segments):
            if s.type == "pomodoro" and s.end is None:
                s.end = now
                s.restarted = True
                break
        self.events.append({"type": "pomodoro_restarted", "t": now})
        # start new pomodoro
        newseg = Segment("pomodoro", now)
        self.segments.append(newseg)
        self._clear_notification_flags()
        self._notified_start = True
        self.notify(f"Pomodoro Restarted - {self.pomodoro_minutes} min")

    # ---------- Tick & transitions ----------
    def _segment_length_seconds(self, seg_type: str) -> int:
        if seg_type == "pomodoro":
            return int(self.pomodoro_minutes * 60)
        if seg_type == "short_break":
            return int(self.short_break_minutes * 60)
        if seg_type == "long_break":
            return int(self.long_break_minutes * 60)
        # paused or other
        return 0

    def tick(self, now: Optional[datetime] = None):
        """
        Advance the session clock. Call every second from UI.
        Handles pre-end notifications and transitions.
        """
        if now is None:
            now = datetime.now()
        if not self.running:
            return
        if self.paused:
            return

        # ensure there is an active segment
        if not self.segments:
            return
        seg = self.segments[-1]
        if seg.end is not None:
            return

        seg_type = seg.type
        length = self._segment_length_seconds(seg_type)
        elapsed = (now - seg.start).total_seconds()
        remaining = length - elapsed

        # If this is brand-new segment and we haven't sent start yet for it (fresh session start or after transition),
        # ensure start notification sent once
        if not self._notified_start:
            # send start notification appropriate message
            if seg_type == "pomodoro":
                self.notify(f"Pomodoro Started - {self.pomodoro_minutes} min")
            elif seg_type == "short_break":
                self.notify(f"Break Started - {self.short_break_minutes} min")
            elif seg_type == "long_break":
                self.notify(f"Long Break Started - {self.long_break_minutes} min")
            self._notified_start = True

        # Pre-end 5-minute warning (if segment is at least 5 minutes long)
        if not self._notified_pre5 and length >= 5 * 60 and remaining <= 5 * 60:
            if seg_type == "pomodoro":
                self.notify("Pomodoro ending in 5 min")
            elif seg_type == "long_break":
                # special: long break -> warn Pomodoro starts in 5 min
                self.notify("Pomodoro starts in 5 min")
            else:
                self.notify("Break ending in 5 min")
            self._notified_pre5 = True

        # Pre-end 1-minute warning
        if not self._notified_pre1 and remaining <= 60:
            if seg_type == "pomodoro":
                self.notify("Pomodoro ending in 1 min")
            elif seg_type == "long_break":
                self.notify("Pomodoro starts in 1 min")
            else:
                self.notify("Break ending in 1 min")
            self._notified_pre1 = True

        # If time up -> transition
        if remaining <= 0:
            # close current segment at exact end time
            seg.end = seg.start + timedelta(seconds=length)
            if seg_type == "pomodoro":
                # log end
                self.events.append({"type": "pomodoro_end", "t": seg.end})
                # increment completed pomodoros
                self.pomodoros_completed += 1
                # choose break type
                if self.pomodoros_completed % max(1, self.cycles_before_long_break) == 0:
                    self.current_mode = "long_break"
                    next_seg = Segment("long_break", seg.end)
                    self.segments.append(next_seg)
                    self.events.append({"type": "long_break_start", "t": seg.end})
                else:
                    self.current_mode = "short_break"
                    next_seg = Segment("short_break", seg.end)
                    self.segments.append(next_seg)
                    self.events.append({"type": "break_start", "t": seg.end})
                # reset notification flags for new segment
                self._clear_notification_flags()
            elif seg_type in ("short_break", "long_break"):
                self.events.append({"type": "break_end", "t": seg.end})
                self.current_mode = "pomodoro"
                next_seg = Segment("pomodoro", seg.end)
                self.segments.append(next_seg)
                self.events.append({"type": "pomodoro_start", "t": seg.end})
                self._clear_notification_flags()

    # ---------- Utility accessors ----------
    def get_segments_snapshot(self):
        """Return safe copy of segments for UI rendering."""
        return [s.to_dict() for s in self.segments]

    def get_events(self):
        return list(self.events)

    def get_session_start(self) -> Optional[datetime]:
        if not self.segments:
            return None
        return self.segments[0].start