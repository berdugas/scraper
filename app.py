"""
Universal Exhibition Scraper — Streamlit UI
Run with: streamlit run app.py
"""

import os
from datetime import datetime

import pandas as pd
import streamlit as st

from scraper import (
    run_scraper, list_checkpoints, load_checkpoint, inspect_page,
    explore_page, test_sample_link, validate_sample_links,
)

# ---------------------------------------------------------------------------
# Page type labels (full labels for expander/banner, short for metric tile)
# ---------------------------------------------------------------------------

_PAGE_TYPE_LABELS = {
    "algolia":         "Algolia InstantSearch (EasyFairs)",
    "react":           "React (JS-rendered)",
    "nextjs":          "Next.js (JS-rendered)",
    "nuxt":            "Nuxt.js (JS-rendered)",
    "angular":         "Angular (JS-rendered)",
    "vue":             "Vue.js (JS-rendered)",
    "dynamic_unknown": "Dynamic / Unknown JS Framework",
    "standard_html":   "Standard HTML",
}

_PAGE_TYPE_SHORT = {
    "algolia":         "Algolia",
    "react":           "React",
    "nextjs":          "Next.js",
    "nuxt":            "Nuxt.js",
    "angular":         "Angular",
    "vue":             "Vue.js",
    "dynamic_unknown": "Dynamic JS",
    "standard_html":   "Standard HTML",
}

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Universal Exhibition Scraper",
    page_icon="🌐",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Session state initialization
# ---------------------------------------------------------------------------

if "results_df" not in st.session_state:
    st.session_state.results_df = pd.DataFrame()
if "errors" not in st.session_state:
    st.session_state.errors = []
if "inspection_result" not in st.session_state:
    st.session_state.inspection_result = None
if "inspection_confirmed" not in st.session_state:
    st.session_state.inspection_confirmed = False
if "last_inspected_url" not in st.session_state:
    st.session_state.last_inspected_url = ""
if "explorer_result" not in st.session_state:
    st.session_state.explorer_result = None
if "sample_test_result" not in st.session_state:
    st.session_state.sample_test_result = None
if "explorer_mode" not in st.session_state:
    st.session_state.explorer_mode = False
if "selected_container_pattern" not in st.session_state:
    st.session_state.selected_container_pattern = None
if "validation_results" not in st.session_state:
    st.session_state.validation_results = None
if "validation_auto_selected" not in st.session_state:
    st.session_state.validation_auto_selected = False
if "link_group_sections" not in st.session_state:
    st.session_state.link_group_sections = {}

# ---------------------------------------------------------------------------
# Sidebar — settings
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("Settings")

    api_key = st.text_input(
        "Anthropic API Key",
        type="password",
        value=os.getenv("ANTHROPIC_API_KEY", ""),
        help="Required for AI fallback extraction. Get yours at console.anthropic.com",
    )

    driver_path = st.text_input(
        "ChromeDriver Path (optional)",
        value="",
        placeholder=r"C:\path\to\chromedriver.exe",
        help="Leave blank to use ChromeDriver from PATH",
    )

    headless = st.checkbox("Headless mode (hide browser)", value=True)

    delay = st.slider(
        "Delay between requests (seconds)",
        min_value=0.5,
        max_value=5.0,
        value=1.5,
        step=0.5,
        help="Higher delay = less likely to be blocked",
    )

    max_exhibitors = st.number_input(
        "Max exhibitors to scrape",
        min_value=1,
        max_value=5000,
        value=100,
        step=10,
    )

    st.divider()

    # Resume section
    st.subheader("Resume a Previous Session")
    checkpoints = list_checkpoints()
    if checkpoints:
        selected_checkpoint = st.selectbox(
            "Available sessions",
            options=["— Start fresh —"] + checkpoints,
        )
    else:
        selected_checkpoint = "— Start fresh —"
        st.info("No saved sessions found.")

# ---------------------------------------------------------------------------
# Main panel — inputs
# ---------------------------------------------------------------------------

st.title("Universal Exhibition Scraper")
st.caption(
    "Paste any exhibition website URL — the scraper handles navigation, "
    "link collection, and detail extraction automatically."
)

url_input = st.text_input(
    "Exhibition Website URL",
    placeholder="https://www.example-exhibition.com",
)

instructions_input = st.text_area(
    "Additional Instructions (optional)",
    placeholder=(
        "e.g. Also extract booth number and product category if available.\n"
        "Focus on companies from Germany and Netherlands."
    ),
    height=100,
)

