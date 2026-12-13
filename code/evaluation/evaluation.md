# Campaign Agent Evaluation Report (`evaluation.md`)

## 1. Evaluation Architecture

The evaluator separates **authoritative deterministic verification** from **optional qualitative LLM-as-judge grading**:

- **Deterministic Validators (`code/evaluation/validators.py`):** Recompute allocations, `as_of` / `effective_on` cutoffs, primary & secondary metrics, shared scope caps, ad limits, A/B confounding restrictions, creative visual provenance honesty, and `source_id` citations directly from SQLite and campaign briefs.
- **Qualitative Judge (`code/evaluation/llm_judge.py`):** Optional structured 1–5 rubric via `LLMReasoningProvider`. Mock judge runs never emit fabricated numeric scores (`explanation_quality = null`).
- **Non-Masking Rule:** Any hard deterministic check failure forces `hard_correctness = 0.0` and `verdict = HARD_FAIL`, regardless of average scores or judge ratings.

## 2. Metrics, Formulas, and Thresholds

| Dimension | Formula | Threshold / Rule |
| :--- | :--- | :--- |
| `hard_correctness` | `1.0` if all hard checks pass else `0.0` | Mandatory `1.0` for `PASS` |
| `objective_performance` | `passed(alloc + metric checks) / total(alloc + metric checks)` | Target `1.0` |
| `evidence_grounding` | `passed(evidence checks) / total(evidence checks)` | Target `1.0` |
| `creative_quality` | `passed(creative checks) / total(creative checks)` (when recs present) | Penalizes false visual verification |
| `experiment_quality` | `passed(A/B checks) / total(A/B checks)` (when comparisons present) | Hard-fails unflagged confounding |
| `explanation_quality` | `sum(6 rubric scores 1..5) / 30.0` (real judge only) | `null` in mock/skipped mode |

### Hard Constraints Checked
- `budget_reconciliation`: `sum(allocation_usd) + unallocated_budget_usd == budget_usd` and `unallocated_budget_usd >= 0`.
- `positive_allocations` & `no_duplicate_allocations`: every allocation `> 0`, unique `(ad_variant_id, scope_id)`.
- `eligible_scopes_only` & `no_peer_ads_funded`: only `case_scopes.eligible == 1` and `ads.ad_source == 'campaign'`.
- `shared_scope_caps_respected` & `ad_limits_respected`: `sum_ad(alloc in scope) <= scope.max_spend_usd` and `alloc <= active_ad_limit.max_spend_usd` (`remaining_capacity != 0`).
- `secondary_constraints_met`: funded candidates require `secondary.meets_limit is True`.
- `temporal_cutoff_respected` & `pending_values_preserved`: no record dated after `as_of`; pending/unavailable never coerced to `0`.
- `optimizer_allocation_parity`, `objective_metric_match`, `metric_values_accurate`: exact parity with `Decimal` engine (`±0.02` rounding tolerance).
- `creative_no_false_visual_verification`: `visual_inspection` claims require `InspectionStatus.INSPECTED` (never `UNINSPECTED`, `UNCERTAIN`, `FAILED`, or mock).
- `ab_confounding_respected` & `ab_feasibility_math_accurate`: confounded tests must qualify causal scope; test cost/deadline math must match.

## 3. Commands

```bash
# Evaluate 37 worked sample plans + mock agent in offline mode
py code/evaluation/main.py --sample --provider mock

# Evaluate a single case
py code/evaluation/main.py --case-id case_01 --sample --provider mock

# Evaluate all 500 scored requests in mock mode (no output.csv generated)
py code/evaluation/main.py --all --provider mock
```

## 4. Aggregate Results

