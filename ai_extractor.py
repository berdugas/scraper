"""
Claude API-based fallback extractor.
Called only when heuristic confidence is below the threshold (0.6).
Sends visible page text to Claude and asks it to fill in missing fields.
"""

import json
import re
import os
from bs4 import BeautifulSoup

try:
    import anthropic
    _ANTHROPIC_AVAILABLE = True
except ImportError:
    _ANTHROPIC_AVAILABLE = False


# ---------------------------------------------------------------------------
# Text cleaning helpers
# ---------------------------------------------------------------------------

def _html_to_visible_text(html: str) -> str:
    """Strip HTML tags and return clean visible text."""
    soup = BeautifulSoup(html, "lxml")
    # Remove script and style blocks
    for tag in soup(["script", "style", "noscript", "head"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    # Collapse blank lines
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines)


def _smart_truncate(text: str, max_chars: int = 8000) -> str:
    """
    Keep the first 6000 chars (main content) + last 2000 chars (footer often
    has contact info), deduplicated if the text is short enough.
    """
    if len(text) <= max_chars:
        return text
    head = text[:6000]
    tail = text[-2000:]
    return head + "\n...[truncated]...\n" + tail


# ---------------------------------------------------------------------------
# JSON parsing helpers
# ---------------------------------------------------------------------------

def _parse_json_response(response_text: str) -> dict:
    """
    Try to parse Claude's response as JSON.
    Handles cases where Claude wraps JSON in markdown code blocks.
    """
    text = response_text.strip()

    # Strip ```json ... ``` or ``` ... ``` wrappers
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try to find a JSON object anywhere in the response
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    return {}


# ---------------------------------------------------------------------------
# Main extraction function
# ---------------------------------------------------------------------------

_EXPECTED_FIELDS = [
    "company_name", "country", "city", "address",
    "postal_code", "phone", "email", "website", "linkedin", "social_links",
]

_SYSTEM_PROMPT = """You are a precise data extraction assistant for trade show and exhibition websites.
Your task is to extract specific company/exhibitor information from web page text.
Always return ONLY valid JSON with no markdown formatting, no code blocks, no explanation.
Use null for fields not found. Never guess or fabricate data."""


def extract_with_ai(
    page_html: str,
    current_data: dict,
    user_instructions: str = "",
    api_key: str = "",
) -> dict:
    """
    Use Claude to extract exhibitor fields from a page.

    Args:
        page_html: Raw HTML of the exhibitor page
        current_data: Fields already found by heuristics (AI fills gaps only)
        user_instructions: Optional extra instructions from the user
        api_key: Anthropic API key (falls back to ANTHROPIC_API_KEY env var)

    Returns:
        dict with extracted fields (null values for missing fields)
    """
    if not _ANTHROPIC_AVAILABLE:
        raise RuntimeError(
            "The 'anthropic' package is not installed. "
            "Run: pip install anthropic"
        )

    resolved_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
    if not resolved_key:
        raise ValueError(
            "No Anthropic API key provided. Set ANTHROPIC_API_KEY in your "
            "environment or enter it in the sidebar."
        )

    # Build visible text from HTML
    visible_text = _html_to_visible_text(page_html)
    truncated_text = _smart_truncate(visible_text)

    # Describe what was already found so AI doesn't waste tokens re-extracting
    already_found = {k: v for k, v in current_data.items() if v}
    missing_fields = [f for f in _EXPECTED_FIELDS if not current_data.get(f)]

    user_message = f"""Extract the following missing fields from the page text below.

Fields already found (do NOT re-extract these):
{json.dumps(already_found, ensure_ascii=False, indent=2)}

Fields to extract: {missing_fields}

{f"Additional instructions: {user_instructions}" if user_instructions else ""}

Return ONLY a JSON object with these keys: {_EXPECTED_FIELDS}
Use null for any field you cannot find with confidence.

--- PAGE TEXT ---
{truncated_text}
--- END PAGE TEXT ---

Return ONLY valid JSON, no markdown, no explanation."""

    client = anthropic.Anthropic(api_key=resolved_key)

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        system=_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
    )

    response_text = message.content[0].text if message.content else ""
    extracted = _parse_json_response(response_text)

    # Normalize: ensure all expected keys exist
    for field in _EXPECTED_FIELDS:
        if field not in extracted:
            extracted[field] = None

    return extracted


# ---------------------------------------------------------------------------
# AI-assisted navigation helper
# ---------------------------------------------------------------------------

def find_exhibitor_list_link_with_ai(
    page_links: list[dict],
    api_key: str = "",
) -> str | None:
    """
    Given a list of {text, href} dicts from a landing page,
    ask Claude which one most likely leads to an exhibitor list.

    Returns the href string or None.
    """
    if not _ANTHROPIC_AVAILABLE or not page_links:
        return None

    resolved_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
    if not resolved_key:
        return None

    links_text = "\n".join(
        f"- text: {l.get('text', '')!r}  href: {l.get('href', '')}"
        for l in page_links[:80]  # cap to avoid huge prompts
    )

    user_message = f"""I have a trade show or exhibition website.
Below is a list of navigation links from the homepage.
Which one most likely leads to a list of exhibiting companies?

{links_text}

Return ONLY the href value of the best link, nothing else.
If none seem relevant, return null."""

    client = anthropic.Anthropic(api_key=resolved_key)
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=200,
        messages=[{"role": "user", "content": user_message}],
    )

    result = message.content[0].text.strip() if message.content else ""
    if result and result.lower() != "null" and result.startswith("/") or result.startswith("http"):
        return result
    return None
