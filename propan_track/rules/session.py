"""Bounded publication of the latest selected card, independent of motion."""

from collections import deque

from propan_track.core.models import PlaybackState, display_text

SESSION_MS = 120
PARTIAL_START_MS = 420


class SessionPublication:
    """Own only a deadline and an incomplete-start key, never another card copy.

    The controller owns live/held cards; the presenter owns the displayed card.
    Updates during a wait are sampled from the controller at the fixed deadline.
    """

    def __init__(self):
        self.cancel()

    def cancel(self):
        self.deadline = None
        self.opening = None

    def delay(self, shown, latest, now, *, active=True):
        """Milliseconds until publication; zero means publish now.

        Explicit hold, selection locks and unmapped presentation bypass waiting.
        A different first title supersedes an incomplete start immediately.
        Repeated events never extend a deadline.
        """
        if not active or shown is None or shown.held or latest.held:
            self.cancel()
            return 0
        first = not shown.usable and latest.usable
        key = latest.track.source_id, latest.track.title
        if self.deadline is not None:
            if not first or self.opening == key:
                return max(0, self.deadline - now)
            if (self.opening is not None and latest.status == PlaybackState.STOPPED
                    and not latest.track.artists):
                self.opening = key
                return max(0, self.deadline - now)
            self.cancel()
        if first and latest.status == PlaybackState.STOPPED and not latest.track.artists:
            self.opening = key
            self.deadline = now + PARTIAL_START_MS
        elif not first and (latest.artwork_pending or not latest.usable or latest.status != shown.status
                            or (shown.artwork is not None and latest.artwork is None
                                and shown.track.source_id == latest.track.source_id)):
            self.deadline = now + SESSION_MS
        return max(0, self.deadline - now) if self.deadline is not None else 0


def presentation_key(card, *, decorated=True, artwork_visible=True):
    """Data that changes the visible card. Invisible refinements can bind now."""
    t = card.track
    text = t.display_lines if card.usable else ()
    return (text, display_text(t.source_name), card.status, card.held, card.edited,
            card.artwork if card.usable and artwork_visible else None, card.tone if decorated else None)


class PresentedFrames:
    """A bounded native frame pipeline, not a media history.

    Rendering is not presentation. The native adapter supplies the actual
    snapshot's frame number and completed presentation timestamps. Keep only
    immutable references needed to resolve an input during that pipeline.
    """

    def __init__(self):
        self.reset(None)

    def reset(self, card):
        self.visible = card
        self.frame = None
        self.time = 0
        self.frames = deque(maxlen=8)

    def painted(self, frame, card):
        if self.frames and self.frames[-1][0] == frame:
            self.frames.pop()
        self.frames.append((frame, card))

    def confirm(self, completed):
        for frame, card in self.frames:
            timestamp = completed.get(frame, 0)
            if timestamp > self.time:
                self.visible, self.frame, self.time = card, frame, timestamp

        # Completed timings are final. Keep the visible snapshot and all
        # frames still waiting for presentation, including gaps in feedback.
        while self.frames and self.frames[0][0] in completed:
            self.frames.popleft()

    def equivalent(self, card, *, decorated=True, artwork_visible=True):
        options = dict(decorated=decorated, artwork_visible=artwork_visible)
        return (self.visible is not None
                and presentation_key(self.visible, **options) == presentation_key(card, **options))
