# What's new after a Windows update

The installer stages the installed version marker with the program. A forward update sets it, and setup restores the previous marker if it rolls back. The first visible window claims the notice once. The notes stay available under About and come from the bundled changelog.

```mermaid
flowchart TD
    A[Setup installs Lockdown] --> B{Newer than the previous installation?}
    B -->|No| C[Open Lockdown quietly]
    B -->|Yes| D[First visible window claims the notice]
    D --> E{Newer update already offered?}
    E -->|Yes| F[Show the update offer]
    E -->|No| G[Show What's new for 15 seconds]
    G -->|Open| H[Read recent release notes]
    G -->|Dismiss, close, or timeout| I[Hide notice]
    G -->|Newer update offered| F
    J[About] --> H
```
