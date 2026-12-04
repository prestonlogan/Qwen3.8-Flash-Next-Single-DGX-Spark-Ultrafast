"""Compare the speculative EOS mask to committed-token sampling on CPU."""
import torch

from hibana.engine import think_close as tc
from hibana.engine.config import EngineConfig, using
from hibana.engine.think_guard import _TOOL_CLOSE_ID as TOOL_CLOSE, _TOOL_OPEN_ID as TOOL_OPEN
from test_0036_line_start_think_fences import VOCAB, executor, request

NL, TEXT, FENCE, TICK, INDENT = 4, 1, 2, 7, 5
CASES = (
    (False, [TEXT], [TOOL_OPEN, TEXT, TOOL_CLOSE], [False, True, True, False]),
    (False, [TOOL_OPEN], [TEXT, TOOL_CLOSE, TEXT], [True, True, False, False]),
    (False, [NL], [FENCE, NL, TEXT, NL, FENCE], [False, True, True, True, True, False]),
    (False, [NL], [INDENT, FENCE, NL, TEXT], [False, False, True, True, True]),
    (False, [TEXT], [FENCE, TEXT, NL], [False, False, False, False]),
    (False, [TEXT], [TICK, TEXT, TICK], [False, True, True, False]),
    (False, [TEXT], [TICK, TEXT, NL], [False, True, True, False]),
    (False, [TEXT], [8, TICK, TEXT], [False, True, False, False]),  # reset + odd tail in one token
    (True, [NL, FENCE, NL], [tc.CLOSE_ID, TEXT, TICK, NL], [True, False, False, True, False]),
)


def masked(logits):
    first, second = (torch.isneginf(logits[:, eos]).tolist() for eos in tc.EOS_IDS)
    assert first == second
    return first


def check():
    for on in (False, True):
        with using(EngineConfig.from_env({"HIBANA_VISIBLE_EOS_GUARD": str(int(on))})):
            ex = executor({**VOCAB, "Ċ`": 8})
            for thinking, prefix, drafts, enabled_expected in CASES:
                prompt = [tc.OPEN_ID] if thinking else []
                expected = enabled_expected if on else [thinking and tc.CLOSE_ID not in drafts[:j]
                                                       for j in range(len(drafts) + 1)]
                speculative = torch.zeros(len(drafts) + 1, ex.target.vocab_size)
                req = request(prompt, prefix)
                tc.verify(speculative, [req], torch.tensor([drafts]), torch.tensor(prefix[-1:] + drafts),
                          ex._think_nl, fence=ex._think_fence, bt=ex._think_bt)
                assert masked(speculative) == expected, (on, prefix, drafts, masked(speculative))
                for j, mask in enumerate(expected):
                    req = request(prompt, prefix + drafts[:j])
                    eager = torch.zeros(1, ex.target.vocab_size)
                    tc.sample(eager, [req], [req.output_ids[-1]], ex._think_nl)
                    assert masked(eager) == [mask], (on, prefix, drafts, j)
    print(f"0038 visible EOS guard: {len(CASES) * 2 * 2} path cases passed")


if __name__ == "__main__":
    check()
