import pytest

from revenue_os.services.auto_post.templates import render_template, score_profile


@pytest.mark.parametrize("language", ["en", "th", "id"])
@pytest.mark.parametrize("step", range(5))
def test_each_sequence_step_has_localized_template(language, step):
    draft = render_template(language=language, step=step, name="Ari", company="Merchant",
                            sender="Nok", offer="channel diagnostics")
    assert draft.subject and draft.body
    assert "Nok" in draft.body
    assert "{" not in draft.body
    assert draft.requires_manual_review == (step == 3)


def test_template_rejects_unsupported_step_and_language():
    with pytest.raises(ValueError):
        render_template(language="en", step=5, sender="Nok", offer="test")
    with pytest.raises(ValueError):
        render_template(language="xx", step=0, sender="Nok", offer="test")


def test_scoring_uses_public_signals_and_clamps():
    assert score_profile(channels=["a", "b", "c", "d"], country="TH", pain_signal=True,
                         estimated_ad_spend_usd=1000) == 90
    assert score_profile(channels=[], country="US", is_agency=True) == 0
    assert score_profile(channels=["a", "a", "a", "a"], country="TH") == 10


def test_score_rejects_negative_or_nonfinite_spend():
    for value in [-1, float("nan"), float("inf")]:
        with pytest.raises(ValueError):
            score_profile(channels=[], estimated_ad_spend_usd=value)
