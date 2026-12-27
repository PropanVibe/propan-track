"""Logical pixels for Track's widgets. Native chrome and PNG have their own metrics."""

COMPACT = 6
RELATED = 12
GROUP = 18
INSET = 24
WINDOW_MIN_WIDTH = 440
WINDOW_MIN_HEIGHT = 400
CARD_SHARE = .85  # Centered content in both the window and the PNG.

ICON_GAP = COMPACT
ACTION_GAP = RELATED
FIELD_GAP = COMPACT
FOOTER_GAP = GROUP
ACTION_WIDTH = 540  # Baseline cap for the pair, scaled up with the system font.
ACTION_HEIGHT = 48  # Whole button including GTK padding, expandable for wrapped labels.

# The viewport contributes part of the gap above the fixed actions.
PAGE_PADDING = RELATED
PAGE_LIMIT = 220  # Preferred height for GTK measurement only.
DIALOG_WIDTH = 440