# ---------------------------------------------------------------------------
# URL change detection — reset inspection when URL is edited
# ---------------------------------------------------------------------------

if url_input.strip() != st.session_state.last_inspected_url:
    if st.session_state.inspection_result is not None:
        st.session_state.inspection_result = None
        st.session_state.inspection_confirmed = False
        st.session_state.explorer_result = None
        st.session_state.sample_test_result = None
        st.session_state.explorer_mode = False
        st.session_state.selected_container_pattern = None
        st.session_state.validation_results = None
        st.session_state.validation_auto_selected = False

# ---------------------------------------------------------------------------
# Dual buttons: Quick Inspect / Page Explorer
# ---------------------------------------------------------------------------

col_inspect, col_explore = st.columns(2)
with col_inspect:
    inspect_btn = st.button(
        "Quick Inspect",
        use_container_width=True,
        disabled=not url_input.strip(),
        help="Fast check: link count, container detection, pagination",
    )
with col_explore:
    explore_btn = st.button(
        "Page Explorer (X-Ray)",
        use_container_width=True,
        disabled=not url_input.strip(),
        type="primary",
        help="Deep analysis: all links grouped by section, interactive elements, repeating patterns",
    )

# ---------------------------------------------------------------------------
# Button handlers — Inspect / Explore
# ---------------------------------------------------------------------------

if inspect_btn:
    st.session_state.inspection_result = None
    st.session_state.inspection_confirmed = False
    st.session_state.explorer_result = None
    st.session_state.sample_test_result = None
    st.session_state.explorer_mode = False
    st.session_state.results_df = pd.DataFrame()
    st.session_state.errors = []
    st.session_state.last_inspected_url = url_input.strip()
    st.session_state.selected_container_pattern = None
    st.session_state.validation_results = None
    st.session_state.validation_auto_selected = False

    with st.spinner("Inspecting page... (loading page, analyzing structure)"):
        result = inspect_page(
            url=url_input.strip(),
            headless=headless,
            driver_path=driver_path.strip(),
            api_key=api_key.strip(),
        )
        st.session_state.inspection_result = result
    st.rerun()

if explore_btn:
    st.session_state.inspection_result = None
    st.session_state.inspection_confirmed = False
    st.session_state.explorer_result = None
    st.session_state.sample_test_result = None
    st.session_state.explorer_mode = True
    st.session_state.results_df = pd.DataFrame()
    st.session_state.errors = []
    st.session_state.last_inspected_url = url_input.strip()
    st.session_state.selected_container_pattern = None
    st.session_state.validation_results = None
    st.session_state.validation_auto_selected = False

    with st.spinner("Analyzing page structure... (this takes 10-15 seconds)"):
        result = explore_page(
            url=url_input.strip(),
            headless=headless,
            driver_path=driver_path.strip(),
            api_key=api_key.strip(),
        )
        st.session_state.explorer_result = result
        # Also store inspection part for Confirm & Start Scraping flow
        st.session_state.inspection_result = result["inspection"]

    # Build link groups for validation from detected patterns + high-score links
    _sections = result.get("links_by_section", {})
    _link_groups = {}
    _link_group_sections = {}

    # Extract language prefix (ISO 639: 2-3 chars) for pattern prioritisation
    from urllib.parse import urlparse as _up
    _parsed_input = _up(url_input.strip())
    _path_segs = [s for s in _parsed_input.path.split("/") if s]
    _input_lang = _path_segs[0] if _path_segs and len(_path_segs[0]) <= 3 else ""

    for _pat in _sections.get("patterns", []):
        _label = _pat["label"]
        _urls = [s["url"] for s in _pat.get("sample_links", []) if s.get("url")]
        _dominant = _pat.get("dominant_section", "unknown")
        if _urls:
            _link_groups[_label] = _urls
            _link_group_sections[_label] = _dominant

    _top_links = [
        l["url"] for l in _sections.get("main_content", [])
        if l.get("score", 0) >= 3 and l.get("url")
    ]
    if _top_links:
        _link_groups["High-Score Main Content Links"] = _top_links[:5]
        _link_group_sections["High-Score Main Content Links"] = "main_content"

    # Sort so patterns whose URL prefix matches the input language come first
    if _input_lang:
        _link_groups = dict(
            sorted(
                _link_groups.items(),
                key=lambda item: (0 if f"/{_input_lang}/" in item[0] else 1),
            )
        )

    if _link_groups:
        _n_tests = sum(min(3, len(v)) for v in _link_groups.values())
        with st.spinner(
            f"Validating {_n_tests} sample links across "
            f"{len(_link_groups)} pattern group(s)..."
        ):
            _validation = validate_sample_links(
                link_groups=_link_groups,
                samples_per_group=3,
                headless=headless,
                driver_path=driver_path.strip(),
                api_key=api_key.strip(),
                delay=0.8,
                user_instructions=instructions_input.strip(),
            )
            st.session_state.validation_results = _validation
            st.session_state.link_group_sections = _link_group_sections

        # Auto-select the best recommended group
        _recommended = [v for v in _validation if v["recommended"]]
        if _recommended:
            _best = max(_recommended, key=lambda v: v["avg_confidence"])
            st.session_state.selected_container_pattern = _best["group_label"]
            st.session_state.validation_auto_selected = True

    st.rerun()


