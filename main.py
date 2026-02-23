"""
file_trans V0.1 - Entry point.

Usage:
    python main.py                     # Launch GUI (default)
    python main.py --mode test         # Launch CLI test mode
    python main.py -p 5001 --mode test # Specify port
"""

from cli import main

if __name__ == "__main__":
    main()