**Primary Evaluated Run:** `marketing_requests.csv (500 scored cases)` (`500` cases)
- **Verdicts:** `PASS`: 500 | `PASS_WITH_WARNINGS`: 0 | `HARD_FAIL`: 0
- **Execution Modes:** `{'deterministic_offline': 500}`
- **Avg `objective_performance`:** `1.0`
- **Avg `evidence_grounding`:** `1.0`
- **Avg `creative_quality`:** `None`
- **Avg `experiment_quality`:** `1.0`
- **Avg `explanation_quality` (Real Judge):** `None`

**Reference Worked Sample Check:** `sample_output.csv (37 worked plans)` (`37` cases)
- **Verdicts:** `PASS`: 37 | `PASS_WITH_WARNINGS`: 0 | `HARD_FAIL`: 0
- **Avg `objective_performance`:** `1.0` | **Avg `evidence_grounding`:** `1.0`

## 5. Known Limitations

- In `deterministic_offline` mode (zero API cost), allocations, metrics, A/B comparison analyses (including confounding caveats), test feasibility math, `source_id` citations, and grounded rationales are produced deterministically, while visual creative assets remain `UNINSPECTED` (`creative_recommendations_json: []`) with no fabricated VLM claims.
- In `mock_test` mode, `creative_recommendations`, `comparisons`, `evidence_refs`, and `rationale` are offline mock stubs.
- Without a live LLM judge key, qualitative `explanation_quality` remains `null` rather than emitting synthetic scores.

## 6. Per-Case Verdicts

