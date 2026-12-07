"""
Path helpers so the connector works both as plain .py scripts and as a single
PyInstaller .exe.

  * res_dir()  - read-only bundled resources (mapping, profiles, example config).
                 Inside a one-file exe this is the temp extraction dir (_MEIPASS).
  * app_dir()  - where the user's writable files live (config.json, logs). Next
                 to the .exe when frozen; the source folder when run as a script.
"""
import os
import sys


def res_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def res_path(*parts):
    return os.path.join(res_dir(), *parts)


def app_path(*parts):
    return os.path.join(app_dir(), *parts)
