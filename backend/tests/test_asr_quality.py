import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.schema import AgentConfig
from app.quality import keyterms
from app.quality.asr_metrics import edit_distance, entity_hits, live_score, score, tokens, wer_between


def test_tokens_normalise_case_punctuation_and_digits():
    assert tokens("Mera PIN code ४०० ०७०, hai!") == ["mera", "pin", "code", "400070", "hai"]
    # Devanagari vowel signs are combining marks and must survive.
    assert tokens("मेरा ऑर्डर कब आएगा?") == ["मेरा", "ऑर्डर", "कब", "आएगा"]
    assert tokens("Zivo-Max 2 kg") == ["zivo", "max", "2", "kg"]


def test_number_words_become_digits():
    # Deepgram writes Hindi numbers as words; a reviewer types digits.
    assert tokens("बारह MG road") == ["12", "mg", "road"]
    assert tokens("नौ आठ सात double five ट्रिपल ज़ीरो") == ["98755000"]
    assert tokens("पाँच अडतीस") == tokens("पांच अड़तीस") == ["538"]
    # दो/एक are digits only among other numbers: not in "de do", "ek baar".
    assert tokens("दे दो, एक baar") == ["दे", "दो", "एक", "baar"]
    assert tokens("नौ आठ दो एक") == tokens("nine eight do ek") == ["9821"]
    assert tokens("this one") == ["this", "one"]
    assert tokens("double one") == ["11"]
    assert tokens("double check karo") == ["double", "check", "karo"]


def test_edit_distance_and_wer():
    assert edit_distance("a b c".split(), "a x c d".split()) == 2
    assert wer_between("haan ji order confirm", "haan order confirm") == 0.25
    assert wer_between("", "anything") is None


def test_entities_are_numbers_and_keyterms():
    said, heard = "pin code 400070 aur Zivo shampoo", "pin code 400017 aur zivo shampoo"
    assert entity_hits(said, heard, ["Zivo"]) == (1, 2)  # the brand right, the pin code wrong
    assert entity_hits(said, said, ["Zivo"]) == (2, 2)
    assert entity_hits("haan ji", "haan", []) == (0, 0)
    assert entity_hits("Andheri East mein", "andheri east mein", ["Andheri East"]) == (1, 1)


def test_score_counts_words_and_entities():
    s = score([("pin code 400070", "pin code 400017"), ("haan ji", "haan ji"), ("", "noise")])
    assert s == {"cases": 2, "words": 5, "wer": 0.2, "entities": 1, "entity_accuracy": 0.0}
    assert score([])["wer"] is None


def call(*labels, call_id="c1"):
    return {"id": call_id, "labels": [{"turn": i, "flag": "caller_correction", **lb} for i, lb in enumerate(labels)]}


def corrected(said, heard):
    return {"answer": "corrected", "transcript": said, "heard": heard}


def test_live_score_uses_corrected_labels_only():
    calls = [call(corrected("order Zivo ka", "order jeevo ka"), {"answer": "dismissed", "heard": "x"})]
    s = live_score(calls, ["Zivo"])
    assert s["cases"] == 1 and s["wer"] == pytest.approx(1 / 3, abs=1e-4) and s["entity_accuracy"] == 0.0


def test_keyterm_suggestions_rank_the_agents_own_words_first():
    config = AgentConfig(system_prompt="You confirm Zivo shampoo orders for Kopra Naturals.")
    calls = [
        call(corrected("Zivo shampoo ka order", "jeevo shampoo ka order"), corrected("haan Zivo wala", "haan jivo wala")),
        call(corrected("Bandra mein delivery", "bandar mein delivery"), corrected("Bandra West", "bandar west"), call_id="c2"),
    ]
    out = keyterms.suggest(calls, config)
    assert [s["term"] for s in out] == ["Zivo", "Bandra"]
    assert out[0]["in_prompt"] and out[0]["count"] == 2 and not out[1]["in_prompt"]
    assert out[0]["examples"][0] == {"call_id": "c1", "turn": 0, "said": "Zivo shampoo ka order", "heard": "jeevo shampoo ka order"}
    # Already a keyterm: not suggested again. Stopwords and numbers never are.
    config.stt.keyterms = ["zivo"]
    assert [s["term"] for s in keyterms.suggest(calls, config)] == ["Bandra"]
    assert keyterms.suggest([call(corrected("haan ji 400070", "haan"))], config) == []


@pytest.fixture
async def client(monkeypatch):
    from app.api.main import app
    from app.core.store import init_db

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.mark.db
async def test_asr_endpoint(client):
    from app.agents.repo import AgentRepo
    from app.core.store import CallRepo

    agent = await AgentRepo.create("ASR", agent_id=f"asr-{uuid.uuid4().hex[:6]}", config=AgentConfig(system_prompt="Zivo orders"))
    assert (await client.get(f"/api/agents/{agent.id}/asr")).json()["live"]["cases"] == 0

    call_id = f"call-{uuid.uuid4().hex[:8]}"
    labels = [{"turn": 0, "flag": "caller_correction", **corrected("Zivo order 400070", "jeevo order 400017")}]
    await CallRepo.create(call_id, agent_id=agent.id, labels=labels)
    body = (await client.get(f"/api/agents/{agent.id}/asr")).json()
    assert body["live"] == {"cases": 1, "words": 3, "wer": pytest.approx(2 / 3, abs=1e-4), "entities": 1, "entity_accuracy": 0.0}
    assert body["suggestions"][0]["term"] == "Zivo" and body["suggestions"][0]["examples"]
    assert (await client.get("/api/agents/nope/asr")).status_code == 404
