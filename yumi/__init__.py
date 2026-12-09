"""Modular YUMI Py application package.

Organizes configuration, services, UI widgets/dialogs/tabs/controllers,
and application entrypoint while delegating core disk/imaging/install logic
to ``yumi_engine``.
"""

from yumi.config.paths import APP_VERSION

__all__ = ["APP_VERSION"]
