"""Exercise real fence transitions on committed, sampled and draft tokens."""
from types import SimpleNamespace

import torch

from hibana.engine import think_close as tc


VOCAB = {"inside": 1, "```": 2, "Ġ```": 3, "Ċ": 4, "ĠĠĉ": 5, "ĊĠ```": 6, "`": 7}


def executor(vocab=VOCAB):
    tok = SimpleNamespace(_tok=SimpleNamespace(get_vocab=lambda **kwargs: vocab))
    ex = SimpleNamespace(device=torch.device("cpu"),
                         target=SimpleNamespace(vocab_size=max(tc.CLOSE_ID, *tc.EOS_IDS) + 1))
    tc.install(ex, tok)
    return ex


def request(prompt, tokens):
    req = SimpleNamespace(prompt_ids=prompt, output_ids=[])
    for token in tokens:
        req.output_ids.append(token)
        tc.note(req, token)
    return req


CASES = (
    ([1], [3, 4], False),         # inline mention
    ([4], [2, 4], True),          # line start
    ([4], [5, 2, 4], True),       # leading space and tab, separate token
    ([4], [3, 4], True),          # leading space, same token
    ([1], [6, 4], True),          # newline and fence inside one token
    ([4, 2, 4], [1, 3, 4], True), # inline mention does not close a fence
    ([4, 2, 4], [5, 2, 4], False),
)


def check():
    ex = executor()
    for prefix, drafts, inside in CASES:
        req = request([tc.OPEN_ID], prefix + drafts)
        assert tc.fence_par(req) == inside
        logits = torch.zeros(1, ex.target.vocab_size)
        tc.sample(logits, [req], [drafts[-1]], ex._think_nl)
        assert bool(torch.isneginf(logits[0, tc.CLOSE_ID])) == inside
        assert all(torch.isneginf(logits[0, eos]) for eos in tc.EOS_IDS)

        req = request([tc.OPEN_ID], prefix)
        logits = torch.zeros(len(drafts) + 1, ex.target.vocab_size)
        tc.verify(logits, [req], torch.tensor([drafts]), torch.tensor(prefix[-1:] + drafts),
                  ex._think_nl, fence=ex._think_fence)
        assert bool(torch.isneginf(logits[-1, tc.CLOSE_ID])) == inside
        assert all(torch.isneginf(logits[:, eos]).all() for eos in tc.EOS_IDS)
    print(f"0036 line-start fences: {len(CASES) * 3} path cases passed")


if __name__ == "__main__":
    check()
