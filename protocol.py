"""
file_trans protocol definition and message handling.

Protocol V2.0 - 8-byte fixed header + variable-length payload (TLV).
Post-handshake messages are AES-256-GCM encrypted (handled in connection.py).
"""

import struct
from enum import IntEnum

# Protocol version
PROTO_MAJOR = 0x02
PROTO_MINOR = 0x00

# Header format: major(1B) + minor(1B) + command(2B) + payload_length(4B) = 8B
HEADER_FORMAT = "!BBHI"
HEADER_SIZE = 8

# Default chunk size for file transfer
DEFAULT_CHUNK_SIZE = 65536  # 64KB

# File list entry types
ENTRY_FILE = 0x00
ENTRY_DIR  = 0x01


class Command(IntEnum):
    HELLO = 0x0000
    BYE = 0x0001
    HELLO_ACK = 0x0002
    FILE_OFFER = 0x0010
    FILE_ACCEPT = 0x0011
    FILE_REJECT = 0x0012
    FILE_DATA = 0x0013
    FILE_COMPLETE = 0x0014
    FILE_VERIFY_OK = 0x0015
    FILE_VERIFY_NG = 0x0016
    FILE_REQUEST = 0x0020
    FILE_ACCEPT_RESUME = 0x0028
    HEARTBEAT = 0x0030
    HEARTBEAT_ACK = 0x0031
    FILE_LIST_REQUEST = 0x0040
    FILE_LIST_RESPONSE = 0x0041


class Message:
    """Represents a single protocol message (header + payload)."""

    __slots__ = ("major", "minor", "command", "payload")

    def __init__(self, command: Command, payload: bytes = b"",
                 major: int = PROTO_MAJOR, minor: int = PROTO_MINOR):
        self.major = major
        self.minor = minor
        self.command = command
        self.payload = payload

    def pack(self) -> bytes:
        header = struct.pack(HEADER_FORMAT, self.major, self.minor,
                             self.command, len(self.payload))
        return header + self.payload

    @staticmethod
    def unpack_header(data: bytes) -> tuple:
        """Unpack 8-byte header. Returns (major, minor, command, payload_length)."""
        if len(data) < HEADER_SIZE:
            raise ValueError(f"Header too short: {len(data)} bytes")
        major, minor, cmd, payload_len = struct.unpack(HEADER_FORMAT, data[:HEADER_SIZE])
        return major, minor, cmd, payload_len

    def __repr__(self):
        try:
            cmd_name = Command(self.command).name
        except ValueError:
            cmd_name = f"0x{self.command:04x}"
        return f"Message({cmd_name}, payload={len(self.payload)}B)"


# --- Payload builders ---

def build_file_offer_payload(file_size: int, sha256: bytes, filename: str) -> bytes:
    """V2.0: [size 8B][sha256 32B][name_len 2B][name]"""
    if len(sha256) != 32:
        raise ValueError(f"sha256 must be 32 bytes, got {len(sha256)}")
    name_bytes = filename.encode("utf-8")
    return struct.pack("!Q", file_size) + sha256 + struct.pack("!H", len(name_bytes)) + name_bytes


def parse_file_offer_payload(payload: bytes) -> tuple:
    """Returns (file_size, sha256: bytes, filename)."""
    file_size = struct.unpack_from("!Q", payload, 0)[0]
    sha256 = payload[8:40]
    name_len = struct.unpack_from("!H", payload, 40)[0]
    filename = payload[42:42 + name_len].decode("utf-8")
    return file_size, sha256, filename


def build_file_data_payload(offset: int, chunk: bytes) -> bytes:
    return struct.pack("!Q", offset) + chunk


def parse_file_data_payload(payload: bytes) -> tuple:
    """Returns (offset, chunk_data)."""
    offset = struct.unpack("!Q", payload[:8])[0]
    return offset, payload[8:]


def build_file_complete_payload(sha256_hash: bytes) -> bytes:
    if len(sha256_hash) != 32:
        raise ValueError(f"SHA-256 hash must be 32 bytes, got {len(sha256_hash)}")
    return sha256_hash


def parse_file_complete_payload(payload: bytes) -> bytes:
    """Returns SHA-256 hash (32 bytes)."""
    return payload[:32]


def build_file_request_payload(filename: str) -> bytes:
    name_bytes = filename.encode("utf-8")
    return struct.pack("!H", len(name_bytes)) + name_bytes


