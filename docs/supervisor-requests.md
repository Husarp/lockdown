# Online supervisor approvals

On the supervisor's Windows PC, open **Notifications → Requests → Create invitation**.
On the requester’s PC, choose **Use an invitation** in the same place. Keep the
invitation between the two PCs. The existing supervisor codes can be used
independently.

The challenge can offer **Send request** for Add time, app and site rule edits,
emergency unlock settings, and turning off an unprotected challenge.
The action is fixed before the comment window opens. Online approval only
authorizes that action and opens no general edit window.
On an unpaired PC, **Send request** opens setup and links directly to the
invitation. Supervisor codes use a separate pairing.

```mermaid
flowchart TD
    Challenge["Challenge for a particular action"]
    Pair["Online supervisor setup"]
    Composer["Review the fixed change and add an optional comment"]
    Outbox["Saved in local outbox"]
    Inbox["Pending in the supervisor inbox"]
    Decision["Encrypted, signed decision"]
    Rejected["Declined in requester history"]
    Expired["Approved too late in requester history"]
    Stale["Original action changed or could not be applied"]
    Applied["The exact action is applied once"]

    Challenge -->|"Send request on a paired PC"| Composer
    Challenge -->|"Send request before online pairing"| Pair
    Pair -->|"Use the supervisor's invitation and reopen the edit"| Challenge
    Composer -->|"Cancel"| Challenge
    Composer -->|"Send and save locally"| Outbox
    Outbox -->|"Relay offline"| Outbox
    Outbox -->|"Relay delivers while request is live"| Inbox
    Inbox -->|"Approve or decline"| Decision
    Decision -->|"Decline"| Rejected
    Decision -->|"Approval processed after deadline"| Expired
    Decision -->|"Approval received before deadline and original change still valid"| Applied
    Decision -->|"The target or original saved settings changed"| Stale
    Expired -->|"Send again"| Composer
    Stale -->|"Open the original setting and start again"| Challenge
```

Requests expire after two hours or at the original daily limit reset, whichever
comes first. Lockdown checks the limit period again just before adding time.
The relay carries encrypted messages. The requester verifies the supervisor's
signature and claims the local operation before applying it. If a crash interrupts
application, history asks the owner to check the current rule before retrying.

Requests and decisions are kept locally for seven days. Windows popups are on
by default while Lockdown is open or in the tray. The popup's **View request**
button opens the matching item. Unread dots stay visible until you open the
item, even if Windows popups are turned off.
