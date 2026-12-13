#!/usr/bin/env python3
"""Regenerate the CoCo report from the frozen experiment snapshot."""
from pathlib import Path
import runpy
import sys

if __name__ == '__main__':
    source=Path(__file__).resolve().parent/'figures/src'
    sys.path.insert(0,str(source))
    runpy.run_path(str(source/'render.py'), run_name='__main__')