# ---------------------------------------------------------------------------
# Link Validation Report renderer
# ---------------------------------------------------------------------------

def _render_validation_report():
    """Render the auto-validation report card beneath the Page Summary."""
    validation = st.session_state.get("validation_results")
    if not validation:
        return

    st.subheader("Link Validation Report")

    if st.session_state.get("validation_auto_selected"):
        best_label = st.session_state.selected_container_pattern
        st.success(
            f"We automatically selected the best pattern for you: **{best_label}**  \n"
            "You can override this selection using the buttons below."
        )

    section_map = st.session_state.get("link_group_sections", {})
    _section_display = {
        "main_content": "🟢 Links sourced from: Main Content",
        "navigation":   "🟡 Links sourced from: Navigation (may not be exhibitor pages)",
        "footer":       "🟡 Links sourced from: Footer (may not be exhibitor pages)",
        "header":       "🟡 Links sourced from: Header (may not be exhibitor pages)",
        "sidebar":      "🟠 Links sourced from: Sidebar",
        "other":        "⚪ Links sourced from: Unclassified section",
        "unknown":      "⚪ Links sourced from: Unknown",
    }

    for group in validation:
        label = group["group_label"]
        pass_count = group["pass_count"]
        total = group["total_tested"]
        avg_conf = group["avg_confidence"]
        recommended = group["recommended"]
        results = group["results"]

        # Choose status icon and colour
        if recommended and pass_count == total and total > 0:
            icon = "✅"
            banner_fn = st.success
        elif recommended:
            icon = "⚠️"
            banner_fn = st.warning
        else:
            icon = "❌"
            banner_fn = st.error

        banner_fn(
            f"{icon} **{label}**  \n"
            f"Tested {total} link(s) → **{pass_count}/{total} contained usable company data**"
            + (f"  (avg confidence: {avg_conf:.0%})" if total > 0 else "")
        )
        dominant = section_map.get(label, "unknown")
        st.caption(_section_display.get(dominant, f"Links sourced from: {dominant}"))

        # Details table
        if results:
            rows = []
            for r in results:
                rows.append({
                    "Company Name": r["company_name"] or "—",
                    "Email": "✓" if r["has_email"] else "✗",
                    "Phone": "✓" if r["has_phone"] else "✗",
                    "Website": "✓" if r["has_website"] else "✗",
                    "Confidence": f"{r['confidence']:.0%}",
                    "Status": "Pass" if r["passed"] else "Fail",
                })
            st.dataframe(
                pd.DataFrame(rows),
                use_container_width=True,
                hide_index=True,
            )

            # Show any errors
            errors = [r for r in results if r.get("_error")]
            if errors:
                with st.expander("Extraction errors"):
                    for r in errors:
                        st.caption(f"{r['url']}: {r['_error']}")

        # "Use This Pattern" button
        safe_key = label.replace(" ", "_").replace("/", "_").replace("*", "X")
        if st.button(
            f"{'✓ ' if recommended else ''}Use This Pattern for Scraping",
            key=f"val_use_{safe_key}",
            type="primary" if recommended else "secondary",
        ):
            st.session_state.selected_container_pattern = label
            st.session_state.validation_auto_selected = False
            st.success(f"Pattern selected: **{label}**")

    st.divider()


# ---------------------------------------------------------------------------
# Explorer UI rendering
# ---------------------------------------------------------------------------

