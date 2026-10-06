from app.agent.sanitizer import clean_chunk, is_noise_transcript


def run(chunks):
    depth, out = 0, []
    for c in chunks:
        text, depth = clean_chunk(c, depth)
        out.append(text)
    return "".join(out)


def test_leaked_tool_call_is_removed_across_chunks():
    chunks = ["May I have your name? ", '{"name":"verify', '_patient","arguments":{"first_name":"John",', '"last_name":"Doe"}}', " Thanks."]
    assert run(chunks) == "May I have your name?  Thanks."


def test_dot_runs_and_control_tokens():
    assert run(["Okay.............. ", "<|channel|>sure"]) == "Okay. sure"
    assert run(["Nine A M. Is that ok?"]) == "Nine A M. Is that ok?"


def test_noise_transcripts_are_dropped_but_real_answers_kept():
    for junk in ["3.", "6.", "", "...", "Uh.", "hmm um", "12"]:
        assert is_noise_transcript(junk), junk
    for real in ["Yes.", "No.", "1988.", "The first one works.", "Ok", "Monday"]:
        assert not is_noise_transcript(real), real


def test_reply_stops_at_first_question():
    from app.agent.sanitizer import limit_reply

    kept, done = limit_reply("Could you spell it? Also your phone number?", "")
    assert kept == "Could you spell it?" and done


def test_reply_capped_at_sentence_after_max_words():
    from app.agent.sanitizer import limit_reply

    said = " ".join(["word"] * 34)
    kept, done = limit_reply(" more words here. And another sentence", said)
    assert kept == " more words here." and done
    kept, done = limit_reply("Dr. Patel sees patients on Monday", "")
    assert kept == "Dr. Patel sees patients on Monday" and not done
