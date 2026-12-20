# Opening the main Windows window

```mermaid
flowchart TD
    Waiting["Main page loading, window hidden"]
    Hidden["Main window hidden"]
    Maximized["Main window maximized"]
    Normal["Main window at its normal size"]
    Minimized["Main window minimized"]
    Retry["Restart the agent or show its startup error"]

    Waiting -->|"Page ready with an open pending"| Maximized
    Waiting -->|"Page ready with no open pending"| Hidden
    Waiting -->|"Page startup timed out"| Retry
    Hidden -->|"Open from tray, shortcut or notification"| Maximized
    Maximized -->|"Restore Down in the title bar"| Normal
    Normal -->|"Maximize in the title bar"| Maximized
    Maximized -->|"Minimize"| Minimized
    Normal -->|"Minimize"| Minimized
    Minimized -->|"Taskbar restore or app Open"| Maximized
    Maximized -->|"Close"| Hidden
    Normal -->|"Close"| Hidden
```

Reopening the main window maximizes it to the monitor’s work area, with the
title bar and taskbar accessible. Restore Down works while the window is open.
