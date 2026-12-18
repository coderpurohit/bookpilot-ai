"""Category picker and AI question on pages laid out like live KDP (from page maps of a real run)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "kdp_mock"))
OPTS = {"ai_used": True, "ai_text_level": "Entire work, with minimal or no editing", "ai_images_level": "None",
        "ai_translation_level": "None", "ai_tool": "qwen3:14b (local AI model, via Ollama)"}


@pytest.fixture(scope="module")
def browser():
    pw_api = pytest.importorskip("playwright.sync_api")
    try:
        pw = pw_api.sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Chromium not available: {e}")
    yield b
    b.close()
    pw.stop()


@pytest.fixture
def agent(browser, monkeypatch):
    from app.kdp import automation

    monkeypatch.setattr(automation.activity, "record", lambda *a, **k: None)
    a = automation.KdpAgent()
    monkeypatch.setattr(a, "_snapshot", lambda *x: None)
    a._page = browser.new_page()
    yield a
    a._page.close()


def details(agent):
    import server
    agent._page.set_content("<html><body>" + server.DETAILS + "</body></html>")


def content(agent):
    import server
    agent._page.set_content("<html><body>" + server.CONTENT.split("async function up(")[0] + "</script></body></html>")


def test_names_kdp_does_not_have_get_the_closest_category(agent):
    details(agent)
    r = agent._choose_categories("p", ["Self-Help > Personal Growth", "Psychology & Mental Health > Coping"])
    assert r["status"] == "verified", r
    assert r["value"] == "Self-Help > Personal Transformation; Health, Fitness & Dieting > Mental Health > Emotions"
    assert "not a KDP category" in r["note"]
    assert agent._shown_categories() == r["value"].split("; ")


def test_exact_sub_category_path_and_same_category_twice(agent):
    details(agent)
    cats = ["Self-Help > Compulsive Behavior > Obsessive Compulsive Disorder (OCD)", "Self-Help > Motivational",
            "Self-Help > Stress Management"]
    r = agent._choose_categories("p", cats)
    assert r["status"] == "verified" and r["value"].split("; ") == cats and "note" not in r, r


def test_nothing_suitable_closes_the_picker(agent):
    details(agent)
    r = agent._choose_categories("p", ["Zymurgy > Barrels"])
    assert r["status"] == "not_found", r
    assert agent._category_dialog() is None  # an open picker used to block the whole page
    assert agent._shown_categories() == []  # "Classics/General", listed before any choice, was not ticked


def test_saved_categories_are_kept(agent):
    details(agent)
    agent._page.evaluate("showCats(['Travel > General'])")
    r = agent._choose_categories("p", ["Self-Help > Motivational"])
    assert r["status"] == "verified" and r["value"] == "Travel > General"


def test_ai_yes_and_follow_ups(agent):
    content(agent)
    drm = agent._set_radio("drm", agent.sel["content"]["drm_no"])
    rs = agent._answer_ai("p", OPTS)
    assert drm["status"] == "verified" and all(r["status"] == "verified" for r in rs), rs
    val = lambda n: agent._page.evaluate(f"document.getElementsByName('{n}')[0].value")  # noqa: E731
    assert [val(n) for n in ("ai_answer", "ai_text", "ai_img", "ai_tr", "ai_text_tool")] == [
        "y", OPTS["ai_text_level"], "None", "None", OPTS["ai_tool"]]
    assert agent._page.evaluate("document.querySelector('[name=q_rights_mgmt]:checked').value") == "n"
    assert all(r["status"] == "verified" for r in agent._answer_ai("p", OPTS))  # again, after a reload


def test_ai_no_only_when_declared(agent):
    content(agent)
    rs = agent._answer_ai("p", {"ai_used": False})
    assert [r["status"] for r in rs] == ["verified"]
    assert agent._page.evaluate("document.getElementById('ai-answer').value") == "n"


def test_missing_follow_up_is_left_to_the_user(agent):
    content(agent)
    rs = {r["field"]: r["status"] for r in agent._answer_ai("p", {**OPTS, "ai_images_level": None})}
    assert rs["ai_disclosure"] == "verified" and rs["ai_images"] == "manual"


def test_kdp_attestation_is_seen_but_not_ticked(agent):
    content(agent)
    agent._page.evaluate("document.getElementById('attest').style.display = 'block'")
    assert "my answers are accurate" in agent._unticked_attestation()
    agent._checkbox_by_question(agent.sel["content"]["answers_confirmation"]).set_checked(True)
    assert agent._unticked_attestation() is None


def test_weekly_title_limit_is_named(agent):
    details(agent)
    agent._page.evaluate("""document.body.insertAdjacentHTML('beforeend', '<div role=dialog><h4>Title creation limit reached'
        + '</h4><p>You have reached your weekly title creation limit for this format.</p><button>OK</button></div>')""")
    problems = agent._diagnose_details()
    assert any(p["field"] == "title_limit" for p in problems), problems
    assert "limited number of new books per week" in " ".join(agent._details_errors_action(problems, [], None)["instructions"])


def test_category_suggestions_are_never_empty():
    from app.agents.metadata import fallback_categories

    assert fallback_categories("zzz")[0]["category"] == "Nonfiction > General"
    assert fallback_categories("a novel")[0]["category"].startswith("Literature & Fiction")
    assert fallback_categories("stress and anxiety and coping")[0]["category"] == "Self-Help > Stress Management"


def test_written_book_discloses_ai_and_keeps_the_publishers_answers():
    from app.writing import ai_disclosure

    o = ai_disclosure({}, "qwen3:14b", True)
    assert o["ai_used"] is True and o["ai_text_level"].startswith("Entire work") and "qwen3:14b" in o["ai_tool"]
    assert ai_disclosure({"ai_used": False}, "m", True) == {"ai_used": False}
    o = ai_disclosure({"ai_used": True, "ai_images_level": "Some sections, with extensive editing",
                       "ai_tool": "Qwen 2.5 via Ollama (qwen3:14b)"}, "m", True)
    assert o["ai_images_level"].startswith("Some") and o["ai_tool"].startswith("qwen3:14b")


def test_royalty_radio_not_its_hidden_mirror(agent):
    # Live pricing page: on a second visit the hidden mirror already holds 70_PERCENT.
    agent._page.set_content("""<input type="hidden" name="data[digital][royalty_rate]" value="70_PERCENT">
        <label><input type="radio" name="data[digital][royalty_rate]-radio" value="35_PERCENT"> 35%</label>
        <label><input type="radio" name="data[digital][royalty_rate]-radio" value="70_PERCENT"> 70%</label>""")
    assert agent._set_radio("royalty", agent.sel["pricing"]["royalty_70"])["status"] == "verified"
    assert agent._page.evaluate("document.querySelector('input:checked').value") == "70_PERCENT"
