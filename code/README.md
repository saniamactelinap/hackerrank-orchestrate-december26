# HackerRank Orchestrate · December 2026 — Solution (`code/`)

## Architecture Overview

Hybrid deterministic-first + evidence-grounded multimodal AI agent:

1. **Data Access & Temporal Cutoffs (`code/data/`, `code/retrieval/`):** Read-only SQLite access enforcing `delivery_date <= as_of`, `reported_on <= as_of`, and `effective_on <= as_of` for `ad_limits`.
2. **Deterministic Metric, Constraint, A/B & Optimization Engine (`code/engine/`):** `Decimal`-precision metrics, worst-case audit bounds, shared scope cap pooling, mutually exclusive reservation logic, multi-delivery A/B arm pooling, confounding detection, and test budget/deadline feasibility.
3. **Multimodal Creative Pipeline (`code/creative/`):** SHA-256 asset indexing (`88` unique media files across `221` ads), OpenCV video frame sampling aligned with `video_segment_metrics`, carousel individual + aggregate inspection, and composite-keyed (`hash + provider + model + prompt_version + config_fingerprint`) caching.
4. **Provider-Independent AI & Adapters (`code/ai/`):** Unified `LLMReasoningProvider` and `VLMInspectionProvider` interfaces supporting Google Gemini, OpenAI, Anthropic Claude, and offline `mock` providers.
5. **Agent Orchestrator & Traceability (`code/agent/`, `code/main.py`):** Evidence packet builder, schema + `source_id` grounding validator, authoritative optimizer lock, and JSONL per-case trace logging (`code/traces/`).

## Setup & Offline Tests

```bash
pip install -r code/requirements.txt
python3 -m unittest discover -s code/tests -v
```

For real external provider runs, copy `.env.example` to `.env`, set `LLM_PROVIDER` / `VLM_PROVIDER` and the corresponding API key, and install only that provider's SDK (`google-genai`, `openai`, or `anthropic`).

## CLI Commands (`code/main.py`)

```bash
# Check active provider config & credential readiness (secrets never printed)
python3 code/main.py config

# Run a single case offline in mock mode
python3 code/main.py run-case --case-id case_01 --sample --provider mock

# Run a bounded batch on sample requests
python3 code/main.py run-batch --sample --limit 5 --provider mock

# Inspect creative media (single ad or all visual constraint pairs)
python3 code/main.py inspect-media --ad-id ad_36 --provider mock
python3 code/main.py inspect-media --visual-constraints-only --provider mock

# Summarize token usage and estimated costs from a JSONL trace file
python3 code/main.py usage-summary --trace-file code/traces/<trace>.jsonl
```

## Nondeterminism & Cost Controls

- All deterministic metrics, eligibility gates, A/B pooling, test math, and budget allocations run with `Decimal` precision outside the LLM.
- VLM creative inspections are cached once per unique asset (`88` assets total instead of `500`x repeated calls) and keyed by `sha256 + provider + model + prompt_version + config_fingerprint`.
- Video inspection extracts up to `8` deduplicated keyframes aligned with `video_segment_metrics` timestamps rather than uploading raw video streams across providers.