def _render_explorer():
    """Render the full Page Explorer (X-Ray) UI from session state."""
    er = st.session_state.explorer_result
    insp = er["inspection"]

    st.divider()

    # ---- Status banner ----
    if insp["page_loaded"] and insp["link_count"] > 0 and not insp["captcha_detected"]:
        st.success(
            f"Page loaded successfully — **{insp['link_count']} exhibitor links** "
            f"detected on page 1"
        )
    elif insp["captcha_detected"]:
        st.error("CAPTCHA detected on this page — scraping will likely be blocked")
    elif insp["link_count"] == 0:
        st.warning("No exhibitor links found on this page")
    elif not insp["page_loaded"]:
        st.error("Failed to load page")
    else:
        st.info("Page analysis complete")

    # ---- Page Summary ----
    st.subheader("Page Summary")
    summary = er.get("summary", {})
    c1, c2, c3, c4, c5, c6 = st.columns([1, 1, 1, 1, 1, 2])
    c1.metric("Links", summary.get("total_links", 0))
    c2.metric("Buttons", summary.get("total_buttons", 0))
    c3.metric("Forms", summary.get("total_forms", 0))
    c4.metric("Inputs", summary.get("total_inputs", 0))
    c5.metric("Repeating Patterns", len(er.get("repeating_structures", [])))
    _pt = insp.get("page_type") or "standard_html"
    c6.metric("Page Type", _PAGE_TYPE_SHORT.get(_pt, _pt))

    # ---- Validation Report (auto, appears after explore) ----
    _render_validation_report()

    # ---- Tabbed sections ----
    tab_links, tab_interactive, tab_patterns, tab_test = st.tabs([
        "Links by Section",
        "Buttons & Interactive",
        "Repeating Structures",
        "Test a Sample Link",
    ])

    # ---- TAB 1: Links by Section ----
    with tab_links:
        sections = er.get("links_by_section", {})

        # Show pattern highlights at top with sample links
        patterns = sections.get("patterns", [])
        if patterns:
            for pat in patterns:
                st.info(f"**Pattern detected:** {pat['label']}")
                samples = pat.get("sample_links", [])
                if samples:
                    sample_lines = "  \n".join(
                        f"- {s['text']} — `{s['url'][-50:]}`" if s.get("text")
                        else f"- `{s['url'][-60:]}`"
                        for s in samples
                    )
                    st.caption(f"Examples:\n{sample_lines}")

        # Section display order
        section_order = [
            ("main_content", "Main Content"),
            ("header", "Header"),
            ("navigation", "Navigation"),
            ("sidebar", "Sidebar"),
            ("footer", "Footer"),
            ("other", "Other / Unclassified"),
        ]

        any_links = False
        for section_key, section_label in section_order:
            links = sections.get(section_key, [])
            if not links:
                continue
            any_links = True
            expanded = (section_key == "main_content")

            with st.expander(f"{section_label} ({len(links)} links)", expanded=expanded):
                df = pd.DataFrame(links)
                display_cols = [c for c in ["score", "text", "url"] if c in df.columns]
                if display_cols:
                    st.dataframe(
                        df[display_cols],
                        use_container_width=True,
                        column_config={
                            "score": st.column_config.NumberColumn("Score", width="small"),
                            "text": st.column_config.TextColumn("Link Text", width="medium"),
                            "url": st.column_config.LinkColumn("URL", width="large"),
                        },
                    )

        if not any_links:
            st.warning(
                "No links found on this page. The page may load content via JavaScript. "
                "Try disabling headless mode."
            )

    # ---- TAB 2: Buttons & Interactive Elements ----
    with tab_interactive:
        elements = er.get("interactive_elements", [])
        if not elements:
            st.info("No interactive elements found beyond standard links.")
        else:
            # Group by type
            type_groups = [
                ("button", "Buttons"),
                ("a_button", "Button-like Links"),
                ("select", "Dropdowns / Select Elements"),
                ("input", "Input Fields"),
            ]

            for elem_type, label in type_groups:
                group = [e for e in elements if e["type"] == elem_type]
                if not group:
                    continue
                st.markdown(f"**{label}** ({len(group)})")

                rows = []
                for e in group:
                    row = {
                        "Text": e.get("text", ""),
                        "Action": e.get("inferred_action", "unknown"),
                        "Selector": e.get("selector", ""),
                    }
                    if elem_type == "select" and e.get("options"):
                        opts = e["options"]
                        row["Options"] = ", ".join(opts[:5])
                        if len(opts) > 5:
                            row["Options"] += f"... (+{len(opts) - 5} more)"
                    if elem_type == "input":
                        row["Input Type"] = e.get("input_type", "")
                    rows.append(row)

                st.dataframe(pd.DataFrame(rows), use_container_width=True)

    # ---- TAB 3: Repeating Structures ----
    with tab_patterns:
        structures = er.get("repeating_structures", [])
        if not structures:
            st.info("No clear repeating DOM structures detected.")
        else:
            for i, struct in enumerate(structures):
                conf_pct = f"{struct['confidence']:.0%}"
                with st.expander(
                    f"Pattern {i + 1}: `{struct['css_selector']}` "
                    f"({struct['count']} elements, {conf_pct} confidence)",
                    expanded=(i == 0),
                ):
                    col_l, col_r = st.columns([1, 1])
                    with col_l:
                        st.markdown(f"**CSS Selector:** `{struct['css_selector']}`")
                        st.markdown(f"**Count:** {struct['count']}")
                        st.markdown(f"**Contains Links:** {'Yes' if struct['has_links'] else 'No'}")
                        st.markdown(f"**Avg. Children:** {struct['avg_children']:.1f}")
                    with col_r:
                        if struct.get("sample_texts"):
                            st.markdown("**Sample Items:**")
                            for txt in struct["sample_texts"][:5]:
                                st.text(f"  - {txt}")

                    st.markdown("**Sample HTML Structure:**")
                    st.code(struct["sample_structure"], language="html")

                    # Action buttons
                    btn_col1, btn_col2 = st.columns([3, 1])
                    with btn_col1:
                        if st.button(
                            f"Use This Pattern for Scraping",
                            key=f"use_pattern_{i}",
                        ):
                            st.session_state.selected_container_pattern = struct["css_selector"]
                            st.success(
                                f"Pattern saved! The scraper will look for links inside "
                                f"`{struct['css_selector']}`"
                            )
                    with btn_col2:
                        st.code(struct["css_selector"])

    # ---- TAB 4: Test a Sample Link ----
    with tab_test:
        exhibitor_links = insp.get("links", [])
        if not exhibitor_links:
            st.warning("No exhibitor links detected to test.")
        else:
            # Build dropdown options
            link_options = {}
            for l in exhibitor_links[:50]:  # cap at 50 for dropdown
                label = f"{l['text'][:50]} ({l['url'][-40:]})" if l['text'] else l['url'][-60:]
                link_options[label] = l["url"]

            selected_label = st.selectbox(
                "Select an exhibitor link to test",
                options=list(link_options.keys()),
            )
            selected_url = link_options.get(selected_label, "")

            test_btn = st.button("Test This Link", type="primary")

            if test_btn and selected_url:
                with st.spinner("Loading exhibitor page and extracting data..."):
                    test_result = test_sample_link(
                        url=selected_url,
                        headless=headless,
                        driver_path=driver_path.strip(),
                        api_key=api_key.strip(),
                        user_instructions=instructions_input.strip(),
                    )
                    st.session_state.sample_test_result = test_result
                st.rerun()

            # Display test results
            if st.session_state.sample_test_result:
                tr = st.session_state.sample_test_result

                st.divider()

                if tr.get("_error"):
                    st.error(f"Extraction failed: {tr['_error']}")
                else:
                    st.success(
                        f"Extraction complete — Confidence: "
                        f"**{tr.get('confidence', 0):.0%}**"
                    )

                    # Show fields with visual indicators
                    fields = [
                        ("company_name", "Company Name"),
                        ("email", "Email"),
                        ("phone", "Phone"),
                        ("website", "Website"),
                        ("address", "Address"),
                        ("city", "City"),
                        ("postal_code", "Postal Code"),
                        ("country", "Country"),
                        ("linkedin", "LinkedIn"),
                        ("social_links", "Social Links"),
                    ]

                    col_a, col_b = st.columns(2)
                    for idx, (field_key, field_label) in enumerate(fields):
                        value = tr.get(field_key)
                        target = col_a if idx % 2 == 0 else col_b
                        with target:
                            if value and str(value).strip():
                                st.markdown(f"**{field_label}:** {value}")
                            else:
                                st.markdown(
                                    f"**{field_label}:** *not found*"
                                )

                    st.caption(f"Source: {tr.get('exhibitor_url', selected_url)}")

    # ---- Selected pattern indicator ----
    if st.session_state.selected_container_pattern:
        st.divider()
        auto = st.session_state.get("validation_auto_selected", False)
        prefix = "Auto-selected" if auto else "Selected"
        st.info(
            f"{prefix} pattern: `{st.session_state.selected_container_pattern}` — "
            f"this will be used to scope link detection during scraping."
        )


