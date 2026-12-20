# LLM post-training and RL: study notes

Original study notes, not a transcript. Reading: [Shani Singh, “LLM post training and RL from the ground up, in depth”](https://x.com/iykshani/status/2132494929977065958), December 14, 2026.

## The mental model

| Piece | What it does |
| --- | --- |
| Pretraining | Learns to predict the next token from large text collections. |
| Supervised fine-tuning (SFT) | Learns from demonstrations of what a good response or action looks like. |
| Reinforcement learning (RL) | Samples attempts, scores them, and updates the model so higher-scoring behavior is more likely. |
| RL with verifiable rewards (RLVR) | Uses a checker, such as a test suite or an exact answer, rather than a learned preference score. |
| PPO and GRPO | Limit how aggressively the policy changes. PPO commonly uses a learned value baseline; GRPO compares attempts sampled for the same prompt. |

## What to measure

- **Reward is not correctness.** A model can learn to satisfy a weak checker without finishing the actual job. Test the checker with plausible wrong outputs, not just obvious failures.
- **One good answer is different from one good attempt.** Pass@1 measures first-attempt success. Pass@k asks whether any of k attempts succeeds. Report both with the decoding settings and inspect why extra samples help.
- **The mean can hide the learning pattern.** Track success per task alongside the overall score. Keep a separate holdout and report variation across seeds before drawing conclusions.
- **Training and serving can disagree.** In asynchronous RL, rollouts may come from older weights; different inference and training stacks can also compute different token probabilities. Record the rollout policy version and sanity-check the two paths.
- **Treat the article's experiments as demonstrations, not recipes.** The author reports mostly small-model, small-seed runs. They suggest things to test; they do not establish universal data volumes or optimizer choices.

## A first environment to build

**Example: match supplier invoices to purchase orders.** Give the agent fictional invoice and order files, a short policy, and a clean workspace. Ask it to export a reconciliation CSV that marks matched, duplicate, partial, and unresolved rows.

1. Write the grading rules and fixture data first. Use stable transaction IDs and integer cents. Judge the result, not a preferred sequence of commands.
2. Build an independent answer key. Include ambiguous cases where the correct action is to flag the record rather than guess.
3. Grade the exported rows and totals in a fresh process. Reject missing or extra rows, double-counted invoices, and changes to source files. Keep the answer key outside the agent workspace.
4. Test known-good and known-bad submissions before running any model. In particular, fail a report with correct grand totals but wrong per-invoice allocations.
5. Run a baseline on held-out fixtures. Review failure categories, task-level pass rates, and whether the grader reliably distinguishes a real fix from a shortcut.

Start with one reproducible task and a trustworthy grader. Actual model training can wait until the environment is worth training on.
