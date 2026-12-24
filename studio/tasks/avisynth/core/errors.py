"""Exceptions shared by the core."""


class JobError(Exception):
    """A problem the user can fix (bad setting, missing file, tool failure...)."""


class Canceled(Exception):
    """The job was canceled by the user."""
