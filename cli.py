"""
CLI interface for file_trans application.

Provides test mode with interactive commands for protocol evaluation.
"""

import argparse
import logging
import sys
import time
import threading
import socket

from connection import Session
from transfer import FileTransferManager
from protocol import Command

logger = logging.getLogger(__name__)

DEFAULT_PORT = 5000


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def format_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def test_tcp_connect(host: str, port: int):
    """Test: simple TCP connection to the specified address."""
    print(f"Connecting to {host}:{port} ...")
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(10)
        sock.connect((host, port))
        print(f"OK: TCP connection to {host}:{port} succeeded")
        sock.close()
    except socket.timeout:
        print(f"FAIL: Connection timed out (10s)")
    except ConnectionRefusedError:
        print(f"FAIL: Connection refused (port {port} may not be listening)")
    except OSError as e:
        print(f"FAIL: {e}")


def test_nat_type():
    """Test: detect NAT type using STUN."""
    try:
        import stun
    except ImportError:
        print("pystun3 is not installed. Install with: pip install pystun3")
        return

    print("Detecting NAT type (this may take a moment) ...")
    try:
        nat_type, external_ip, external_port = stun.get_ip_info()
        print(f"NAT Type     : {nat_type}")
        print(f"External IP  : {external_ip}")
        print(f"External Port: {external_port}")
    except Exception as e:
        print(f"STUN detection failed: {e}")


def _make_session_and_transfer(host, port, is_master, receive_dir=".", share_dir="."):
    """Create session, handshake, set up transfer manager, return (session, transfer_mgr)."""
    if is_master:
        session = Session.connect_as_master(host, port)
    else:
        session = Session.listen_as_slave(port)

    if not session.handshake():
        print("Handshake failed")
        session.close()
        return None, None

    print(f"Session established as {session.role} with {session.remote_addr}")

    ftm = FileTransferManager(session)
    ftm.receive_dir = receive_dir
    ftm.share_dir = share_dir

    def on_msg(msg):
        ftm.handle_message(msg)

    session.on_message = on_msg
    session.start_recv_loop()
    session.start_heartbeat()

    return session, ftm


def _progress_printer():
    """Returns a progress callback for file transfers."""
    last_print = [0.0]

    def on_progress(transferred, total):
        now = time.monotonic()
        if now - last_print[0] < 0.5 and transferred < total:
            return
        last_print[0] = now
        pct = transferred / total * 100 if total > 0 else 0
        print(f"\r  Progress: {format_size(transferred)} / {format_size(total)}"
              f" ({pct:.1f}%)", end="", flush=True)
        if transferred >= total:
            print()  # newline

    return on_progress


def _wait_session(session):
    """Keep session alive until user hits Enter or session dies."""
    print("Session active. Press Enter to disconnect...")
    try:
        while session.alive:
            if sys.stdin in _select_stdin(timeout=1.0):
                sys.stdin.readline()
                break
    except KeyboardInterrupt:
        pass
    session.close()


def _select_stdin(timeout=1.0):
    """Cross-platform stdin readiness check."""
    import select
    try:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        return ready
    except (OSError, TypeError):
        # Windows: select doesn't work on stdin, fall back to sleep
        time.sleep(timeout)
        return []


def test_mode(args):
    """Interactive test mode."""
    port = args.port

    print("=" * 50)
    print("  file_trans V0.1 - Test Mode")
    print("=" * 50)
    print()
    print("Commands:")
    print("  1) TCP connect test")
    print("  2) Detect NAT type")
    print("  3) Master: Connect + Hello, keep session")
    print("  4) Master: Connect + Hello, disconnect after 5s")
    print("  5) Master: Connect + send file")
    print("  6) Master: Connect + request file from slave")
    print("  7) Slave: Wait for connection")
    print("  q) Quit")
    print()

    while True:
        choice = input("Select> ").strip()

        if choice == "q":
            break

        elif choice == "1":
            host = input("  Target IP: ").strip()
            test_tcp_connect(host, port)

        elif choice == "2":
            test_nat_type()

        elif choice == "3":
            host = input("  Target IP: ").strip()
            session, ftm = _make_session_and_transfer(host, port, is_master=True)
            if session:
                _wait_session(session)

        elif choice == "4":
            host = input("  Target IP: ").strip()
            session, ftm = _make_session_and_transfer(host, port, is_master=True)
            if session:
                print("Waiting 5 seconds ...")
                time.sleep(5)
                session.close()
                print("Disconnected.")

        elif choice == "5":
            host = input("  Target IP: ").strip()
            filepath = input("  File to send: ").strip()
            session, ftm = _make_session_and_transfer(host, port, is_master=True)
            if session and ftm:
                ftm.on_progress = _progress_printer()
                print(f"Sending file: {filepath}")
                ok = ftm.send_file(filepath)
                print(f"Transfer result: {'OK' if ok else 'FAILED'}")
                _wait_session(session)

        elif choice == "6":
            host = input("  Target IP: ").strip()
            filename = input("  Filename to request: ").strip()
            recv_dir = input("  Save directory [.]: ").strip() or "."
            session, ftm = _make_session_and_transfer(
                host, port, is_master=True, receive_dir=recv_dir)
            if session and ftm:
                ftm.on_progress = _progress_printer()

                def on_done(fname, success, message):
                    print(f"\nTransfer {'OK' if success else 'FAILED'}: {fname} - {message}")

                ftm.on_transfer_complete = on_done
                ftm.request_file(filename)
                _wait_session(session)

        elif choice == "7":
            share_dir = input("  Share directory [.]: ").strip() or "."
            recv_dir = input("  Receive directory [.]: ").strip() or "."
            print(f"Waiting for master connection on port {port} ...")
            session, ftm = _make_session_and_transfer(
                None, port, is_master=False,
                receive_dir=recv_dir, share_dir=share_dir)
            if session and ftm:
                ftm.on_progress = _progress_printer()

                def on_done(fname, success, message):
                    print(f"\nTransfer {'OK' if success else 'FAILED'}: {fname} - {message}")

                ftm.on_transfer_complete = on_done
                _wait_session(session)

        else:
            print("Unknown command.")

        print()


def main():
    setup_logging()

    parser = argparse.ArgumentParser(description="file_trans V0.1")
    parser.add_argument("-p", "--port", type=int, default=DEFAULT_PORT,
                        help=f"Port number (default: {DEFAULT_PORT})")
    parser.add_argument("--mode", choices=["test", "gui"], default="gui",
                        help="Run mode (default: gui)")
    args = parser.parse_args()

    if args.mode == "test":
        test_mode(args)
    elif args.mode == "gui":
        try:
            import tkinter
        except ImportError:
            print("[WARNING] tkinter is not available on this Python installation.")
            print("  Fix: Re-run the Python installer, choose Modify,")
            print("       and check 'tcl/tk and IDLE' in Optional Features.")
            print()
            print("Falling back to test mode (CLI)...")
            print()
            test_mode(args)
            return
        from gui import run_gui
        run_gui(args.port)


if __name__ == "__main__":
    main()
