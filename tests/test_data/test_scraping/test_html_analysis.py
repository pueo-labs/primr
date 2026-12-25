"""Differential parity, single-parse, and performance tests for analyze_html_v1."""

from __future__ import annotations

import time
import warnings
from pathlib import Path
from unittest.mock import patch

import bs4
import pytest

from primr.data.scraping import content as content_mod
from primr.data.scraping import html_analysis as ha_mod
from primr.data.scraping.cache import ScrapeCache
from primr.data.scraping.content import extract_clean_text, extract_main_content
from primr.data.scraping.models import PageAccessState, ScrapeResult, ScrapeTier
from primr.data.scraping.orchestrator import ScrapeOrchestrator
from primr.data.scraping.page_access import classify_page_access
from primr.data.scraping.rate_limiter import NoOpRateLimiter

FIXTURE_HTML = Path(__file__).resolve().parents[2] / "fixtures" / "html" / "normal_content.html"


SAMPLE_DOCUMENTS = [
    (
        "marketing_main",
        b"""<!DOCTYPE html>
<html>
<head>
  <title>ExampleCo | Official Site</title>
  <script type="application/ld+json">{"@type":"Organization"}</script>
</head>
<body>
  <header><nav><a>Shop</a><a>About</a><a>Careers</a><a>Contact</a></nav></header>
  <main>
    <h1>Industrial Automation Systems</h1>
    <p>ExampleCo manufactures industrial controllers for automated assembly facilities.</p>
    <p>Customers deploy our telemetry gateways across North America and Europe.</p>
  </main>
  <aside class="sidebar">Promotions and cookie consent notice.</aside>
  <footer><a>Privacy</a><a>Terms</a></footer>
</body>
</html>""",
    ),
    (
        "article_no_main",
        b"""<!DOCTYPE html>
<html>
<head><title>Engineering Blog</title></head>
<body>
  <nav>Home Products Docs Pricing</nav>
  <article>
    <h2>Streaming Telemetry Architecture</h2>
    <p>Our edge collectors buffer metrics locally before transmitting signed batches.</p>
    <p>Redundant gateways preserve delivery guarantees during transient WAN outages.</p>
  </article>
  <div class="footer-links">Copyright ExampleCo</div>
</body>
</html>""",
    ),
    (
        "div_content_rich",
        b"""<!DOCTYPE html>
<html>
<head><title>About ExampleCo</title></head>
<body>
  <div class="nav">Menu Link1 Link2 Link3</div>
  <div>
    <p>ExampleCo operates five regional service centers supporting manufacturing clients.</p>
    <p>Founded in 1998, the firm maintains long-term maintenance agreements for plant fleets.</p>
    <p>Its field engineers commission PLC upgrades and predictive diagnostic sensors.</p>
  </div>
</body>
</html>""",
    ),
    (
        "kasada_shell",
        b"""<!DOCTYPE html>
<html><head><title>Please wait</title></head>
<body>
<script>window.KPSDK={};</script>
<script src="/challenge/ips.js?x-kpsdk-im=test"></script>
<iframe src="javascript:;" style="display:none;"></iframe>
</body></html>""",
    ),
]


def test_html_analysis_matches_legacy_extractors_across_samples():
    samples = list(SAMPLE_DOCUMENTS)
    if FIXTURE_HTML.is_file():
        samples.append(("fixture_normal", FIXTURE_HTML.read_bytes()))

    for name, raw in samples:
        analysis = ha_mod.analyze_html_v1(raw, base_url="https://example.com/")
        assert analysis.decode_status == "ok", name
        assert analysis.main_text == extract_main_content(raw), name
        assert analysis.aggressive_text == extract_clean_text(raw, mode="aggressive"), name
        assert analysis.conservative_text == extract_clean_text(raw, mode="conservative"), name

        expected_assess = classify_page_access(
            raw, url="https://example.com/", http_status=200, content_type="text/html"
        )
        reused_assess = classify_page_access(
            raw,
            url="https://example.com/",
            http_status=200,
            content_type="text/html",
            analysis=analysis,
        )
        assert reused_assess == expected_assess, name


