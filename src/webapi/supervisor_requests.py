"""The online approval inbox bridge. The worker applies only authenticated decisions."""
import supervisor_requests as inbox

from .core import loosen, read, ui


@read
def supervisor_requests_get(ctx):
    return inbox.for_context(ctx).get()


@ui
def supervisor_pairing_create(ctx, name):
    return inbox.for_context(ctx).create_pair(name)


@loosen
def supervisor_pairing_save(ctx, name, invitation):
    action = inbox.for_context(ctx).prepare_pair(name, invitation)
    return ctx.guard.request([f"Pair with supervisor {name.strip()} for online approvals"], action)


@ui
def supervisor_request_send(ctx, ticket, comment):
    return inbox.for_context(ctx).send(ticket, comment)


@ui
def supervisor_request_decide(ctx, request_id, decision, note=""):
    return inbox.for_context(ctx).decide(request_id, decision, note)


@ui
def supervisor_request_resend(ctx, request_id, comment):
    return inbox.for_context(ctx).resend(request_id, comment)


@ui
def supervisor_requests_set_popups(ctx, requests, results):
    return inbox.for_context(ctx).set_popups(requests, results)


@read
def supervisor_requests_has_unread(ctx):
    return inbox.for_context(ctx).has_unread()


@read
def supervisor_requests_waiting(ctx):
    return inbox.for_context(ctx).waiting()


@ui
def supervisor_request_mark_read(ctx, direction, request_id):
    return inbox.for_context(ctx).mark_read(direction, request_id)


@ui
def supervisor_request_report_send(ctx, report_id):
    return inbox.for_context(ctx).send_report(report_id)


@ui
def supervisor_requests_auto_reports_set(ctx, automatic):
    return inbox.for_context(ctx).set_report_uploads(automatic)
