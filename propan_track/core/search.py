"""Pure Python search query and URL builder."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote_plus

from propan_track.core.models import TrackSnapshot, comparison_key

GOOGLE_SEARCH_BASE_URL = "https://www.google.com/search?q="


def build_search_query(snapshot: Optional[TrackSnapshot]) -> str:
    """Build base search query from available artists followed by title."""
    if snapshot is None:
        return ""
    title = snapshot.title_display
    artists = snapshot.display_artists
    names = ", ".join(artists)
    if not title or not names:
        return title or names
    folded = comparison_key(title)
    first, *others = map(comparison_key, artists)
    if re.match(re.escape(first) + r"(?!\w)", folded):
        rest = folded[len(first):]
        if all(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", rest) for name in others):
            return title
    return f"{names} {title}"


def build_search_url(query: str) -> Optional[str]:
    """Encode query into a Google search URL, or return None if query is empty."""
    cleaned = query.strip()
    if not cleaned:
        return None
    return f"{GOOGLE_SEARCH_BASE_URL}{quote_plus(cleaned)}"


def copy_formats(track: TrackSnapshot) -> dict[str, str]:
    url = track.http_source_uri
    if not track.has_usable_metadata or not url:
        return {}
    return {
        "text_with_link": f"{track.combined_display}\n{url}",
        "copy_link": url,
    }
