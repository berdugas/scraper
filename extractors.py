"""
Heuristic field extractors for the universal exhibition scraper.
Each function accepts a BeautifulSoup object (and optionally raw HTML / base URL)
and returns a string value or None.
"""

import re
from urllib.parse import urlparse, urljoin
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Social media domains to exclude when looking for a company website
# ---------------------------------------------------------------------------
SOCIAL_DOMAINS = {
    "linkedin.com", "facebook.com", "twitter.com", "x.com",
    "instagram.com", "youtube.com", "xing.com", "tiktok.com",
    "pinterest.com", "vimeo.com", "flickr.com",
}

# ---------------------------------------------------------------------------
# Company name
# ---------------------------------------------------------------------------

def extract_company_name(soup: BeautifulSoup) -> str | None:
    # 1. schema.org Organization name
    for tag in soup.find_all(attrs={"itemprop": "name"}):
        text = tag.get_text(strip=True)
        if text:
            return text

    # 2. Open Graph title
    og = soup.find("meta", property="og:title")
    if og and og.get("content"):
        return og["content"].strip()

    # 3. Common CSS classes / IDs
    class_candidates = [
        "company-name", "exhibitor-name", "exhibitor__name",
        "company_name", "organisation-name", "profile-name",
        "Firmanaam",  # used by some Belgian exhibition sites
    ]
    for cls in class_candidates:
        tag = soup.find(class_=cls) or soup.find(id=cls)
        if tag:
            text = tag.get_text(strip=True)
            if text:
                return text

    # 4. First <h1> on the page
    h1 = soup.find("h1")
    if h1:
        text = h1.get_text(strip=True)
        if text:
            return text

    # 5. <title> tag (strip common suffixes like " | ExhibitionName")
    title = soup.find("title")
    if title:
        text = title.get_text(strip=True)
        if "|" in text:
            text = text.split("|")[0].strip()
        if text:
            return text

    return None


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

_EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")

def extract_email(soup: BeautifulSoup, html: str = "") -> str | None:
    # 1. mailto: href
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().startswith("mailto:"):
            email = href[7:].split("?")[0].strip()
            if email:
                return email

    # 2. Regex over raw HTML (catches obfuscated or plain-text emails)
    if html:
        match = _EMAIL_REGEX.search(html)
        if match:
            return match.group(0)

    return None


# ---------------------------------------------------------------------------
# Phone
# ---------------------------------------------------------------------------

_PHONE_REGEX = re.compile(
    r"(\+?[\d\s\-\.\(\)]{7,20})"
)

def extract_phone(soup: BeautifulSoup, html: str = "") -> str | None:
    # 1. tel: href
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().startswith("tel:"):
            phone = href[4:].strip()
            if phone:
                return phone

    # 2. itemprop="telephone"
    tag = soup.find(attrs={"itemprop": "telephone"})
    if tag:
        text = tag.get_text(strip=True)
        if text:
            return text

    # 3. Common classes
    for cls in ("phone", "telephone", "tel", "phone-number", "contact-phone"):
        tag = soup.find(class_=cls)
        if tag:
            text = tag.get_text(strip=True)
            if text:
                return text

    # 4. Regex over raw HTML as last resort
    if html:
        match = _PHONE_REGEX.search(html)
        if match:
            candidate = match.group(0).strip()
            # Must have at least 7 digits
            if len(re.sub(r"\D", "", candidate)) >= 7:
                return candidate

    return None


# ---------------------------------------------------------------------------
# Company website
# ---------------------------------------------------------------------------

def extract_website(soup: BeautifulSoup, base_url: str = "") -> str | None:
    base_domain = urlparse(base_url).netloc.lower().lstrip("www.") if base_url else ""

    # 1. itemprop="url"
    tag = soup.find(attrs={"itemprop": "url"})
    if tag:
        url = tag.get("href") or tag.get("content") or tag.get_text(strip=True)
        if url and url.startswith("http"):
            return url.strip()

    # 2. Common classes / link text hints
    class_candidates = ["website", "website-link", "web", "company-website", "ex-contact-box__website-link"]
    for cls in class_candidates:
        tag = soup.find(class_=cls)
        if tag:
            href = tag.get("href") or (tag.find("a") and tag.find("a").get("href"))
            if href and href.startswith("http"):
                return href.strip()

    # 3. All external links — pick one that isn't social and isn't the base site
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.startswith("http"):
            continue
        parsed = urlparse(href)
        domain = parsed.netloc.lower().lstrip("www.")
        if domain == base_domain:
            continue
        if any(s in domain for s in SOCIAL_DOMAINS):
            continue
        return href

    return None


