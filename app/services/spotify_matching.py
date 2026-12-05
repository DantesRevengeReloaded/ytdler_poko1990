from __future__ import annotations

import re
from typing import Dict, List, Literal, Optional

SpotifyMirrorKind = Literal["audio", "video"]

_PENALTY_KEYWORDS = (
    "cover",
    "live",
    "remix",
    "1 hour",
    "10 hours",
    "slowed",
    "reverb",
    "karaoke",
    "instrumental",
    "nightcore",
)


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-zA-Z0-9\u0370-\u03ff\u1f00-\u1fff]+", (text or "").lower())
        if len(tok) > 1
    }


def score_youtube_candidate(
    entry: Dict,
    target_title: str,
    target_artist: str,
    kind: SpotifyMirrorKind = "audio",
) -> float:
    """Score a YouTube search candidate by title/artist match, official signals, and duration sanity."""
    cand_title = (entry.get("title") or "").lower()
    cand_channel = (entry.get("channel") or entry.get("uploader") or "").lower()
    combined_cand = f"{cand_title} {cand_channel}"

    title_tokens = _tokenize(target_title)
    artist_tokens = _tokenize(target_artist)
    cand_tokens = _tokenize(combined_cand)

    score = 0.0
    if title_tokens:
        score += 4.0 * (len(title_tokens & cand_tokens) / len(title_tokens))
    if artist_tokens:
        score += 2.5 * (len(artist_tokens & cand_tokens) / len(artist_tokens))

    if kind == "audio":
        if "official audio" in cand_title or "topic" in cand_channel:
            score += 1.5
        elif "lyrics" in cand_title or "audio" in cand_title:
            score += 0.6
    else:
        if "official video" in cand_title or "official music video" in cand_title:
            score += 1.5

    target_lower = f"{target_title} {target_artist}".lower()
    for bad in _PENALTY_KEYWORDS:
        if bad in cand_title and bad not in target_lower:
            score -= 1.8

    duration = entry.get("duration")
    if isinstance(duration, (int, float)):
        if duration < 30 or duration > 900:
            score -= 3.0
        elif 90 <= duration <= 480:
            score += 0.5

    return round(score, 3)


def select_best_candidate(
    entries: List[Dict],
    target_title: str,
    target_artist: str,
    kind: SpotifyMirrorKind = "audio",
) -> Optional[Dict]:
    valid = [e for e in (entries or []) if e and (e.get("webpage_url") or e.get("url") or e.get("id"))]
    if not valid:
        return None
    return max(valid, key=lambda e: score_youtube_candidate(e, target_title, target_artist, kind))
