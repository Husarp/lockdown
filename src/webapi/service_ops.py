"""The tray app's own writes that are not Api methods, by name: each runs in the service and checks its values.
Reason: only the service writes config.db. The tray app sends these writes, and the page cannot call them.
Defines: OPERATIONS."""
from . import (approval_service, backup_service, draft_service, inbox_service, protection, resident_ops, uninstall_service,
               usage_service)

OPERATIONS = {
    "approval_decision": approval_service.decide,       # a supervisor's decision (approval_worker.py _decision)
    # the approvals worker's writes to config.db.approvals (approval_worker.py RelayWorker, the tray app's Inbox)
    "approvals_open": inbox_service.open_inbox,         # supervisor_requests.Inbox(): the file is missing or behind
    "approval_incoming": inbox_service.incoming,        # Inbox._receive: a request found on the approval server
    "approval_delivered": inbox_service.delivered,      # Inbox._deliver: a request or decision published there
    "approvals_maintain": inbox_service.maintain,       # Inbox._maintain: expiry and the 7-day history cleanup
    "approval_report": inbox_service.report,            # Inbox._record: a relay error or an application fault
    "approval_report_next": inbox_service.report_next,  # Inbox._flush: the next error report to send
    "approval_report_sent": inbox_service.report_sent,  # Inbox._flush: an error report sent
    "backup_import": backup_service.restore,            # Import (webapi/settings.py backup_import_apply)
    "draft_apply": draft_service.apply,                 # Save, or an edit with Auto-save on (webapi/draft.py WebDraft)
    "draft_block_now": draft_service.block_now,         # Block now (gui/draft.py Draft.block_now)
    "draft_autosave": draft_service.set_autosave,       # Auto-save on or off (gui/draft.py Draft.autosave)
    "protection_connect_apply": protection.connect_apply,   # Connect a list (webapi/protection.py protection_connect)
    # the tray app's workers and its own Api methods (service_writes.write, service_methods.service_call)
    "applog_record": resident_ops.applog_record,        # applog.record
    "applog_started": resident_ops.applog_started,      # applog.process_started
    "applog_stopped": resident_ops.applog_stopped,      # applog.process_stopped
    "agent_exited": resident_ops.agent_exited,          # agent.py: tray Exit, opened again, started
    "notification_recorded": resident_ops.notification_recorded,   # resident/notices.py Notices.record
    "digest_shown": resident_ops.digest_shown,          # resident/workers.py: the weekly summary
    "reminder_logged": resident_ops.reminder_logged,    # reminders.py ReminderEngine: the reminder log
    "alerts_saved": resident_ops.alerts_saved,          # resident/workers.py: "last notified" times
    "retention_run": resident_ops.retention_run,        # retention.py RetentionThread
    "bedtime_emergency": resident_ops.bedtime_emergency,  # reminders.py ReminderEngine: Emergency at bedtime
    "icons_download": resident_ops.icons_download,      # webapi/settings.py set_icons_download
    "lockdown_on": resident_ops.lockdown_on,            # webapi/shell.py antibypass_switch_on
    "pause_end": resident_ops.pause_end,                # webapi/shell.py pause_resume
    "update_tried": resident_ops.update_tried,          # resident/workers.py: an update check started
    "update_checked": resident_ops.update_checked,      # resident/workers.py, resident/update_flow.py
    "update_snoozed": resident_ops.update_snoozed,      # resident/workers.py: Remind me later
    "update_said": resident_ops.update_said,            # resident/workers.py, resident/update_flow.py
    "categories_seed": resident_ops.categories_seed,    # resident/workers.py: the built-in category lists
    "games_seed": resident_ops.games_seed,              # resident/catalog.py: installed games into Games
    "database_migrate": resident_ops.database_migrate,  # db.py Database: the tray app found config.db behind
    "usage_flush": usage_service.usage_flush,           # monitor/usage.py UsageTracker.flush
    "uninstall_challenge": uninstall_service.uninstall_challenge,   # resident/challenge_cli.py exit_code
    "uninstall_passed": uninstall_service.uninstall_passed,         # resident/challenge_cli.py exit_code
}
