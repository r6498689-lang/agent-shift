"""Offline test entry point for Windows."""
from pathlib import Path
import subprocess
import sys

if __name__ == '__main__':
    for filename in ('test_pc.py','test_guest.py','test_night.py','demo.py'):
        subprocess.run([sys.executable,'-B','-X','utf8',str(Path(__file__).with_name(filename))],
                       check=True)
