# Search and keyboard shortcuts

```mermaid
flowchart TD
    Any[Any page]
    Search[Search dialog with the actions and the sidebar pages]
    Ranked[Matching rows, with small typos allowed]
    Any -->|Ctrl+K or the Search button in the top line| Search
    Search -->|Type| Ranked
    Ranked -->|Enter on a page or a tab| Page[Open that page or tab]
    Ranked -->|Enter on a setting| Setting[Open the page at the setting's row and mark the row]
    Ranked -->|Enter on an item| Item[Open Blocking > Add on that item]
    Ranked -->|Enter on a group| Group[Open Blocking > Groups on that group]
    Ranked -->|Enter on a mode| Mode[Open that mode's Start panel on Modes]
    Ranked -->|Enter on an action| Action[Run the button's action, with the same challenge]
    Search -->|Esc or Ctrl+K| Any
    Any -->|Ctrl+N| Add[Blocking > Add]
    Any -->|Ctrl+F| Box[The page's search box, or the Search dialog on pages without a box]
    Any -->|Ctrl+1 to Ctrl+9| Nav[The sidebar page with that number]
    Any -->|? outside a text box| List[Keyboard shortcuts: everywhere, on this page, in text boxes]
```

Shortcuts are off while another dialog is open, and Ctrl+K does not change that dialog.
