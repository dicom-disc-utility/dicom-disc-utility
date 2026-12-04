# Third-party software

DICOM Disc Utility is licensed under the GNU General Public License v3.0 (see `LICENSE`).
It uses the following software, each under its own licence:

| Software | Use | Licence |
|---|---|---|
| pydicom | reading and writing DICOM files | MIT |
| pynetdicom | DICOM networking (echo, find, move, store) | MIT |
| pylibjpeg | image decoding framework | MIT |
| pylibjpeg-libjpeg | JPEG decoding | GPL-3.0 |
| pylibjpeg-openjpeg | JPEG 2000 decoding | MIT |
| pycdlib | writing disc images (.iso) | LGPL-2.1 |
| pywebview | the desktop window | BSD-3-Clause |
| pywin32 | Windows disc burning (IMAPI2) | PSF |
| NumPy | image arrays | BSD-3-Clause |
| Pillow | images | MIT-CMU |
| cryptography | locking support files | Apache-2.0 or BSD-3-Clause |
| PyInstaller (build only) | packaging the .exe | GPL-2.0-or-later with bootloader exception |

Optional, not part of this repository: **Weasis** (weasis.org), a free DICOM viewer that the program can
copy onto each disc, is distributed under its own licence (EPL-2.0 / Apache-2.0). Weasis is not a
certified medical device.

The test files used by the tests are the sample files that ship with pydicom.
