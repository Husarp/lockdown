# Desktop notification history

Open **Notifications → History** to revisit the latest 100 notices on this device. The newest notice appears first with its local date and time. History survives restarting Lockdown and stays out of Settings backups.

```mermaid
flowchart TD
    A[Lockdown notice] --> B{Allowed by mute and batching?}
    B -->|Yes| C[Submit Windows notification, corner card, or both]
    B -->|No| D[Skip]
    R[Deliver a reminder popup or its Windows fallback] --> E
    C --> E[Store the time and text once in the local database]
    E --> F[Keep the latest 100 entries]
    F --> G[Notifications → History]
```

The online supervisor inbox is still a design prototype. It requires a separate implementation before supervisors can receive or approve requests online.
