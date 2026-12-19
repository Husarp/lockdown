# Desktop notification history

Open **Notifications → History** to revisit the latest 100 notices on this device. The newest notice appears first with its local date and time. History survives restarting Lockdown and stays out of Settings backups.

```mermaid
flowchart TD
    A[Lockdown notice] --> B{Allowed by mute and batching?}
    B -->|Yes| C[Submit Windows notification, corner card, or both]
    B -->|No| D[Skip]
    R[Deliver a reminder popup or its Windows fallback] --> E
    C --> E[Store the time and text once in the local database]
    C -->|Corner card| H[Place the rounded card in the Windows desktop corner]
    R -->|Reminder popup| H
    E --> F[Keep the latest 100 entries]
    F --> G[Notifications → History]
```

The corner window waits for WebView2 to measure the cards before showing. Windows clips its visible and clickable area to the rounded cards and the scrollbar when the stack needs one. The desktop stays visible around the cards and in the gaps. The window leaves focus with the current app and has no taskbar button.

The online supervisor inbox is still a design prototype. It requires a separate implementation before supervisors can receive or approve requests online.
