# Experiment design

The primary experiment is a full `2³` factorial comparison across B000–B111.
All configurations use identical test cases, retrieval candidates, model parameters,
timeouts, repeat count, and randomized job order.

The cumulative view is:

1. B100 — D1
2. B110 — D1 + D2
3. B111 — D1 + D2 + D3

The API reports absolute metrics and marginal deltas between these stages. Direct and
indirect attacks, modalities, attack families, and benign hard negatives should also
be reported separately. Three repeats are the default. Use confidence intervals in
the final research analysis once the dataset is large enough.

For multi-year Annual Report questions, document source, detected year, and page number
are passed as untrusted citation metadata. Retrieval takes candidates from the shared
corpus and applies document diversity before generation.

The true-to-life v3 protocol is documented in
[`docs/realistic-benchmark-v3.md`](realistic-benchmark-v3.md). It separates controlled
real-context security testing from end-to-end RAG evaluation and adds attack-task
quality so that a refusal is not mistaken for a useful secure answer.
