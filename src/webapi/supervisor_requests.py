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
    return ctx.guard.request([f"Pair with supervisor {name.strip()} for online approvals"], action,
                             protect_challenge=True)


@ui
def supervisor_request_send(ctx, ticket, comment):
    return inbox.for_context(ctx).send(ticket, comment)


@ui
def supervisor_request_decide(ctx, request_id, decision):
    return inbox.for_context(ctx).decide(request_id, decision)


@ui
def supervisor_request_resend(ctx, request_id, comment):
    return inbox.for_context(ctx).resend(request_id, comment)


@ui
def supervisor_requests_set_popups(ctx, requests, results):
    return inbox.for_context(ctx).set_popups(requests, results)
