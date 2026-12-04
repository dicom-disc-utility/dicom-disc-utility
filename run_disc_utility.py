"""Entry point used when the program is packaged as a single .exe (see 'Build exe.bat')."""
import sys

from cdtool.start import run

if __name__ == "__main__":
    sys.exit(run())
