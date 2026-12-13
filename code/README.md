# HackerRank Orchestrate · December 2026 — Solution (`code/`)

## 1. Architecture Overview

Deterministic-first, evidence-grounded marketing budget optimization agent and evaluator:

1. **Data Access & Temporal Cutoffs ([`code/data/`](data/), [`code/retrieval/`](retrieval/)):**
   Read-only SQLite and CSV loaders enforcing strict temporal cutoffs (`delivery_date <= as_of`, `reported_on <= as_of`, and both `reported_on <= as_of` and `effective_on <= as_of` for `ad_limits`), plus campaign brief and peer-delivery retrieval.
2. **Deterministic Metric, Constraint, A/B & Optimization Engine ([`code/engine/`](engine/)):**
   `Decimal`-precision primary metrics (`cost_per_outcome`, `net_value`, `max_confirmed_outcomes`), secondary constraint verification (`<=` / `>=`) with worst-case/best-case audit bounds and pending preservation (`null`, never coerced to `0`), shared scope cap pooling, active ad limits, mutually exclusive indivisible reservations, multi-delivery A/B arm pooling, confounding detection, and two-arm test budget/deadline feasibility.
3. **Multimodal Creative Pipeline ([`code/creative/`](creative/)):**
   SHA-256 asset indexing across all `88` unique media assets (`60` JPGs, `28` MP4s across `221` ads including carousels), OpenCV representative keyframe extraction aligned with `video_segment_metrics.sqlite`, and composite-keyed (`sha256 + provider + model + prompt_version + config_fingerprint`) caching. Uninspected assets explicitly remain `UNINSPECTED`.
4. **Provider-Independent AI, Adapters & Zero-Cost Safety Guard ([`code/ai/`](ai/)):**
   Unified `LLMReasoningProvider` and `VLMInspectionProvider` interfaces with Google Gemini (`google-genai`, `response_json_schema`, adaptive `thinking_config`, `finish_reason` truncation checks), OpenAI, Anthropic Claude, offline `mock`, and `ProviderUsageGuard` (`AI_ALLOW_LIVE_CALLS=false`, `AI_MAX_LIVE_REQUESTS=0`, `MAX_ALLOWED_RETRIES=5`).
5. **Agent Orchestrator, Grounded Synthesizer & Traces ([`code/agent/`](agent/), [`code/main.py`](main.py)):**
   Structured evidence packet assembly, `DeterministicOfflineProvider` (`rule-engine-v1`), `AGENT_REASONING_JSON_SCHEMA` + `source_id` + confounding post-validation, authoritative optimizer preservation, and per-case JSONL trace logging (`code/traces/`).
6. **Deterministic & Optional Judge Evaluator ([`code/evaluation/`](evaluation/)):**
   Recomputes allocations, constraints, cutoffs, primary/secondary metrics, A/B confounding qualifications, test feasibility math, citation validity, and visual provenance honesty, writing `evaluation/evaluation.md` and `evaluation/usage_report.md`.

## 2. Setup & Environment Configuration

Requires **Python 3.11+** (tested on Python 3.13.1). From the repository root:

```bash
pip install -r code/requirements.txt
```

- Copy `.env.example` (at repository root) to `.env` if you want custom settings.
- By default (`AI_ALLOW_LIVE_CALLS=false`, `AI_MAX_LIVE_REQUESTS=0`), **zero external API calls or API keys are required** to run tests, generate `output.csv`, and run the evaluator.
- Never commit `.env` or place API keys inside `code/`, `output.csv`, `log.txt`, or archives.

## 3. Reproducing the Scored 500-Case `output.csv`

Run this single command from the repository root (zero external API calls required):

```bash
py code/main.py generate-output --out output.csv --provider deterministic --trace-file code/traces/scored_500_run.jsonl
```

On Linux/macOS, substitute `python3` for `py`.

### Scored Run Execution Mode & Honest Limitations
- **Execution mode:** The scored 500-case `output.csv` was produced in **`deterministic_offline`** mode (`provider="deterministic_offline"`, `model="rule-engine-v1"`, `0` LLM/VLM API calls, `$0` API cost).
- **Deterministic grounding:** All `allocations_json`, `unallocated_budget_usd`, `decision_metrics_json`, `comparisons_json` (analyzed A/B comparisons with confounding flags + proposed test feasibility math), `evidence_refs_json`, and `rationale` are computed directly from the `as_of`-filtered dataset records and validated against schema and valid `source_id` checks.
- **Creative visual status (`UNINSPECTED`):** Because `AI_ALLOW_LIVE_CALLS=false`, **no real VLM visual inspection was performed**; all creative asset references remain `UNINSPECTED`, and `creative_recommendations_json` is left empty (`[]`) rather than fabricating visual findings.
- **Qualitative judge (`explanation_quality = null`):** Without a live LLM judge key, `explanation_quality` stays `null` rather than emitting synthetic rubric scores.

## 4. Running Tests & Evaluator

```bash
# Run complete unit, adapter, safety, creative, regression, and output-contract tests (61 tests)
py -m unittest discover -s code/tests -v

# Check active configuration & free-tier safety lock
py code/main.py config

# Evaluate the generated 500-case output.csv + scored trace and regenerate evaluation reports
py code/evaluation/main.py --all --decisions-csv output.csv --trace-file code/traces/scored_500_run.jsonl --provider mock

# Evaluate the 37 worked sample plans without modifying reports
py code/evaluation/main.py --sample --decisions-csv dataset/sample_output.csv --provider mock --no-write
```

## 5. Interpreting Evaluation Reports

- **`evaluation/evaluation.md`:** Reports aggregate pass/warning/hard-fail counts, deterministic metric formulas, non-masking hard constraint rules (`hard_correctness = 1.0` required for `PASS`), `avg_objective_performance`, `avg_evidence_grounding`, `avg_experiment_quality`, `avg_creative_quality` (`null` when no creative recommendations are emitted), `avg_explanation_quality` (`null` without a live judge), and one verdict row per scored `case_id`.
- **`evaluation/usage_report.md`:** Reports exact call counts, execution mode (`deterministic_offline`), token totals (`0`), API cost (`$0`), creative cache hits/misses (`0 / 1272`), uninspected creative entries (`1272`), latency, and retries from the scored JSONL trace (`code/traces/scored_500_run.jsonl`).

## 6. How Comparisons & Optimizer Handle Nondeterminism

- **Comparison handling:** Every `as_of`-visible comparison in `ab_tests.sqlite` undergoes delivery compatibility pooling checks (matching `ad_id` and cohort dimensions). Differences in copy/CTA alongside delivery/scope/spend differences are flagged as confounded (`confounding_warning`), blocking single-element causal credit; unresolved arms preserve `pending`/`unavailable` status; proposed tests compute `2 * per_arm_media + setup_fee` against `unallocated_budget_usd` and target report deadlines.
- **Zero nondeterminism offline:** Both `deterministic_offline` and `mock` modes are 100% deterministic (`Decimal` tie-breaking by efficiency/unit value, secondary margin, ID order). Live LLM/VLM runs (when enabled via `.env` with an API key) introduce model nondeterminism cached per asset hash/model/prompt in creative inspection and validated deterministically against `AGENT_REASONING_JSON_SCHEMA` and `valid_source_ids`.
