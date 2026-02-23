"""
file_trans V1.0 - Entry point.

Usage:
    python main.py                     # Launch GUI (default)
    python main.py --mode test         # Launch CLI test mode
    python main.py -p 5001 --mode test # Specify port
"""

import os


def _ensure_default_dirs():
    """Create share/ and recv/ directories if they don't exist."""
    for d in ("share", "recv"):
        os.makedirs(d, exist_ok=True)


if __name__ == "__main__":
    _ensure_default_dirs()
    from cli import main
    main()
