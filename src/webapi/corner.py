"""Api for the corner window (BLUEPRINT 3.8): the reminder popups and in-app notices.

The page only asks what is on screen and says what was pressed. Python decides: the card must really be up, the button
must be one of its buttons. Answering or dismissing a popup is free, as it always was (the Important switch locks the
reminder's settings, not the popup). `ctx.corner` is the agent's resident.corner.Corner."""
from . import core
from .core import ApiError
from .shell import get_theme

MAX_HEIGHT = 4000       # css px: more than any screen
MAX_KEY = 80
MAX_OUTLINES = 128


def _corner(ctx):
    corner = getattr(ctx, "corner", None)
    if corner is None:
        raise ApiError("There is no notice window here.")
    return corner


@core.ui
def corner_ready(ctx):
    """The page has loaded: the look and the cards that are up now (a push before this may have been missed)."""
    return {"look": get_theme(ctx), **_corner(ctx).ready()}


@core.ui
def corner_size(ctx, height, dpr=1, outlines=None, seq=None):
    """Resize the window and clip it to the card bounds in CSS pixels."""
    if outlines is None:
        outlines = []
    ok = (isinstance(height, (int, float)) and not isinstance(height, bool) and 0 <= height <= MAX_HEIGHT
          and isinstance(dpr, (int, float)) and not isinstance(dpr, bool) and 0.5 <= dpr <= 5)
    if not ok:
        raise ApiError("Bad request: a size is expected.")
    if seq is not None and (type(seq) is not int or seq < 0):
        raise ApiError("Bad request: a card revision is expected.")
    if not isinstance(outlines, list) or len(outlines) > MAX_OUTLINES:
        raise ApiError("Bad request: card outlines are expected.")
    for outline in outlines:
        if (not isinstance(outline, list) or len(outline) != 5
                or not all(type(edge) in (int, float) and -MAX_HEIGHT <= edge <= MAX_HEIGHT for edge in outline)):
            raise ApiError("Bad request: card outlines are expected.")
        left, top, right, bottom, radius = outline
        if not (0 <= left < right and top < bottom and 0 <= radius <= 100):
            raise ApiError("Bad request: card outlines are expected.")
    if _corner(ctx).page_size(float(height), float(dpr), outlines, seq) is False:
        raise ApiError("The corner window could not be placed.")


@core.ui
def corner_answer(ctx, key, action):
    """A button on a card (or its ✕ / the notice closing). The card is taken down first, then the answer is acted on.
    No challenge, even for an Important reminder; the engine alone decides what an answer does (strict break, max snooze)."""
    if not (isinstance(key, str) and isinstance(action, str) and 0 < len(key) <= MAX_KEY and 0 < len(action) <= MAX_KEY):
        raise ApiError("Bad request: text expected.")
    try:
        reply = _corner(ctx).answer(key, action)
    except ValueError as error:
        raise ApiError(str(error))
    return reply if reply is not None else {"done": True}
