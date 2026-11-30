"""Intent desktop helper: tray icon + global hotkeys + floating window.

  Ctrl+Shift+Space  improve the text selected in any app
  Ctrl+Shift+V      speak a request (press again to stop)
  Ctrl+Shift+R      restore real values in a selected AI answer
(Hotkeys come from config.yaml.)
"""
from __future__ import annotations

import ctypes
import html
import sys
import threading
import time

import keyboard
import pyperclip
import transformers
from PySide6.QtCore import QObject, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPushButton, QSystemTrayIcon,
                               QTextBrowser, QTextEdit, QVBoxLayout, QWidget)

transformers.logging.set_verbosity_error()

from intent_engine import firewall, library, llm, pii, pipeline, voice  # noqa: E402
from intent_engine.config import section  # noqa: E402

user32 = ctypes.windll.user32


def _icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#2458A6"))
    p.setPen(Qt.NoPen)
    p.drawEllipse(4, 4, 56, 56)
    p.setPen(QColor("white"))
    f = p.font(); f.setPointSize(26); f.setBold(True); p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "I")
    p.end()
    return QIcon(pm)


VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "space": 0x20, "a": 0x41, "c": 0x43, "v": 0x56,
      "r": 0x52, "lwin": 0x5B}


def _wait_keys_released(timeout: float = 2.0):
    """Wait until the user lets go of the hotkey; otherwise Ctrl+C arrives as Ctrl+Shift+C."""
    end = time.time() + timeout
    while time.time() < end:
        if not any(user32.GetAsyncKeyState(VK[k]) & 0x8000 for k in ("ctrl", "shift", "alt", "space", "lwin")):
            return
        time.sleep(0.02)


def _chord(*keys: str):
    """Press a key chord with the Win32 keybd_event API (works in every app)."""
    for k in keys:
        user32.keybd_event(VK[k], 0, 0, 0)
        time.sleep(0.01)
    for k in reversed(keys):
        user32.keybd_event(VK[k], 0, 2, 0)   # 2 = KEYEVENTF_KEYUP
        time.sleep(0.01)


def _copy_selection() -> str:
    """Copy whatever is selected in the foreground app (empty string if nothing)."""
    _wait_keys_released()
    sentinel = f"__intent_{time.time()}__"
    pyperclip.copy(sentinel)
    _chord("ctrl", "c")
    for _ in range(30):
        time.sleep(0.05)
        txt = pyperclip.paste()
        if txt != sentinel:
            return txt
    return ""


def _paste():
    _wait_keys_released()
    _chord("ctrl", "v")


class Worker(QObject):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kw):
        super().__init__()
        self.fn, self.args, self.kw = fn, args, kw

    def run(self):
        try:
            self.done.emit(self.fn(*self.args, **self.kw))
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class Bridge(QObject):
    """Hotkeys fire on the keyboard thread; signals move them to the UI thread."""
    improve = Signal()
    voice = Signal()
    restore = Signal()
    explain = Signal()