# ---------------------------------------------------------------------------
# LinkedIn
# ---------------------------------------------------------------------------

def extract_linkedin(soup: BeautifulSoup) -> str | None:
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "linkedin.com" in href.lower():
            return href.strip()
    return None


# ---------------------------------------------------------------------------
# Other social links
# ---------------------------------------------------------------------------

_SOCIAL_KEYWORDS = {
    "facebook.com": "facebook",
    "twitter.com": "twitter",
    "x.com": "twitter",
    "instagram.com": "instagram",
    "xing.com": "xing",
    "youtube.com": "youtube",
    "tiktok.com": "tiktok",
}

def extract_social_links(soup: BeautifulSoup) -> dict:
    """Returns a dict of {platform: url} for found social links (excludes LinkedIn)."""
    found = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        for domain, platform in _SOCIAL_KEYWORDS.items():
            if domain in href and platform not in found:
                found[platform] = a["href"].strip()
    return found


# ---------------------------------------------------------------------------
# Address / city / country
# ---------------------------------------------------------------------------

def extract_address(soup: BeautifulSoup) -> dict:
    """
    Returns a dict with keys: address, city, postal_code, country.
    Uses schema.org first, then common class patterns.
    """
    result = {"address": None, "city": None, "postal_code": None, "country": None}

    # 1. schema.org / microdata
    _itemprop_map = {
        "streetAddress": "address",
        "addressLocality": "city",
        "postalCode": "postal_code",
        "addressCountry": "country",
        "addressRegion": "city",  # fallback
    }
    for prop, key in _itemprop_map.items():
        tag = soup.find(attrs={"itemprop": prop})
        if tag and not result[key]:
            result[key] = tag.get_text(strip=True) or tag.get("content", "").strip()

    # 2. JSON-LD
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            import json
            data = json.loads(script.string or "")
            address = data.get("address", {})
            if isinstance(address, dict):
                result["address"] = result["address"] or address.get("streetAddress")
                result["city"] = result["city"] or address.get("addressLocality")
                result["postal_code"] = result["postal_code"] or address.get("postalCode")
                result["country"] = result["country"] or address.get("addressCountry")
        except Exception:
            pass

    # 3. Common CSS classes fallback
    class_map = {
        "address": ["address", "company-address", "street-address", "vcard-address",
                    "contact-address", "exhibitor-address", "ex-contact-box__address-field-full-address"],
        "city": ["city", "locality", "town"],
        "postal_code": ["postal-code", "zip", "postcode", "zip-code"],
        "country": ["country", "nation", "country-name"],
    }
    for key, classes in class_map.items():
        if not result[key]:
            for cls in classes:
                tag = soup.find(class_=cls)
                if tag:
                    text = tag.get_text(strip=True)
                    if text:
                        result[key] = text
                        break

    return result


def extract_country(soup: BeautifulSoup, html: str = "") -> str | None:
    addr = extract_address(soup)
    if addr.get("country"):
        return addr["country"]
    return None


# ---------------------------------------------------------------------------
# Confidence scoring
# ---------------------------------------------------------------------------

_CONFIDENCE_WEIGHTS = {
    "company_name": 0.30,
    "email": 0.15,
    "phone": 0.15,
    "website": 0.15,
    "country": 0.15,
    "address": 0.10,
}

def calculate_confidence(record: dict) -> float:
    """
    Returns a confidence score 0.0–1.0 based on core fields only.
    linkedin, social_links, postal_code, city are NOT part of this score —
    they are extracted freely but never trigger the AI fallback on their own.
    """
    score = 0.0
    for field, weight in _CONFIDENCE_WEIGHTS.items():
        value = record.get(field)
        if value and str(value).strip():
            score += weight
    return round(score, 3)


# ---------------------------------------------------------------------------
# Full heuristic extraction (convenience wrapper)
# ---------------------------------------------------------------------------

def extract_all(soup: BeautifulSoup, html: str, base_url: str) -> dict:
    """
    Run all heuristic extractors and return a unified record dict.
    """
    addr = extract_address(soup)
    social = extract_social_links(soup)

    record = {
        "company_name": extract_company_name(soup),
        "email": extract_email(soup, html),
        "phone": extract_phone(soup, html),
        "website": extract_website(soup, base_url),
        "linkedin": extract_linkedin(soup),
        "address": addr.get("address"),
        "city": addr.get("city"),
        "postal_code": addr.get("postal_code"),
        "country": addr.get("country"),
        "social_links": ", ".join(f"{k}: {v}" for k, v in social.items()) if social else None,
        "exhibitor_url": base_url,
    }

    record["confidence"] = calculate_confidence(record)
    return record
