"""Convenience entry point.

    python run.py            # http://127.0.0.1:8800
    python run.py --port 9000 --reset
"""
from sut.server import main

if __name__ == "__main__":
    main()
