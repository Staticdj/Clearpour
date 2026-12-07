"""
Single entry point for the Clearpour connector .exe.

  ClearpourSetup.exe            -> runs the setup wizard (first-time install)
  ClearpourSetup.exe --push     -> does the daily POS push (what the scheduled
                                   task runs every morning)
  ClearpourSetup.exe --discover -> connect + list sites (diagnostics)

As plain Python this is `python clearpour.py [--push|--discover]`.
"""
import sys

# import both so PyInstaller bundles them
import setup_wizard
import pos_push


def main(argv):
    if "--push" in argv:
        return pos_push.main([a for a in argv if a != "--push"])
    if "--discover" in argv:
        return pos_push.main(["--discover"])
    return setup_wizard.run()


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        pass
