"""
Page Analyzer — Pure HTML analysis engine for the Page Explorer (X-Ray) feature.

Provides rich structural analysis of any web page:
  - Link grouping by DOM section (header, nav, main, sidebar, footer)
  - URL pattern detection (finds groups of similar links)
  - Interactive element discovery (buttons, selects, inputs)
  - Repeating structure detection (potential exhibitor cards)

Zero Selenium dependency — works entirely with BeautifulSoup objects.
"""

import re
from collections import Counter
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Constants (migrated from scraper.py — canonical location)
# ---------------------------------------------------------------------------

# Multilingual keywords that suggest a URL leads to an exhibitor profile page
EXHIBITOR_URL_PATTERNS = [
    "exhibitor", "company", "profile", "detail", "participant",
    # Dutch
    "bedrijf", "deelnemer", "exposant",
    # German
    "aussteller", "firma", "unternehmen",
    # French
    "exposant", "entreprise",
    # Italian
    "espositore", "azienda",
    # Spanish
    "expositor", "empresa",
]

# Navigation-style words that disqualify a link from being an exhibitor profile
NAV_BLACKLIST_WORDS = {
    "home", "contact", "about", "login", "register", "sign in", "sign up",
    "cookie", "privacy", "terms", "imprint", "impressum", "sitemap", "faq",
    "help", "search", "filter", "sort", "back", "next", "previous", "page",
    "sponsor", "partner", "venue", "ticket", "program", "schedule", "agenda",
    "news", "blog", "press", "media", "newsletter", "subscribe",
    "facebook", "twitter", "linkedin", "instagram", "youtube",
}


# ---------------------------------------------------------------------------
# Migrated utility functions (canonical location)
# ---------------------------------------------------------------------------

def normalize_url(url: str) -> str:
    """Normalize a URL for deduplication (strip fragment, lowercase, strip trailing /)."""
    parsed = urlparse(url)
    return urlunparse(parsed._replace(fragment="")).rstrip("/").lower()


def get_parent_classes(tag) -> str:
    """Get the combined class string of a tag and its parent chain (2 levels)."""
    classes = []
    for _ in range(3):
        if tag is None:
            break
        cls = tag.get("class", [])
        if isinstance(cls, list):
            classes.extend(cls)
        elif cls:
            classes.append(cls)
        tag = tag.parent
    return " ".join(classes).lower()


def looks_like_company_name(text: str) -> bool:
    """
    Check if link text resembles a company name.
    Company names are typically 1-8 words, capitalized, not navigation words.
    """
    text = text.strip()
    if not text or len(text) < 2 or len(text) > 120:
        return False
    words = text.lower().split()
    if len(words) > 8:
        return False
    if text.lower() in NAV_BLACKLIST_WORDS:
        return False
    if any(w in NAV_BLACKLIST_WORDS for w in words):
        return False
    if text[0].isupper() or text.isupper():
        return True
    return False


def score_exhibitor_link(
    href: str,
    link_text: str,
    parent_classes: str,
    base_path: str,
) -> int:
    """
    Score a link on how likely it is to point to an exhibitor profile page.
    Higher score = more likely.
    """
    score = 0
    href_lower = href.lower()
    text_lower = link_text.strip().lower()

    # Signal 1: URL contains exhibitor-related keywords (+3)
    for kw in EXHIBITOR_URL_PATTERNS:
        if kw in href_lower:
            score += 3
            break

    # Signal 2: Parent element has card/item/exhibitor class (+2)
    card_keywords = [
        "card", "item", "exhibitor", "company", "participant",
        "list-item", "grid-item", "result", "entry",
        "ais-hits", "hit__container", "card--clickable", "card__link",  # EasyFairs/Algolia
        "ais-highlight", "hit__body",                                    # broader Algolia coverage
    ]
    for kw in card_keywords:
        if kw in parent_classes:
            score += 2
            break

    # Signal 3: Link text looks like a company name (+2)
    if looks_like_company_name(link_text):
        score += 2

    # Signal 4: Path is deeper than the list page path (+1)
    a_path = urlparse(href).path.rstrip("/")
    if base_path and a_path.startswith(base_path) and len(a_path) > len(base_path) + 1:
        score += 1

    # Penalty: text is a navigation word (-5)
    if text_lower in NAV_BLACKLIST_WORDS:
        score -= 5

    # Penalty: URL looks like pagination (-3)
    if re.search(r"[?&]page=\d", href_lower):
        score -= 3

    return score


