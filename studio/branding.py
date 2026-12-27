"""The app's display name and its fixed internal IDs: the only place they are written.

``APP_NAME`` is what people see (window title, dialogs, the shortcut) and may
change; shortcuts pinned to the taskbar must then be made again (their identity
is the name, see below). ``APP_ID`` names everything that must stay the same when
the display name changes: the single-instance lock, the environment variables and
the working folder. Changing it is a breaking change (.env lines, the working
folder).
"""

APP_NAME = "Migaki"
APP_DESCRIPTION = "Video processing queue"

APP_ID = "studio"
# Windows AppUserModelID: groups the windows and pinned shortcuts on the taskbar. Windows
# shows it as the sender of the notifications (without a Start menu shortcut), so it is the
# display name.
APP_USER_MODEL_ID = APP_NAME
# Prefix of the app's environment variables, e.g. STUDIO_HOME.
ENV_PREFIX = APP_ID.upper() + "_"


def env_name(name: str) -> str:
    """The full name of one of the app's environment variables."""
    return ENV_PREFIX + name