# ---------------------------------------------------------------------------
# Quick Inspect results display (existing flow — unchanged)
# ---------------------------------------------------------------------------

def _render_quick_inspect():
    """Render the quick inspection results (simple view)."""
    r = st.session_state.inspection_result

    st.divider()

    # ---- Status banner ----
    if r["page_loaded"] and r["link_count"] > 0 and not r["captcha_detected"]:
        st.success(
            f"Page loaded successfully — **{r['link_count']} exhibitor links** "
            f"detected on page 1"
        )
    elif r["captcha_detected"]:
        st.error("CAPTCHA detected on this page — scraping will likely be blocked")
    elif r["link_count"] == 0:
        st.warning("No exhibitor links found on this page")
    elif not r["page_loaded"]:
        st.error("Failed to load page")
    else:
        st.info("Page analysis complete")

    # ---- Summary metrics ----
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Links Found", r["link_count"])
    method_display = {
        "already_list": "List page",
        "heuristic": "Nav detected",
        "ai": "AI detected",
        "unchanged": "As entered",
    }
    col2.metric("Navigation", method_display.get(r["nav_method"], r["nav_method"]))
    col3.metric("Confidence", f"{r['nav_confidence']:.0%}")
    col4.metric("Container", "Found" if r["container_found"] else "None")

    # ---- Detected links table ----
    if r["links"]:
        st.subheader("Detected Exhibitor Links")
        links_df = pd.DataFrame(r["links"])
        display_links = links_df[["score", "text", "url"]].copy()
        display_links.columns = ["Score", "Link Text", "URL"]
        st.dataframe(
            display_links,
            use_container_width=True,
            column_config={
                "Score": st.column_config.NumberColumn(width="small"),
                "Link Text": st.column_config.TextColumn(width="medium"),
                "URL": st.column_config.LinkColumn(width="large"),
            },
        )

    # ---- Page structure details (expandable) ----
    with st.expander("Page Structure Details", expanded=False):
        col_left, col_right = st.columns(2)
        with col_left:
            st.markdown("**Navigation**")
            st.text(f"Input URL:       {r['input_url']}")
            st.text(f"List URL:        {r['list_url']}")
            st.text(f"Method:          {r['nav_method']}")
            st.text(f"Page Title:      {r['page_title'] or 'N/A'}")
            _pt = r.get("page_type") or "standard_html"
            st.text(f"Page Type:       {_PAGE_TYPE_LABELS.get(_pt, _pt)}")
            st.text(f"HTML Size:       {r['html_length']:,} chars")

        with col_right:
            st.markdown("**Container & Pagination**")
            st.text(f"Container:       {r['container_selector'] or 'None'}")
            st.text(f"Score Threshold: {r['score_threshold']}")
            pag = r["pagination"]
            st.text(f"Pagination:      {pag['type'] or 'None detected'}")
            if pag.get("page_numbers"):
                st.text(f"Page Numbers:    {pag['page_numbers']}")
            if pag.get("estimated_total_pages"):
                st.text(f"Est. Pages:      {pag['estimated_total_pages']}")
            if pag.get("estimated_total_exhibitors"):
                st.text(f"Est. Total:      ~{pag['estimated_total_exhibitors']} exhibitors")

    # ---- Potential issues ----
    if r["issues"]:
        with st.expander(f"Potential Issues ({len(r['issues'])})", expanded=True):
            for issue in r["issues"]:
                if "CAPTCHA" in issue or "Failed" in issue:
                    st.error(issue)
                elif "No exhibitor" in issue or "JavaScript" in issue:
                    st.warning(issue)
                else:
                    st.info(issue)


