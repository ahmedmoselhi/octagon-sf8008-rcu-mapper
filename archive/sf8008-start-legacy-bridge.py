#!/usr/bin/python3
"""Start the SF8008 IR bridge at boot.

The remote mapper installer replaces the exec line below with its own
launcher, so keep that line in one piece.
"""
import os

os.execv('/usr/bin/python3', ['/usr/bin/python3', '/etc/sf8008-bridge.py'])
