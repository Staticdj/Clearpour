"""
Canonical venue identity.

Gaming data arrives from Utopia named like "Area Hotel - Griffith"; POS data
arrives from Idealpos named "Area Hotel". Both describe one physical venue, so
the dashboard must merge them. Every stored row keeps its own raw venue slug,
but also a `canonical` slug computed here, and the dashboard groups by canonical.

Add a venue = add an entry (or let the fallback handle it): an unknown venue
becomes its own canonical venue, so nothing is ever dropped.
"""
import re

# canonical slug -> (display name, [alias slugs/substrings])
CANONICAL = {
    "area-hotel":      ("Area Hotel",      ["area-hotel", "area-hotel-griffith"]),
    "hotel-leeton":    ("Hotel Leeton",    ["hotel-leeton", "leeton-hotel", "leeton"]),
    "clubhouse-hotel": ("Clubhouse Hotel", ["clubhouse-hotel", "clubhouse", "merino"]),
    "yenda-hotel":     ("Yenda Hotel",     ["yenda-hotel", "yenda"]),
    "royal-hotel":     ("The Royal Hotel", ["royal-hotel", "the-royal-hotel", "pizza-royale"]),
}

# Sites that exist in the POS but aren't trading venues (e.g. head office): kept
# out of every venue list the dashboard shows. Canonical slugs.
HIDDEN = {"golden-crown-hotels"}

_ALIAS = {}
for _canon, (_name, _aliases) in CANONICAL.items():
    for a in _aliases:
        _ALIAS[a] = _canon


def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower())
    return s.strip("-") or "venue"


def is_hidden(name_or_slug):
    """True for a non-trading site (see HIDDEN), by name, slug or canonical."""
    return slugify(name_or_slug) in HIDDEN or canonical(name_or_slug)[0] in HIDDEN


def canonical(name_or_slug):
    """Return (canonical_slug, display_name) for any venue name or slug."""
    raw = slugify(name_or_slug)
    if raw in _ALIAS:
        c = _ALIAS[raw]
        return c, CANONICAL[c][0]
    # try dropping a trailing " - town" suffix: area-hotel-griffith -> area-hotel
    parts = raw.split("-")
    for cut in range(len(parts) - 1, 1, -1):
        cand = "-".join(parts[:cut])
        if cand in _ALIAS:
            c = _ALIAS[cand]
            return c, CANONICAL[c][0]
    # substring match against known aliases
    for a, c in _ALIAS.items():
        if a in raw or raw in a:
            return c, CANONICAL[c][0]
    # unknown venue: it is its own canonical, display name title-cased
    disp = re.sub(r"\s+", " ", (name_or_slug or raw.replace("-", " ")).strip()).title()
    return raw, disp