def find_exhibitor_container(soup: BeautifulSoup):
    """
    Find the repeating container that holds exhibitor cards.
    Returns the container element, or None if not found.
    """
    # Direct class-based selectors (most common patterns)
    container_selectors = [
        "[class*='ais-Hits']",        # EasyFairs/Algolia — most specific, try first
        "[class*='hit__container']",  # EasyFairs/Algolia
        "[class*='card--clickable']", # EasyFairs/Algolia
        "[class*='exhibitor-list']",
        "[class*='exhibitorlist']",
        "[class*='exhibitor-gallery']",
        "[class*='company-list']",
        "[class*='participant-list']",
        "[id*='exhibitor']",
        "[id*='company-list']",
        "[data-testid*='exhibitor']",
    ]
    for sel in container_selectors:
        match = soup.select_one(sel)
        if match:
            return match

    # Repeating child structure detection
    for parent_tag in ("ul", "ol", "div", "section", "table"):
        for parent in soup.find_all(parent_tag):
            children = [c for c in parent.children if hasattr(c, "name") and c.name]
            if len(children) < 5:
                continue
            child_tags = [c.name for c in children]
            most_common_tag = max(set(child_tags), key=child_tags.count)
            uniform = [c for c in children if c.name == most_common_tag]
            if len(uniform) < 5:
                continue
            with_links = [c for c in uniform if c.find("a", href=True)]
            if len(with_links) >= len(uniform) * 0.6:
                return parent

    return None


# ---------------------------------------------------------------------------
# Section classification
# ---------------------------------------------------------------------------

_LANDMARK_MAP = {
    "header": "header",
    "nav": "navigation",
    "main": "main_content",
    "aside": "sidebar",
    "footer": "footer",
}

_ROLE_MAP = {
    "banner": "header",
    "navigation": "navigation",
    "main": "main_content",
    "complementary": "sidebar",
    "contentinfo": "footer",
}

_CLASS_KEYWORDS = {
    "header": "header", "hdr": "header",
    "nav": "navigation", "menu": "navigation", "navbar": "navigation",
    "sidebar": "sidebar", "aside": "sidebar", "side-bar": "sidebar",
    "footer": "footer", "foot": "footer", "bottom-bar": "footer",
    "main": "main_content", "content": "main_content",
}


def _classify_link_section(tag) -> str:
    """
    Walk up the parent chain from a tag to classify which page section it belongs to.
    Returns one of: "header", "navigation", "main_content", "sidebar", "footer", "other".
    """
    current = tag.parent
    for _ in range(10):
        if current is None or not hasattr(current, "name") or current.name == "[document]":
            break

        # Check HTML5 landmark tags
        if current.name in _LANDMARK_MAP:
            return _LANDMARK_MAP[current.name]

        # Check ARIA roles
        role = (current.get("role") or "").lower()
        if role in _ROLE_MAP:
            return _ROLE_MAP[role]

        # Check class/id keywords
        classes = " ".join(current.get("class", [])).lower() if current.get("class") else ""
        elem_id = (current.get("id") or "").lower()
        combined = classes + " " + elem_id

        for keyword, section in _CLASS_KEYWORDS.items():
            if keyword in combined:
                return section

        current = current.parent

    return "other"


# ---------------------------------------------------------------------------
# URL pattern detection
# ---------------------------------------------------------------------------

