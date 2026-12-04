"""A forced close rescues only an empty or whitespace-only visible answer."""
from guard_replay import detector, replay
from hibana.engine import think_guard as guard


def check():
    module = detector("PREMATURE_EOS", HIBANA_TG_POST_CLOSE_EOS_ENABLED="1")
    module["install_whitespace_ids"]({"Ċ": 198, "ĊĊ": 271, "Ġ": 500, "ĉ": 501, "ĠC": 502,
                                     "####": 503, "350": 504, ".Ċ": 505})
    eos = guard._EOS_ID
    cases = (
        ([], [eos], guard._NL2_ID),
        ([198, 500], [501, eos], guard._NL2_ID),
        ([502], [eos], eos),
        ([], [502, eos], eos),
        ([198, 503, 500], [504, eos], eos),
        ([], [503, 500, 504, eos], eos),
        ([], [505, eos], eos),
        ([198] * 8, [eos], eos),
    )
    for committed, proposed, last in cases:
        req = replay(module, [*range(1000, 1072), eos], [guard._OPEN_ID], chunk=1)
        assert req.output_ids[-1] == guard._CLOSE_ID
        for tokens in (committed, proposed):
            actual = module["apply_think_guard"](req, tokens, enabled_override=True)
            for token in actual:
                req.push(token)
        assert req.output_ids[-len(proposed):] == [*proposed[:-1], last]
        assert req.finished is (last == eos)
    req = replay(module, [*range(1000, 1072), eos], [guard._OPEN_ID], chunk=1)
    assert req.output_ids[-1] == guard._CLOSE_ID
    req.push(502)  # a normal, non-speculative decode step did not call the guard
    assert module["apply_think_guard"](req, [eos], enabled_override=True) == [eos]
    print(f"0037 empty-answer rescue: {len(cases) + 1} cases passed")


if __name__ == "__main__":
    check()
