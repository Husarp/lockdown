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
    load -->|Row boxes, Ctrl or Shift selection, or Select all| picked[Show the batch bar with the count in the list's heading]
    picked -->|Escape, a row without Ctrl or Shift, or Clear the selection| load
    picked -->|Disable, Enable, Move to group or Remove| batch[Save 1 draft edit for all picked rows]
    batch -->|Autosave off| pending[Keep the batch in the unsaved draft]
    batch -->|Anti-Bypass locked and the batch loosens a block| challenge[Show 1 challenge with all changes]
    challenge -->|Cancel| picked
    challenge -->|Challenge completed| applied[Apply the batch and show the notice]
    batch -->|No challenge needed| applied
    applied -->|List reloaded| load
```
