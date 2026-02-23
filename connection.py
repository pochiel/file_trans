"""
TCP session management with heartbeat support.

Provides Session class that wraps a TCP socket and handles:
- Message send/receive with the protocol header
- HeartBeat keep-alive (master sends, slave responds)
- Session lifecycle (connect, accept, close)
"""

import socket
import threading
import logging
import time

from protocol import (
    HEADER_SIZE, PROTO_MAJOR, PROTO_MINOR,
    Message, Command,
    msg_hello, msg_hello_ack, msg_bye,
    msg_heartbeat, msg_heartbeat_ack,
)

logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 30  # seconds
HEARTBEAT_TIMEOUT = 10   # seconds to wait for HeartBeatAck
HEARTBEAT_MAX_RETRY = 3
SLAVE_TIMEOUT = 120      # seconds without any message before slave considers master dead


class Session:
    """Manages a single TCP session between master and slave."""

    def __init__(self, sock: socket.socket, is_master: bool):
        self.sock = sock
        self.is_master = is_master
        self.alive = True
        self.transferring = False  # True while a file transfer is in progress

        self._send_lock = threading.Lock()
        self._recv_lock = threading.Lock()
        self._heartbeat_thread = None
        self._last_recv_time = time.monotonic()

        # Callback for incoming messages (set by the application layer)
        self.on_message = None

        self.sock.settimeout(None)

    @property
    def role(self) -> str:
        return "master" if self.is_master else "slave"

    @property
    def remote_addr(self):
        try:
            return self.sock.getpeername()
        except OSError:
            return ("?", 0)

    # --- Send / Receive ---

    def send_message(self, msg: Message):
        data = msg.pack()
        with self._send_lock:
            try:
                self.sock.sendall(data)
                logger.debug(f"[{self.role}] Sent {msg}")
            except OSError as e:
                logger.error(f"[{self.role}] Send failed: {e}")
                self.alive = False
                raise

    def recv_message(self) -> Message | None:
        """Blocking receive of one message. Returns None if connection closed."""
        try:
            header = self._recv_exact(HEADER_SIZE)
            if header is None:
                return None
            major, minor, cmd, payload_len = Message.unpack_header(header)
            payload = b""
            if payload_len > 0:
                payload = self._recv_exact(payload_len)
                if payload is None:
                    return None
            self._last_recv_time = time.monotonic()
            msg = Message(Command(cmd) if cmd in Command._value2member_map_ else cmd,
                          payload, major, minor)
            logger.debug(f"[{self.role}] Recv {msg}")
            return msg
        except OSError as e:
            if self.alive:
                logger.error(f"[{self.role}] Recv failed: {e}")
            self.alive = False
            return None

    def _recv_exact(self, n: int) -> bytes | None:
        """Receive exactly n bytes. Returns None on connection close."""
        buf = bytearray()
        while len(buf) < n:
            try:
                chunk = self.sock.recv(n - len(buf))
            except OSError:
                return None
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)

    # --- Session lifecycle ---

    @classmethod
    def connect_as_master(cls, host: str, port: int, timeout: float = 10.0) -> "Session":
        """Create a TCP connection as master."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        logger.info(f"[master] Connecting to {host}:{port} ...")
        sock.connect((host, port))
        sock.settimeout(None)
        logger.info(f"[master] TCP connected to {host}:{port}")
        return cls(sock, is_master=True)

    @classmethod
    def listen_as_slave(cls, port: int, bind_addr: str = "0.0.0.0") -> "Session":
        """Wait for one incoming TCP connection as slave."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((bind_addr, port))
        server.listen(1)
        logger.info(f"[slave] Listening on {bind_addr}:{port} ...")
        conn, addr = server.accept()
        server.close()
        logger.info(f"[slave] Accepted connection from {addr[0]}:{addr[1]}")
        return cls(conn, is_master=False)

    def handshake(self) -> bool:
        """Perform Hello/HelloAck handshake. Returns True on success."""
        if self.is_master:
            self.send_message(msg_hello())
            reply = self.recv_message()
            if reply is None:
                logger.error("[master] No reply to Hello")
                return False
            if reply.command == Command.HELLO_ACK:
                logger.info("[master] Session established (HelloAck received)")
                return True
            elif reply.command == Command.BYE:
                logger.error("[master] Peer rejected session (Bye received, version mismatch?)")
                return False
            else:
                logger.error(f"[master] Unexpected reply: {reply}")
                return False
        else:
            msg = self.recv_message()
            if msg is None:
                logger.error("[slave] No Hello received")
                return False
            if msg.command != Command.HELLO:
                logger.error(f"[slave] Expected Hello, got {msg}")
                return False
            if msg.major != PROTO_MAJOR or msg.minor != PROTO_MINOR:
                logger.error(f"[slave] Version mismatch: {msg.major}.{msg.minor}")
                self.send_message(msg_bye())
                return False
            self.send_message(msg_hello_ack())
            logger.info("[slave] Session established (HelloAck sent)")
            return True

    def close(self):
        """Send Bye and close the TCP connection."""
        if self.alive:
            try:
                self.send_message(msg_bye())
            except OSError:
                pass
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        logger.info(f"[{self.role}] Session closed")

    # --- HeartBeat ---

    def start_heartbeat(self):
        """Start heartbeat thread. Master sends, slave monitors."""
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._heartbeat_thread.start()

    def _heartbeat_loop(self):
        if self.is_master:
            self._heartbeat_master()
        else:
            self._heartbeat_slave()

    def _heartbeat_master(self):
        """Periodically send HeartBeat and expect HeartBeatAck."""
        while self.alive:
            time.sleep(HEARTBEAT_INTERVAL)
            if not self.alive:
                break
            # HeartBeat is handled by the receive loop, so we just send it.
            # The receive loop will process HeartBeatAck.
            try:
                logger.info(f"[{self.role}] Sending HeartBeat")
                self.send_message(msg_heartbeat())
            except OSError:
                break

    def _heartbeat_slave(self):
        """Monitor that messages keep arriving within SLAVE_TIMEOUT."""
        while self.alive:
            time.sleep(10)
            if not self.alive:
                break
            elapsed = time.monotonic() - self._last_recv_time
            if elapsed > SLAVE_TIMEOUT:
                logger.warning(f"[slave] No messages for {elapsed:.0f}s, considering master dead")
                self.alive = False
                break

    # --- Receive loop ---

    def start_recv_loop(self):
        """Start a thread that continuously receives messages and dispatches them."""
        t = threading.Thread(target=self._recv_loop, daemon=True)
        t.start()
        return t

    def _recv_loop(self):
        while self.alive:
            msg = self.recv_message()
            if msg is None:
                self.alive = False
                break
            # Auto-handle protocol-level messages
            if msg.command == Command.HEARTBEAT:
                logger.info(f"[{self.role}] HeartBeat received, sending Ack")
                self.send_message(msg_heartbeat_ack())
                continue
            if msg.command == Command.HEARTBEAT_ACK:
                logger.info(f"[{self.role}] HeartBeatAck received")
                continue
            if msg.command == Command.BYE:
                logger.info(f"[{self.role}] Bye received from peer")
                self.alive = False
                break
            # Dispatch to application handler
            if self.on_message:
                self.on_message(msg)
            else:
                logger.warning(f"[{self.role}] No handler for {msg}")
