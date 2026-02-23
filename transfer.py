"""
File transfer logic: send and receive files over an established Session.

Handles FileOffer/FileAccept/FileData/FileComplete/FileVerify sequences,
FileRequest, and FileListRequest/FileListResponse (V1.0).
"""

import os
import hashlib
import logging
import threading

from protocol import (
    Command, Message, DEFAULT_CHUNK_SIZE,
    msg_file_offer, msg_file_accept, msg_file_reject,
    msg_file_data, msg_file_complete,
    msg_file_verify_ok, msg_file_verify_ng,
    msg_file_request,
    msg_file_list_request, msg_file_list_response,
    parse_file_offer_payload, parse_file_data_payload,
    parse_file_complete_payload, parse_file_request_payload,
    parse_file_list_request_payload, parse_file_list_response_payload,
)

logger = logging.getLogger(__name__)


class FileTransferManager:
    """Manages file transfer operations for a Session."""

    def __init__(self, session):
        self.session = session
        self._recv_state = None         # dict with receive-in-progress state
        self._offer_response = threading.Event()
        self._offer_accepted = False
        self._verify_response = threading.Event()
        self._verify_ok = False

        # Directory to save received files
        self.receive_dir = "."
        # Directory to serve files from (for FileRequest and FileListRequest)
        self.share_dir = "."

        # Track the last path requested from the peer (for callback context)
        self._pending_list_path = ""

        # Progress callback: func(bytes_transferred, total_bytes)
        self.on_progress = None
        # Transfer complete callback: func(filename, success, message)
        self.on_transfer_complete = None
        # File list received callback: func(entries, path)
        #   entries: list of {"name": str, "is_dir": bool, "size": int}
        #   path: relative path that was requested (empty string = root)
        self.on_file_list_received = None

    def handle_message(self, msg: Message):
        """Called from the session's recv loop for file-related commands."""
        cmd = msg.command

        if cmd == Command.FILE_OFFER:
            self._handle_file_offer(msg)
        elif cmd == Command.FILE_ACCEPT:
            self._offer_accepted = True
            self._offer_response.set()
        elif cmd == Command.FILE_REJECT:
            self._offer_accepted = False
            self._offer_response.set()
        elif cmd == Command.FILE_DATA:
            self._handle_file_data(msg)
        elif cmd == Command.FILE_COMPLETE:
            self._handle_file_complete(msg)
        elif cmd == Command.FILE_VERIFY_OK:
            self._verify_ok = True
            self._verify_response.set()
        elif cmd == Command.FILE_VERIFY_NG:
            self._verify_ok = False
            self._verify_response.set()
        elif cmd == Command.FILE_REQUEST:
            self._handle_file_request(msg)
        elif cmd == Command.FILE_LIST_REQUEST:
            self._handle_file_list_request(msg)
        elif cmd == Command.FILE_LIST_RESPONSE:
            self._handle_file_list_response(msg)

    # --- Sending a file ---

    def send_file(self, filepath: str) -> bool:
        """Send a file to the peer. Blocks until transfer is complete."""
        if self.session.transferring:
            logger.error("Another transfer is already in progress")
            return False

        if not os.path.isfile(filepath):
            logger.error(f"File not found: {filepath}")
            return False

        file_size = os.path.getsize(filepath)
        filename = os.path.basename(filepath).replace("\\", "/")

        logger.info(f"Offering file: {filename} ({file_size} bytes)")
        self.session.transferring = True

        # Send FileOffer and wait for Accept/Reject
        self._offer_response.clear()
        self._offer_accepted = False
        self.session.send_message(msg_file_offer(file_size, filename))

        if not self._offer_response.wait(timeout=30):
            logger.error("Timeout waiting for FileAccept/FileReject")
            self.session.transferring = False
            return False

        if not self._offer_accepted:
            logger.warning("Peer rejected the file transfer")
            self.session.transferring = False
            return False

        # Send file data in chunks
        sha256 = hashlib.sha256()
        offset = 0
        try:
            with open(filepath, "rb") as f:
                while offset < file_size:
                    chunk = f.read(DEFAULT_CHUNK_SIZE)
                    if not chunk:
                        break
                    sha256.update(chunk)
                    self.session.send_message(msg_file_data(offset, chunk))
                    offset += len(chunk)
                    if self.on_progress:
                        self.on_progress(offset, file_size)
        except OSError as e:
            logger.error(f"Error reading file: {e}")
            self.session.transferring = False
            return False

        # Send FileComplete with SHA-256
        self.session.send_message(msg_file_complete(sha256.digest()))
        logger.info(f"File data sent, SHA-256: {sha256.hexdigest()}")

        # Wait for verify response
        self._verify_response.clear()
        self._verify_ok = False
        if not self._verify_response.wait(timeout=60):
            logger.error("Timeout waiting for FileVerifyOK/NG")
            self.session.transferring = False
            return False

        self.session.transferring = False
        if self._verify_ok:
            logger.info(f"File transfer verified: {filename}")
            if self.on_transfer_complete:
                self.on_transfer_complete(filename, True, "Transfer complete")
            return True
        else:
            logger.error(f"File transfer verification failed: {filename}")
            if self.on_transfer_complete:
                self.on_transfer_complete(filename, False, "SHA-256 mismatch")
            return False

    # --- Receiving a file ---

    def _handle_file_offer(self, msg: Message):
        file_size, filename = parse_file_offer_payload(msg.payload)
        logger.info(f"FileOffer received: {filename} ({file_size} bytes)")

        if self.session.transferring:
            logger.warning("Rejecting FileOffer: transfer already in progress")
            self.session.send_message(msg_file_reject())
            return

        self.session.transferring = True
        save_path = os.path.join(self.receive_dir, os.path.basename(filename))

        self._recv_state = {
            "filename": filename,
            "file_size": file_size,
            "save_path": save_path,
            "received": 0,
            "sha256": hashlib.sha256(),
            "file": open(save_path, "wb"),
        }

        self.session.send_message(msg_file_accept())
        logger.info(f"FileAccept sent, saving to: {save_path}")

    def _handle_file_data(self, msg: Message):
        if self._recv_state is None:
            logger.warning("FileData received but no transfer in progress")
            return

        offset, chunk = parse_file_data_payload(msg.payload)
        state = self._recv_state
        state["file"].write(chunk)
        state["sha256"].update(chunk)
        state["received"] += len(chunk)

        if self.on_progress:
            self.on_progress(state["received"], state["file_size"])

    def _handle_file_complete(self, msg: Message):
        if self._recv_state is None:
            logger.warning("FileComplete received but no transfer in progress")
            return

        state = self._recv_state
        state["file"].close()

        expected_hash = parse_file_complete_payload(msg.payload)
        actual_hash = state["sha256"].digest()

        if actual_hash == expected_hash:
            logger.info(f"File verified OK: {state['filename']} "
                        f"SHA-256={actual_hash.hex()}")
            self.session.send_message(msg_file_verify_ok())
            if self.on_transfer_complete:
                self.on_transfer_complete(state["filename"], True, "Transfer complete")
        else:
            logger.error(f"File verification FAILED: {state['filename']} "
                         f"expected={expected_hash.hex()} actual={actual_hash.hex()}")
            self.session.send_message(msg_file_verify_ng())
            try:
                os.remove(state["save_path"])
            except OSError:
                pass
            if self.on_transfer_complete:
                self.on_transfer_complete(state["filename"], False, "SHA-256 mismatch")

        self._recv_state = None
        self.session.transferring = False

    # --- File request ---

    def request_file(self, filename: str):
        """Request a file from the peer (FileRequest). Peer responds with FileOffer."""
        logger.info(f"Requesting file: {filename}")
        self.session.send_message(msg_file_request(filename))

    def _handle_file_request(self, msg: Message):
        filename = parse_file_request_payload(msg.payload)
        logger.info(f"FileRequest received: {filename}")

        filepath = self._safe_share_path(filename)
        if filepath is None:
            logger.error(f"FileRequest rejected (path traversal attempt): {filename}")
            return

        if not os.path.isfile(filepath):
            logger.error(f"Requested file not found: {filepath}")
            return

        t = threading.Thread(target=self.send_file, args=(filepath,), daemon=True)
        t.start()

    # --- File list (V1.0) ---

    def request_file_list(self, path: str = ""):
        """Send FileListRequest for the given relative path (empty = root)."""
        self._pending_list_path = path
        logger.info(f"Requesting file list: path={path!r}")
        self.session.send_message(msg_file_list_request(path))

    def send_file_list(self, path: str = ""):
        """Scan share_dir at the given relative path and send FileListResponse."""
        entries = self._scan_share_dir(path)
        logger.info(f"Sending file list: path={path!r}, {len(entries)} entries")
        self.session.send_message(msg_file_list_response(entries))

    def _handle_file_list_request(self, msg: Message):
        path = parse_file_list_request_payload(msg.payload)
        logger.info(f"FileListRequest received: path={path!r}")

        if path and self._safe_share_path(path) is None:
            logger.error(f"FileListRequest rejected (path traversal attempt): {path}")
            self.session.send_message(msg_file_list_response([]))
            return

        entries = self._scan_share_dir(path)
        logger.info(f"Responding with {len(entries)} entries for path={path!r}")
        self.session.send_message(msg_file_list_response(entries))

    def _handle_file_list_response(self, msg: Message):
        entries = parse_file_list_response_payload(msg.payload)
        path = self._pending_list_path
        logger.info(f"FileListResponse received: path={path!r}, {len(entries)} entries")
        if self.on_file_list_received:
            self.on_file_list_received(entries, path)

    # --- Internal helpers ---

    def _safe_share_path(self, relative_path: str):
        """
        Resolve relative_path against share_dir and verify it stays within share_dir.
        Returns the resolved absolute path on success, None on traversal attempt.
        """
        base = os.path.realpath(self.share_dir)
        target = os.path.realpath(os.path.join(base, relative_path))
        if target == base or target.startswith(base + os.sep):
            return target
        return None

    def _scan_share_dir(self, path: str = "") -> list:
        """
        Scan share_dir/path (one level only) and return entry dicts.
        Returns [] if the path doesn't exist or is inaccessible.
        """
        base = os.path.realpath(self.share_dir)
        if path:
            scan_dir = os.path.realpath(os.path.join(base, path))
            if scan_dir != base and not scan_dir.startswith(base + os.sep):
                logger.error(f"_scan_share_dir: path outside share_dir: {path}")
                return []
        else:
            scan_dir = base

        if not os.path.isdir(scan_dir):
            logger.warning(f"Directory not found or inaccessible: {scan_dir}")
            return []

        entries = []
        try:
            for name in sorted(os.listdir(scan_dir)):
                full = os.path.join(scan_dir, name)
                if os.path.isdir(full):
                    entries.append({"name": name, "is_dir": True, "size": 0})
                elif os.path.isfile(full):
                    entries.append({"name": name, "is_dir": False,
                                    "size": os.path.getsize(full)})
        except OSError as e:
            logger.error(f"Error scanning directory {scan_dir}: {e}")

        return entries