# ---------------------------------------------------------------------------
# Render the appropriate view
# ---------------------------------------------------------------------------

# Initialize button state variables
confirm_btn = False
reset_btn = False
preview_btn = False
full_btn = False

if st.session_state.explorer_mode and st.session_state.explorer_result is not None:
    _render_explorer()

    # Action buttons below explorer
    st.divider()
    r = st.session_state.inspection_result

    if not st.session_state.inspection_confirmed:
        btn_col1, btn_col2 = st.columns([3, 1])
        with btn_col1:
            est_text = ""
            pag = r["pagination"]
            if pag.get("estimated_total_exhibitors") and pag["estimated_total_exhibitors"] > r["link_count"]:
                est_text = f" (~{pag['estimated_total_exhibitors']} est. across all pages)"
            confirm_btn = st.button(
                f"Confirm & Start Scraping ({r['link_count']} links on page 1{est_text})",
                type="primary",
                use_container_width=True,
                disabled=r["link_count"] == 0,
            )
        with btn_col2:
            reset_btn = st.button("Reset", use_container_width=True)

    if st.session_state.inspection_confirmed:
        col_p, col_f = st.columns([1, 1])
        with col_p:
            preview_btn = st.button(
                "Preview (first 5 exhibitors)", use_container_width=True
            )
        with col_f:
            full_btn = st.button(
                "Start Full Scrape", type="primary", use_container_width=True
            )

