"""
Local integration test: master sends a file to slave on localhost.
"""

import os
import sys
import time
import threading
import tempfile
import hashlib
import logging

sys.path.insert(0, os.path.dirname(__file__))

from connection import Session
from transfer import FileTransferManager

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s",
                    datefmt="%H:%M:%S")

PORT = 15432
TEST_FILE_SIZE = 256 * 1024  # 256KB test file

results = {"send_ok": None, "recv_ok": None, "recv_file": None}


def run_slave(recv_dir):
    session = Session.listen_as_slave(PORT)
    if not session.handshake():
        print("SLAVE: Handshake failed")
        return

    ftm = FileTransferManager(session)
    ftm.receive_dir = recv_dir

    done_event = threading.Event()

    def on_done(filename, success, message):
        results["recv_ok"] = success
        results["recv_file"] = os.path.join(ftm.receive_dir, filename)
        print(f"SLAVE: Transfer done: {filename} success={success} {message}")
        done_event.set()

    ftm.on_transfer_complete = on_done
    session.on_message = ftm.handle_message
    session.start_recv_loop()
    session.start_heartbeat()

    # Wait for transfer to complete
    done_event.wait(timeout=30)
    time.sleep(0.5)
    session.close()


def run_master(test_filepath):
    time.sleep(0.5)  # Let slave start listening
    session = Session.connect_as_master("127.0.0.1", PORT)
    if not session.handshake():
        print("MASTER: Handshake failed")
        return

    ftm = FileTransferManager(session)
    session.on_message = ftm.handle_message
    session.start_recv_loop()
    session.start_heartbeat()

    time.sleep(0.5)
    ok = ftm.send_file(test_filepath)
    results["send_ok"] = ok
    print(f"MASTER: send_file returned {ok}")

    time.sleep(0.5)
    session.close()


def main():
    # Create test file
    test_data = os.urandom(TEST_FILE_SIZE)
    test_hash = hashlib.sha256(test_data).hexdigest()

    with tempfile.NamedTemporaryFile(delete=False, suffix=".dat", prefix="ft_test_") as f:
        f.write(test_data)
        test_filepath = f.name

    # Use a separate directory for receiving to avoid overwriting the source file
    recv_dir = tempfile.mkdtemp(prefix="ft_recv_")

    print(f"Test file: {test_filepath} ({TEST_FILE_SIZE} bytes)")
    print(f"Recv dir:  {recv_dir}")
    print(f"SHA-256: {test_hash}")
    print()

    slave_t = threading.Thread(target=run_slave, args=(recv_dir,))
    master_t = threading.Thread(target=run_master, args=(test_filepath,))

    slave_t.start()
    master_t.start()

    slave_t.join(timeout=60)
    master_t.join(timeout=60)

    print()
    print("=" * 40)
    print(f"Send result: {results['send_ok']}")
    print(f"Recv result: {results['recv_ok']}")

    recv_filepath = results.get("recv_file")
    if recv_filepath and os.path.isfile(recv_filepath):
        with open(recv_filepath, "rb") as f:
            recv_hash = hashlib.sha256(f.read()).hexdigest()
        print(f"Recv SHA-256: {recv_hash}")
        print(f"Hash match: {recv_hash == test_hash}")
        os.remove(recv_filepath)
    else:
        print("Received file not found")

    os.remove(test_filepath)
    os.rmdir(recv_dir)

    if results["send_ok"] and results["recv_ok"]:
        print("\nALL TESTS PASSED")
        return 0
    else:
        print("\nTEST FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main())
