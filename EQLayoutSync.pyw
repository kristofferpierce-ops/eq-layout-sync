# Double-click launcher for machines with Python installed (no console window).
# Same as running: python eqlayout_gui.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eqlayout_gui  # noqa: E402

eqlayout_gui.main()
