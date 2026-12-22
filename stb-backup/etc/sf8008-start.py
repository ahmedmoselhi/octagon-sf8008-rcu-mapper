#!/usr/bin/python3
"""Start the SF8008 remote mapper."""
import os

os.execv('/usr/bin/python3', ['/usr/bin/python3', '/etc/sf8008-remote-mapper.py', '--config', '/etc/sf8008-remote-map.json', 'run'])
