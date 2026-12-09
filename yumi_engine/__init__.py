"""YUMI Py engine: the non-UI code of yumi_gui.py, split into modules.

Import order (each module only imports from the ones before it):
  errlog    Records errors the code deliberately ignores (errors.log).
  wineject  Windows: safely remove the USB device behind a drive letter.
  core      Core: imports, paths, settings, platform and subprocess helpers, distro catalog, HTTPS.
  theme     Fonts, UI scaling and the color theme.
  winraw    Windows raw disk I/O (handles, IOCTLs, volume lock/dismount).
  drives    Drive detection, status, mount helpers and Ventoy version checks.
  imaging   Backup / restore / clone (raw drive imaging).
  jobs      Install, prepare and wipe job runners.
  testboot  Test boot (QEMU).
"""
