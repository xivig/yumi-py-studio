# YUMI Py Formal Compatibility Test Matrix

This matrix defines required verification across operating systems, boot firmware modes, and USB/external storage hardware. Engine rules, ISO classification, persistence configuration, FAT32/exFAT size limits, GPT/MBR layout parsing, and fixed-vs-removable disk handling are covered automatically in `tests/test_compatibility_matrix.py`; end-to-end physical hardware boots require on-device lab sign-off.

## 1. Platform & Firmware Matrix

| Platform / Firmware | Required Validation | Automation Status | Physical Hardware Status |
| :--- | :--- | :--- | :--- |
| **Windows 10** | USB preparation (`/I`, `/U`), ISO/VHD install, raw backup & verified restore, FAT32 >4 GiB guard | Mocked & temp-dir tests in `tests/` | Requires physical Windows 10 host + USB media |
| **Windows 11** | UEFI boot mode, Secure Boot (`/NOSB` default disabled = SB enabled), exFAT >4 GiB ISO, physical disk guard | Mocked & temp-dir tests in `tests/` | Requires physical Windows 11 host + UEFI Secure Boot |
| **Ubuntu** | USB preparation, `writable` persistence (`ubuntu-*.iso`), `ventoy.json` registration, QEMU boot | Mocked & temp-dir tests in `tests/` | Requires physical bare-metal boot verification |
| **Debian** | Drive management, ISO install (`debian-*.iso`), `persistence` backend resolution | Mocked & temp-dir tests in `tests/` | Requires physical bare-metal boot verification |
| **Fedora** | UEFI & Secure Boot flags, non-destructive update (`-u`), ISO classification & QEMU test | Mocked & temp-dir tests in `tests/` | Requires physical Fedora / UEFI boot hardware |
| **Linux Mint** | ISO install, `casper-rw` / `writable` persistence creation & `ventoy.json` wiring | Mocked & temp-dir tests in `tests/` | Requires physical bare-metal boot verification |
| **Arch Linux** | Rolling ISO filename matching (`archlinux-*.iso`), EFI/BIOS QEMU cmdline & bootability | Mocked & temp-dir tests in `tests/` | Requires physical bare-metal boot verification |
| **Legacy BIOS** | MBR partition style (`convert mbr` / `mklabel msdos`), SeaBIOS QEMU invocation | Verified in command/layout tests | Requires legacy CSM/BIOS test PC |
| **UEFI** | GPT partition layout, VTOYEFI 32 MB EFI partition checks, OVMF QEMU firmware selection | Verified in command/layout tests | Requires UEFI test PC |

## 2. Storage Bus & Media Matrix

| Media / Bus Type | Key Safety & Operational Checks | Handling in Engine |
| :--- | :--- | :--- |
| **USB 2.0 Flash** | Slower I/O settling after `clean`, chunked flush (`ChunkedFlusher`), USB disconnect cleanup | Covered (`_diskpart_rc_hint` retry on `0x80070015`, `.copying` staging) |
| **USB 3.x Flash** | High-speed transfer rate metering, identity re-check after partition clean | Covered (`_guard_job_target` pre-command reconfirmation) |
| **Removable Flash Drive** | Volume lock/dismount strategy on Windows, `removable=True` safety labeling | Covered (`_prepare_disk_for_raw_write`) |
| **External HDD** | Fixed vs removable flag, explicit capacity validation, `ERASE` confirmation when non-removable | Covered (`PrepareDriveDialog` token + `offline disk` strategy) |
| **External SSD / NVMe Enclosure** | Windows fixed-disk offline handling, high-capacity exFAT defaults, NVMe `nvme0n1p1` / `p1` naming | Covered (`wipe`/`prepare` `nvme` partition globbing & capacity checks) |