class Panel(QWidget):
    # Results from worker threads are re-emitted through this signal so the callback
    # always runs on the GUI thread (touching widgets from a worker thread crashes Qt).
    _relay = Signal(object, object)

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.WindowStaysOnTopHint)
        self._relay.connect(lambda cb, value: cb(value))
        self.setWindowTitle("Intent")
        self.setWindowIcon(_icon())
        self.resize(560, 640)
        self.vault = pii.Vault()          # shared across requests so restore always works
        self.source_hwnd = None
        self.text = ""
        self.result = None
        self.threads = []
        self.recorder = voice.Recorder()
        self.recording = False

        v = QVBoxLayout(self)
        opts = QHBoxLayout()
        self.target = QComboBox()
        for key, prof in section("targets").items():
            self.target.addItem(prof["label"], key)
        self.private = QCheckBox("Private (local AI only)")
        self.private.setChecked(section("routing").get("private_mode", False))
        self.use_kb = QCheckBox("Company knowledge")
        self.use_kb.setChecked(True)
        opts.addWidget(QLabel("For:")); opts.addWidget(self.target)
        opts.addWidget(self.private); opts.addWidget(self.use_kb)
        v.addLayout(opts)

        self.status = QLabel("Select text anywhere and press " + section("hotkeys")["improve"])
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.safety = QLabel()
        self.safety.setWordWrap(True)
        v.addWidget(self.safety)

        self.qbox = QWidget()
        self.qform = QFormLayout(self.qbox)
        v.addWidget(self.qbox)
        self.qbox.hide()

        v.addWidget(QLabel("Prompt (personal data stays masked):"))
        self.prompt = QTextEdit()
        v.addWidget(self.prompt, 3)
        self.scores = QLabel()
        self.scores.setWordWrap(True)
        v.addWidget(self.scores)
        self.answer = QTextEdit()
        self.answer.setReadOnly(True)
        self.answer.hide()
        v.addWidget(self.answer, 2)

        row = QHBoxLayout()
        self.btn_improve = QPushButton("Improve")
        self.btn_improve.setToolTip("Improve the text typed in the box above")
        self.btn_improve.clicked.connect(self._improve_typed)
        row.addWidget(self.btn_improve)
        self.btn_continue = QPushButton("Continue")
        self.btn_replace = QPushButton("Replace in app")
        self.btn_copy = QPushButton("Copy")
        self.btn_send = QPushButton("Send to AI")
        self.btn_save = QPushButton("Save to library")
        for b in (self.btn_continue, self.btn_replace, self.btn_copy, self.btn_send, self.btn_save):
            row.addWidget(b)
        v.addLayout(row)
        self.btn_continue.hide()
        self.btn_continue.clicked.connect(self._continue)
        self.btn_replace.clicked.connect(self._replace)
        self.btn_copy.clicked.connect(lambda: pyperclip.copy(self.prompt.toPlainText()))
        self.btn_send.clicked.connect(self._send)
        self.btn_save.clicked.connect(self._save)

    # ------------------------------------------------------------ helpers
    def _bg(self, fn, on_done, *args, **kw):
        t, w = QThread(), Worker(fn, *args, **kw)
        w.moveToThread(t)
        t.started.connect(w.run)
        w.done.connect(lambda value: self._relay.emit(on_done, value))
        w.failed.connect(lambda msg: self._relay.emit(self._fail, msg))
        for s in (w.done, w.failed):
            s.connect(t.quit)
        # Drop our references only after Qt has fully finished with the thread; removing
        # them inside the `finished` signal can free the QThread mid-emit (segfault).
        pair = (t, w)
        t.finished.connect(lambda: QTimer.singleShot(2000, lambda: self._release(pair)))
        self.threads.append(pair)
        t.start()

    def _release(self, pair):
        t, _ = pair
        if not t.isRunning() and pair in self.threads:
            self.threads.remove(pair)

    def _fail(self, msg):
        self.status.setText(f"⚠ {msg}")

    def _show_near_cursor(self):
        pos = QCursor.pos() + QPoint(16, 16)
        screen = QApplication.screenAt(QCursor.pos()).availableGeometry()
        x = min(pos.x(), screen.right() - self.width())
        y = min(pos.y(), screen.bottom() - self.height())
        self.move(max(screen.left(), x), max(screen.top(), y))
        self.show(); self.raise_(); self.activateWindow()

    def _clear(self):
        while self.qform.rowCount():
            self.qform.removeRow(0)
        self.qbox.hide(); self.btn_continue.hide()
        self.prompt.clear(); self.scores.clear(); self.safety.clear()
        self.answer.clear(); self.answer.hide()

    # ------------------------------------------------------------ flows
    def start_improve(self, text: str | None = None):
        self.source_hwnd = user32.GetForegroundWindow()
        self.text = text if text is not None else _copy_selection()
        self._clear()
        self._show_near_cursor()
        if not self.text.strip():
            self.status.setText("Nothing selected. Type or paste your request in the box below and click Improve, "
                                "or select text in any app and press the hotkey.")
            return
        self.prompt.setPlainText(self.text)
        self._run(None)

    def _improve_typed(self):
        text = self.prompt.toPlainText().strip()
        if not text:
            self.status.setText("Type a request in the box first.")
            return
        self.text = text
        self._clear()
        self.prompt.setPlainText(text)
        self._run(None)

    def _run(self, answers):
        self.status.setText("Working: checking safety, masking, analysing…")
        self._bg(pipeline.run, self._show, self.text, target=self.target.currentData(),
                 answers=answers, use_knowledge=self.use_kb.isChecked(),
                 private=self.private.isChecked() or None, vault=self.vault)

    def _show(self, r):
        self.result = r
        fw = r.firewall
        clf = fw.get("classifier_score")
        esc = html.escape                      # placeholders like <PAN_1> must not be read as HTML tags
        fw_line = f"Firewall: <b>{fw['action'].upper()}</b>" + (f" (classifier {clf:.2f})" if clf is not None else "")
        if fw.get("reasons"):
            fw_line += " · " + esc("; ".join(fw["reasons"][:3]))
        masked = esc(", ".join(f"{m['kind']} → {m['placeholder']}" for m in r.masked)) or "nothing sensitive found"
        route = esc(f"Route: {r.route} ({r.route_reason})") if r.route else ""
        self.safety.setText(f"{fw_line}<br>Masked: <b>{masked}</b><br>{route}")
        if r.masked_request:
            self.prompt.setPlainText(r.masked_request)   # show what will leave the machine

        if r.stage == "blocked":
            self.status.setText("⛔ Blocked: this text looks like a prompt-injection attack.")
            return
        if r.stage == "needs_answers":
            self.status.setText("A few details will make this much better:")
            self._answers = []
            for q in r.questions:
                e = QLineEdit()
                self.qform.addRow(QLabel(q), e)
                self._answers.append((q, e))
            self.qbox.show(); self.btn_continue.show()
            return
        self.status.setText("Done. Review, then Replace in app or Send to AI.")
        self.prompt.setPlainText(r.prompt)
        b, a = r.score_before, r.score_after
        tips = "<br>".join(f"• {html.escape(str(t))}" for t in a.get("tips", []))
        kb = html.escape(", ".join(sorted({k["source"] for k in r.knowledge})) or "none used")
        self.scores.setText(f"Score: <b>{b.get('score')}</b> → <b>{a.get('score')}</b> / 100"
                            f" · knowledge: {kb}<br>{tips}")

    def _continue(self):
        answers = {q: e.text() for q, e in self._answers if e.text().strip()}
        while self.qform.rowCount():
            self.qform.removeRow(0)
        self.qbox.hide(); self.btn_continue.hide()
        self._run(answers or {"note": "no further details"})

    def _replace(self):
        pyperclip.copy(self.prompt.toPlainText())
        self.hide()
        if self.source_hwnd:
            user32.SetForegroundWindow(self.source_hwnd)
        time.sleep(0.25)
        _paste()

    def _send(self):
        text = self.prompt.toPlainText()
        if not text.strip():
            return
        self.status.setText("Sending to the AI…")
        private = self.private.isChecked() or (self.result and self.result.route == "local")

        def go():
            ans, used = llm.generate(text, private=private)
            return self.vault.restore(ans), used

        def show(res):
            ans, used = res
            self.answer.setPlainText(ans)
            self.answer.show()
            self.status.setText(f"Answer from {used}; masked values restored locally.")
        self._bg(go, show)

    def _save(self):
        text = self.prompt.toPlainText()
        if not text.strip():
            return
        title = (self.text.strip().splitlines() or ["prompt"])[0][:60]
        score = self.result.score_after.get("score") if self.result else None
        pid = library.save(title, text, target=self.target.currentData(), score=score)
        self.status.setText(f"Saved to the team library (id {pid}).")

    def toggle_voice(self):
        if not self.recording:
            self.source_hwnd = user32.GetForegroundWindow()
            self._clear()
            self._show_near_cursor()
            self.recorder.start()
            self.recording = True
            self.status.setText("🎙 Listening… press " + section("hotkeys")["voice"] + " again to stop.")
            return
        self.recording = False
        audio = self.recorder.stop()
        self.status.setText("Transcribing…")

        def heard(text):
            self.status.setText(f"Heard: “{text}”")
            hwnd = self.source_hwnd
            self.start_improve(text)
            self.source_hwnd = hwnd
        self._bg(voice.transcribe, heard, audio)

    def restore_selection(self):
        hwnd = user32.GetForegroundWindow()
        text = _copy_selection()
        restored = self.vault.restore(text)
        if restored != text:
            pyperclip.copy(restored)
            user32.SetForegroundWindow(hwnd)
            _paste()


