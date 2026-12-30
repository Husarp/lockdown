"""The approvals inbox's writes sent by the tray app's worker (approval_worker.py RelayWorker) and made by the
service.
Reason: only the service writes config.db.approvals. The tray app polls the approval server and sends the results.
Defines: open_inbox(), incoming(), delivered(), maintain(), report(), report_next(), report_sent()."""


def _inbox(ctx):
    import supervisor_requests
    return supervisor_requests.for_context(ctx)


def open_inbox(ctx):
    """approvals_open: the approvals file made and brought up to date (the tray app found it missing or behind)."""
    _inbox(ctx)
    return True


def incoming(ctx, pair_id, message):
    """approval_incoming: a request found on the approval server -> Inbox.store_request's answer."""
    return _inbox(ctx).store_request(pair_id, message)


def delivered(ctx, direction, pair_id, request_id):
    """approval_delivered: a request or decision the tray app published."""
    _inbox(ctx).clear_delivery(direction, pair_id, request_id)
    return True


def maintain(ctx):
    """approvals_maintain: expiry and the 7-day history cleanup -> anything changed."""
    return _inbox(ctx).maintain_rows()


def report(ctx, operation, category, status, can_send):
    """approval_report: a relay error or an application fault for the error reports -> a new report was added."""
    return _inbox(ctx).record_report(operation, category, status, can_send)


def report_next(ctx, pairs, application):
    """approval_report_next: the next queued error report to send -> its fields, or None."""
    return _inbox(ctx).next_report(pairs, application)


def report_sent(ctx, report_id):
    """approval_report_sent: an error report the tray app sent."""
    _inbox(ctx).report_sent(report_id)
    return True
