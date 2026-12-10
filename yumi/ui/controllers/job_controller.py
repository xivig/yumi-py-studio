"""JobControllerMixin extracted from legacy monolithic yumi_gui.py."""

from __future__ import annotations

from yumi_engine.errlog import ignored, recent as errlog_recent
from yumi_engine.core import *  # noqa: F401,F403
from yumi_engine.theme import *  # noqa: F401,F403
from yumi_engine.winraw import *  # noqa: F401,F403
from yumi_engine.drives import *  # noqa: F401,F403
from yumi_engine.imaging import *  # noqa: F401,F403
from yumi_engine.jobs import *  # noqa: F401,F403
from yumi_engine.testboot import *  # noqa: F401,F403
from yumi.config.paths import (
    APP_VERSION,
    AUTO_CHECK_FOR_UPDATES,
    PENDRIVELINUX_OS_URL,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)
from yumi.ui.widgets import *  # noqa: F401,F403
from yumi.ui.dialogs import *  # noqa: F401,F403
from yumi.ui.system_helpers import (
    _fetch_latest_version, _open_url, _parse_version
)


class JobControllerMixin:
    def _queue_work_running(self) -> bool:
        """True while Add Multiple copies or Auto Download downloads are writing to a drive
        (or are queued to start as part of a run)."""
        for it in (getattr(self, "_drop_queue", None) or []):
            if isinstance(it, dict) and (it.get("state") == "running"
                                         or (it.get("state") == "queued" and it.get("go"))):
                return True
        return bool(getattr(self, "_autodl_active", None))

    def _exclusive_job_running(self) -> bool:
        return self._job_queue is not None and getattr(self, "_job_exclusive", False)

    def _busy_message(self, exclusive: bool = True) -> Optional[str]:
        if self._job_queue is not None:
            what = (getattr(self, "_job_title", "") or "another task").rstrip("…. ")
            return (f"YUMI is still working on: {what}.\n\n"
                    "Wait for it to finish, then try again. YUMI runs one task at a time "
                    "so two jobs never change a drive at once.")
        if exclusive and self._queue_work_running():
            return ("Copies or downloads in the Add Multiple / Auto Download queue are still "
                    "writing to a drive.\n\nLet them finish (or stop them) first, then try "
                    "again.")
        return None

    def _refuse_if_busy(self, exclusive: bool = True) -> bool:
        """Call at the top of a button handler, before any dialogs. Returns True (and tells
        the user why) if the action must wait."""
        msg = self._busy_message(exclusive)
        if msg:
            messagebox.showinfo("YUMI - one task at a time", msg)
            return True
        return False

    def _set_job_lock(self, locked: bool):
        """Lock the drive picker and the drive-changing buttons while a job runs."""
        self._job_ui_locked = locked
        try:
            self.drive_combo.configure(state="disabled" if locked else "readonly")
        except Exception:
            ignored()
        alive = []
        for b in list(getattr(self, "_job_lock_btns", [])):
            try:
                if b.winfo_exists():
                    b.configure(state="disabled" if locked else "normal")
                    alive.append(b)
            except Exception:
                ignored()
        self._job_lock_btns = alive   # rows rebuilt by Manage Installed drop their old buttons
        self._refresh_wipe_btn_state()
        self._refresh_status_chip()

    def _refresh_status_chip(self, d: Optional[dict] = None):
        chip = getattr(self, "_status_chip", None)
        if chip is None:
            return
        d = d if d is not None else self.selected_drive
        text, fg, _bg, tip = _status_chip_words(d, busy=getattr(self, "_job_ui_locked", False))
        if not text:
            chip.pack_forget()
            if hasattr(self, "_drive_card_stripe"):
                self._drive_card_stripe.configure(bg=C["border"])
            return
        soft_map = {
            "success": C["success_soft"],
            "warn":    C["warn_soft"],
            "accent":  C["accent_soft"],
            "danger":  C["danger_soft"],
            "muted":   C["panel2"],
        }
        chip_fg = C.get(fg, fg)
        chip_bg = soft_map.get(fg, C["panel2"])
        chip_border = chip_fg if fg in ("success", "warn", "accent", "danger") else C["border"]
        chip.configure(text=text, fg=chip_fg, bg=chip_bg, highlightbackground=chip_border)
        if hasattr(self, "_drive_card_stripe"):
            _stripe = chip_fg if fg in ("success", "warn", "accent", "danger") else C["border"]
            self._drive_card_stripe.configure(bg=_stripe)
            if hasattr(self, "_drive_info_card"):
                self._drive_info_card.set_colors(border=_stripe)
        tipobj = getattr(self, "_status_chip_tip", None)
        if tipobj is not None:
            tipobj.text = tip
        if not chip.winfo_manager():
            chip.pack(side="right")

    def _refresh_wipe_btn_state(self, d: Optional[dict] = None):
        """Wipe & Format is greyed out while a job runs and for a protected drive, with a
        hover note saying why (and, for a lock file, how to turn it back on)."""
        btn = getattr(self, "wipe_btn", None)
        if btn is None:
            return
        d = d if d is not None else self.selected_drive
        why = _wipe_disabled_reason(d, busy=getattr(self, "_job_ui_locked", False))
        try:
            btn.configure(state="disabled" if why else "normal")
        except Exception:
            return
        tip = getattr(self, "_wipe_btn_tip", None)
        if tip is not None:
            tip.text = why or ("Erases the whole drive and formats it as one plain drive. "
                               "You'll be asked to confirm.")

    def _tick_job_timer(self, token: int = 0):
        """Once a second while a job runs: elapsed time (and distinct phase if any)."""
        if self._job_queue is None or token != getattr(self, "_job_timer_token", 0):
            return
        lbl = getattr(self, "_prog_timer_lbl", None)
        if lbl is not None:
            el = _fmt_elapsed(time.time() - getattr(self, "_job_started_at", time.time()))
            phase = getattr(self, "_job_phase", "")
            stage_lbl = getattr(self, "_prog_stage_lbl", None)
            stage_txt = ""
            if stage_lbl is not None:
                try:
                    stage_txt = str(stage_lbl.cget("text") or "")
                except Exception:
                    stage_txt = ""
            show_phase = bool(phase) and phase.strip().upper() != stage_txt.strip().upper()
            lbl.configure(text=f"{phase}  \u00b7  {el}" if show_phase else el, fg=C["muted"])
            if not lbl.winfo_manager():
                lbl.pack(side="right", padx=(0, 6))
        self.after(1000, lambda: self._tick_job_timer(token))

    def _hide_finish_card(self):
        card = getattr(self, "_finish_card", None)
        if card is not None:
            card.pack_forget()
        lbl = getattr(self, "_prog_timer_lbl", None)
        if lbl is not None:
            lbl.pack_forget()

    def _show_finish_card(self, rc: int):
        """A card tinted by outcome with next steps, shown when a one-off job ends."""
        card = getattr(self, "_finish_card", None)
        if card is None or self._job_queue is not None:
            return
        for w in card.winfo_children():
            w.destroy()
        el = _fmt_elapsed(time.time() - getattr(self, "_job_started_at", time.time()))
        title = (getattr(self, "_job_title", "") or "Task").rstrip("…. ")
        tone = {0: "success", 2: "warn"}.get(rc, "danger")
        soft_bg = C.get(f"{tone}_soft", C["panel2"])
        head = {0: f"\u2713  {title} - finished in {el}",
                2: f"{title} - cancelled after {el}"}.get(
                    rc, f"\u2715  {title} - failed after {el}. Open Diagnostics for recovery steps & searchable logs.")
        card.configure(bg=soft_bg, highlightbackground=C[tone])
        tk.Frame(card, bg=C[tone], width=3).pack(side="left", fill="y")
        tk.Label(card, text=head, bg=soft_bg, fg=C[tone], font=UF(9, "bold"),
                 anchor="w", justify="left", wraplength=520).pack(side="left", padx=10, pady=6)
        btns = tk.Frame(card, bg=soft_bg)
        btns.pack(side="right", padx=8, pady=4)
        d = self.selected_drive or {}
        if rc == 0:
            if d.get("prepared"):
                styled_button(btns, "View Installed", lambda: self.switch_tab("installed"),
                              small=True).pack(side="left", padx=2)
                styled_button(btns, "Add a distro", lambda: self.switch_tab("create"),
                              small=True).pack(side="left", padx=2)
            if d.get("path"):
                styled_button(btns, "Open drive", self._open_selected_drive,
                              small=True).pack(side="left", padx=2)
            if d.get("removable") and d.get("path"):
                styled_button(btns, "Eject", self._eject_selected_drive,
                              small=True).pack(side="left", padx=2)
        else:
            if hasattr(self, "open_diagnostics_dialog"):
                styled_button(btns, "Diagnostics…", self.open_diagnostics_dialog,
                              small=True).pack(side="left", padx=2)
        styled_button(btns, "\u2715", self._hide_finish_card, small=True).pack(side="left", padx=(6, 0))
        card.pack(fill="x", pady=(2, 4), before=self._prog_bar_frame)

    def _open_selected_drive(self):
        d = self.selected_drive or {}
        if d.get("path"):
            _open_url(str(d["path"]))

    def _eject_selected_drive(self):
        """Safely remove the selected drive (Windows Shell 'Eject'; udisksctl on Linux)."""
        if self._refuse_if_busy(True):
            return
        d = self.selected_drive or {}
        path = str(d.get("path") or "")
        if not path:
            return

        # No background drive checks while ejecting: a check reading the
        # drive at that moment is enough for Windows to refuse.
        self._ejecting = True

        def work():
            ok, msg = _eject_drive(d)
            def done():
                self._ejecting = False
                self._prog_log.configure(state="normal")
                self._prog_log.insert(END, msg + "\n", "success" if ok else "warn")
                self._prog_log.see(END)
                self._prog_log.configure(state="disabled")
                if ok:
                    self._hide_finish_card()
                    self.after(800, self.refresh_drives)
            self._post_ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _lockable(self, btn):
        """Register a button that is greyed out while a job runs. Returns the button."""
        self.__dict__.setdefault("_job_lock_btns", []).append(btn)
        return btn

    def _start_job(self, fn, body: dict, title: str = "Working…", on_done=None,
                   cancelable: bool = False):
        exclusive = getattr(fn, "__name__", "") in _EXCLUSIVE_JOBS
        if self._refuse_if_busy(exclusive):
            return
        fp_key = _JOB_FP_KEYS.get(getattr(fn, "__name__", ""))
        if fp_key and not body.get(fp_key):
            # Never start a job that changes a drive without a record of exactly
            # which drive the user confirmed - the worker would refuse it anyway.
            messagebox.showerror(
                "YUMI",
                "YUMI couldn't identify this drive well enough to change it safely, so "
                "nothing was changed.\n\nRefresh the drive list and try again.")
            return
        self._job_queue = queue.Queue()
        self._job_title = title
        self._job_exclusive = exclusive
        self._on_done   = on_done
        self._prog_pct  = 0
        self._hints_shown = set()      # each plain-language hint is shown once per job
        self._prog_pct_val = None
        self._autodl_panel_busy = False   # this job owns the progress panel now
        self._autodl_prog_shown = None

        # Cancelable jobs (currently: Backup/Restore/Clone) get a shared
        # threading.Event passed through in body["cancel_event"] - the job
        # runner checks it between chunks of its own raw copy loop and stops
        # cleanly (see _raw_block_copy/_verify_raw_copy). Everything else
        # (diskpart/Ventoy2Disk.exe/DISM/dd-based jobs) doesn't get one -
        # killing those mid-script is a much easier way to leave a drive
        # half-partitioned or half-formatted than to actually cancel it.
        if cancelable:
            self._job_cancel_event = threading.Event()
            body = dict(body, cancel_event=self._job_cancel_event)
            self._prog_cancel_btn.configure(state="normal", text="Cancel")
            timer_lbl = getattr(self, "_prog_timer_lbl", None)
            if timer_lbl is not None and timer_lbl.winfo_manager():
                self._prog_cancel_btn.pack(side="right", padx=(6, 0), before=timer_lbl)
            else:
                self._prog_cancel_btn.pack(side="right", padx=(6, 0))
        else:
            self._job_cancel_event = None
            self._prog_cancel_btn.pack_forget()

        # Show and reset the inline progress panel
        self._prog_title_lbl.configure(text=title, fg=C["text"])
        if hasattr(self, "_prog_status_dot"):
            self._prog_status_dot.configure(fg=C["accent"])
        self._set_prog_pct_text("")
        self._prog_bar.place(relwidth=0)
        self._prog_bar.configure(bg=C["accent"])
        self._prog_log.configure(state="normal")
        self._prog_log.delete("1.0", END)
        self._prog_log.configure(state="disabled")

        # Disable action buttons while job runs
        self.install_btn.configure(state="disabled")
        self.prep_chk.configure(state="disabled")
        self._hide_finish_card()
        self._set_job_lock(True)
        self._job_started_at = time.time()
        self._job_phase = ""
        self._job_timer_token = getattr(self, "_job_timer_token", 0) + 1
        self._tick_job_timer(self._job_timer_token)

        def worker():
            try:
                fn(body, self._job_queue)
            except Exception as exc:
                self._job_queue.put({"type": "error", "text": f"Unexpected error: {exc}"})
                self._job_queue.put({"type": "done", "rc": 1})

        threading.Thread(target=worker, daemon=True).start()

    def _on_cancel_job_click(self):
        if self._job_cancel_event is None:
            return
        title = getattr(self, "_job_title", "") or ""
        is_qemu_job = ("QEMU" in title) or ("in a VM" in title)
        msg = (
            "Stop the running QEMU virtual machine now?"
            if is_qemu_job else
            "Stop the current operation now?\n\n"
            "The drive will be left in whatever state the copy had reached "
            "- for a restore or clone, that likely means it won't be "
            "usable until you run Restore/Clone again (or Wipe & Format) "
            "to completion."
        )
        if not messagebox.askyesno("Cancel operation", msg, icon="warning"):
            return
        self._job_cancel_event.set()
        self._prog_cancel_btn.configure(state="disabled", text="Cancelling…")

    def _clear_progress(self):
        """Reset the always-visible progress panel to its idle state."""
        # The download summary only rewrites what changed - tell it the panel was wiped
        # (e.g. picking a distro while downloads run) so its next tick repaints everything.
        self._autodl_prog_shown = None
        self._hide_finish_card()
        self._prog_title_lbl.configure(text="Activity & Progress", fg=C["text"])
        if hasattr(self, "_prog_status_dot"):
            self._prog_status_dot.configure(fg=C["muted"])
        if hasattr(self, "_prog_stage_lbl"):
            self._prog_stage_lbl.configure(text="IDLE", bg=C["panel2"], fg=C["muted"])
        if hasattr(self, "_prog_verify_lbl"):
            self._prog_verify_lbl.pack_forget()
        self._set_prog_pct_text("Idle")
        self._prog_bar.place(relwidth=0)
        self._prog_bar.configure(bg=C["accent"])
        self._prog_cancel_btn.pack_forget()
        self._prog_log.configure(state="normal")
        self._prog_log.delete("1.0", END)
        self._prog_log.insert("1.0", "Ready — select a drive and distribution to get started.\n", "muted")
        self._prog_log.configure(state="disabled")
        self._prog_has_placeholder = True

    def _set_prog_pct_text(self, text: str):
        self._prog_pct_full_text = text or ""
        self._fit_prog_pct_text()

    def _fit_prog_pct_text(self):
        lbl = getattr(self, "_prog_pct_lbl", None)
        if lbl is None:
            return
        full = getattr(self, "_prog_pct_full_text", None)
        if full is None:
            full = str(lbl.cget("text") or "")
        if not full:
            lbl.configure(text="")
            return
        try:
            avail = lbl.winfo_width()
            mapped = bool(lbl.winfo_ismapped())
            rb = getattr(self, "_prog_right_box", None)
            if mapped and rb is not None and rb.winfo_ismapped():
                avail = min(avail, max(0, rb.winfo_rootx() - lbl.winfo_rootx() - 4))
        except Exception:
            avail = 0
            mapped = False
        if avail <= 24:
            if mapped:
                shown = ""
            else:
                shown = full if len(full) <= 70 else full[:67].rstrip() + "\u2026"
            if lbl.cget("text") != shown:
                lbl.configure(text=shown)
            return
        try:
            import tkinter.font as tkfont
            fnt = tkfont.Font(font=lbl.cget("font"))
            max_px = max(20, avail - 4)
            if fnt.measure(full) <= max_px:
                shown = full
            else:
                ell = "\u2026"
                lo, hi = 0, len(full)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    cand = full[:mid].rstrip() + ell
                    if fnt.measure(cand) <= max_px:
                        lo = mid
                    else:
                        hi = mid - 1
                shown = (full[:lo].rstrip() + ell) if lo > 0 else ell
        except Exception:
            shown = full if len(full) <= 70 else full[:67].rstrip() + "\u2026"
        if lbl.cget("text") != shown:
            lbl.configure(text=shown)

    def _prog_append(self, text: str, typ: str, pct: Optional[int], rc: int = 0,
                     label: Optional[str] = None):
        if pct is not None:
            self._prog_bar.place(relwidth=min(pct / 100, 1.0))
            self._prog_pct_val = pct
            self._set_prog_pct_text(f"{pct}%")
        if label:
            # e.g. "ubuntu.iso ... 123/4500 MB" - jobs have always sent this, but it was never shown
            lead = f"{self._prog_pct_val}%  " if getattr(self, "_prog_pct_val", None) is not None else ""
            self._set_prog_pct_text(lead + label)
        if text and self._job_queue is not None and typ != "done":
            phase = _job_phase_for(text)
            if phase:
                self._job_phase = phase
        if text:
            self.__dict__.setdefault("_session_log_lines", []).append(text)
            if len(self._session_log_lines) > 2000:
                self._session_log_lines = self._session_log_lines[-1500:]
            self._prog_log.configure(state="normal")
            if getattr(self, "_prog_has_placeholder", False):
                self._prog_log.delete("1.0", END)
                self._prog_has_placeholder = False
            tag = typ if typ in ("success", "error", "warn") else "log"
            self._prog_log.insert(END, text + "\n", tag)
            if typ == "error":
                hint = friendly_hint(text)
                shown = getattr(self, "_hints_shown", None)
                if hint and shown is not None and hint not in shown:
                    shown.add(hint)
                    self._prog_log.insert(END, "   \u2192 " + hint + "\n", "warn")
            self._prog_log.see(END)
            self._prog_log.configure(state="disabled")
        if typ == "done":
            self._prog_bar.place(relwidth=1.0)
            if rc == 0:
                done_color, done_text = C["success"], "Done ✓"
            elif rc == 2:
                done_color, done_text = C["warn"], "Cancelled"
            else:
                done_color, done_text = C["danger"], "Failed ✗"
            self._prog_bar.configure(bg=done_color)
            if hasattr(self, "_prog_status_dot"):
                self._prog_status_dot.configure(fg=done_color)
            self._set_prog_pct_text(done_text)
            self._prog_cancel_btn.pack_forget()
            self._job_cancel_event = None
            self.install_btn.configure(state="normal")
            self.prep_chk.configure(state="normal")
            _sd = self.selected_drive
            if rc not in (0, 2) and _sd and not _sd.get("prepared") and not _sd.get("unformatted"):
                self._prog_log.configure(state="normal")
                self._prog_log.insert(
                    END, "   \u2192 If this drive won't prepare, Wipe & Format (Drive Tools tab) "
                         "can reformat it from scratch.\n", "warn")
                self._prog_log.see(END)
                self._prog_log.configure(state="disabled")

    def _poll_job(self):
        jq = self._job_queue
        if jq is not None:
            try:
                for _ in range(40):
                    msg  = jq.get_nowait()
                    typ  = msg.get("type", "log")
                    text = msg.get("text", "")
                    pct  = msg.get("pct")
                    rc   = msg.get("rc", 0)
                    label = msg.get("label")
                    if typ == "sudo_prompt":
                        pw = _ask_sudo_password()
                        msg["result"][0] = pw
                        msg["event"].set()
                        continue
                    if typ == "job_state":
                        st = str(msg.get("state") or "").upper()
                        self._job_phase = st
                        stage_lbl = getattr(self, "_prog_stage_lbl", None)
                        if stage_lbl is not None and st:
                            tone_map = {
                                "COMPLETED": (C["success_soft"], C["success"]),
                                "FAILED": (C["danger_soft"], C["danger"]),
                                "CANCELLED": (C["warn_soft"], C["warn"]),
                                "VERIFYING": (C["accent_soft"], C["accent"]),
                            }
                            sbg, sfg = tone_map.get(st, (C["accent_soft"], C["accent"]))
                            stage_lbl.configure(text=st, bg=sbg, fg=sfg)
                        vlbl = getattr(self, "_prog_verify_lbl", None)
                        if vlbl is not None:
                            if st == "VERIFYING":
                                vlbl.configure(text="Verifying SHA-256…", bg=C["accent_soft"], fg=C["accent"])
                                vlbl.pack(side="left", padx=(6, 0), before=self._prog_pct_lbl)
                            elif st == "COMPLETED" and vlbl.winfo_manager():
                                vlbl.configure(text="✓ Integrity Verified", bg=C["success_soft"], fg=C["success"])
                            elif st == "FAILED" and vlbl.winfo_manager():
                                vlbl.configure(text="✗ Verify/Job Failed", bg=C["danger_soft"], fg=C["danger"])
                        continue
                    if typ == "dry_run":
                        vlbl = getattr(self, "_prog_verify_lbl", None)
                        if vlbl is not None:
                            vlbl.configure(text="DRY-RUN PREVIEW", bg=C["warn_soft"], fg=C["warn"])
                            vlbl.pack(side="left", padx=(6, 0), before=self._prog_pct_lbl)
                        continue
                    self._prog_append(text, typ, pct, rc, label)
                    if typ == "done":
                        self._job_finished_at = time.time()
                        self._job_queue = None
                        self._job_exclusive = False
                        self._set_job_lock(False)
                        lbl = getattr(self, "_prog_timer_lbl", None)
                        if lbl is not None:
                            lbl.pack_forget()
                        # After on_done's drive refresh, so Open drive / Eject see the new state.
                        self.after(1500, lambda rc_=rc: self._show_finish_card(rc_))
                        # Copies queued while a whole-drive job ran were held back; start them now.
                        if getattr(self, "_drop_running", False):
                            self.after(300, self._drop_pump)
                        # Some jobs (e.g. run_prepare) report the device
                        # they actually acted on, which can differ from
                        # what was selected if Ventoy reassigned the
                        # drive letter mid-job - stash it for on_done to
                        # use when it refreshes the drive list.
                        self._last_job_device = msg.get("device")
                        if self._on_done:
                            self.after(200, self._on_done)
                        self._on_done = None
            except queue.Empty:
                pass
        self.after(100, self._poll_job)