class ExplainPanel(QWidget):
    """Side chat docked to the right edge: explains highlighted text, then takes follow-ups."""
    _relay = Signal(object, object)

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.WindowStaysOnTopHint)
        self._relay.connect(lambda cb, value: cb(value))
        self.setWindowTitle("Intent · Explain")
        self.setWindowIcon(_icon())
        self.session = None
        self.threads = []
        v = QVBoxLayout(self)
        self.status = QLabel("Highlight text anywhere and press " + section("hotkeys")["explain"])
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        v.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask a follow-up…")
        self.input.returnPressed.connect(self._ask)
        self.btn = QPushButton("Send")
        self.btn.clicked.connect(self._ask)
        row.addWidget(self.input, 1); row.addWidget(self.btn)
        v.addLayout(row)

    def _bg(self, fn, on_done, *args):
        t, w = QThread(), Worker(fn, *args)
        w.moveToThread(t)
        t.started.connect(w.run)
        w.done.connect(lambda value: self._relay.emit(on_done, value))
        w.failed.connect(lambda msg: self._relay.emit(self._fail, msg))
        for s in (w.done, w.failed):
            s.connect(t.quit)
        pair = (t, w)
        t.finished.connect(lambda: QTimer.singleShot(2000, lambda: self.threads.remove(pair)
                                                    if pair in self.threads else None))
        self.threads.append(pair)
        t.start()

    def _fail(self, msg):
        self.status.setText(f"⚠ {msg}")
        self.input.setEnabled(True); self.btn.setEnabled(True)

    def dock(self):
        geo = QApplication.primaryScreen().availableGeometry()
        w = min(460, geo.width() // 3)
        self.setGeometry(geo.right() - w - 8, geo.top() + 40, w, geo.height() - 80)
        self.show(); self.raise_(); self.activateWindow()

    def start(self, text: str | None = None, context: str = "", source: str = ""):
        text = text if text is not None else _copy_selection()
        self.dock()
        if not text.strip():
            self.status.setText("Nothing selected. Highlight a sentence first, then press the hotkey.")
            return
        self.selection = text.strip()
        self.session = None
        self.view.setMarkdown(f"> {self.selection}\n\n*Checking safety, masking personal data and explaining…*")
        self.status.setText("Working…")
        self.input.setEnabled(False); self.btn.setEnabled(False)
        from intent_engine import explain
        self._bg(lambda: explain.start(self.selection, context, source), self._show)

    def _ask(self):
        q = self.input.text().strip()
        if not q or not self.session:
            return
        self.input.clear()
        self.input.setEnabled(False); self.btn.setEnabled(False)
        self.view.setMarkdown(self._transcript(self.session.public()) + f"\n\n**You:** {q}\n\n*…*")
        from intent_engine import explain
        self._bg(lambda: explain.ask(self.session.id, q), self._show)

    def _transcript(self, p: dict) -> str:
        parts = [f"> {self.selection}"]
        for i, t in enumerate(p["turns"]):
            if i == 0 and t["role"] == "user":
                continue
            parts.append(f"**You:** {t['text']}" if t["role"] == "user" else t["text"])
        return "\n\n---\n\n".join(parts)

    def _show(self, s):
        self.session = s
        p = s.public()
        fw = p["firewall"]
        masked = ", ".join(f"{m['kind']} → {m['placeholder']}" for m in p["masked"]) or "nothing sensitive"
        kb = ", ".join(k["source"] for k in p["knowledge"]) or "none"
        self.status.setText(html.escape(f"Firewall: {fw.get('action', '').upper()} · Masked: {masked} · "
                                        f"Knowledge: {kb}" + (f" · Model: {p['provider']}" if p["provider"] else "")))
        self.view.setMarkdown(self._transcript(p))
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
        self.input.setEnabled(not p["blocked"]); self.btn.setEnabled(not p["blocked"])
        if not p["blocked"]:
            self.input.setFocus()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    panel = Panel()
    bridge = Bridge()
    bridge.improve.connect(lambda: panel.start_improve())
    bridge.voice.connect(panel.toggle_voice)
    bridge.restore.connect(panel.restore_selection)
    explainer = ExplainPanel()
    bridge.explain.connect(lambda: explainer.start())
    hk = section("hotkeys")
    keyboard.add_hotkey(hk["explain"], bridge.explain.emit, suppress=True)
    # Local API for the browser extension's right-click "Explain with Intent".
    from intent_engine import server
    try:
        server.serve_in_background()
    except OSError as e:
        print(f"[Intent] extension server not started: {e}", file=sys.stderr)
    # suppress=True: the app never sees the hotkey (in Notepad/Word, Ctrl+Shift+Space would
    # otherwise replace the selection with a non-breaking space). Copying waits for the keys
    # to be released and uses keybd_event, so the suppressing hook does not swallow it.
    keyboard.add_hotkey(hk["improve"], bridge.improve.emit, suppress=True)
    keyboard.add_hotkey(hk["voice"], bridge.voice.emit, suppress=True)
    keyboard.add_hotkey(hk["restore"], bridge.restore.emit, suppress=True)

    tray = QSystemTrayIcon(_icon())
    menu = QMenu()
    for label, fn in (("Open Intent", panel._show_near_cursor), ("Quit", app.quit)):
        act = QAction(label, menu); act.triggered.connect(fn); menu.addAction(act)
    tray.setContextMenu(menu)
    tray.setToolTip("Intent: " + ", ".join(f"{k} {v}" for k, v in hk.items()))
    tray.show()

    if not (llm.gemini_available() or llm.ollama_available()):
        QMessageBox.warning(None, "Intent", "No AI model connected. Add GEMINI_API_KEY to intent/.env "
                            "or start Ollama. Masking and the firewall still work.")

    # Warm the models in the background so the first hotkey press is fast.
    threading.Thread(target=lambda: (pii.mask("warm up Rahul"), firewall.scan("warm up", use_judge=False)),
                     daemon=True).start()
    tray.showMessage("Intent is running", f"Select text and press {hk['improve']}", _icon(), 4000)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
