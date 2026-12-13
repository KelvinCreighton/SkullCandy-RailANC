#!/usr/bin/env python3
"""Run railanc straight from the project folder: ./railanc.py status"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from railanc.cli import main  # noqa: E402

sys.exit(main())
