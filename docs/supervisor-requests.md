# Online supervisor approvals

On the supervisor's Windows PC, open **Requests → Create invitation**.
On the requester’s PC, choose **Use an invitation** in the same place. Keep the
invitation between the two PCs. The existing supervisor codes can be used
independently.

The challenge can offer **Send request** for Add time, app and site rule edits,
emergency unlock settings, Pause my blocks, stopping a locked mode, and
changing or switching off the challenge. A supervisor can approve those exact changes even when Protect the
challenge is on. A pause of a fixed duration starts when approval arrives. A
rest-of-day pause ends at the original reset time.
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
    Ended["Expired in both histories"]
    Rejected["Declined in requester history"]
    Expired["Approved too late in requester history"]
    Old["Marked in red after 3 hours"]
    Stale["Original action changed or could not be applied"]
    Applied["The exact action is applied once"]

    Challenge -->|"Send request on a paired PC"| Composer
    Challenge -->|"Send request before online pairing"| Pair
    Pair -->|"Use the supervisor's invitation and reopen the edit"| Challenge
    Composer -->|"Cancel"| Challenge
    Composer -->|"Send and save locally"| Outbox
    Outbox -->|"Relay offline"| Outbox
    Outbox -->|"Relay delivers"| Inbox
    Inbox -->|"No answer for 3 hours"| Old
    Inbox -->|"Temporary: the day, limit or mode it was for has ended"| Ended
    Ended -->|"Send again"| Composer
    Old -->|"Approve or decline"| Decision
    Old -->|"Requester sends it again; it replaces the old one"| Composer
    Inbox -->|"Approve or decline"| Decision
    Decision -->|"Decline"| Rejected
    Decision -->|"Approval processed after the original daily limit reset"| Expired
    Decision -->|"Original change still valid"| Applied
    Decision -->|"The target or original saved settings changed"| Stale
    Expired -->|"Send again"| Composer
    Stale -->|"Open the original setting and start again"| Challenge
```

A request that changes a rule or a setting never expires: app and site rules
(also how much time is allowed), categories, protection, blocked words, modes,
reminders, the challenge, switching it or Lockdown off, the Minimize interval and
emergency unlock settings. Only a request for something temporary expires, on both
PCs, when that ends:

| Request | Expires |
| --- | --- |
| Add time | when the daily limit resets |
| Pause my blocks, silence notifications | at the next reset time after it was asked |
| Start a fresh limit day now | when the current limit day ends |
| Stop a locked mode, or start another one over it | when that mode or schedule ends |

After three hours a waiting request is marked in red with its age, and the
requester can send it again; the new request replaces the old one on both PCs. An
expired request can be sent again too, while what it asks for still makes sense.
An approval that arrives after the end is not applied: the requester sees
"Approved too late". Lockdown checks the limit period again just before adding time. Versions up to
0.100.1 still expire requests after two hours on their own side.
The relay carries encrypted messages. The requester verifies the supervisor's
signature and claims the local operation before applying it. If a crash interrupts
application, history asks the owner to check the current rule before retrying.

Answered requests and decisions are kept locally for seven days. Pop-ups are on
by default while Lockdown is open or in the tray. They are Lockdown's own cards,
with a sound, because Windows silently holds its notifications back during Do not
disturb and full-screen apps. The card of an incoming request has **Approve**,
**Decline** and **Comment** (it opens the request in Lockdown; **View request** on
pairs without reply notes). It stays until it is answered, opened or closed with ✕,
and is shown once more after a restart if the request still waits. The card of a
decision stays until it is closed. If the card window does not work, a Windows
notification is used instead; it only opens the request, because Windows cuts long texts off. A new request also lights the taskbar button once.

While incoming requests wait, a bar above every page shows the oldest one with
**Approve**, **Decline** and **View request**. Unread dots stay visible until you open the
item, even if Windows popups are turned off.

## Relay errors and reports

Open **Requests** to see incoming requests at the top. Cloudflare pairings can
attach a reply note when approving or declining. Received decisions stay in
compact history rows, with any reply note inside the details.

Lockdown shows under **Requests** since when it cannot use the approval server
and displays the HTTP status when the server returned one. A lost connection is
shown after three failed tries in a row, or at once when a request or decision
waits to be sent. The message disappears with the first successful try. On the Cloudflare pilot,
**Send error report** queues the displayed error. The **Send error reports
automatically** switch is off by default. Turning it off cancels unsent automatic
reports. Reports you chose to send stay queued.

Reports contain the status or error category, operation, first occurrence time,
repeat count, a random report ID, and the Lockdown version. The relay can add
the request's country. Report contents exclude approval messages, invitations,
credentials, and device identifiers. Lockdown drops unsent reports after seven
days. The pilot stores received reports separately for 14 days. The operator
can inspect them in Cloudflare Durable Objects Data Studio.

Automatic reporting also queues allowlisted window startup, page, and worker
diagnostic codes on the same seven-day limit. Those reports are quiet and
available before a supervisor is paired. The operator can open the separate
`lockdown-app` object in **DiagnosticReports → Data Studio**.