def _detect_url_patterns(links: list[dict], min_group_size: int = 5) -> list[dict]:
    """
    Group links by URL path structure, replacing likely-ID segments with *.
    Returns patterns with count >= min_group_size.
    """
    def path_to_pattern(url: str) -> str:
        path = urlparse(url).path.strip("/")
        if not path:
            return "/"
        parts = path.split("/")
        pattern_parts = []
        for part in parts:
            # Numeric, UUID-like (32+ chars), or slug-like (long with dashes+digits) = wildcard
            if (part.isdigit()
                    or len(part) >= 32
                    or (len(part) > 10 and "-" in part
                        and any(c.isdigit() for c in part))):
                pattern_parts.append("*")
            else:
                pattern_parts.append(part)
        return "/" + "/".join(pattern_parts) + "/"

    if not links:
        return []

    # Group links by their pattern (not just count)
    groups: dict[str, list[dict]] = {}
    for link in links:
        pat = path_to_pattern(link["url"])
        if pat not in groups:
            groups[pat] = []
        groups[pat].append(link)

    # Sort by group size descending, filter by min size
    sorted_patterns = sorted(groups.items(), key=lambda x: len(x[1]), reverse=True)

    results = []
    for pattern, members in sorted_patterns[:10]:
        if len(members) < min_group_size:
            continue
        # Pick first 3 links as samples (main_content links appear first due to priority ordering)
        sample_links = [
            {
                "text": m.get("text", "")[:60],
                "url": m["url"],
                "section": m.get("section", "unknown"),
            }
            for m in members[:3]
        ]
        section_counts = Counter(m.get("section", "unknown") for m in members)
        dominant_section = section_counts.most_common(1)[0][0]
        results.append({
            "pattern": pattern,
            "count": len(members),
            "label": f"{len(members)} links matching {pattern}",
            "sample_links": sample_links,
            "dominant_section": dominant_section,
        })

    return results


# ---------------------------------------------------------------------------
# Link grouping by section
# ---------------------------------------------------------------------------

def group_links_by_section(soup: BeautifulSoup, list_url: str) -> dict:
    """
    Group ALL links on the page by DOM section.

    Returns:
        {
            "header": [LinkInfo, ...],
            "navigation": [LinkInfo, ...],
            "main_content": [LinkInfo, ...],
            "sidebar": [LinkInfo, ...],
            "footer": [LinkInfo, ...],
            "other": [LinkInfo, ...],
            "patterns": [{"pattern": str, "count": int, "label": str}, ...]
        }

    Each LinkInfo is: {"url": str, "text": str, "score": int}
    """
    parsed_base = urlparse(list_url)
    base_path = parsed_base.path.rstrip("/")

    sections = {
        "header": [],
        "navigation": [],
        "main_content": [],
        "sidebar": [],
        "footer": [],
        "other": [],
    }

    seen = set()

    for a in soup.find_all("a", href=True):
        href_raw = a["href"].strip()
        if not href_raw or href_raw.startswith("#") or href_raw.startswith("javascript"):
            continue

        absolute = urljoin(list_url, href_raw)
        norm = normalize_url(absolute)

        if norm in seen:
            continue
        seen.add(norm)

        link_text = a.get_text(strip=True)
        parent_classes = get_parent_classes(a)

        # Only score same-domain links
        if urlparse(absolute).netloc == parsed_base.netloc:
            score = score_exhibitor_link(absolute, link_text, parent_classes, base_path)
        else:
            score = 0

        section = _classify_link_section(a)
        link_info = {
            "url": absolute,
            "text": link_text[:80] if link_text else "",
            "score": score,
            "section": section,
        }

        sections[section].append(link_info)

    # Sort each section by score descending
    for section_key in sections:
        sections[section_key].sort(key=lambda x: x["score"], reverse=True)

    # Detect URL patterns — main content first so members[:3] samples prefer exhibitor cards
    _section_priority = ["main_content", "other", "sidebar", "header", "navigation", "footer"]
    all_links = []
    for _sec in _section_priority:
        all_links.extend(sections.get(_sec, []))
    sections["patterns"] = _detect_url_patterns(all_links)

    return sections


# ---------------------------------------------------------------------------
# Interactive elements
# ---------------------------------------------------------------------------

def _get_element_label(tag) -> str:
    """Get the best text label for a button/input, checking multiple sources."""
    return (
        tag.get("aria-label")
        or tag.get("title")
        or tag.get_text(strip=True)
        or tag.get("value")
        or tag.get("placeholder")
        or ""
    )


