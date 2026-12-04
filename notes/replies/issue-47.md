Patch 0037 fixes the EOS rescue after a forced thinking close. The guard checks visible tokens in
both the committed answer and the current speculative chunk. Answers like `C` and `#### 350`
can therefore end normally. An empty or whitespace-only answer can still get the existing rescue.

The CPU regression cases pass. The short-answer replays on the final image are pending a Spark run.
Thanks for the diagnosis and the repro cases.
