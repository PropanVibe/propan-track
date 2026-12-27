"""Shortcut edit intent, successful reads and commit outcomes, without GTK."""

from dataclasses import dataclass
from enum import Enum, auto


class Reason(Enum):
    RECORD = auto()
    RELEASE = auto()
    ADD_MODIFIER = auto()
    AMBIGUOUS = auto()
    DENIED = auto()
    DISABLE = auto()
    STALE = auto()
    UNAVAILABLE = auto()
    CHANGED = auto()
    CONFLICT = auto()
    INCOMPLETE = auto()
    LAYOUT = auto()
    FAILED = auto()
    UNCERTAIN = auto()
    RESERVED = auto()
    INVALID = auto()
    LAUNCHER = auto()
    GNOME_ONLY = auto()
    OWNERSHIP = auto()
    EXTERNAL = auto()
    WRITE_LOCKED = auto()
    OPEN_SETTINGS = auto()


class ShortcutError(Exception):
    def __init__(self, reason, context=""):
        self.reason, self.context = reason, context
        super().__init__(reason.name)


@dataclass(frozen=True)
class Status:
    binding: str = ""
    problem: Reason | None = None
    listed: bool = False

    @property
    def record_key(self):
        # Launcher availability can recover without changing the saved record.
        owner = self.problem if self.problem in (Reason.OWNERSHIP, Reason.EXTERNAL) else None
        return self.binding, self.listed, owner


@dataclass(frozen=True)
class Conflict:
    binding: str
    source: str
    owner: str


class DraftKind(Enum):
    UNCHANGED = auto()
    REPLACEMENT = auto()
    DISABLE = auto()
    INVALID = auto()


@dataclass(frozen=True)
class Draft:
    kind: DraftKind = DraftKind.UNCHANGED
    binding: str = ""
    reason: Reason = Reason.RECORD


@dataclass(frozen=True)
class Verdict:
    reason: Reason = Reason.RECORD
    allowed: bool = False
    warning: bool = False
    context: str = ""


class ShortcutEdit:
    """Native adapter supplies bounded reads, key validation, scans and writes.

    A failed read is unknown state, never a successful external-change snapshot.
    Only this use case owns original/current records, intent and stale/rollback
    state. Physical release and compositor permission stay in the native UI.
    """

    def __init__(self):
        self.original = self.current = None
        self.draft = Draft()
        self.unknown = None
        self.stale = self.locked = False
        self._validation = None

    def replace(self, binding):
        self.draft = Draft(DraftKind.REPLACEMENT, binding)
        self.invalidate()

    def invalid(self, reason, *, preserve=False):
        self.draft = Draft(DraftKind.INVALID, self.draft.binding if preserve else "", reason)
        self.invalidate()

    def disable(self):
        if self.can_disable:
            self.draft = Draft(DraftKind.DISABLE)
            self.invalidate()

    def invalidate(self):
        self._validation = None

    @property
    def can_disable(self):
        return bool(self.current and self.can_remove(self.current) and not self.unknown
                    and not self.locked and not self.stale and self.draft.kind != DraftKind.DISABLE)

    def check(self, adapter, watch=None, *, force=False):
        if force:
            self.invalidate()
        try:
            current = adapter.read(watch)
        except (ShortcutError, OSError) as error:
            self.unknown = error.reason if isinstance(error, ShortcutError) else Reason.INCOMPLETE
            self.invalidate()
            return Verdict(self.unknown, warning=True,
                           context=error.context if isinstance(error, ShortcutError) else "")
        self.unknown = None
        self.current = current
        if self.original is None:
            self.original = current
            if self.draft.kind == DraftKind.UNCHANGED:
                self.draft = Draft(binding=current.binding)
        self.stale |= current.record_key != self.original.record_key
        if self.stale:
            return Verdict(Reason.STALE, warning=True)
        if self.locked:
            return Verdict(Reason.UNCERTAIN, warning=True)
        draft = self.draft
        if current.problem and (draft.kind != DraftKind.DISABLE or not self.can_remove(current)):
            return Verdict(current.problem, warning=True)
        if draft.kind == DraftKind.INVALID:
            return Verdict(draft.reason, warning=True)
        if draft.kind == DraftKind.DISABLE:
            return Verdict(Reason.DISABLE, allowed=self.can_remove(current))
        if not draft.binding:
            return Verdict()
        # Release/focus notifications often repeat the same check. Settings and
        # keymap notifications invalidate it; Apply always scans authoritatively.
        if self._validation is None:
            try:
                adapter.validate(draft.binding)
                conflict = adapter.scan(draft.binding, watch)
                self._validation = (Verdict(Reason.CONFLICT, warning=True, context=conflict.owner)
                                    if conflict else Verdict())
            except ShortcutError as error:
                self._validation = Verdict(error.reason, warning=True, context=error.context)
        verdict = self._validation
        if verdict.warning:
            return verdict
        allowed = (draft.kind == DraftKind.REPLACEMENT
                   and adapter.normalize(draft.binding) != adapter.normalize(current.binding))
        return Verdict(allowed=allowed)

    @staticmethod
    def can_remove(current):
        return current.listed and current.problem in (None, Reason.LAUNCHER, Reason.UNAVAILABLE)

    def commit(self, adapter, watch=None):
        verdict = self.check(adapter, watch, force=True)
        if not verdict.allowed:
            return False, verdict
        try:
            # Adapter retains ownership checks, authoritative validation, fresh
            # write verification and rollback. No write occurs on preview/cancel.
            adapter.change(self.current, self.draft.binding)
        except ShortcutError as error:
            self.locked |= error.reason == Reason.UNCERTAIN
            self.stale |= error.reason == Reason.CHANGED
            retry = self.check(adapter, watch, force=True)
            return False, Verdict(error.reason, allowed=retry.allowed, warning=True, context=error.context)
        return True, verdict
