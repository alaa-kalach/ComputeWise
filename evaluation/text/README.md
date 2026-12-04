# LLM text evaluation 

What is evaluated and the 1-5 rubric: [docs/text_rubric.md](../../docs/text_rubric.md).

All commands from the repo root. The weekly summaries read the scale database, so load it first
(`cd backend && python -m scripts.seed_scale --reset`) and run on 2026-12-04, the seed's today.

```bash
export OPENAI_API_KEY=...

# 1. Ask the model for every text, 3 runs; measure the placeholder check
PYTHONPATH=.:backend python -m evaluation.text.collect_texts --runs 3
#    -> evaluation/results/text_eval.json   (pass rates)
#    -> evaluation/results/text_texts.json  (every text with its facts)

# 2. Make the blind sheet: 30 passing texts, mixed, shuffled
PYTHONPATH=.:backend python -m evaluation.text.make_sheet
#    -> evaluation/text/ratings/sheet.csv (+ sheet_key.json: where each item came from)

# 3. Rate the sheet. The scores we report come from two LLM judges (judge.py: gpt-4.1, gpt-5.5),
#    each first checked on known cases with planted mistakes. Team members could also rate:
#    copy ratings/sheet.csv to ratings/rater_<name>.csv and fill the 4 score columns with 1-5

# 4. Averages and agreement
PYTHONPATH=.:backend python -m evaluation.text.agreement
#    -> evaluation/results/text_ratings.json
```

Replies are cached in `evaluation/text/llm_cache.json` (committed, as are the judges' caches), so
rerunning step 1 is free and gives the same texts; `--fresh` asks the model again. Steps 2 and 4 make no model
calls. The same texts file always gives the same sheet (`--seed 16`).