from __future__ import annotations


def show_alert(title: str, message: str) -> bool:
    """Show a Windows toast, returning False if toast support is unavailable."""
    try:
        from winotify import Notification

        Notification(
            app_id="LibreAlarm",
            title=title,
            msg=message,
            duration="short",
        ).show()
        return True
    except Exception:
        return False
