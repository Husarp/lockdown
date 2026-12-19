# Complete the challenge yourself

```mermaid
flowchart TD
    Standard["Standard Anti-Bypass"]
    SelfOnly["Challenge-only protection"]
    Pending["Challenge awaiting answers"]
    Restart["Dialog reloads the challenge"]
    Wait["Waiting for the edit window"]
    Edit["Edit window open"]
    Failed["Change failed. Show the error"]

    Standard -->|"Save the option with Ask a challenge on and confirm"| SelfOnly
    Standard -->|"Save with Ask a challenge off"| Standard
    SelfOnly -->|"Request a protected change while locked"| Pending
    SelfOnly -->|"Request a change outside allowed hours"| SelfOnly
    Pending -->|"Submit a supervisor, recovery or incorrect answer"| Pending
    Pending -->|"Submit after the challenge requirements changed"| Restart
    Restart -->|"Updated challenge is available"| Pending
    Restart -->|"Updated hours or wait prevent editing"| SelfOnly
    Pending -->|"Cancel or let the request expire"| SelfOnly
    Pending -->|"Complete every step with a wait configured"| Wait
    Wait -->|"Wait ends"| Edit
    Pending -->|"Complete every step without a wait"| Edit
    Edit -->|"Requested change succeeds with both settings on"| Edit
    Edit -->|"Switch off either setting"| Standard
    Edit -->|"Lock now or let the edit window expire"| SelfOnly
    Edit -->|"The requested change fails to save"| Failed
    Failed -->|"Retry within the edit window"| Edit
    Failed -->|"Retry after the window expires"| SelfOnly
```

Enabling the option while the challenge is on closes any existing edit window.
A fresh emergency unlock for an app or site follows the same challenge flow and
still spends one emergency use. A quick undo of a Protection change uses the
standard edit flow while challenge-only protection is active.
