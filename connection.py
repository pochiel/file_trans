"""
TCP session management with heartbeat support.

Provides Session class that wraps a TCP socket and handles:
- Message send/receive with the protocol header
- AES-256-GCM encryption of all post-handshake messages (V2.0)
- ECDH (X25519) key exchange during Hello/HelloAck handshake
- HeartBeat keep-alive (master sends, slave responds)
- Session lifecycle (connect, accept, close)
"""

import os
import struct
import socket
import threading
import logging
import time

from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey)
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from protocol import (
    HEADER_SIZE, HEADER_FORMAT, PROTO_MAJOR, PROTO_MINOR,
    Message, Command,
    msg_hello, msg_hello_ack, msg_bye,
    msg_heartbeat, msg_heartbeat_ack,
)

logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 30  # seconds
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

        # AES-256-GCM cipher — None until handshake establishes the session key
        self._aesgcm: AESGCM | None = None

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
        if self._aesgcm is not None:
            # Encrypt payload; nonce is 12 random bytes prepended to ciphertext
            nonce = os.urandom(12)
            ciphertext = self._aesgcm.encrypt(nonce, msg.payload, None)
            enc_payload = nonce + ciphertext  # 12 + len(plaintext) + 16 bytes
            header = struct.pack(HEADER_FORMAT, msg.major, msg.minor,
                                 int(msg.command), len(enc_payload))
            data = header + enc_payload
        else:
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

            # Decrypt if the session key is established
            if self._aesgcm is not None:
                if len(payload) < 28:  # nonce(12) + tag(16) minimum
                    logger.error(f"[{self.role}] Encrypted payload too short: {len(payload)}B")
                    return None
                nonce = payload[:12]
                ciphertext = payload[12:]
                try:
                    payload = self._aesgcm.decrypt(nonce, ciphertext, None)
                except Exception:
                    logger.error(f"[{self.role}] AES-GCM decryption failed — bad tag")
                    self.alive = False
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

    # --- Key derivation ---

    def _derive_session_key(self, priv_key: X25519PrivateKey, peer_pub_bytes: bytes):
        """Perform X25519 key exchange and derive AES-256-GCM session key via HKDF-SHA256."""
        peer_pub = X25519PublicKey.from_public_bytes(peer_pub_bytes)
        shared_secret = priv_key.exchange(peer_pub)
        kdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                   info=b"file_trans_v2_session")
        session_key = kdf.derive(shared_secret)
        self._aesgcm = AESGCM(session_key)
        logger.info(f"[{self.role}] Session key derived (X25519 + HKDF-SHA256)")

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
        """
        V2.0 handshake: exchange X25519 public keys in Hello/HelloAck,
        then derive AES-256-GCM session key.
        Hello and HelloAck are sent in plaintext; all subsequent messages are encrypted.
        """
        if self.is_master:
            priv = X25519PrivateKey.generate()
            pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            self.send_message(msg_hello(pub))

            reply = self.recv_message()
            if reply is None:
                logger.error("[master] No reply to Hello")
                return False
            if reply.command == Command.BYE:
                logger.error("[master] Peer rejected session (version mismatch?)")
                return False
            if reply.command != Command.HELLO_ACK:
                logger.error(f"[master] Unexpected reply: {reply}")
                return False

            self._derive_session_key(priv, reply.payload)
            logger.info("[master] Session established (HelloAck received, encryption ON)")
            return True
        else:
            msg = self.recv_message()
            if msg is None:
                logger.error("[slave] No Hello received")
                return False
            if msg.command != Command.HELLO:
                logger.error(f"[slave] Expected Hello, got {msg}")
                return False
            if msg.major != PROTO_MAJOR or msg.minor != PROTO_MINOR:
                logger.error(f"[slave] Version mismatch: {msg.major}.{msg.minor} "
                             f"(expected {PROTO_MAJOR}.{PROTO_MINOR})")
                self.send_message(msg_bye())
                return False

            priv = X25519PrivateKey.generate()
            pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            # Send HelloAck in plaintext BEFORE setting _aesgcm
            self.send_message(msg_hello_ack(pub))
            # Now derive session key — all subsequent messages will be encrypted
            self._derive_session_key(priv, msg.payload)
            logger.info("[slave] Session established (HelloAck sent, encryption ON)")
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
        """Periodically send HeartBeat."""
        while self.alive:
            time.sleep(HEARTBEAT_INTERVAL)
            if not self.alive:
                break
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
            if self.on_message:
                self.on_message(msg)
            else:
                logger.warning(f"[{self.role}] No handler for {msg}")
