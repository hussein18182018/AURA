import os

import pytest

from config.settings import Settings, get_settings
from core.router import Router
from core.session import Session


@pytest.fixture(autouse=True)
def _clean_settings_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("AURA_"):
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_default_thresholds():
    router = Router()
    assert router.MOE_THRESHOLD == 0.6
    assert router.HYBRID_THRESHOLD == 0.85


def test_greeting_routes_dense():
    decision = Router().score("hi", Session("u1"))
    assert decision.route == "dense"
    assert decision.score < 0.6


def test_empty_query_routes_dense_with_zero_score():
    decision = Router().score("", Session("u2"))
    assert decision.route == "dense"
    assert decision.score == 0.0


def test_memory_complex_query_routes_moe():
    query = (
        "Compare and analyze the two options from my notes. "
        "What did I say about this earlier? First collect criteria, "
        "then evaluate each option, and then synthesize a recommendation. "
        "Search my notes."
    )
    decision = Router().score(query, Session("u3"))
    assert decision.route == "moe"
    assert 0.6 <= decision.score < 0.85


def test_multistep_query_routes_hybrid():
    query = (
        "1. Compare option A. 2. Analyze option B. Then synthesize a "
        "recommendation based on what I said in my notes. "
        "Search my notes for the details."
    )
    decision = Router().score(query, Session("u4"))
    assert decision.route == "hybrid"
    assert decision.score >= 0.85


def test_force_moe_flag_pins_score_to_threshold():
    session = Session("u5")
    session.debug_flags["force_moe"] = True
    decision = Router().score("hi", session)
    assert decision.route == "moe"
    assert decision.score == 0.6


def test_sticky_reasoning_pins_score_to_threshold():
    session = Session("u6")
    session.enter_reasoning_mode()
    assert session.sticky_reasoning()
    decision = Router().score("hi", session)
    assert decision.route == "moe"
    assert decision.score == 0.6


def test_raised_moe_threshold_demotes_moe_query_to_dense(monkeypatch):
    monkeypatch.setenv("AURA_MOE_THRESHOLD", "0.9")
    monkeypatch.setenv("AURA_HYBRID_THRESHOLD", "0.95")
    get_settings.cache_clear()
    query = (
        "Compare and analyze the two options from my notes. "
        "What did I say about this earlier? First collect criteria, "
        "then evaluate each option, and then synthesize a recommendation. "
        "Search my notes."
    )
    decision = Router().score(query, Session("u7"))
    assert decision.route == "dense"


def test_invalid_threshold_env_value_is_rejected(monkeypatch):
    monkeypatch.setenv("AURA_MOE_THRESHOLD", "not-a-number")
    with pytest.raises(Exception):
        Settings(_env_file=None)
