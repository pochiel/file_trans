"""
Tkinter GUI frontend for file_trans V1.0.

Layout: Connection | Remote File List + Local Dirs | Send File | Progress | Log
"""

import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext
import threading
import logging
import time
import os
import socket

from connection import Session
from transfer import FileTransferManager

DEFAULT_PORT = 5000


class TextHandler(logging.Handler):
    """Logging handler that appends records to a tkinter ScrolledText widget."""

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

        # Current path being displayed in the remote file list
        self._remote_path = ""
        # Map treeview iid → {"name": str, "is_dir": bool}
        self._tree_items: dict = {}

        self.root = tk.Tk()
        self.root.title(f"file_trans V1.0 - Port {port}")
        self.root.geometry("900x680")
        self.root.minsize(700, 500)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        self._setup_logging()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        # ---- Connection frame ----
        conn_frame = ttk.LabelFrame(self.root, text="Connection", padding=5)
        conn_frame.pack(fill=tk.X, padx=5, pady=(5, 2))

        row0 = ttk.Frame(conn_frame)
        row0.pack(fill=tk.X)

        ttk.Label(row0, text="Target IP:").pack(side=tk.LEFT, padx=(0, 2))
        self.ip_entry = ttk.Entry(row0, width=18)
        self.ip_entry.insert(0, "127.0.0.1")
        self.ip_entry.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(row0, text="Port:").pack(side=tk.LEFT)
        ttk.Label(row0, text=str(self.port), width=5).pack(side=tk.LEFT, padx=(0, 8))

        self.connect_btn = ttk.Button(row0, text="Connect (Master)",
                                      command=self._on_connect_master)
        self.connect_btn.pack(side=tk.LEFT, padx=2)

        self.listen_btn = ttk.Button(row0, text="Listen (Slave)",
                                     command=self._on_listen_slave)
        self.listen_btn.pack(side=tk.LEFT, padx=2)

        self.disconnect_btn = ttk.Button(row0, text="Disconnect",
                                         command=self._on_disconnect,
                                         state=tk.DISABLED)
        self.disconnect_btn.pack(side=tk.LEFT, padx=2)

        ttk.Button(row0, text="TCP Test",
                   command=self._on_tcp_test).pack(side=tk.LEFT, padx=(12, 2))
        ttk.Button(row0, text="NAT Type",
                   command=self._on_nat_detect).pack(side=tk.LEFT, padx=2)

        self.status_var = tk.StringVar(value="Disconnected")
        ttk.Label(conn_frame, textvariable=self.status_var,
                  foreground="gray").pack(anchor=tk.W, pady=(2, 0))

        # ---- Middle pane (Remote File List + Local dirs) ----
        middle_frame = ttk.Frame(self.root)
        middle_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=2)

        # Left: Remote File List
        remote_frame = ttk.LabelFrame(middle_frame, text="Remote File List", padding=5)
        remote_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))

        self._remote_path_label = ttk.Label(remote_frame, text="./", anchor=tk.W,
                                             font=("Consolas", 9))
        self._remote_path_label.pack(fill=tk.X)

        tree_outer = ttk.Frame(remote_frame)
        tree_outer.pack(fill=tk.BOTH, expand=True, pady=(2, 0))

        self._file_tree = ttk.Treeview(tree_outer, columns=("name", "size"),
                                        show="headings", selectmode="browse")
        self._file_tree.heading("name", text="Name", anchor=tk.W)
        self._file_tree.heading("size", text="Size", anchor=tk.E)
        self._file_tree.column("name", width=220, minwidth=120, stretch=True, anchor=tk.W)
        self._file_tree.column("size", width=80, minwidth=60, stretch=False, anchor=tk.E)

        vsb = ttk.Scrollbar(tree_outer, orient=tk.VERTICAL,
                             command=self._file_tree.yview)
        self._file_tree.configure(yscrollcommand=vsb.set)
        self._file_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self._file_tree.bind("<Double-1>", self._on_tree_double_click)

        tree_btn = ttk.Frame(remote_frame)
        tree_btn.pack(fill=tk.X, pady=(3, 0))

        self._refresh_btn = ttk.Button(tree_btn, text="Refresh",
                                        command=self._on_refresh, state=tk.DISABLED)
        self._refresh_btn.pack(side=tk.LEFT, padx=3)

        self._download_btn = ttk.Button(tree_btn, text="Download",
                                         command=self._on_download, state=tk.DISABLED)
        self._download_btn.pack(side=tk.LEFT, padx=3)

        # Right: Local Share Dir + Recv Dir
        local_frame = ttk.LabelFrame(middle_frame, text="Local", padding=8)
        local_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(4, 0))
        local_frame.pack_propagate(False)
        local_frame.config(width=230)

        ttk.Label(local_frame, text="Share Dir", font=("", 9, "bold")).pack(anchor=tk.W)

        self.share_dir_var = tk.StringVar(value=os.path.abspath("share"))
        share_entry = ttk.Entry(local_frame, textvariable=self.share_dir_var, width=26)
        share_entry.pack(fill=tk.X, pady=(1, 2))

        ttk.Button(local_frame, text="Browse",
                   command=self._browse_share_dir).pack(anchor=tk.W)

        ttk.Separator(local_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=8)

        ttk.Label(local_frame, text="Recv Dir", font=("", 9, "bold")).pack(anchor=tk.W)

        self.recv_dir_var = tk.StringVar(value=os.path.abspath("recv"))
        recv_entry = ttk.Entry(local_frame, textvariable=self.recv_dir_var, width=26)
        recv_entry.pack(fill=tk.X, pady=(1, 2))

        ttk.Button(local_frame, text="Browse",
                   command=lambda: self._browse_dir(self.recv_dir_var)).pack(anchor=tk.W)

        # ---- Send File frame ----
        send_frame = ttk.LabelFrame(self.root, text="Send File", padding=5)
        send_frame.pack(fill=tk.X, padx=5, pady=2)

        self.send_btn = ttk.Button(send_frame, text="Select & Send File",
                                    command=self._on_send_file, state=tk.DISABLED)
        self.send_btn.pack(side=tk.LEFT, padx=3)

        # ---- Progress frame ----
        prog_frame = ttk.LabelFrame(self.root, text="Progress", padding=5)
        prog_frame.pack(fill=tk.X, padx=5, pady=2)

        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(prog_frame, variable=self.progress_var,
                                             maximum=100)
        self.progress_bar.pack(fill=tk.X)
        self.progress_label = ttk.Label(prog_frame, text="")
        self.progress_label.pack(anchor=tk.W)

        # ---- Log frame ----
        log_frame = ttk.LabelFrame(self.root, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=(2, 5))

        self.log_text = scrolledtext.ScrolledText(log_frame, height=8,
                                                   state="disabled",
                                                   font=("Consolas", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _setup_logging(self):
        handler = TextHandler(self.log_text)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)

    # ------------------------------------------------------------------
    # Directory browsing
    # ------------------------------------------------------------------

    def _browse_dir(self, var: tk.StringVar):
        d = filedialog.askdirectory()
        if d:
            var.set(os.path.abspath(d))

    def _browse_share_dir(self):
        d = filedialog.askdirectory()
        if d:
            self.share_dir_var.set(os.path.abspath(d))
            if self.ftm:
                self.ftm.share_dir = self.share_dir_var.get()
                threading.Thread(target=lambda: self.ftm.send_file_list(""),
                                 daemon=True).start()

    # ------------------------------------------------------------------
    # Connected / disconnected state
    # ------------------------------------------------------------------

    def _set_connected(self, connected: bool):
        on = tk.NORMAL if connected else tk.DISABLED
        off = tk.DISABLED if connected else tk.NORMAL

        self.disconnect_btn.config(state=on)
        self.send_btn.config(state=on)
        self._refresh_btn.config(state=on)
        self._download_btn.config(state=on)
        self.connect_btn.config(state=off)
        self.listen_btn.config(state=off)

    def _setup_session(self, session):
        self.session = session
        self.ftm = FileTransferManager(session)
        self.ftm.share_dir = self.share_dir_var.get()
        self.ftm.receive_dir = self.recv_dir_var.get()
        self.ftm.on_progress = self._update_progress
        self.ftm.on_transfer_complete = self._on_transfer_done
        self.ftm.on_file_list_received = self._on_file_list_received

        session.on_message = self.ftm.handle_message
        session.start_recv_loop()
        session.start_heartbeat()

        self._set_connected(True)
        self.status_var.set(f"Connected as {session.role} to {session.remote_addr}")

        # V1.0: proactively send our own file list, then request peer's
        threading.Thread(target=self.ftm.send_file_list, args=("",),
                         daemon=True).start()
        threading.Thread(target=self.ftm.request_file_list, args=("",),
                         daemon=True).start()

        def monitor():
            while session.alive:
                time.sleep(1)
            self.root.after(0, self._on_session_died)

        threading.Thread(target=monitor, daemon=True).start()

    def _on_session_died(self):
        self._set_connected(False)
        self.status_var.set("Disconnected")
        self._clear_file_list()
        self.session = None
        self.ftm = None

    # ------------------------------------------------------------------
    # Remote file list display
    # ------------------------------------------------------------------

    def _on_file_list_received(self, entries: list, path: str):
        """Called from recv thread — schedule UI update on main thread."""
        self.root.after(0, self._update_file_list, entries, path)

    def _update_file_list(self, entries: list, path: str):
        self._remote_path = path

        # Update path label
        if path:
            self._remote_path_label.config(text=f"./{path}/")
        else:
            self._remote_path_label.config(text="./")

        # Rebuild tree
        self._clear_file_list()

        # ".." entry when not at root
        if path:
            iid = self._file_tree.insert("", tk.END, values=("..", ""))
            self._tree_items[iid] = {"name": "..", "is_dir": True}

        for e in entries:
            name = e["name"]
            is_dir = e["is_dir"]
            display = f"[DIR]  {name}" if is_dir else name
            size_str = "" if is_dir else _format_size(e["size"])
            iid = self._file_tree.insert("", tk.END, values=(display, size_str))
            self._tree_items[iid] = {"name": name, "is_dir": is_dir}

    def _clear_file_list(self):
        for iid in self._file_tree.get_children():
            self._file_tree.delete(iid)
        self._tree_items.clear()

    def _on_tree_double_click(self, event):
        if not self.ftm:
            return
        selection = self._file_tree.selection()
        if not selection:
            return
        item = selection[0]
        meta = self._tree_items.get(item)
        if not meta:
            return

        name = meta["name"]
        is_dir = meta["is_dir"]

        if name == "..":
            # Navigate to parent
            if "/" in self._remote_path:
                new_path = self._remote_path.rsplit("/", 1)[0]
            else:
                new_path = ""
            threading.Thread(target=self.ftm.request_file_list,
                             args=(new_path,), daemon=True).start()

        elif is_dir:
            # Navigate into directory
            new_path = f"{self._remote_path}/{name}" if self._remote_path else name
            threading.Thread(target=self.ftm.request_file_list,
                             args=(new_path,), daemon=True).start()

        else:
            # Download file
            self._download_entry(name)

    def _download_entry(self, name: str):
        if not self.ftm:
            return
        filename = f"{self._remote_path}/{name}" if self._remote_path else name
        self.ftm.receive_dir = self.recv_dir_var.get()
        self.ftm.request_file(filename)

    def _on_refresh(self):
        if self.ftm:
            threading.Thread(target=self.ftm.request_file_list,
                             args=(self._remote_path,), daemon=True).start()

    def _on_download(self):
        if not self.ftm:
            return
        selection = self._file_tree.selection()
        if not selection:
            return
        item = selection[0]
        meta = self._tree_items.get(item)
        if not meta or meta["is_dir"]:
            return
        self._download_entry(meta["name"])

    # ------------------------------------------------------------------
    # Progress and transfer result
    # ------------------------------------------------------------------

    def _update_progress(self, transferred: int, total: int):
        pct = (transferred / total * 100) if total > 0 else 0
        self.root.after(0, self._set_progress, pct, transferred, total)

    def _set_progress(self, pct: float, transferred: int, total: int):
        self.progress_var.set(pct)
        self.progress_label.config(
            text=f"{_format_size(transferred)} / {_format_size(total)} ({pct:.1f}%)")

    def _on_transfer_done(self, filename: str, success: bool, message: str):
        self.root.after(0, self._show_transfer_result, filename, success, message)

    def _show_transfer_result(self, filename: str, success: bool, message: str):
        status = "OK" if success else "FAILED"
        self.progress_label.config(
            text=f"Transfer {status}: {os.path.basename(filename)} — {message}")

    # ------------------------------------------------------------------
    # Button handlers: connection
    # ------------------------------------------------------------------

    def _on_connect_master(self):
        host = self.ip_entry.get().strip()
        if not host:
            return
        self.status_var.set("Connecting ...")
        self.connect_btn.config(state=tk.DISABLED)
        self.listen_btn.config(state=tk.DISABLED)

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
        self.connect_btn.config(state=tk.DISABLED)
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

    def _connect_failed(self, reason: str):
        self._set_connected(False)
        self.status_var.set(f"Connection failed: {reason}")

    def _on_disconnect(self):
        if self.session:
            threading.Thread(target=self.session.close, daemon=True).start()

    # ------------------------------------------------------------------
    # Button handlers: tools
    # ------------------------------------------------------------------

    def _on_tcp_test(self):
        host = self.ip_entry.get().strip()
        if not host:
            return
        log = logging.getLogger(__name__)

        def do():
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(10)
                sock.connect((host, self.port))
                log.info(f"TCP connect test OK: {host}:{self.port}")
                sock.close()
            except socket.timeout:
                log.error(f"TCP connect test FAIL: timeout ({host}:{self.port})")
            except ConnectionRefusedError:
                log.error(f"TCP connect test FAIL: connection refused ({host}:{self.port})")
            except OSError as e:
                log.error(f"TCP connect test FAIL: {e}")

        threading.Thread(target=do, daemon=True).start()

    def _on_nat_detect(self):
        log = logging.getLogger(__name__)

        def do():
            try:
                import stun
                nat_type, ext_ip, ext_port = stun.get_ip_info()
                log.info(f"NAT Type: {nat_type}  External: {ext_ip}:{ext_port}")
            except ImportError:
                log.error("pystun3 not installed. Run: pip install pystun3")
            except Exception as e:
                log.error(f"NAT detection failed: {e}")

        threading.Thread(target=do, daemon=True).start()

    def _on_send_file(self):
        if not self.session or not self.session.alive:
            return
        filepath = filedialog.askopenfilename()
        if not filepath:
            return
        self.ftm.share_dir = self.share_dir_var.get()
        self.ftm.receive_dir = self.recv_dir_var.get()
        threading.Thread(target=self.ftm.send_file, args=(filepath,),
                         daemon=True).start()

    # ------------------------------------------------------------------
    # Close
    # ------------------------------------------------------------------

    def _on_close(self):
        if self.session and self.session.alive:
            self.session.close()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _format_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def run_gui(port: int = DEFAULT_PORT):
    app = App(port)
    app.run()
