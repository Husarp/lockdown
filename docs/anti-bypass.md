# Protect the challenge

```mermaid
flowchart TD
    Standard["Standard Anti-Bypass"]
    SelfOnly["Challenge protected from supervisor codes"]
    Pending["Challenge awaiting answers"]
    Restart["Dialog reloads the challenge"]
    Wait["Waiting for the edit window"]
    Edit["Edit window open"]
    Applied["Requested change applied"]
    Failed["Change failed. Show the error"]

    Standard -->|"Save Protect the challenge with Ask a challenge on and confirm"| SelfOnly
    Standard -->|"Save with Ask a challenge off"| Standard
    SelfOnly -->|"Request a change that turns off or replaces the challenge"| Pending
    SelfOnly -->|"Request an ordinary change while locked"| Pending
    SelfOnly -->|"Request a change outside allowed hours"| SelfOnly
    Pending -->|"Submit a supervisor code for a protected change or give an incorrect answer"| Pending
    Pending -->|"Supervisor code for one ordinary change"| Applied
    Pending -->|"Supervisor code for Unlock to edit"| Edit
    Pending -->|"Submit after the challenge requirements changed"| Restart
    Restart -->|"Updated challenge is available"| Pending
    Restart -->|"Updated hours or wait prevent editing"| SelfOnly
    Pending -->|"Cancel or let the request expire"| SelfOnly
    Pending -->|"Complete the challenge or use a recovery code with a wait"| Wait
    Wait -->|"Wait ends"| Edit
    Pending -->|"Complete the challenge or use a recovery code without a wait"| Edit
    Pending -->|"Paired supervisor approves the exact online request"| Applied
    Edit -->|"Requested change succeeds with both settings on"| Edit
    Edit -->|"Switch off either setting after a personal challenge or recovery code"| Standard
    Edit -->|"Try to switch off either setting with a supervisor edit window"| Pending
    Edit -->|"Lock now or let the edit window expire"| SelfOnly
    Edit -->|"The requested change fails to save"| Failed
    Failed -->|"Retry within the edit window"| Edit
    Failed -->|"Retry after the window expires"| SelfOnly
```

Enabling the option while the challenge is on closes any existing edit window.
A supervisor code can still approve ordinary changes or open an edit window.
Turning protection or the challenge off requires completing the challenge,
using a recovery code, or getting approval of that specific online request.