| `case_id` | `campaign_id` | `objective` | `mode` | `verdict` | `hard` | `obj_perf` | `grounding` | `failed_checks` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `case_36` | `campaign_02` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_37` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_38` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_41` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_43` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_44` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_46` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_47` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_48` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_49` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_50` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_52` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_54` | `campaign_09` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_55` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_57` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_58` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_59` | `campaign_22` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_60` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_61` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_62` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_63` | `campaign_06` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_64` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_65` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_67` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_68` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_70` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_71` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_72` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_73` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_74` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_75` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_76` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_77` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_78` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_80` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_81` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_82` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_83` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_85` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_86` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_87` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_88` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_89` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_90` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_91` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_93` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_94` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_99` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_100` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_101` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_102` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_103` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_106` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_107` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_109` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_111` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_112` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_113` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_114` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_115` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_116` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_117` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_118` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_119` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_121` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_122` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_123` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_124` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_126` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_127` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_128` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_129` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_131` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_132` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_133` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_134` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_135` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_138` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_139` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_140` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_141` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_142` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_143` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_145` | `campaign_20` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_147` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_148` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_149` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_150` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_151` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_152` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_153` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_155` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_156` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_157` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_158` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_160` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_161` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_162` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_164` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_165` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_166` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_168` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_169` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_170` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_171` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_172` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_173` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_175` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_176` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_177` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_178` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_179` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_180` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_182` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_183` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_184` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_188` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_189` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_190` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_191` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_192` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_193` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_195` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_196` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_197` | `campaign_17` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_198` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_199` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_200` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_201` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_202` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_205` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_207` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_208` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_209` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_210` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_211` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_212` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_213` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_214` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_215` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_216` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_217` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_218` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_219` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_221` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_222` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_224` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_225` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_226` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_227` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_228` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_229` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_231` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_232` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_233` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_234` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_235` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_236` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_237` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_238` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_240` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_241` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_242` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_243` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_244` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_245` | `campaign_07` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_246` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_247` | `campaign_28` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_249` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_250` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_251` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_253` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_254` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_255` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_256` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_257` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_258` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_260` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_261` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_263` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_264` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_265` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_266` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_267` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_268` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_270` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_272` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_273` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_274` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_275` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_276` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_277` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_281` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_282` | `campaign_07` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_283` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_285` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_287` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_288` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_289` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_290` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_291` | `campaign_27` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_293` | `campaign_03` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_294` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_295` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_296` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_297` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_298` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_299` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_300` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_302` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_303` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_304` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_305` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_306` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_307` | `campaign_09` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_308` | `campaign_28` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_309` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_311` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_312` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_313` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_314` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_315` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_316` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_317` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_318` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_319` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_320` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_322` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_323` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_325` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_326` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_327` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_328` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_329` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_330` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_331` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_332` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_333` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_334` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_335` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_336` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_337` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_339` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_340` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_342` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_343` | `campaign_18` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_346` | `campaign_20` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_347` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_348` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_349` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_350` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_351` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_352` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_353` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_354` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_355` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_358` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_359` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_360` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_361` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_362` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_364` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_365` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_366` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_367` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_370` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_371` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_372` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_374` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_375` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_376` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_377` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_378` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_379` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_380` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_382` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_383` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_384` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_385` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_386` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_387` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_388` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_389` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_390` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_391` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_392` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_393` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_394` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_395` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_396` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_397` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_398` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_399` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_400` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_401` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_402` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_404` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_406` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_407` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_408` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_409` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_411` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_412` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_413` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_414` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_415` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_416` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_417` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_418` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_419` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_421` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_422` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_423` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_424` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_425` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_426` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_427` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_429` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_430` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_431` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_432` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_433` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_434` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_435` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_436` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_437` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_438` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_440` | `campaign_06` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_441` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_442` | `campaign_03` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_443` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_444` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_446` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_447` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_448` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_449` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_450` | `campaign_27` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_451` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_452` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_453` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_454` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_455` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_456` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_457` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_458` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_459` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_460` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_461` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_462` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_463` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_464` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_465` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_466` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_467` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_468` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_469` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_470` | `campaign_22` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_471` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_472` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_473` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_474` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_477` | `campaign_03` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_479` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_480` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_481` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_482` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_483` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_484` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_485` | `campaign_10` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_486` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_487` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_488` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_490` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_491` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_492` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_494` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_495` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_497` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_498` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_499` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_500` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_501` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_502` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_503` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_505` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_507` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_510` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_512` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_513` | `campaign_22` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_514` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_515` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_516` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_517` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_518` | `campaign_27` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_519` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_520` | `campaign_03` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_521` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_522` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_523` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_525` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_526` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_528` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_529` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_531` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_532` | `campaign_02` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_533` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_534` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_535` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_536` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_537` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_538` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_539` | `campaign_01` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_541` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_542` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_543` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_544` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_545` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_546` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_547` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_548` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_550` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_551` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_552` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_553` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_554` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_555` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_556` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_557` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_559` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_561` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_562` | `campaign_12` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_565` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_567` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_568` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_569` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_570` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_571` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_572` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_573` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_574` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_575` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_576` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_577` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_578` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_579` | `campaign_05` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_580` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_581` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_582` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_584` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_585` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_586` | `campaign_17` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_587` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_588` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_589` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_590` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_591` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_592` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_593` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_595` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_596` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_597` | `campaign_02` | `max_confirmed_outcomes` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_598` | `campaign_07` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_599` | `campaign_13` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_600` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_601` | `campaign_03` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_602` | `campaign_28` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_603` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_604` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_605` | `campaign_15` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_606` | `campaign_11` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_607` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_608` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_609` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_610` | `campaign_26` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_611` | `campaign_29` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_612` | `campaign_06` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_613` | `campaign_24` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_614` | `campaign_04` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_617` | `campaign_20` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_618` | `campaign_09` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_619` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_620` | `campaign_14` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_621` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_622` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_624` | `campaign_25` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_625` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_626` | `campaign_18` | `net_value` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_627` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_628` | `campaign_18` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_629` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_631` | `campaign_21` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_632` | `campaign_17` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_634` | `campaign_08` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_635` | `campaign_30` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_638` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_639` | `campaign_16` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_640` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_641` | `campaign_19` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_642` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
| `case_643` | `campaign_23` | `cost_per_outcome` | `deterministic_offline` | **PASS** | `1.0` | `1.00` | `1.00` | - |