def test_html_analysis_handles_xml_empty_binary_and_budget_limits():
    empty = ha_mod.analyze_html_v1(b"")
    assert empty.decode_status == "empty"
    assert empty.best_visible_text == ""

    binary = ha_mod.analyze_html_v1(b"\x00\x01\x02\x03\x04\x05" * 100)
    assert binary.decode_status == "binary_rejected"
    assert binary.main_text == ""

    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://example.com/about</loc></url>
    </urlset>"""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        xml_analysis = ha_mod.analyze_html_v1(xml)
    assert xml_analysis.is_xml is True
    assert xml_analysis.conservative_text == extract_clean_text(xml, mode="conservative")
    assert not any(isinstance(w.message, bs4.XMLParsedAsHTMLWarning) for w in caught)

    deep = ("<div>" * 500 + "<p>Nested text content here.</p>" + "</div>" * 500).encode()
    budgeted = ha_mod.analyze_html_v1(deep)
    assert budgeted.decode_status == "structure_budget_exceeded"
    assert budgeted.main_text == ""

    oversized = (
        b"<html><body><main><p>" + (b"Hello world sentence. " * 200) + b"</p></main></body></html>"
    )
    truncated = ha_mod.analyze_html_v1(oversized, max_input_bytes=256)
    assert truncated.truncated is True
    assert truncated.input_bytes == 256


def test_orchestrator_parses_html_once_per_page(tmp_path):
    raw = FIXTURE_HTML.read_bytes() if FIXTURE_HTML.is_file() else SAMPLE_DOCUMENTS[0][1]
    parse_calls = 0
    real_bs = bs4.BeautifulSoup

    def counting_bs(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return real_bs(*args, **kwargs)

    tier = ScrapeTier(
        name="httpx",
        scrape_fn=lambda url, timeout: ScrapeResult(
            url=url,
            success=True,
            raw_content=raw,
            http_status=200,
            content_type="text/html",
            tier="httpx",
        ),
        timeout=10,
    )
    orch = ScrapeOrchestrator(
        tiers=[tier],
        cache=ScrapeCache(cache_dir=str(tmp_path)),
        rate_limiter=NoOpRateLimiter(),
        delay_between_tiers=(0.0, 0.0),
    )

    with (
        patch("primr.utils.security.is_safe_url", return_value=(True, None)),
        patch.object(ha_mod, "BeautifulSoup", side_effect=counting_bs),
        patch.object(content_mod, "BeautifulSoup", side_effect=counting_bs),
    ):
        result = orch.scrape_url("https://acme.example/about")

    assert result.success is True
    assert result.access_assessment is not None
    assert result.access_assessment.state == PageAccessState.SUCCESS
    assert parse_calls == 1


@pytest.mark.timing
def test_single_pass_beats_repeated_legacy_extraction_on_128kb_html():
    paragraph = (
        "<p>ExampleCo designs industrial telemetry sensors and predictive analytics "
        "for manufacturing facilities across global supply chains.</p>"
    )
    body = "<main><h1>Operations Overview</h1>" + (paragraph * 750) + "</main>"
    raw = (
        "<!DOCTYPE html><html><head><title>ExampleCo</title></head>"
        f"<body><header><nav><a>Home</a><a>Docs</a></nav></header>{body}</body></html>"
    ).encode("utf-8")
    assert len(raw) >= 100_000

    t0 = time.perf_counter()
    analysis = ha_mod.analyze_html_v1(raw, base_url="https://example.com/")
    single_s = time.perf_counter() - t0

    t1 = time.perf_counter()
    legacy_main = extract_main_content(raw)
    legacy_aggr = extract_clean_text(raw, mode="aggressive")
    legacy_cons = extract_clean_text(raw, mode="conservative")
    legacy_s = time.perf_counter() - t1

    assert analysis.main_text == legacy_main
    assert analysis.aggressive_text == legacy_aggr
    assert analysis.conservative_text == legacy_cons
    assert single_s < legacy_s