_PAGINATION_RE = re.compile(
    r"next|prev|previous|page|>>|<<|weiter|volgende|suivant|vorige", re.I
)
_LOAD_MORE_RE = re.compile(
    r"load more|show more|meer tonen|mehr anzeigen|voir plus|show all", re.I
)
_SEARCH_RE = re.compile(r"search|zoek|suche|cherch|find", re.I)
_FILTER_RE = re.compile(r"filter|sort|category|categorie|country|land|type", re.I)
_SUBMIT_RE = re.compile(r"submit|send|apply|toepassen|anwenden", re.I)


def _infer_action(tag, text: str) -> str:
    """Infer the purpose of an interactive element based on text and attributes."""
    combined = text.lower()
    classes = " ".join(tag.get("class", [])).lower() if tag.get("class") else ""
    aria = (tag.get("aria-label") or "").lower()
    tag_type = (tag.get("type") or "").lower()
    all_text = combined + " " + classes + " " + aria

    if _LOAD_MORE_RE.search(all_text):
        return "load_more"
    if _PAGINATION_RE.search(all_text) or "paginat" in classes:
        return "pagination"
    if tag_type == "search" or _SEARCH_RE.search(tag.get("placeholder", "")):
        return "search"
    if _FILTER_RE.search(all_text):
        return "filter"
    if tag_type == "submit" or _SUBMIT_RE.search(combined):
        return "submit"
    return "unknown"


def _build_css_selector(tag) -> str:
    """Build a simple CSS selector for an element."""
    parts = [tag.name]
    if tag.get("id"):
        parts.append(f"#{tag['id']}")
    elif tag.get("class"):
        for cls in tag["class"][:2]:  # max 2 classes for readability
            parts.append(f".{cls}")
    elif tag.get("name"):
        parts.append(f"[name='{tag['name']}']")
    elif tag.get("type"):
        parts.append(f"[type='{tag['type']}']")
    return "".join(parts)


def find_interactive_elements(soup: BeautifulSoup) -> list[dict]:
    """
    Find all interactive elements on the page (buttons, selects, inputs).

    Returns:
        [{
            "type": "button" | "select" | "input" | "a_button",
            "text": str,
            "inferred_action": str,
            "selector": str,
            "options": [str, ...],   # only for <select>
            "input_type": str,       # only for <input>
            "name": str | None,
        }, ...]
    """
    elements = []

    # 1. <button> elements
    for btn in soup.find_all("button"):
        text = _get_element_label(btn)
        elements.append({
            "type": "button",
            "text": text[:80],
            "inferred_action": _infer_action(btn, text),
            "selector": _build_css_selector(btn),
            "options": [],
            "input_type": "",
            "name": btn.get("name"),
        })

    # 2. <a> tags that look like buttons (role="button" or button-like classes)
    for a in soup.find_all("a", attrs={"role": "button"}):
        text = _get_element_label(a)
        elements.append({
            "type": "a_button",
            "text": text[:80],
            "inferred_action": _infer_action(a, text),
            "selector": _build_css_selector(a),
            "options": [],
            "input_type": "",
            "name": a.get("name"),
        })

    # Also check <a> with button-like classes
    for a in soup.find_all("a", class_=re.compile(r"btn|button", re.I)):
        if a.get("role") == "button":
            continue  # already captured above
        text = _get_element_label(a)
        elements.append({
            "type": "a_button",
            "text": text[:80],
            "inferred_action": _infer_action(a, text),
            "selector": _build_css_selector(a),
            "options": [],
            "input_type": "",
            "name": a.get("name"),
        })

    # 3. <select> elements
    for sel in soup.find_all("select"):
        text = _get_element_label(sel)
        # Get first few option texts
        options = []
        for opt in sel.find_all("option"):
            opt_text = opt.get_text(strip=True)
            if opt_text and opt_text.lower() not in ("", "--", "---", "select", "choose"):
                options.append(opt_text[:50])
        elements.append({
            "type": "select",
            "text": text[:80] if text else (sel.get("name") or "Unnamed dropdown"),
            "inferred_action": _infer_action(sel, text),
            "selector": _build_css_selector(sel),
            "options": options[:10],  # cap at 10
            "input_type": "",
            "name": sel.get("name"),
        })

    # 4. <input> elements (text, search, email — skip hidden/submit already covered)
    for inp in soup.find_all("input"):
        inp_type = (inp.get("type") or "text").lower()
        if inp_type in ("hidden", "submit", "button", "image", "checkbox", "radio"):
            continue
        text = _get_element_label(inp)
        elements.append({
            "type": "input",
            "text": text[:80] if text else (inp.get("name") or "Unnamed input"),
            "inferred_action": _infer_action(inp, text),
            "selector": _build_css_selector(inp),
            "options": [],
            "input_type": inp_type,
            "name": inp.get("name"),
        })

    return elements


