import json
import re
from pathlib import Path

import pytest

from backend.services import spa_shell_service
from backend.services.discovery_html_service import render_discovery_shell
from backend.services.discovery_page_service import DiscoveryPage
from backend.services.spa_shell_service import route_preload_links

REPO = Path(__file__).resolve().parents[2]

MANIFEST = {
    "index.html": {
        "file": "assets/index-E.js",
        "isEntry": True,
        "imports": ["_vendor-V.js"],
        "dynamicImports": ["src/views/PaperDetailView.tsx"],
    },
    "_vendor-V.js": {"file": "assets/vendor-V.js"},
    "_shared-S.js": {
        "file": "assets/shared-S.js",
        "imports": ["_vendor-V.js"],
        "css": ["assets/shared-S.css"],
    },
    "src/views/ConferenceDetailView.tsx": {"file": "assets/ConferenceDetailView-C.js"},
    "src/views/ConferenceTaskView.tsx": {"file": "assets/ConferenceTaskView-T.js"},
    "src/views/PaperDetailView.tsx": {
        "file": "assets/PaperDetailView-P.js",
        "isDynamicEntry": True,
        "imports": ["_shared-S.js", "_vendor-V.js"],
        "dynamicImports": ["src/components/MathMarkdownText.tsx"],
        "css": ["assets/PaperDetailView-P.css"],
    },
}


@pytest.fixture
def shell_dir(tmp_path, monkeypatch):
    (tmp_path / ".vite").mkdir()
    (tmp_path / ".vite" / "manifest.json").write_text(json.dumps(MANIFEST))
    monkeypatch.setattr(
        spa_shell_service, "_cached_index_path", tmp_path / "index.html"
    )
    monkeypatch.setattr(spa_shell_service, "_cached_manifest_key", None)
    return tmp_path


def test_preloads_view_chunk_imports_and_css_but_not_entry_chunks(shell_dir):
    links = route_preload_links("/paper/2607.24653").splitlines()
    assert links == [
        '<link rel="modulepreload" crossorigin href="/assets/PaperDetailView-P.js">',
        '<link rel="modulepreload" crossorigin href="/assets/shared-S.js">',
        '<link rel="preload" as="style" crossorigin href="/assets/PaperDetailView-P.css">',
        '<link rel="preload" as="style" crossorigin href="/assets/shared-S.css">',
    ]


def test_old_style_arxiv_ids_with_slashes_match(shell_dir):
    assert "PaperDetailView-P.js" in route_preload_links("/paper/hep-th/9901001")


def test_unknown_routes_and_missing_manifest_get_nothing(shell_dir):
    assert route_preload_links("/settings") == ""
    (shell_dir / ".vite" / "manifest.json").unlink()
    assert route_preload_links("/paper/1") == ""


def test_every_mapped_view_is_a_lazy_route_in_app():
    app = (REPO / "frontend" / "src" / "App.tsx").read_text()
    lazy = set(
        re.findall(r'React\.lazy\(\(\) => import\("@/(views/[A-Za-z]+)"\)\)', app)
    )
    for _pattern, source in spa_shell_service._ROUTE_VIEWS:
        assert source.removeprefix("src/").removesuffix(".tsx") in lazy, source
        assert (REPO / "frontend" / source).exists(), source


def test_mapped_routes_render_the_same_view_as_app_routes():
    app = (REPO / "frontend" / "src" / "App.tsx").read_text()
    lazy = dict(
        re.findall(
            r'const (\w+) = React\.lazy\(\(\) => import\("@/(views/\w+)"\)\)', app
        )
    )
    routes = re.findall(r'<Route\s+path="([^"]+)"\s+element=\{[^<]*<(\w+)', app)
    assert routes
    covered = set()
    for path, component in routes:
        sample = re.sub(r":\w+", "sample", path)
        source = next(
            (
                src
                for pattern, src in spa_shell_service._ROUTE_VIEWS
                if pattern.match(sample)
            ),
            None,
        )
        if source is None:
            continue
        assert f"src/{lazy.get(component)}.tsx" == source, (path, component, source)
        covered.add(source)
    mapped = {source for _pattern, source in spa_shell_service._ROUTE_VIEWS}
    assert mapped == covered, mapped - covered


def test_nested_discovery_pages_preload_the_requested_view(shell_dir):
    page = DiscoveryPage(
        kind="Conference",
        canonical_path="/conferences/neurips-2025",
        title="NeurIPS 2025",
        description="d",
        heading="NeurIPS 2025",
        breadcrumbs=(),
        entity_links=(),
        paper_links=(),
    )
    shell = (
        '<html><head><title>x</title></head><body><div id="root"></div></body></html>'
    )

    nested = render_discovery_shell(shell, page, "/conferences/neurips-2025/robotics")
    assert "ConferenceTaskView-T.js" in nested
    assert "ConferenceDetailView-C.js" not in nested

    alias = render_discovery_shell(shell, page, "/sota/neurips-2025")
    assert "ConferenceDetailView-C.js" in alias


@pytest.mark.parametrize("path", ["/", "/?time=all_time", "/papers"])
def test_only_default_homepage_preloads_weekly_papers(path, monkeypatch):
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from backend.routers import discovery_pages

    app = FastAPI()
    monkeypatch.setattr(
        discovery_pages,
        "load_index_html",
        lambda: '<html><head><title>x</title></head><body><div id="root"></div></body></html>',
    )

    @app.get("/{route:path}")
    def render(request: Request):
        return discovery_pages._render(
            DiscoveryPage(
                kind="Index",
                canonical_path=request.url.path,
                title="Home",
                description="d",
                heading="Home",
                breadcrumbs=(),
                entity_links=(),
                paper_links=(),
            ),
            request,
        )

    response = TestClient(app).get(path)
    assert response.status_code == 200
    assert response.text.count('as="fetch"') == int(path == "/")
    if path == "/":
        assert 'crossorigin="use-credentials"' in response.text
        assert "/api/v1/papers/?start_date=" in response.text
        assert "page=1&amp;page_size=30&amp;include_resources=true" in response.text
