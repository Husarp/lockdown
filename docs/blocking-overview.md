# Blocking Overview rules

```mermaid
flowchart TD
    load[Overview data loaded] -->|Row has rules| show[Show every rule chip in the row]
    load -->|Row has no rules or is disabled| plain[Show the row without chips]
    show -->|Three or more chips and room beside the name| wide[Give Rules more horizontal room]
    show -->|One or two chips and room beside the name| standard[Keep the standard column widths]
    show -->|Narrow window| below[Place Rules beneath the name and status]
    wide -->|Chips exceed the available width| wrap[Wrap chips and grow the row]
    standard -->|Chips exceed the available width| wrap
    below -->|Chips exceed the available width| wrap
    wrap -->|Window resized or rules refreshed| show
    show -->|Member selected| member[Open the member's blockers]
    show -->|Edit selected in the row menu| edit[Open the item or group editor]
```