def parse_file_request_payload(payload: bytes) -> str:
    """Returns filename (may include relative path e.g. 'sub_dir/file.txt')."""
    name_len = struct.unpack("!H", payload[:2])[0]
    return payload[2:2 + name_len].decode("utf-8")


def build_file_accept_resume_payload(offset: int) -> bytes:
    return struct.pack("!Q", offset)


def parse_file_accept_resume_payload(payload: bytes) -> int:
    """Returns resume offset (bytes)."""
    return struct.unpack("!Q", payload[:8])[0]


def build_file_list_request_payload(path: str) -> bytes:
    """path: relative path from share root, e.g. '' for root, 'sub_dir1' for subdir."""
    path_bytes = path.encode("utf-8")
    return struct.pack("!H", len(path_bytes)) + path_bytes


def parse_file_list_request_payload(payload: bytes) -> str:
    """Returns path string (empty string = root)."""
    path_len = struct.unpack("!H", payload[:2])[0]
    if path_len == 0:
        return ""
    return payload[2:2 + path_len].decode("utf-8")


def build_file_list_response_payload(entries: list) -> bytes:
    """
    entries: list of dicts {"name": str, "is_dir": bool, "size": int}
    """
    parts = [struct.pack("!H", len(entries))]
    for e in entries:
        name_bytes = e["name"].encode("utf-8")
        entry_type = ENTRY_DIR if e["is_dir"] else ENTRY_FILE
        parts.append(struct.pack("!BH", entry_type, len(name_bytes)))
        parts.append(name_bytes)
        parts.append(struct.pack("!Q", e["size"]))
    return b"".join(parts)


def parse_file_list_response_payload(payload: bytes) -> list:
    """Returns list of dicts {"name": str, "is_dir": bool, "size": int}."""
    offset = 0
    count = struct.unpack_from("!H", payload, offset)[0]
    offset += 2
    entries = []
    for _ in range(count):
        entry_type, name_len = struct.unpack_from("!BH", payload, offset)
        offset += 3
        name = payload[offset:offset + name_len].decode("utf-8")
        offset += name_len
        size = struct.unpack_from("!Q", payload, offset)[0]
        offset += 8
        entries.append({"name": name, "is_dir": entry_type == ENTRY_DIR, "size": size})
    return entries


# --- Convenience message constructors ---

def msg_hello(pub_key: bytes) -> Message:
    """V2.0: Hello carries 32-byte X25519 public key."""
    return Message(Command.HELLO, pub_key)

def msg_hello_ack(pub_key: bytes) -> Message:
    """V2.0: HelloAck carries 32-byte X25519 public key."""
    return Message(Command.HELLO_ACK, pub_key)

def msg_bye() -> Message:
    return Message(Command.BYE)

def msg_heartbeat() -> Message:
    return Message(Command.HEARTBEAT)

def msg_heartbeat_ack() -> Message:
    return Message(Command.HEARTBEAT_ACK)

def msg_file_offer(file_size: int, sha256: bytes, filename: str) -> Message:
    """V2.0: includes full-file SHA-256 for resume support."""
    return Message(Command.FILE_OFFER, build_file_offer_payload(file_size, sha256, filename))

def msg_file_accept() -> Message:
    return Message(Command.FILE_ACCEPT)

def msg_file_accept_resume(offset: int) -> Message:
    """Accept a file offer and request resume from the given byte offset."""
    return Message(Command.FILE_ACCEPT_RESUME, build_file_accept_resume_payload(offset))

def msg_file_reject() -> Message:
    return Message(Command.FILE_REJECT)

def msg_file_data(offset: int, chunk: bytes) -> Message:
    return Message(Command.FILE_DATA, build_file_data_payload(offset, chunk))

def msg_file_complete(sha256_hash: bytes) -> Message:
    return Message(Command.FILE_COMPLETE, build_file_complete_payload(sha256_hash))

def msg_file_verify_ok() -> Message:
    return Message(Command.FILE_VERIFY_OK)

def msg_file_verify_ng() -> Message:
    return Message(Command.FILE_VERIFY_NG)

def msg_file_request(filename: str) -> Message:
    return Message(Command.FILE_REQUEST, build_file_request_payload(filename))

def msg_file_list_request(path: str = "") -> Message:
    return Message(Command.FILE_LIST_REQUEST, build_file_list_request_payload(path))

def msg_file_list_response(entries: list) -> Message:
    return Message(Command.FILE_LIST_RESPONSE, build_file_list_response_payload(entries))
