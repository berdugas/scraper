"""
Selenium orchestration for the universal exhibition scraper.
Three-phase approach:
  Phase 0 — Smart navigation: find the exhibitor list URL from a landing page
  Phase 1 — Link collection: gather all individual exhibitor URLs
  Phase 2 — Detail extraction: scrape each exhibitor page for data
"""

import json
import os
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse, urlunparse

import pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from extractors import extract_all, calculate_confidence
from ai_extractor import extract_with_ai, find_exhibitor_list_link_with_ai

# Import analysis functions from page_analyzer (canonical location)
from page_analyzer import (
    analyze_page,
    score_exhibitor_link as _score_exhibitor_link,
    get_parent_classes as _get_parent_classes,
    normalize_url as _normalize_url,
    looks_like_company_name as _looks_like_company_name,
    find_exhibitor_container as _find_exhibitor_container,
    EXHIBITOR_URL_PATTERNS as _EXHIBITOR_URL_PATTERNS,
    NAV_BLACKLIST_WORDS as _NAV_BLACKLIST_WORDS,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

AI_CONFIDENCE_THRESHOLD = 0.6
CHECKPOINT_EVERY = 20
PAGE_LOAD_TIMEOUT = 30  # seconds
MAX_RETRIES = 3

# Multilingual keywords for exhibitor list navigation (scored heuristics)
_NAV_KEYWORDS = {
    "exhibitor": 10, "exhibitors": 10, "exhibitor-list": 12, "exhibitorlist": 12,
    "find exhibitors": 12, "exhibitor search": 12,
    "participants": 8, "participant list": 9,
    "companies": 7, "company list": 9, "find a company": 9,
    # German
    "aussteller": 10, "ausstellerliste": 12, "ausstellersuche": 12,
    # French
    "exposant": 10, "exposants": 10, "liste des exposants": 12,
    # Dutch
    "exposanten": 10, "deelnemers": 8,
    # Italian
    "espositori": 10,
    # Spanish
    "expositores": 10,
}

_CAPTCHA_SIGNALS = ["g-recaptcha", "h-captcha", "/captcha", "cf-turnstile"]

# Generic DOM stability / scroll detection engine constants
DOM_STABLE_POLL_INTERVAL       = 0.5   # seconds between DOM checks
DOM_STABLE_THRESHOLD           = 2     # consecutive stable checks before proceeding
DOM_STABLE_MAX_WAIT            = 15.0  # maximum seconds to wait
ALGOLIA_SCROLL_WAIT            = 1.5   # seconds between scroll steps
ALGOLIA_SCROLL_STEP            = 700   # pixels per scroll step
ALGOLIA_SCROLL_MAX_STEPS       = 15    # maximum scroll attempts
DYNAMIC_LINK_GROWTH_THRESHOLD  = 1.2   # live DOM link count ratio vs raw HTML to flag as dynamic
SCROLL_STABILISE_SLEEP         = 1.0   # initial sleep before first scroll in _scroll_until_stable

# ---------------------------------------------------------------------------
# WebDriver factory
# ---------------------------------------------------------------------------

def create_driver(headless: bool = True, driver_path: str = "") -> webdriver.Chrome:
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1080")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    )
    # Disable image loading to save bandwidth
    prefs = {"profile.managed_default_content_settings.images": 2}
    options.add_experimental_option("prefs", prefs)

    if driver_path and os.path.exists(driver_path):
        service = Service(executable_path=driver_path)
        return webdriver.Chrome(service=service, options=options)
    else:
        # Let Selenium find chromedriver on PATH
        return webdriver.Chrome(options=options)


# ---------------------------------------------------------------------------
# Layer 1 — Generic Detection Engine
# ---------------------------------------------------------------------------

def _wait_for_dom_stable(
    driver: webdriver.Chrome,
    poll_interval: float = DOM_STABLE_POLL_INTERVAL,
    stable_threshold: int = DOM_STABLE_THRESHOLD,
    max_wait: float = DOM_STABLE_MAX_WAIT,
) -> int:
    """
    Poll the DOM until the number of <a> tags stops changing.
    Works for any JS framework without platform-specific knowledge.
    Returns the final stable link count.

    Performance note: On standard HTML pages the DOM is already stable, but this
    function still runs at least one poll cycle (DOM_STABLE_POLL_INTERVAL seconds,
    default 0.5s) before confirming stability. This is a known trade-off: across
    hundreds of exhibitor detail page loads it adds ~500ms × N to the total scrape
    time. Acceptable for correctness; adjust DOM_STABLE_POLL_INTERVAL if needed.
    """
    start = time.time()
    prev_count = len(driver.find_elements(By.TAG_NAME, "a"))
    stable_ticks = 0

    while time.time() - start < max_wait:
        time.sleep(poll_interval)
        count = len(driver.find_elements(By.TAG_NAME, "a"))
        if count == prev_count:
            stable_ticks += 1
            if stable_ticks >= stable_threshold:
                break
        else:
            stable_ticks = 0
            prev_count = count

    return prev_count


def _detect_page_type(
    driver: webdriver.Chrome,
    soup: BeautifulSoup,
    raw_html: str,
) -> str:
    """
    Fingerprint the page to identify its JavaScript framework or rendering pattern.
    Returns a string identifier used to select the scraping strategy.

    Known limitation: when called from the _inspect_page_core else-branch
    (list_url == url, page already loaded), raw_html is set to driver.page_source
    (the rendered DOM). In this case raw_link_count == live_link_count, so the
    dynamic_unknown fallback (check 7) is silently disabled. Algolia and other
    framework DOM checks (1–6) still function correctly as the driver is live.
    """
    # 1. Algolia InstantSearch (EasyFairs and similar)
    if driver.find_elements(By.CSS_SELECTOR, "li.ais-Hits-item"):
        return "algolia"
    if driver.find_elements(By.CSS_SELECTOR, "article.card--clickable"):
        return "algolia"

    # 2. React
    if soup.find(attrs={"data-reactroot": True}):
        return "react"

    # 3. Next.js
    if soup.find(id="__next"):
        return "nextjs"

    # 4. Nuxt.js
    if soup.find(id="__nuxt"):
        return "nuxt"

    # 5. Angular
    if soup.find(attrs={"ng-version": True}):
        return "angular"

    # 6. Vue (scoped CSS attribute prefix)
    # Using attrs= lambda avoids iterating every tag's attribute list manually.
    # Performance note: still O(tags × attrs) on large pages — acceptable for
    # fingerprinting but noted as a known cost on Vue-heavy sites.
    try:
        if soup.find(True, attrs=lambda a: any(k.startswith("data-v-") for k in a)):
            return "vue"
    except Exception:
        pass  # defensive — malformed attrs should not crash detection

    # 7. Unknown dynamic JS: live DOM has DYNAMIC_LINK_GROWTH_THRESHOLD more links
    #    than raw HTML snapshot. Disabled when raw_html == rendered_html (see docstring).
    raw_soup = BeautifulSoup(raw_html, "lxml")
    raw_link_count = len(raw_soup.find_all("a", href=True))
    live_link_count = len(driver.find_elements(By.TAG_NAME, "a"))
    if live_link_count > raw_link_count * DYNAMIC_LINK_GROWTH_THRESHOLD:
        return "dynamic_unknown"

    return "standard_html"


def _scroll_until_stable(
    driver: webdriver.Chrome,
    page_type: str,
    progress_callback=None,
) -> None:
    """
    Scroll incrementally until no new content loads.
    Uses Algolia-specific element counting for Algolia pages;
    generic <a> tag counting for all others.
    """
    time.sleep(SCROLL_STABILISE_SLEEP)  # let initial render stabilise before first scroll

    # Define selector up-front so it is always bound regardless of page_type,
    # preventing any potential UnboundLocalError if new page types are added later.
    selector = None
    if page_type == "algolia":
        selector = "li.ais-Hits-item"
        prev_count = len(driver.find_elements(By.CSS_SELECTOR, selector))
    else:
        prev_count = len(driver.find_elements(By.TAG_NAME, "a"))

    for i in range(ALGOLIA_SCROLL_MAX_STEPS):
        driver.execute_script(f"window.scrollBy(0, {ALGOLIA_SCROLL_STEP});")
        time.sleep(ALGOLIA_SCROLL_WAIT)

        if selector:
            new_count = len(driver.find_elements(By.CSS_SELECTOR, selector))
        else:
            new_count = len(driver.find_elements(By.TAG_NAME, "a"))

        if progress_callback:
            progress_callback(f"Scroll step {i + 1}: {new_count} items loaded...")

        if new_count == prev_count:
            break
        prev_count = new_count


# ---------------------------------------------------------------------------
# Safe page loader with retries
# ---------------------------------------------------------------------------

def _load_page(driver: webdriver.Chrome, url: str) -> tuple[str, str] | tuple[None, None]:
    """
    Load a URL with retry logic (exponential backoff).
    Returns (raw_html, rendered_html) tuple, or (None, None) on failure.

    raw_html is an early DOM snapshot captured after <body> appears but before JS
    frameworks finish rendering. It is NOT the raw server HTML — synchronous scripts
    may already have modified the DOM — but it is meaningfully different from the
    fully rendered DOM on JS-heavy pages, which is what matters for _detect_page_type.
    """
    for attempt in range(MAX_RETRIES):
        try:
            driver.get(url)
            WebDriverWait(driver, PAGE_LOAD_TIMEOUT).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            # Early DOM snapshot — before JS frameworks finish rendering
            raw_html = driver.execute_script("return document.documentElement.outerHTML;")
            # Wait for DOM to stabilise (works for any JS framework)
            _wait_for_dom_stable(driver)
            rendered_html = driver.page_source
            if not rendered_html or len(rendered_html.strip()) < 100:
                return None, None
            return raw_html, rendered_html
        except TimeoutException:
            wait = 2 ** (attempt + 1)
            time.sleep(wait)
        except WebDriverException as e:
            if attempt == MAX_RETRIES - 1:
                raise
            time.sleep(2 ** (attempt + 1))
    return None, None


def _detect_captcha(html: str) -> bool:
    lower = html.lower()
    return any(signal in lower for signal in _CAPTCHA_SIGNALS)


# ---------------------------------------------------------------------------
# Phase 0 — Smart navigation
# ---------------------------------------------------------------------------

def find_exhibitor_list_url(
    driver: webdriver.Chrome,
    url: str,
    api_key: str = "",
) -> dict:
    """
    Given any URL (landing page or list page), return:
      {
        "url": <best_candidate_url>,
        "method": "already_list" | "heuristic" | "ai" | "unchanged",
        "confidence": float 0-1,
      }
    """
    _, html = _load_page(driver, url)
    if not html:
        return {"url": url, "method": "unchanged", "confidence": 0.0}

    soup = BeautifulSoup(html, "lxml")

    # Check if already a list page: look for 5+ similar repeating structures
    cards = (
        soup.select("div.exhibitor-card")
        or soup.select("div.exhibitor")
        or soup.select("article.exhibitor")
        or soup.select("li.exhibitor")
        or soup.select("tr.js-List")
        or soup.select(".company-item")
        or soup.select(".participant")
    )
    if len(cards) >= 5:
        return {"url": url, "method": "already_list", "confidence": 1.0}

    # Collect all anchor tags
    all_links = []
    for a in soup.find_all("a", href=True):
        text = a.get_text(strip=True).lower()
        href = a["href"]
        if not href or href.startswith("#") or href.startswith("javascript"):
            continue
        absolute = urljoin(url, href)
        all_links.append({"text": text, "href": absolute, "raw_href": href})

    # Score each link against keyword dictionary
    scored = []
    for link in all_links:
        score = 0
        combined = (link["text"] + " " + link["href"]).lower()
        for kw, weight in _NAV_KEYWORDS.items():
            if kw in combined:
                score += weight
        if score > 0:
            scored.append((score, link["href"]))

    if scored:
        scored.sort(reverse=True)
        best_href = scored[0][1]
        best_score = scored[0][0]
        confidence = min(best_score / 20.0, 1.0)  # normalize to 0-1
        return {"url": best_href, "method": "heuristic", "confidence": confidence}

    # AI fallback
    if api_key or os.getenv("ANTHROPIC_API_KEY"):
        ai_href = find_exhibitor_list_link_with_ai(all_links, api_key=api_key)
        if ai_href:
            absolute = urljoin(url, ai_href)
            return {"url": absolute, "method": "ai", "confidence": 0.7}

    return {"url": url, "method": "unchanged", "confidence": 0.0}


# ---------------------------------------------------------------------------
# Pagination detection (page 1 only — no navigation)
# ---------------------------------------------------------------------------

def _detect_pagination_signals(soup: BeautifulSoup, list_url: str, page_type: str = "standard_html") -> dict:
    """
    Detect pagination mechanisms on the current page WITHOUT navigating.
    Analyzes HTML structure to identify next buttons, load-more buttons,
    numbered page links, and estimates total pages.
    """
    result = {
        "detected": False,
        "type": None,
        "next_url": None,
        "page_numbers": [],
        "estimated_total_pages": None,
    }

    # 1. Check for "Next" link (same regex as collect_exhibitor_links)
    next_link = (
        soup.find("a", string=re.compile(r"next|weiter|volgende|suivant|›|»", re.I))
        or soup.find("a", attrs={"aria-label": re.compile(r"next", re.I)})
        or soup.find("a", class_=re.compile(r"next", re.I))
        or soup.find("li", class_=re.compile(r"next", re.I))
    )

    # 2. Check for "Next" / "Load More" button
    next_button = soup.find(
        "button", string=re.compile(
            r"next|weiter|volgende|suivant|load more|meer laden", re.I
        )
    )

    load_more = soup.find(
        "button", string=re.compile(
            r"load more|show more|meer tonen|mehr anzeigen|voir plus", re.I
        )
    ) or soup.find(
        "a", string=re.compile(
            r"load more|show more|meer tonen|mehr anzeigen|voir plus", re.I
        )
    )

    if next_link:
        result["detected"] = True
        result["type"] = "next_link"
        href = next_link.get("href") or (
            next_link.find("a") and next_link.find("a").get("href")
        )
        if href and not href.startswith("#"):
            result["next_url"] = urljoin(list_url, href)
    elif next_button:
        result["detected"] = True
        result["type"] = "next_button"
    elif load_more:
        result["detected"] = True
        result["type"] = "load_more"

    # 3. Detect numbered pagination (e.g. 1 2 3 ... 10)
    pag_container = (
        soup.find(class_=re.compile(r"paginat", re.I))
        or soup.find(attrs={
            "role": "navigation",
            "aria-label": re.compile(r"paginat", re.I),
        })
        or soup.find("nav", class_=re.compile(r"paginat|pager", re.I))
    )
    scope = pag_container if pag_container else soup

    page_nums = set()
    for a in scope.find_all("a", href=True):
        text = a.get_text(strip=True)
        if text.isdigit():
            num = int(text)
            if 1 <= num <= 999:
                page_nums.add(num)

    if page_nums:
        result["page_numbers"] = sorted(page_nums)
        result["estimated_total_pages"] = max(page_nums)
        if not result["detected"]:
            result["detected"] = True
            result["type"] = "page_numbers"

    # 4. Algolia scroll-based results (no traditional pagination)
    # Uses page_type rather than re-querying the soup for ais-Hits-item — type is already known.
    # Known limitation: "results" anchor is English only; other languages fall back to first number.
    if not result["detected"] and page_type == "algolia":
        result["detected"] = True
        result["type"] = "algolia_scroll"
        stats_el = soup.find(class_=re.compile(r"ais-stats", re.I))
        if stats_el:
            m = re.search(r"(\d+)\s+results", stats_el.get_text(), re.I)
            if not m:
                m = re.search(r"(\d+)", stats_el.get_text())  # fallback: first number
            if m:
                result["estimated_total_exhibitors"] = int(m.group(1))

    return result


# ---------------------------------------------------------------------------
# Page inspection — core logic (shared by inspect_page and explore_page)
# ---------------------------------------------------------------------------

def _inspect_page_core(
    driver: webdriver.Chrome,
    url: str,
    api_key: str = "",
) -> tuple[dict, BeautifulSoup | None, str]:
    """
    Core inspection logic shared by inspect_page() and explore_page().
    Returns (result_dict, soup_or_None, html_string).
    Does NOT manage the driver lifecycle (caller must create/quit driver).

    NOTE: find_exhibitor_list_url() loads the original URL internally as a
    side effect. If it returns a different list_url, we must reload that page
    before extracting the soup. The soup returned ALWAYS reflects the LIST
    page, not the original URL.
    """
    result = {
        "input_url": url,
        "list_url": url,
        "nav_method": "unchanged",
        "nav_confidence": 0.0,
        "page_loaded": False,
        "page_title": None,
        "captcha_detected": False,
        "html_length": 0,
        "container_found": False,
        "container_selector": None,
        "links": [],
        "link_count": 0,
        "score_threshold": 3,
        "page_type": None,
        "pagination": {"detected": False, "type": None, "next_url": None,
                        "page_numbers": [], "estimated_total_pages": None,
                        "estimated_total_exhibitors": None},
        "issues": [],
    }

    try:
        # ---- Step 1: Phase 0 — Smart navigation ----
        nav_result = find_exhibitor_list_url(driver, url, api_key=api_key)
        list_url = nav_result["url"]
        result["list_url"] = list_url
        result["nav_method"] = nav_result["method"]
        result["nav_confidence"] = nav_result["confidence"]

        # ---- Step 2: Load the resolved list page ----
        # find_exhibitor_list_url loaded the *original* url internally.
        # If it found a different list_url, we need to load that page now.
        if list_url != url:
            raw_html, html = _load_page(driver, list_url)
        else:
            # The page is already loaded from find_exhibitor_list_url.
            # raw_html == rendered html here (JS has already run); the
            # dynamic_unknown check in _detect_page_type is thus disabled for
            # this branch, but Algolia/framework DOM checks remain functional.
            raw_html = html = driver.page_source

        if not html or len(html.strip()) < 100:
            result["issues"].append("Failed to load page — empty or too short response")
            return result, None, ""

        result["page_loaded"] = True
        result["html_length"] = len(html)

        # ---- Step 3: Captcha check ----
        if _detect_captcha(html):
            result["captcha_detected"] = True
            result["issues"].append("CAPTCHA detected — scraping will likely be blocked. "
                                    "Try disabling headless mode.")

        # ---- Step 4: Parse and extract title ----
        soup = BeautifulSoup(html, "lxml")
        page_type = _detect_page_type(driver, soup, raw_html)
        result["page_type"] = page_type
        if soup.title and soup.title.string:
            result["page_title"] = soup.title.string.strip()

        # ---- Step 5: Find exhibitor container ----
        container = _find_exhibitor_container(soup)
        search_scope = container if container else soup

        if container:
            result["container_found"] = True
            tag_name = container.name
            classes = container.get("class", [])
            if classes:
                result["container_selector"] = f"{tag_name}.{'.'.join(classes)}"
            elif container.get("id"):
                result["container_selector"] = f"{tag_name}#{container['id']}"
            else:
                result["container_selector"] = f"<{tag_name}> (repeating children)"
        else:
            result["issues"].append(
                "No exhibitor container found — full page scan used (less precise)"
            )

        # ---- Step 6: Score all links in scope ----
        parsed_base = urlparse(list_url)
        base_path = parsed_base.path.rstrip("/")
        seen = set()
        scored_links = []

        for a in search_scope.find_all("a", href=True):
            href_raw = a["href"].strip()
            if not href_raw or href_raw.startswith("#") or href_raw.startswith("javascript"):
                continue

            absolute = urljoin(list_url, href_raw)
            norm = _normalize_url(absolute)

            # Same domain only
            if urlparse(absolute).netloc != parsed_base.netloc:
                continue
            # Deduplicate
            if norm in seen:
                continue
            # Skip self-links
            if norm == _normalize_url(list_url):
                continue
            seen.add(norm)

            link_text = a.get_text(strip=True)
            parent_classes = _get_parent_classes(a)
            score = _score_exhibitor_link(absolute, link_text, parent_classes, base_path)

            scored_links.append({
                "url": absolute,
                "text": link_text[:80] if link_text else "",
                "score": score,
            })

        # Sort by score descending
        scored_links.sort(key=lambda x: x["score"], reverse=True)

        # Filter by threshold
        threshold = 1 if container else 3
        accepted = [l for l in scored_links if l["score"] >= threshold]

        result["links"] = accepted
        result["link_count"] = len(accepted)
        result["score_threshold"] = threshold

        if len(accepted) == 0:
            result["issues"].append("No exhibitor links detected on this page")

        # ---- Step 7: Pagination detection (page 1 only) ----
        pagination = _detect_pagination_signals(soup, list_url, page_type=page_type)

        # Estimate total exhibitors
        if pagination.get("estimated_total_pages") and len(accepted) > 0:
            pagination["estimated_total_exhibitors"] = (
                len(accepted) * pagination["estimated_total_pages"]
            )
        else:
            pagination["estimated_total_exhibitors"] = len(accepted) or None

        result["pagination"] = pagination

        if pagination["detected"]:
            result["issues"].append(
                f"Pagination detected ({pagination['type']}) — "
                f"full scrape will visit all pages"
            )

        # ---- Step 8: Additional warnings ----
        if result["html_length"] < 2000:
            result["issues"].append(
                "Very short page — content may be loaded via JavaScript only. "
                "Try disabling headless mode."
            )

        # Count external links skipped
        all_links_on_page = soup.find_all("a", href=True)
        external_count = sum(
            1 for a in all_links_on_page
            if urlparse(urljoin(list_url, a.get("href", ""))).netloc != parsed_base.netloc
            and a.get("href", "").startswith("http")
        )
        if external_count > 5:
            result["issues"].append(
                f"{external_count} external links skipped (different domain)"
            )

        return result, soup, html

    except Exception as e:
        result["issues"].append(f"Inspection error: {str(e)}")
        return result, None, ""


# ---------------------------------------------------------------------------
# Public inspection functions
# ---------------------------------------------------------------------------

def inspect_page(
    url: str,
    headless: bool = True,
    driver_path: str = "",
    api_key: str = "",
) -> dict:
    """
    Analyze a URL and return detailed information about what was found.
    Does NOT scrape exhibitor data — just inspects the page structure.
    Manages its own WebDriver lifecycle (create -> use -> quit).

    Returns a rich dict with navigation analysis, detected exhibitor links
    (scored), container info, pagination signals, and potential issues.
    """
    driver = create_driver(headless=headless, driver_path=driver_path)
    try:
        result, _soup, _html = _inspect_page_core(driver, url, api_key)
    finally:
        driver.quit()
    return result


def explore_page(
    url: str,
    headless: bool = True,
    driver_path: str = "",
    api_key: str = "",
) -> dict:
    """
    Rich page analysis for the Page Explorer UI.
    Performs everything inspect_page() does, plus deep structure analysis:
    link grouping by section, interactive element detection, and repeating
    pattern detection.

    Manages its own WebDriver lifecycle (create -> use -> quit).

    Returns:
        {
            "inspection": { ... },           # full inspect_page result
            "summary": { ... },              # page element counts
            "links_by_section": { ... },     # links grouped by DOM section
            "interactive_elements": [...],   # buttons, selects, inputs
            "repeating_structures": [...],   # detected card patterns
        }
    """
    driver = create_driver(headless=headless, driver_path=driver_path)
    try:
        inspection, soup, html = _inspect_page_core(driver, url, api_key)

        if soup is None:
            return {
                "inspection": inspection,
                "summary": {},
                "links_by_section": {},
                "interactive_elements": [],
                "repeating_structures": [],
            }

        explorer_data = analyze_page(
            soup, inspection["list_url"], inspection["links"]
        )

        return {
            "inspection": inspection,
            **explorer_data,
        }
    finally:
        driver.quit()


def test_sample_link(
    url: str,
    headless: bool = True,
    driver_path: str = "",
    api_key: str = "",
    user_instructions: str = "",
) -> dict:
    """
    Load a single exhibitor URL and extract data as a preview.
    Returns the extraction result dict with all fields and confidence.
    Uses its own short-lived driver session.
    """
    driver = create_driver(headless=headless, driver_path=driver_path)
    try:
        record = scrape_exhibitor(
            driver, url, user_instructions=user_instructions,
            delay=0.5, api_key=api_key
        )
        return record or {"_error": "extraction_returned_none"}
    finally:
        driver.quit()


def validate_sample_links(
    link_groups: dict,
    samples_per_group: int = 3,
    headless: bool = True,
    driver_path: str = "",
    api_key: str = "",
    delay: float = 1.0,
    user_instructions: str = "",
) -> list:
    """
    For each group of URLs, test up to samples_per_group links by running
    scrape_exhibitor() on each, then return a validation report per group.

    Args:
        link_groups: dict of {group_label: [url1, url2, ...]}
        samples_per_group: max links to test per group
        headless: whether to run browser headlessly
        driver_path: path to chromedriver
        api_key: Anthropic API key for AI fallback
        delay: seconds to wait between requests
        user_instructions: extra extraction hints

    Returns:
        list of dicts, one per group:
        {
            "group_label": str,
            "urls_tested": [str, ...],
            "results": [{"url", "confidence", "company_name",
                         "has_email", "has_phone", "has_website",
                         "passed", "_error"}, ...],
            "pass_count": int,
            "total_tested": int,
            "avg_confidence": float,
            "recommended": bool,   # True if pass_count/total >= 0.6
        }
    """
    if not link_groups:
        return []

    driver = create_driver(headless=headless, driver_path=driver_path)
    try:
        validation = []
        for group_label, urls in link_groups.items():
            sample_urls = list(urls)[:samples_per_group]
            results = []
            pass_count = 0
            confidence_sum = 0.0

            for url in sample_urls:
                try:
                    record = scrape_exhibitor(
                        driver, url,
                        user_instructions=user_instructions,
                        delay=delay,
                        api_key=api_key,
                    )
                    if record is None:
                        record = {"_error": "extraction_returned_none", "confidence": 0.0}
                except Exception as exc:
                    record = {"_error": str(exc), "confidence": 0.0}

                confidence = float(record.get("confidence") or 0.0)
                passed = confidence >= 0.4
                if passed:
                    pass_count += 1
                confidence_sum += confidence

                results.append({
                    "url": url,
                    "confidence": confidence,
                    "company_name": record.get("company_name") or "",
                    "has_email": bool(record.get("email")),
                    "has_phone": bool(record.get("phone")),
                    "has_website": bool(record.get("website")),
                    "passed": passed,
                    "_error": record.get("_error"),
                })

            total = len(results)
            avg_conf = round(confidence_sum / total, 3) if total else 0.0
            recommended = (pass_count / total >= 0.6) if total > 0 else False

            validation.append({
                "group_label": group_label,
                "urls_tested": sample_urls,
                "results": results,
                "pass_count": pass_count,
                "total_tested": total,
                "avg_confidence": avg_conf,
                "recommended": recommended,
            })

        return validation
    finally:
        driver.quit()


# ---------------------------------------------------------------------------
# Phase 1 — Collect exhibitor links (multi-strategy)
# ---------------------------------------------------------------------------

def collect_exhibitor_links(
    driver: webdriver.Chrome,
    list_url: str,
    max_count: int = 500,
    progress_callback=None,
    debug_callback=None,
) -> tuple[list[str], str]:
    """
    Collect individual exhibitor page URLs from a list page.
    Uses multi-strategy detection: container detection, URL patterns,
    link text analysis, and relative path heuristics.
    Handles pagination and infinite scroll.
    """
    parsed_base = urlparse(list_url)
    base_path = parsed_base.path.rstrip("/")
    seen = set()
    all_links = []

    def _debug(msg: str):
        if debug_callback:
            debug_callback(msg)

    def _extract_links_from_page(html: str) -> list[str]:
        soup = BeautifulSoup(html, "lxml")
        candidates = []

        # ---- Try Strategy 2 first: scoped container ----
        container = _find_exhibitor_container(soup)
        search_scope = container if container else soup

        if container:
            _debug(f"Found exhibitor container: <{container.name}> "
                   f"class={container.get('class', [])}")
        else:
            _debug("No exhibitor container found — scanning full page.")

        # ---- Collect and score all links in scope ----
        for a in search_scope.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith("#") or href.startswith("javascript"):
                continue

            absolute = urljoin(list_url, href)
            norm = _normalize_url(absolute)

            # Must be same domain
            if urlparse(absolute).netloc != parsed_base.netloc:
                continue
            # Already seen
            if norm in seen:
                continue
            # Skip self-links to the list page
            if norm == _normalize_url(list_url):
                continue

            link_text = a.get_text(strip=True)
            parent_classes = _get_parent_classes(a)
            score = _score_exhibitor_link(absolute, link_text, parent_classes, base_path)

            candidates.append((score, absolute, link_text, norm))

        # ---- Filter: only accept links above threshold ----
        # If we found a container, be more lenient (score >= 1)
        # since the container already narrows the scope.
        threshold = 1 if container else 3

        accepted = []
        for score, href, text, norm in candidates:
            if score >= threshold and norm not in seen:
                seen.add(norm)
                accepted.append(href)

        # ---- Debug: show top candidates ----
        candidates.sort(reverse=True)
        top5 = [(s, t[:40], h[-50:]) for s, h, t, _ in candidates[:5]]
        _debug(f"Top 5 candidates (score, text, url): {top5}")
        _debug(f"Accepted {len(accepted)} links (threshold={threshold})")

        return accepted

    # ---- Initial page ----
    raw_html, html = _load_page(driver, list_url)
    if not html:
        return [], "standard_html"
    all_links.extend(_extract_links_from_page(html))

    # ---- Generic detection + scroll ----
    soup = BeautifulSoup(html, "lxml")
    page_type = _detect_page_type(driver, soup, raw_html)
    _debug(f"Page type detected: {page_type}")
    _scroll_until_stable(driver, page_type, progress_callback)
    # Re-extract now that all lazy-loaded content is in the DOM;
    # the outer seen set (closure) deduplicates automatically.
    new_links = _extract_links_from_page(driver.page_source)
    if new_links:
        all_links.extend(new_links)
        if progress_callback:
            progress_callback(f"After scroll: {len(all_links)} links total")

    if progress_callback:
        progress_callback(f"Collected {len(all_links)} links...")

    # ---- Pagination loop ----
    page = 1
    while len(all_links) < max_count:
        soup = BeautifulSoup(driver.page_source, "lxml")

        # Detect "Next" / pagination button (multilingual)
        next_btn = (
            soup.find("a", string=re.compile(r"next|weiter|volgende|suivant|›|»", re.I))
            or soup.find("a", attrs={"aria-label": re.compile(r"next", re.I)})
            or soup.find("a", class_=re.compile(r"next", re.I))
            or soup.find("li", class_=re.compile(r"next", re.I))
            or soup.find("button", string=re.compile(r"next|weiter|volgende|suivant|load more|meer laden", re.I))
        )

        if next_btn:
            # It could be a <button> (click) or an <a> (navigate)
            if next_btn.name == "button":
                try:
                    sel_btn = driver.find_element(
                        By.XPATH,
                        f"//button[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'{next_btn.get_text(strip=True).lower()[:15]}')]"
                    )
                    sel_btn.click()
                    time.sleep(2.0)
                    new_links = _extract_links_from_page(driver.page_source)
                    if new_links:
                        all_links.extend(new_links)
                        page += 1
                        if progress_callback:
                            progress_callback(f"Page {page}: collected {len(all_links)} links...")
                        continue
                except Exception:
                    pass  # fall through to scroll
            else:
                href = next_btn.get("href") or (next_btn.find("a") and next_btn.find("a").get("href"))
                if href and not href.startswith("#"):
                    next_url = urljoin(list_url, href)
                    if _normalize_url(next_url) == _normalize_url(list_url):
                        break  # Same URL = no real pagination
                    _, html = _load_page(driver, next_url)
                    if not html:
                        break
                    new_links = _extract_links_from_page(html)
                    if not new_links:
                        break
                    all_links.extend(new_links)
                    page += 1
                    if progress_callback:
                        progress_callback(f"Page {page}: collected {len(all_links)} links...")
                    continue

        # ---- Try "Load More" buttons ----
        load_more = soup.find(
            "button", string=re.compile(r"load more|show more|meer tonen|mehr anzeigen|voir plus", re.I)
        ) or soup.find(
            "a", string=re.compile(r"load more|show more|meer tonen|mehr anzeigen|voir plus", re.I)
        )
        if load_more:
            try:
                text_hint = load_more.get_text(strip=True).lower()[:20]
                sel_btn = driver.find_element(
                    By.XPATH,
                    f"//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'{text_hint}')]"
                )
                sel_btn.click()
                time.sleep(2.0)
                new_links = _extract_links_from_page(driver.page_source)
                if new_links:
                    all_links.extend(new_links)
                    page += 1
                    if progress_callback:
                        progress_callback(f"Load more: collected {len(all_links)} links...")
                    continue
            except Exception:
                pass

        # ---- Try infinite scroll ----
        prev_count = len(driver.find_elements(By.TAG_NAME, "a"))
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(2.0)
        new_count = len(driver.find_elements(By.TAG_NAME, "a"))
        if new_count > prev_count:
            new_links = _extract_links_from_page(driver.page_source)
            if new_links:
                all_links.extend(new_links)
                if progress_callback:
                    progress_callback(f"Scroll loaded {len(all_links)} links...")
                continue

        break  # No more pages or scroll content

    _debug(f"Total exhibitor links collected: {len(all_links[:max_count])}")
    return all_links[:max_count], page_type


# ---------------------------------------------------------------------------
# Phase 2 — Scrape individual exhibitor page
# ---------------------------------------------------------------------------

def scrape_exhibitor(
    driver: webdriver.Chrome,
    url: str,
    user_instructions: str = "",
    delay: float = 1.5,
    api_key: str = "",
) -> dict | None:
    """
    Load an exhibitor page and extract all fields.
    Returns a record dict or None on hard failure.
    """
    time.sleep(delay)

    try:
        _, html = _load_page(driver, url)
    except WebDriverException as e:
        return {"exhibitor_url": url, "_error": f"load_failed: {e}", "company_name": None}

    if not html:
        return {"exhibitor_url": url, "_error": "empty_page", "company_name": None}

    if _detect_captcha(html):
        return {"exhibitor_url": url, "_error": "captcha_detected", "company_name": None}

    soup = BeautifulSoup(html, "lxml")
    record = extract_all(soup, html, url)

    # AI fallback if confidence is below threshold
    if record["confidence"] < AI_CONFIDENCE_THRESHOLD:
        try:
            ai_data = extract_with_ai(html, record, user_instructions, api_key=api_key)
            # Merge: heuristic wins on non-null values
            for field, value in ai_data.items():
                if value and not record.get(field):
                    record[field] = value
            # Recalculate confidence after merge
            record["confidence"] = calculate_confidence(record)
        except Exception as e:
            record["_ai_error"] = str(e)

    return record


# ---------------------------------------------------------------------------
# Checkpoint helpers
# ---------------------------------------------------------------------------

def _checkpoint_path(session_id: str) -> str:
    return os.path.join(
        os.path.dirname(__file__), f"session_{session_id}.json"
    )


def save_checkpoint(session_id: str, url: str, scraped: list, remaining: list):
    data = {"url": url, "scraped": scraped, "remaining_urls": remaining}
    with open(_checkpoint_path(session_id), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_checkpoint(session_id: str) -> dict | None:
    path = _checkpoint_path(session_id)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def list_checkpoints() -> list[str]:
    """Return session IDs of available checkpoint files."""
    folder = os.path.dirname(__file__)
    files = [f for f in os.listdir(folder) if f.startswith("session_") and f.endswith(".json")]
    return sorted(files, reverse=True)


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------

def run_scraper(
    url: str,
    user_instructions: str = "",
    max_exhibitors: int = 500,
    delay: float = 1.5,
    headless: bool = True,
    driver_path: str = "",
    api_key: str = "",
    session_id: str = "",
    resume_data: dict | None = None,
    pre_inspection: dict | None = None,
):
    """
    Generator that yields status dicts throughout the scrape.

    Yield types:
      {"phase": "navigation",  "result": {...}}
      {"phase": "nav_confirmed","list_url": str}
      {"phase": "collecting",  "count": int}
      {"phase": "collecting_debug", "message": str}
      {"phase": "scraping",    "done": int, "total": int, "record": dict}
      {"phase": "captcha",     "url": str}
      {"phase": "error",       "url": str, "message": str}
      {"phase": "done",        "dataframe": pd.DataFrame, "errors": list}
    """
    if not session_id:
        session_id = datetime.now().strftime("%Y%m%d_%H%M%S")

    driver = create_driver(headless=headless, driver_path=driver_path)

    scraped_records = []
    errors = []
    seen_names = set()
    seen_urls = set()

    try:
        # ---------- RESUME from checkpoint ----------
        if resume_data:
            scraped_records = resume_data.get("scraped", [])
            remaining_urls = resume_data.get("remaining_urls", [])
            for r in scraped_records:
                seen_urls.add(_normalize_url(r.get("exhibitor_url", "")))
                if r.get("company_name"):
                    seen_names.add(r["company_name"].lower().strip())
            list_url = resume_data.get("url", url)
        else:
            # ---------- PHASE 0: Smart navigation ----------
            if pre_inspection and pre_inspection.get("list_url"):
                # Inspection already found the list URL — skip Phase 0
                list_url = pre_inspection["list_url"]
                yield {"phase": "navigation", "result": {
                    "url": list_url,
                    "method": pre_inspection.get("nav_method", "pre_inspected"),
                    "confidence": pre_inspection.get("nav_confidence", 1.0),
                }}
            else:
                nav_result = find_exhibitor_list_url(driver, url, api_key=api_key)
                yield {"phase": "navigation", "result": nav_result}
                list_url = nav_result["url"]

            # ---------- PHASE 1: Collect links ----------
            # Collect debug messages to yield after collection completes
            _debug_messages = []

            def _debug_cb(msg):
                _debug_messages.append(msg)

            yield {"phase": "collecting", "count": 0}
            remaining_urls, page_type = collect_exhibitor_links(
                driver, list_url, max_count=max_exhibitors,
                debug_callback=_debug_cb,
            )
            # Note: page_type_detected is yielded after collect_exhibitor_links returns,
            # so the detection banner appears after the scroll is already complete.
            # This is a known UI ordering quirk — see plan for details.
            yield {"phase": "page_type_detected", "page_type": page_type}
            # Yield debug info so UI can display it
            for msg in _debug_messages:
                yield {"phase": "collecting_debug", "message": msg}
            yield {"phase": "collecting", "count": len(remaining_urls)}

        total = len(remaining_urls)

        # ---------- PHASE 2: Scrape details ----------
        for i, exhibitor_url in enumerate(remaining_urls):
            norm = _normalize_url(exhibitor_url)
            if norm in seen_urls:
                continue

            record = scrape_exhibitor(
                driver, exhibitor_url, user_instructions, delay=delay, api_key=api_key
            )

            if record is None:
                continue

            error = record.get("_error")
            if error == "captcha_detected":
                yield {"phase": "captcha", "url": exhibitor_url}
                errors.append({"url": exhibitor_url, "error": "captcha_detected"})
                continue

            if error:
                errors.append({"url": exhibitor_url, "error": error})
                yield {"phase": "error", "url": exhibitor_url, "message": error}
                continue

            # Duplicate check by company name
            name_key = (record.get("company_name") or "").lower().strip()
            if name_key and name_key in seen_names:
                continue
            if name_key:
                seen_names.add(name_key)
            seen_urls.add(norm)

            # Remove internal keys before storing
            clean = {k: v for k, v in record.items() if not k.startswith("_")}
            scraped_records.append(clean)

            yield {
                "phase": "scraping",
                "done": len(scraped_records),
                "total": total,
                "record": clean,
            }

            # Checkpoint every N records
            if len(scraped_records) % CHECKPOINT_EVERY == 0:
                remaining_left = remaining_urls[i + 1:]
                save_checkpoint(session_id, list_url, scraped_records, remaining_left)

    finally:
        driver.quit()

    df = pd.DataFrame(scraped_records)
    # Reorder columns for readability
    preferred_order = [
        "company_name", "country", "city", "address", "postal_code",
        "phone", "email", "website", "linkedin", "social_links",
        "exhibitor_url", "confidence",
    ]
    existing = [c for c in preferred_order if c in df.columns]
    extra = [c for c in df.columns if c not in preferred_order]
    df = df[existing + extra]

    yield {"phase": "done", "dataframe": df, "errors": errors, "session_id": session_id}
