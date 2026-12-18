"""KDP details page rejected: BookPilot must say which fields KDP complained about."""
import pytest

KDP_LIKE = """<html><body><form>
<div class="a-alert-error"><div class="a-alert-content">Please fix the highlighted errors.</div></div>
<label for="data-title">Book Title</label><input id="data-title" name="title" value="The Light">
<input id="data-primary-author-first-name" value="Asha"><input id="data-primary-author-last-name" value="Menon">
<section><h4>Description</h4><textarea id="data-description"></textarea>
<div class="a-alert-inline-error">Enter a description.</div></section>
<fieldset><legend>Primary audience</legend><p>Sexually explicit images or title?</p>
<label><input type="radio" name="audienceQ1" value="yes"> Yes</label>
<label><input type="radio" name="audienceQ1" value="no"> No</label></fieldset>
<input type="radio" id="non-public-domain" name="pd" value="false" checked>
<input type="radio" id="public-domain" name="pd" value="true">
<button type="button" id="categories-modal-button">Choose categories</button><div id="chosen-cats"></div>
</form></body></html>"""


@pytest.fixture
def agent_on_page():
    pw_api = pytest.importorskip("playwright.sync_api")
    from app.kdp.automation import KdpAgent

    try:
        pw = pw_api.sync_playwright().start()
        browser = pw.chromium.launch()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Chromium not available: {e}")
    agent = KdpAgent()
    agent._page = browser.new_page()
    agent._page.set_content(KDP_LIKE)
    yield agent
    browser.close()
    pw.stop()


def test_details_rejection_lists_fields(agent_on_page):
    problems = agent_on_page._diagnose_details()
    fields = {p["field"]: p["message"] for p in problems}
    assert fields.get("description") == "Enter a description."
    assert fields.get("adult_content") == "not answered"
    assert fields.get("categories") == "no category chosen"
    assert "title" not in fields and "author" not in fields and "rights" not in fields  # filled ones are fine
    action = agent_on_page._details_errors_action(problems, [], "shot.png")
    text = "\n".join(action["instructions"])
    assert "Description: Enter a description." in text
    assert "Choose categories" in text and action["screenshot"] == "shot.png"
    assert action["type"] == "details_errors" and action["problems"] == problems


def test_details_rejection_without_readable_error():
    from app.kdp.automation import KdpAgent

    action = KdpAgent._details_errors_action([], ["description"], None)
    text = " ".join(action["instructions"])
    assert "no error BookPilot could read" in text and "re-filled description" in text and "screenshot" not in action
