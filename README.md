# DICOM Disc Utility

A Windows desktop program for the two jobs a front desk does with patient CDs and DVDs:

- **Burn a disc** - put a patient's study onto a CD or DVD (or save it as a disc image), in standard
  DICOM format with an index (DICOMDIR) and, optionally, a free image viewer that starts from the disc.
- **Import a disc** - read a disc a patient has brought in, correct the patient details where needed,
  and send the images to a PACS over DICOM.

It is written in Python, with the screens as a local web page in a desktop window. It uses the disc
burning built into Windows, so any CD/DVD burner Windows can see should work without extra drivers.

> **Not a medical device.** The program's own image viewer is for checking images, not for diagnosis.
> The optional disc viewer (Weasis) is likewise not a certified medical device.

## Install (Windows 10/11)

**Easiest:** open the Start menu, type `PowerShell`, open it, paste this line and press Enter:

    irm https://raw.githubusercontent.com/dicom-disc-utility/dicom-disc-utility/main/install.ps1 | iex

**Or:** download this repository (green **Code** button, then **Download ZIP**), unzip it and
double-click **`Install.bat`**.

Either way the installer:
- downloads the latest program and the free Weasis disc viewer,
- puts them in your own user folder (no administrator rights needed),
- adds the program to the Start menu and the desktop.

Run it again at any time to update. To remove it, double-click **`Uninstall.bat`**
(or run `install.ps1 -Uninstall`). Your settings are kept unless you delete
`%LOCALAPPDATA%\DICOM Disc Utility` yourself.

The program is not code-signed yet, so Windows may ask once before the first start:
click **More info**, then **Run anyway**.

Prefer to do it by hand? Download `DICOM.Disc.Utility.exe` from the
[latest release](https://github.com/dicom-disc-utility/dicom-disc-utility/releases/latest) and run it.
The disc viewer is optional - see "The viewer on the disc" below.

## What it does

- Burn from an exam zip or a folder of DICOM files; a read-back check after burning compares every file.
- Save the same disc as an `.iso` image instead of, or as well as, burning it.
- Progress from the drive itself while burning; cancel at any time.
- Import: one tab per patient on a disc; correct patient ID (MRN), name, date of birth and accession
  before sending. The disc is never changed; the original values are kept in the sent images
  (Original Attributes Sequence) and in the activity log.
- Optional direct search and retrieve from the PACS (DICOM C-FIND / C-MOVE), switched on per computer
  with a support code.
- Activity log, and a 24-hour diagnostic log that can be saved as one encrypted file for a support team.
  The diagnostic log keeps patient IDs and accession numbers for tracing, and blanks names and dates of birth.
- Runs per user, without administrator rights.

## Running from the source code (for developers)

    py -m pip install -r requirements.txt
    py -m cdtool.start                      or double-click "Start Disc Utility.bat"

`Setup this PC.bat` installs Python 3.12 and the modules with winget on a fresh PC.

Command-line use:

    py -m cdtool inspect  exam.zip                 what is in the zip
    py -m cdtool build    exam.zip C:\temp\disc    make the disc layout
    py -m cdtool drives                            list burners and disc state
    py -m cdtool burn     C:\temp\disc             burn it (blank disc in the drive)
    py -m cdtool verify   E:\ C:\temp\disc         compare a disc with what was built

## Building the .exe

    Build exe.bat                  -> dist\<version>\DICOM Disc Utility.exe

The build uses PyInstaller. Two optional key files change what a build can do; neither belongs in a
public repository (see `cdtool/keys/README.txt`):

- `cdtool/keys/support_code.key` - the secret for support codes (64 hex characters). Without it,
  direct retrieval cannot be switched on.
- `cdtool/keys/support_key.pub` - your support team's public key, made with
  `python tools\support_exports.py make-key`. Without it, the program cannot make support files.

### Your own branding

Everything a user sees that depends on who ships the program - name, wording, logo, icons, default
PACS name, disc label, support-code prefix - comes from a brand pack in `cdtool/brands/<name>/`
(`brand.json` plus pictures). Copy `cdtool/brands/neutral`, change it, and build with
`Build exe.bat <name>`.

### The viewer on the disc

The installer adds it for you. By hand: unpack the Weasis 64-bit Windows `.msi` from
[weasis.org](https://weasis.org) without installing it (`msiexec /a Weasis-x.y.z-x86-64.msi /qn TARGETDIR=C:\temp\w`)
and copy the folder holding `Weasis.exe` to a folder called `viewer` beside the program's .exe, or to
`%LOCALAPPDATA%\DICOM Disc Utility\viewer`. The program copies it onto each disc with a small start program.

## Tests

    python tests\smoke.py          and the other tests in tests\ (no burner is touched)
    python tests\ui_e2e.py         the screens end to end (needs playwright and Edge or Chrome)

`tests\fake_gateway.py` is a small DICOM server used by the tests; `tests\orthanc_live.py` runs against
a local Orthanc server if you have one.

## Licence

GNU General Public License v3.0 - see `LICENSE`. Third-party software and its licences are listed in
`NOTICE.md`.

Copyright (C) 2026 Donald Thompson
