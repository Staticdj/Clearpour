"""
Single entry point for the Clearpour connector .exe.

  ClearpourSetup.exe            -> runs the setup wizard (first-time install)
  ClearpourSetup.exe --serve    -> runs the live relay (serves the cloud dashboard)
  ClearpourSetup.exe --push     -> does the daily POS push (what the scheduled
                                   task runs every morning)
  ClearpourSetup.exe --find     -> searches this PC for the Idealpos database
  ClearpourSetup.exe --discover -> connect + list sites (diagnostics)
  ClearpourSetup.exe --maxfeed  -> runs the live MAX gaming feed (AVDA)
  ClearpourSetup.exe --maxfeed-install -> start the MAX feed now + auto-start at logon

As plain Python this is `python clearpour.py [--serve|--push|--find|--discover]`.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# import so PyInstaller bundles them
import setup_wizard
import pos_push
import dbfind
import relay


def find():
    print("\n  Searching this PC for your Idealpos database...\n")
    text, hit = dbfind.describe()
    print("  " + text.replace("\n", "\n  "))
    print()
    input("  Press Enter to close.")
    return 0 if hit else 1


def main(argv):
    if "--serve" in argv:
        return relay.serve([a for a in argv if a != "--serve"])
    if "--push" in argv:
        return pos_push.main([a for a in argv if a != "--push"])
    if "--find" in argv:
        return find()
    if "--discover" in argv:
        return pos_push.main(["--discover"])
    if "--maxfeed" in argv:
        from maxfeed import service as maxservice
        return maxservice.run([a for a in argv if a != "--maxfeed"])
    if "--maxfeed-install" in argv:
        ok, msg = setup_wizard.schedule_maxfeed(force="--force" in argv)
        print("  " + msg)
        return 0 if ok else 1
    return setup_wizard.run()


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        pass