# ---------------------------------------------------------------------------
# Repeating structure detection
# ---------------------------------------------------------------------------

def _simplify_html(element, max_depth: int = 2, current_depth: int = 0) -> str:
    """
    Create a simplified HTML representation showing structure only.
    Shows tag names, classes, and truncated text content.
    """
    if current_depth > max_depth:
        return "  " * current_depth + "..."

    tag = element.name
    classes = element.get("class", [])
    class_str = f' class="{" ".join(classes)}"' if classes else ""

    indent = "  " * current_depth

    # Get direct text (not from children)
    direct_text = ""
    for child in element.children:
        if isinstance(child, str) and child.strip():
            direct_text = child.strip()
            break

    if len(direct_text) > 30:
        direct_text = direct_text[:30] + "..."

    # Collect child elements
    child_elements = [c for c in element.children if hasattr(c, "name") and c.name]

    if not child_elements:
        # Leaf node
        return f"{indent}<{tag}{class_str}>{direct_text}</{tag}>"

    # Has children — recurse
    lines = [f"{indent}<{tag}{class_str}>"]
    if direct_text:
        lines.append(f"{indent}  {direct_text}")
    for child in child_elements[:5]:  # max 5 children shown
        lines.append(_simplify_html(child, max_depth, current_depth + 1))
    if len(child_elements) > 5:
        lines.append(f"{indent}  <!-- +{len(child_elements) - 5} more -->")
    lines.append(f"{indent}</{tag}>")

    return "\n".join(lines)


def _analyze_children(container) -> list[dict]:
    """
    Analyze the direct children of a container for repeating patterns.
    Returns a list of detected pattern dicts, or empty list.
    """
    children = [c for c in container.children if hasattr(c, "name") and c.name]
    if len(children) < 5:
        return []

    # Build signatures: (tag_name, frozenset(classes))
    signatures = {}
    for child in children:
        child_classes = frozenset(child.get("class", []))
        sig = (child.name, child_classes)
        if sig not in signatures:
            signatures[sig] = []
        signatures[sig].append(child)

    results = []
    for (tag_name, class_set), members in signatures.items():
        if len(members) < 5:
            continue

        # Build CSS selector
        if class_set:
            css_selector = f"{tag_name}.{'.'.join(sorted(class_set))}"
        elif container.get("id"):
            css_selector = f"#{container['id']} > {tag_name}"
        elif container.get("class"):
            parent_cls = ".".join(container["class"][:2])
            css_selector = f"{container.name}.{parent_cls} > {tag_name}"
        else:
            css_selector = f"{container.name} > {tag_name}"

        # Check if most elements contain links
        with_links = sum(1 for m in members if m.find("a", href=True))
        has_links = with_links >= len(members) * 0.5

        # Average number of child elements
        child_counts = [
            len([c for c in m.children if hasattr(c, "name") and c.name])
            for m in members
        ]
        avg_children = sum(child_counts) / len(child_counts) if child_counts else 0

        # Sample texts (first 3 elements)
        sample_texts = []
        for m in members[:3]:
            text = m.get_text(strip=True)[:60]
            if text:
                sample_texts.append(text)

        # Simplified HTML of first element
        sample_structure = _simplify_html(members[0])

        # Confidence scoring
        confidence = 0.0
        if has_links:
            confidence += 0.3
        if len(members) >= 20:
            confidence += 0.3
        elif len(members) >= 10:
            confidence += 0.2
        else:
            confidence += 0.1

        # Check if classes contain exhibitor/card keywords
        exhibitor_keywords = {
            "exhibitor", "company", "card", "item", "participant",
            "result", "entry", "profile", "aussteller", "exposant",
        }
        all_classes = " ".join(class_set).lower()
        if any(kw in all_classes for kw in exhibitor_keywords):
            confidence += 0.3

        # Structural uniformity bonus
        if child_counts and max(child_counts) - min(child_counts) <= 2:
            confidence += 0.1

        confidence = min(confidence, 1.0)

        results.append({
            "css_selector": css_selector,
            "count": len(members),
            "has_links": has_links,
            "avg_children": round(avg_children, 1),
            "sample_structure": sample_structure,
            "sample_texts": sample_texts,
            "confidence": round(confidence, 2),
        })

    return results


