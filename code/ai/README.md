# Provider-Independent AI Foundation (`code/ai/`)

## Supported Providers

| Provider | Env Value | Required API Key Env Var | Optional SDK Package |
| :--- | :--- | :--- | :--- |
| Offline Mock | `mock` | None | None |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | `google-genai` |
| OpenAI | `openai` | `OPENAI_API_KEY` | `openai` |
| Anthropic Claude | `anthropic` | `ANTHROPIC_API_KEY` | `anthropic` |

## Configuration & Local Secrets

1. Copy `.env.example` to `.env` at the repository root (`.env` is gitignored; never commit real keys).
2. Set `LLM_PROVIDER`, `LLM_MODEL`, `VLM_PROVIDER`, `VLM_MODEL`, and the single API key for your chosen provider.
3. Optional per-1M-token rates (`LLM_INPUT_COST_PER_1M_USD`, `LLM_OUTPUT_COST_PER_1M_USD`, `VLM_*`) enable exact USD cost tracking when token counts are returned by the provider SDK.
4. Running inside Antigravity does **not** supply external provider API keys or billing credits.

## Mock vs. Real Execution Semantics

- **Offline Mock (`mock`):** Zero network calls, zero API keys, `is_mock=True`, `ExecutionStatus.MOCK_RESULT`. `MockVLMProvider` **never** marks assets `INSPECTED` or compliant.
- **Real Provider Adapters (`code/ai/adapters/`):** Lazy SDK imports, `temperature=0.0` defaults, bounded exponential-backoff retries on transient `429`/`5xx`/timeouts, immediate non-retryable failure on `401`/`403`, secret redaction in error messages, and **no silent fallback to mock results** when a real provider fails.

## Caching, Video Sampling & Cost Monitoring

- **Creative Cache (`code/creative/cache.py`):** Keyed by `relative_path :: sha256 :: provider :: model :: prompt_version :: config_fingerprint`. Changing any of those five fields forces a clean cache miss rather than reusing stale findings. `FAILED` inspections are never cached.
- **Video Frame Sampling (`code/creative/video_frames.py`):** OpenCV extracts up to `8` deduplicated keyframes aligned with `video_segment_metrics` intervals plus uniform coverage, preserving exact `frame_index` and `timestamp_ms`.
- **Expected API Costs:** With `88` unique media assets cached once and ~1.5k–2.5k tokens per structured reasoning prompt, `500` requests consume roughly `~0.75M–1.25M` input tokens and `~0.25M` output tokens total (typically under \$1–\$3 USD on Flash/Mini/Haiku-tier models). Use `python3 code/main.py usage-summary --trace-file ...` to audit actual counts and costs.

## Known Limitations

- Real provider SDKs (`google-genai`, `openai`, `anthropic`) are optional and must be installed before running non-mock providers.
- Video inspection inspects sampled keyframes aligned with `video_segment_metrics` rather than full audio/video streams unless a native video adapter is added.
- Automated unit tests verify real adapters against mocked SDK clients without consuming live API credits.
