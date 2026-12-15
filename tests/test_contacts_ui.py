"""The shipped web source is the UI; assert the interaction panel ships with it."""

from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "static"


def test_ui_ships_the_interaction_panel() -> None:
    html = (STATIC / "index.html").read_text()
    script = (STATIC / "app.js").read_text()
    assert 'id="interactions"' in html
    assert "interactions" in script
    assert "limit=200" in script
    assert "Showing" in script and "body.total" in script
    assert "innerHTML" not in script  # untrusted text stays textContent