def detect_repeating_structures(soup: BeautifulSoup) -> list[dict]:
    """
    Detect DOM patterns that repeat and likely represent exhibitor cards.
    Searches 2 levels deep to handle wrapper divs (e.g., <div class="row">).

    Returns top 10 patterns sorted by confidence.
    """
    all_results = []

    for container in soup.find_all(["div", "section", "ul", "ol", "table"]):
        # Level 1: Direct children
        direct = _analyze_children(container)
        all_results.extend(direct)

        # Level 2: Grandchildren (handles wrapper rows)
        for child in container.children:
            if hasattr(child, "name") and child.name in ["div", "section"]:
                nested = _analyze_children(child)
                all_results.extend(nested)

    # Deduplicate by CSS selector (keep highest confidence)
    seen_selectors = {}
    for result in all_results:
        selector = result["css_selector"]
        if selector not in seen_selectors or result["confidence"] > seen_selectors[selector]["confidence"]:
            seen_selectors[selector] = result

    deduped = list(seen_selectors.values())
    deduped.sort(key=lambda x: x["confidence"], reverse=True)

    return deduped[:10]


# ---------------------------------------------------------------------------
# Page summary
# ---------------------------------------------------------------------------

def analyze_page_summary(soup: BeautifulSoup) -> dict:
    """
    Generate summary counts for the page.

    Returns:
        {
            "total_links": int,
            "total_buttons": int,
            "total_forms": int,
            "total_inputs": int,
            "total_selects": int,
            "detected_cards": int,
            "page_title": str | None,
            "meta_description": str | None,
        }
    """
    # Count elements
    total_links = len(soup.find_all("a", href=True))
    total_buttons = len(soup.find_all("button"))
    total_forms = len(soup.find_all("form"))
    total_inputs = len(soup.find_all("input"))
    total_selects = len(soup.find_all("select"))

    # Count repeating patterns
    structures = detect_repeating_structures(soup)
    detected_cards = sum(s["count"] for s in structures) if structures else 0

    # Page metadata
    page_title = None
    if soup.title and soup.title.string:
        page_title = soup.title.string.strip()

    meta_description = None
    meta_tag = soup.find("meta", attrs={"name": "description"})
    if meta_tag and meta_tag.get("content"):
        meta_description = meta_tag["content"].strip()

    return {
        "total_links": total_links,
        "total_buttons": total_buttons,
        "total_forms": total_forms,
        "total_inputs": total_inputs,
        "total_selects": total_selects,
        "detected_cards": detected_cards,
        "page_title": page_title,
        "meta_description": meta_description,
    }


# ---------------------------------------------------------------------------
# Top-level orchestrator
# ---------------------------------------------------------------------------

def analyze_page(
    soup: BeautifulSoup,
    list_url: str,
    scored_links: list[dict],
) -> dict:
    """
    Full page analysis for the Explorer UI.

    Args:
        soup: Parsed HTML of the list page
        list_url: Resolved URL of the exhibitor list page
        scored_links: Links already scored by inspect_page (for reference)

    Returns:
        {
            "summary": { ... },
            "links_by_section": { ... },
            "interactive_elements": [...],
            "repeating_structures": [...],
        }
    """
    return {
        "summary": analyze_page_summary(soup),
        "links_by_section": group_links_by_section(soup, list_url),
        "interactive_elements": find_interactive_elements(soup),
        "repeating_structures": detect_repeating_structures(soup),
    }
