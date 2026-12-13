"""PyInstaller entry point for the overlay app (vector365.exe)."""
import sys

from vector365.overlay.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
