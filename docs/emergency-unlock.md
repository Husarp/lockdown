# Emergency unlock

Choose a duration and confirm to spend one use of that duration. The unlock lifts personal app and site blocks from items, groups, categories and modes, including permanent rules. Protection lists, blocked words and browser safety settings still apply.

```mermaid
flowchart TD
    A[Choose duration and confirm] --> B[Check emergency setting and remaining uses]
    B -->|Use available| C[Record one use with its expiry]
    B -->|Unavailable| D[Show error and keep blocks in force]
    C --> E[Lift personal blocks and silence blocking alerts]
    E --> F[Expiry]
    F --> G[Apply current rules and any other active pauses or unlocks]
```

Screen Time still records activity. Time limits, scheduled allowances and opening limits exclude the unlocked interval. Reminders, bedtime and breaks follow their usual settings. Older targeted unlocks and their optional bedtime or break alert pauses keep their own expiry times.