elif st.session_state.inspection_result is not None:
    _render_quick_inspect()

    # Action buttons below quick inspect
    st.divider()
    r = st.session_state.inspection_result

    if not st.session_state.inspection_confirmed:
        btn_col1, btn_col2 = st.columns([3, 1])
        with btn_col1:
            est_text = ""
            pag = r["pagination"]
            if pag.get("estimated_total_exhibitors") and pag["estimated_total_exhibitors"] > r["link_count"]:
                est_text = f" (~{pag['estimated_total_exhibitors']} est. across all pages)"
            confirm_btn = st.button(
                f"Confirm & Start Scraping ({r['link_count']} links on page 1{est_text})",
                type="primary",
                use_container_width=True,
                disabled=r["link_count"] == 0,
            )
        with btn_col2:
            reset_btn = st.button("Reset", use_container_width=True)

    if st.session_state.inspection_confirmed:
        col_p, col_f = st.columns([1, 1])
        with col_p:
            preview_btn = st.button(
                "Preview (first 5 exhibitors)", use_container_width=True
            )
        with col_f:
            full_btn = st.button(
                "Start Full Scrape", type="primary", use_container_width=True
            )


# ---------------------------------------------------------------------------
# Helper: run a scrape (preview or full)
# ---------------------------------------------------------------------------

