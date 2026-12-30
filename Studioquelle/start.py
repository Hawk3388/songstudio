"""Import this before sounddevice. It keeps the start of the app from waiting for Windows.

sounddevice asks platform.system() while it loads. For the answer Python 3.12 queries the
management service of Windows and, if that is busy, starts cmd.exe. This takes up to several
seconds on a busy computer. Everything needed is known without asking.
"""
import os
import platform
import sys


def answer_at_once():
    if sys.platform != "win32" or getattr(platform, "_uname_cache", None) is not None:
        return
    windows = sys.getwindowsversion()
    release = "11" if windows.major == 10 and windows.build >= 22000 else str(windows.major)
    platform._uname_cache = platform.uname_result(
        "Windows", os.environ.get("COMPUTERNAME", ""), release,
        f"{windows.major}.{windows.minor}.{windows.build}", os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64"))


answer_at_once()
