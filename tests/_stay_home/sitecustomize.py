"""Read by the interpreter of every child process a test starts, before its code: the guard goes on there too."""

import os

import stay_home_guard

if stay_home_guard.LEDGER in os.environ:
    stay_home_guard.install()