def run_scrape(limit: int):
    if not url_input.strip():
        st.error("Please enter a URL before starting.")
        return

    resume_data = None
    if selected_checkpoint and selected_checkpoint != "— Start fresh —":
        session_id = selected_checkpoint.replace("session_", "").replace(".json", "")
        resume_data = load_checkpoint(session_id)
        if resume_data:
            st.info(
                f"Resuming session: {selected_checkpoint} — "
                f"{len(resume_data.get('scraped', []))} already scraped, "
                f"{len(resume_data.get('remaining_urls', []))} remaining."
            )

    st.session_state.results_df = pd.DataFrame()
    st.session_state.errors = []

    # ---- Status placeholders ----
    status_area = st.empty()
    nav_area = st.empty()
    debug_area = st.empty()
    progress_bar = st.empty()
    progress_text = st.empty()
    results_area = st.empty()
    errors_area = st.empty()

    records = []
    errors = []

    # Pass inspection result to skip Phase 0 navigation
    pre_inspection = st.session_state.get("inspection_result")

    generator = run_scraper(
        url=url_input.strip(),
        user_instructions=instructions_input.strip(),
        max_exhibitors=limit,
        delay=delay,
        headless=headless,
        driver_path=driver_path.strip(),
        api_key=api_key.strip(),
        resume_data=resume_data,
        pre_inspection=pre_inspection,
    )

    for event in generator:
        phase = event.get("phase")

        # ---- Phase 0: Navigation ----
        if phase == "navigation":
            result = event["result"]
            method_labels = {
                "already_list": "Page is already an exhibitor list",
                "heuristic": "Found via navigation link detection",
                "ai": "Found via AI analysis",
                "unchanged": "Using URL as-is",
                "pre_inspected": "Pre-inspected",
            }
            label = method_labels.get(result["method"], result["method"])
            nav_area.info(
                f"**Step 1 — Exhibitor list page** ({label})\n\n"
                f"`{result['url']}`"
            )

        # ---- Page type detected ----
        elif phase == "page_type_detected":
            _pt = event["page_type"]
            _label = _PAGE_TYPE_LABELS.get(_pt, _pt)
            nav_area.info(
                f"**Page type detected: {_label}**\n\n"
                f"Applying the appropriate scraping strategy..."
            )

        # ---- Phase 1: Collecting debug info ----
        elif phase == "collecting_debug":
            msg = event.get("message", "")
            with debug_area.container():
                st.caption(f"Link detection: {msg}")

        # ---- Phase 1: Collecting links ----
        elif phase == "collecting":
            count = event.get("count", 0)
            if count == 0:
                status_area.info("**Step 2 — Collecting exhibitor links...**")
            else:
                status_area.success(
                    f"**Step 2 — Found {count} exhibitor links.** "
                    f"Starting detail extraction..."
                )

        # ---- Phase 2: Scraping ----
        elif phase == "scraping":
            done = event["done"]
            total = event["total"]
            record = event["record"]
            records.append(record)

            pct = done / total if total > 0 else 0
            progress_bar.progress(pct)
            progress_text.caption(
                f"Scraping: {done} / {total} — "
                f"Latest: **{record.get('company_name', 'Unknown')}** "
                f"({record.get('country', '—')})"
            )

            # Live-update results table every 5 records
            if done % 5 == 0 or done == total:
                df = pd.DataFrame(records)
                display_cols = [c for c in [
                    "company_name", "country", "city", "phone", "email", "website"
                ] if c in df.columns]
                results_area.dataframe(df[display_cols], use_container_width=True)

        # ---- Captcha alert ----
        elif phase == "captcha":
            st.warning(
                f"Captcha detected on `{event['url']}`. "
                "Try disabling headless mode and retrying, or increase the request delay."
            )

        # ---- Error ----
        elif phase == "error":
            errors.append({"url": event["url"], "error": event["message"]})
            errors_area.caption(f"Errors so far: {len(errors)}")

        # ---- Done ----
        elif phase == "done":
            df = event["dataframe"]
            errors = event.get("errors", [])

            st.session_state.results_df = df
            st.session_state.errors = errors

            progress_bar.empty()
            progress_text.empty()
            status_area.success(
                f"Scraping complete — {len(df)} exhibitors collected."
            )
            break

    # ---- Final results display ----
    _show_results()


def _show_results():
    """Render the results table and download buttons."""
    if not st.session_state.results_df.empty:
        df = st.session_state.results_df
        st.subheader(f"Results ({len(df)} rows)")

        display_cols = [c for c in [
            "company_name", "country", "city", "address", "postal_code",
            "phone", "email", "website", "linkedin", "social_links",
            "exhibitor_url", "confidence",
        ] if c in df.columns]
        st.dataframe(df[display_cols], use_container_width=True)

        csv_bytes = df.to_csv(index=False).encode("utf-8")
        filename = f"exhibitors_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        st.download_button(
            label="Download CSV",
            data=csv_bytes,
            file_name=filename,
            mime="text/csv",
            type="primary",
        )

    # ---- Error log ----
    if st.session_state.errors:
        with st.expander(
            f"Errors ({len(st.session_state.errors)})", expanded=False
        ):
            err_df = pd.DataFrame(st.session_state.errors)
            st.dataframe(err_df, use_container_width=True)
            err_csv = err_df.to_csv(index=False).encode("utf-8")
            st.download_button(
                label="Download Error Log",
                data=err_csv,
                file_name=f"errors_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
            )


# ---------------------------------------------------------------------------
# Button handlers
# ---------------------------------------------------------------------------

if confirm_btn:
    st.session_state.inspection_confirmed = True
    st.rerun()

if reset_btn:
    st.session_state.inspection_result = None
    st.session_state.inspection_confirmed = False
    st.session_state.explorer_result = None
    st.session_state.sample_test_result = None
    st.session_state.explorer_mode = False
    st.session_state.results_df = pd.DataFrame()
    st.session_state.errors = []
    st.session_state.selected_container_pattern = None
    st.rerun()

if preview_btn:
    run_scrape(limit=5)

if full_btn:
    run_scrape(limit=int(max_exhibitors))

# ---------------------------------------------------------------------------
# Show persisted results on rerun (no buttons pressed)
# ---------------------------------------------------------------------------

if (
    not st.session_state.results_df.empty
    and not preview_btn
    and not full_btn
    and st.session_state.inspection_confirmed
):
    _show_results()
