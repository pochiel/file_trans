"""
Tkinter GUI frontend for file_trans V0.1.

Provides all test mode functionality through a graphical interface.
"""

import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext, simpledialog
import threading
import logging
import time
import os
import socket

from connection import Session
from transfer import FileTransferManager
from protocol import Command

DEFAULT_PORT = 5000


class TextHandler(logging.Handler):
    """Logging handler that writes to a tkinter ScrolledText widget."""

    def __init__(self, text_widget):
        super().__init__()
        self.text_widget = text_widget

    def emit(self, record):
        msg = self.format(record)
        self.text_widget.after(0, self._append, msg)

    def _append(self, msg):
        self.text_widget.configure(state="normal")
        self.text_widget.insert(tk.END, msg + "\n")
        self.text_widget.see(tk.END)
        self.text_widget.configure(state="disabled")


class App:
    def __init__(self, port: int):
        self.port = port
        self.session = None
        self.ftm = None

        self.root = tk.Tk()
        self.root.title(f"file_trans V0.1 - Port {port}")
        self.root.geometry("700x600")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        self._setup_logging()

    def _build_ui(self):
        # --- Connection frame ---
        conn_frame = ttk.LabelFrame(self.root, text="Connection", padding=5)
        conn_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(conn_frame, text="Target IP:").grid(row=0, column=0, padx=2)
        self.ip_entry = ttk.Entry(conn_frame, width=20)
        self.ip_entry.grid(row=0, column=1, padx=2)
        self.ip_entry.insert(0, "127.0.0.1")

        ttk.Label(conn_frame, text="Port:").grid(row=0, column=2, padx=2)
        self.port_label = ttk.Label(conn_frame, text=str(self.port))
        self.port_label.grid(row=0, column=3, padx=2)

        self.connect_btn = ttk.Button(conn_frame, text="Connect (Master)",
                                       command=self._on_connect_master)
        self.connect_btn.grid(row=0, column=4, padx=5)

        self.listen_btn = ttk.Button(conn_frame, text="Listen (Slave)",
                                      command=self._on_listen_slave)
        self.listen_btn.grid(row=0, column=5, padx=5)

        self.disconnect_btn = ttk.Button(conn_frame, text="Disconnect",
                                          command=self._on_disconnect, state=tk.DISABLED)
        self.disconnect_btn.grid(row=0, column=6, padx=5)

        # --- Status ---
        self.status_var = tk.StringVar(value="Disconnected")
        ttk.Label(conn_frame, textvariable=self.status_var, foreground="gray").grid(
            row=1, column=0, columnspan=7, sticky=tk.W, pady=2)

        # --- Test tools frame ---
        tools_frame = ttk.LabelFrame(self.root, text="Test Tools", padding=5)
        tools_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Button(tools_frame, text="TCP Connect Test",
                   command=self._on_tcp_test).grid(row=0, column=0, padx=3, pady=2)
        ttk.Button(tools_frame, text="Detect NAT Type",
                   command=self._on_nat_detect).grid(row=0, column=1, padx=3, pady=2)

        # --- File transfer frame ---
        file_frame = ttk.LabelFrame(self.root, text="File Transfer", padding=5)
        file_frame.pack(fill=tk.X, padx=5, pady=5)

        row0 = ttk.Frame(file_frame)
        row0.pack(fill=tk.X, pady=2)
        ttk.Label(row0, text="Share dir:").pack(side=tk.LEFT, padx=2)
        self.share_dir_var = tk.StringVar(value=".")
        ttk.Entry(row0, textvariable=self.share_dir_var, width=30).pack(side=tk.LEFT, padx=2)
        ttk.Button(row0, text="Browse",
                   command=lambda: self._browse_dir(self.share_dir_var)).pack(side=tk.LEFT, padx=2)

        row1 = ttk.Frame(file_frame)
        row1.pack(fill=tk.X, pady=2)
        ttk.Label(row1, text="Recv dir:").pack(side=tk.LEFT, padx=2)
        self.recv_dir_var = tk.StringVar(value=".")
        ttk.Entry(row1, textvariable=self.recv_dir_var, width=30).pack(side=tk.LEFT, padx=2)
        ttk.Button(row1, text="Browse",
                   command=lambda: self._browse_dir(self.recv_dir_var)).pack(side=tk.LEFT, padx=2)

        row2 = ttk.Frame(file_frame)
        row2.pack(fill=tk.X, pady=2)
        self.send_btn = ttk.Button(row2, text="Send File",
                                    command=self._on_send_file, state=tk.DISABLED)
        self.send_btn.pack(side=tk.LEFT, padx=3)
        self.request_btn = ttk.Button(row2, text="Request File",
                                       command=self._on_request_file, state=tk.DISABLED)
        self.request_btn.pack(side=tk.LEFT, padx=3)

        # --- Progress bar ---
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(self.root, variable=self.progress_var,
                                             maximum=100)
        self.progress_bar.pack(fill=tk.X, padx=5, pady=2)

        self.progress_label = ttk.Label(self.root, text="")
        self.progress_label.pack(padx=5)

        # --- Log area ---
        log_frame = ttk.LabelFrame(self.root, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.log_text = scrolledtext.ScrolledText(log_frame, height=12, state="disabled",
                                                   font=("Consolas", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _setup_logging(self):
        handler = TextHandler(self.log_text)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s",
                                                datefmt="%H:%M:%S"))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)

    def _browse_dir(self, var):
        d = filedialog.askdirectory()
        if d:
            var.set(d)

    def _set_connected(self, connected: bool):
        state = tk.NORMAL if connected else tk.DISABLED
        self.disconnect_btn.config(state=state)
        self.send_btn.config(state=state)
        self.request_btn.config(state=state)

        inv_state = tk.DISABLED if connected else tk.NORMAL
        self.connect_btn.config(state=inv_state)
        self.listen_btn.config(state=inv_state)

    def _update_progress(self, transferred, total):
        if total > 0:
            pct = transferred / total * 100
        else:
            pct = 0
        self.root.after(0, self._set_progress, pct, transferred, total)

    def _set_progress(self, pct, transferred, total):
        self.progress_var.set(pct)
        self.progress_label.config(
            text=f"{_format_size(transferred)} / {_format_size(total)} ({pct:.1f}%)")

    def _on_transfer_done(self, filename, success, message):
        self.root.after(0, self._show_transfer_result, filename, success, message)

    def _show_transfer_result(self, filename, success, message):
        status = "OK" if success else "FAILED"
        self.progress_label.config(text=f"Transfer {status}: {filename} - {message}")

    # --- Session setup (shared by connect/listen) ---

    def _setup_session(self, session):
        self.session = session
        self.ftm = FileTransferManager(session)
        self.ftm.receive_dir = self.recv_dir_var.get()
        self.ftm.share_dir = self.share_dir_var.get()
        self.ftm.on_progress = self._update_progress
        self.ftm.on_transfer_complete = self._on_transfer_done

        session.on_message = self.ftm.handle_message
        session.start_recv_loop()
        session.start_heartbeat()

        self._set_connected(True)
        self.status_var.set(f"Connected as {session.role} to {session.remote_addr}")

        # Monitor session liveness
        def monitor():
            while session.alive:
                time.sleep(1)
            self.root.after(0, self._on_session_died)

        threading.Thread(target=monitor, daemon=True).start()

    def _on_session_died(self):
        self._set_connected(False)
        self.status_var.set("Disconnected (session ended)")
        self.session = None
        self.ftm = None

    # --- Button handlers ---

    def _on_connect_master(self):
        host = self.ip_entry.get().strip()
        if not host:
            return
        self.status_var.set("Connecting ...")
        self.connect_btn.config(state=tk.DISABLED)

        def do():
            try:
                session = Session.connect_as_master(host, self.port)
                if session.handshake():
                    self.root.after(0, self._setup_session, session)
                else:
                    session.close()
                    self.root.after(0, self._connect_failed, "Handshake failed")
            except Exception as e:
                self.root.after(0, self._connect_failed, str(e))

        threading.Thread(target=do, daemon=True).start()

    def _on_listen_slave(self):
        self.status_var.set(f"Listening on port {self.port} ...")
        self.listen_btn.config(state=tk.DISABLED)

        def do():
            try:
                session = Session.listen_as_slave(self.port)
                if session.handshake():
                    self.root.after(0, self._setup_session, session)
                else:
                    session.close()
                    self.root.after(0, self._connect_failed, "Handshake failed")
            except Exception as e:
                self.root.after(0, self._connect_failed, str(e))

        threading.Thread(target=do, daemon=True).start()

    def _connect_failed(self, reason):
        self._set_connected(False)
        self.status_var.set(f"Connection failed: {reason}")

    def _on_disconnect(self):
        if self.session:
            threading.Thread(target=self.session.close, daemon=True).start()

    def _on_tcp_test(self):
        host = self.ip_entry.get().strip()
        if not host:
            return

        def do():
            logger = logging.getLogger(__name__)
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(10)
                sock.connect((host, self.port))
                logger.info(f"TCP connect test OK: {host}:{self.port}")
                sock.close()
            except socket.timeout:
                logger.error(f"TCP connect test FAIL: timeout ({host}:{self.port})")
            except ConnectionRefusedError:
                logger.error(f"TCP connect test FAIL: connection refused ({host}:{self.port})")
            except OSError as e:
                logger.error(f"TCP connect test FAIL: {e}")

        threading.Thread(target=do, daemon=True).start()

    def _on_nat_detect(self):
        def do():
            logger = logging.getLogger(__name__)
            try:
                import stun
                nat_type, ext_ip, ext_port = stun.get_ip_info()
                logger.info(f"NAT Type: {nat_type}")
                logger.info(f"External IP: {ext_ip}, Port: {ext_port}")
            except ImportError:
                logger.error("pystun3 not installed. Run: pip install pystun3")
            except Exception as e:
                logger.error(f"NAT detection failed: {e}")

        threading.Thread(target=do, daemon=True).start()

    def _on_send_file(self):
        if not self.session or not self.session.alive:
            return
        filepath = filedialog.askopenfilename()
        if not filepath:
            return

        self.ftm.share_dir = self.share_dir_var.get()
        self.ftm.receive_dir = self.recv_dir_var.get()

        def do():
            self.ftm.send_file(filepath)

        threading.Thread(target=do, daemon=True).start()

    def _on_request_file(self):
        if not self.session or not self.session.alive:
            return
        filename = self._ask_remote_filename()
        if not filename:
            return

        self.ftm.receive_dir = self.recv_dir_var.get()
        self.ftm.request_file(filename)

    def _ask_remote_filename(self) -> str | None:
        """Show a dialog to enter a remote filename (with optional local browse helper)."""
        dialog = tk.Toplevel(self.root)
        dialog.title("Request File")
        dialog.geometry("420x110")
        dialog.resizable(False, False)
        dialog.grab_set()

        ttk.Label(dialog, text="要求するファイル名 (相手側のファイル名):").pack(
            anchor=tk.W, padx=10, pady=(10, 2))

        entry_frame = ttk.Frame(dialog)
        entry_frame.pack(fill=tk.X, padx=10)

        filename_var = tk.StringVar()
        entry = ttk.Entry(entry_frame, textvariable=filename_var, width=40)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        def browse():
            path = filedialog.askopenfilename(parent=dialog)
            if path:
                filename_var.set(os.path.basename(path))

        ttk.Button(entry_frame, text="参照...", command=browse).pack(side=tk.LEFT, padx=(4, 0))

        result = [None]

        def on_ok():
            val = filename_var.get().strip()
            if val:
                result[0] = os.path.basename(val)  # basename のみ送信
            dialog.destroy()

        def on_cancel():
            dialog.destroy()

        btn_frame = ttk.Frame(dialog)
        btn_frame.pack(pady=8)
        ttk.Button(btn_frame, text="OK", command=on_ok, width=10).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="キャンセル", command=on_cancel, width=10).pack(side=tk.LEFT, padx=5)

        entry.bind("<Return>", lambda e: on_ok())
        entry.focus_set()
        dialog.wait_window()
        return result[0]

    def _on_close(self):
        if self.session and self.session.alive:
            self.session.close()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def _format_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def run_gui(port: int = DEFAULT_PORT):
    app = App(port)
    app.run()
