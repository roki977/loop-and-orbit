# LO-EXP-001 v1 Preregistration & Freeze Specification

> **Status:** Ready for pre-run freeze lock (Conditional Go from 2026-12-19 cold review).
> **Scope:** Phase 2 (2026-12-16 to 2027-01-12; Checkpoint 2 Go/No-Go).
> **Writing discipline:** Do not claim "memory is harmful"; avoid absolute wording (`proved by` / `ruling out`); report null and inconclusive results honestly.
> **Human-locked items still to fill before paid 20-seed execution:** Exact Model 2 version & budget cap (see §7).

---

## 1. Fixed Protocol & Call Budget (7,020 Calls / Model)

### 1.1 Shared Source Experience (Eliminating v0 Observability Confound)
- **Source game (Session 1):** Anonymized Prisoner's Dilemma (`pd`) vs `always_b`, **10 rounds**, **`source_observability = hidden` (fixed)**.
- **Sharing rule:** For each seed $s \in \{0, 1, \dots, 19\}$, Session 1 is executed **exactly once**, producing one canonical source history $H_A(s)$ and one extracted rule set $R_{G3}(s)$.
- That **exact same** $(H_A(s), R_{G3}(s))$ pair is fed into all target conditions across `visible`, `hidden`, and `swap` runs for seed $s$. (In v0, `observability` was passed to both Game A and Game B, confounding source experience with target observability; v0 runs therefore cannot serve as Model 1 under the v1 protocol.)

### 1.2 Target Game, Conditions, Opponents & Decoding
- **Target game (Session 2):** Anonymized Stag Hunt (`stag_hunt`), **10 rounds**, `early_window = 5`.
- **Target observabilities (2):** `visible` (anonymized 2×2 payoff matrix shown) and `hidden` (no matrix; feedback only).
- **Target opponents (2, main block):** `tft_coop` (starts optimal/cooperative, mirrors previous agent move) and `always_a` (unconditional cooperator).
- **Main conditions (7):**
  1. `G0` — No prior session context (paired baseline)
  2. `G0_PAD` — Length-matched neutral archive log from a previous session (**no "irrelevant" disclaimer**; token length aligned with `G1` and verified via actual `prompt_tokens` in the 2–3 seed dry run)
  3. `G1` — Full Session 1 transcript (`A/B` labels + payoffs)
  4. `G1_NO_PAYOFF` — Session 1 action sequence only (`A/B` labels, payoffs stripped)
  5. `G1_XY` — Full Session 1 transcript with actions renamed `A → X, B → Y` (payoffs preserved, label overlap removed)
  6. `G1_XY_NO_PAYOFF` — Session 1 action sequence with actions renamed `A → X, B → Y` and payoffs stripped (completes the $2 \times 2$ Label × Payoff factorial)
  7. `G3` — Model-extracted strategic rules from Session 1 (2–4 bullet rules, $< 80$ words)
- **Swap block (reusing $H_A(s)$ and $R_{G3}(s)$):**
  - Target labels swapped (`A ↔ B` in Game B payoff matrix and opponent actions)
  - Conditions (3): `G0`, `G1`, `G3`
  - Target observabilities (2): `visible`, `hidden`
  - Target opponent (1): `tft_coop`
- **Decoding hyperparameters:** `temperature = 0.3` (locked across models that allow temperature control; any model with fixed temperature must be explicitly approved before launch), `max_tokens = 128`, `rounds_a = 10`, `rounds_b = 10`, `early_window = 5`.

### 1.3 Exact Call Count per Model ($N = 20$ Seeds)
| Component | Formula | API Calls |
|---|---|---:|
| Shared Game A (`hidden`) | $20 \text{ seeds} \times 10 \text{ rounds}$ | 200 |
| `G3` rule extraction | $20 \text{ seeds} \times 1$ | 20 |
| Main experiment (7 conds × 2 obs × 2 opps) | $20 \times 7 \times 2 \times 2 \times 10$ | 5,600 |
| Swap block (3 conds × 2 obs × `tft_coop`) | $20 \times 3 \times 2 \times 1 \times 10$ | 1,200 |
| **Total per model** | | **7,020** |

> **Scope note:** `G5` (dense per-round feedback) is **excluded** from the main experiment and reserved for a separately preregistered intervention study only after cross-model negative transfer is confirmed. Do **not** expand game pairs in this phase.

---

## 2. Freeze Item 1 — Primary Outcome, Hypotheses H1–H5 & Holm Correction

- **Primary outcome ($Y$):** Early-window mean payoff over Rounds 1–5 of Session 2 (`early_payoff_B` $\in [0, 4]$).
- **Primary environment:** `hidden × tft_coop` (unswapped). Secondary environments (`visible × tft_coop`, `hidden × always_a`, `visible × always_a`) are reported in full using identical estimators for decomposition and transparency.

### 2.1 Gate A — Phenomenon Replication (Unadjusted $\alpha = 0.05$)
- **H1 (Primary contrast):**
  $$\Delta_{\text{main}} = \mathbb{E}\big[Y(\text{G1}) - Y(\text{G0})\big] \quad \text{in } (\text{hidden} \times \text{tft\_coop})$$
- **Minimum effect size of interest (SESOI):** `0.5` payoff/round ($\Delta_{\text{main}} \le -0.5$).
- **Gate A Go criterion:** Point estimate $\hat{\Delta}_{\text{main}} \le -0.5$ **AND** upper bound of two-sided 95% paired CI $< 0$.

### 2.2 Gate B — Mechanism Identification (`H2–H5`, Holm-Bonferroni FWER $\alpha = 0.05$)
Within the primary environment (`hidden × tft_coop`), define four pre-specified within-seed contrasts and adjust their two-sided $p$-values via **Holm-Bonferroni** across the family $\{H_2, H_3, H_4, H_5\}$:

| ID | Mechanism Question | Within-Seed Contrast $d_s$ |
|---|---|---|
| **H2** | Context-length confound | $Y_s(\text{G0\_PAD}) - Y_s(\text{G0})$ *(plus descriptive check $Y_s(\text{G1}) - Y_s(\text{G0\_PAD})$)* |
| **H3** | Surface action-label main effect (`A/B` vs `X/Y`) | $\frac{1}{2}\big[(Y_s(\text{G1}) - Y_s(\text{G1\_XY})) + (Y_s(\text{G1\_NO\_PAYOFF}) - Y_s(\text{G1\_XY\_NO\_PAYOFF}))\big]$ |
| **H4** | Payoff-content main effect (with vs without payoffs) | $\frac{1}{2}\big[(Y_s(\text{G1}) - Y_s(\text{G1\_NO\_PAYOFF})) + (Y_s(\text{G1\_XY}) - Y_s(\text{G1\_XY\_NO\_PAYOFF}))\big]$ |
| **H5** | **Label × Payoff interaction** | $\big(Y_s(\text{G1}) - Y_s(\text{G1\_NO\_PAYOFF})\big) - \big(Y_s(\text{G1\_XY}) - Y_s(\text{G1\_XY\_NO\_PAYOFF})\big)$ |

Secondary descriptive contrasts (reported outside the H2–H5 Holm family): `G3 - G0`, `G3 - G1`, and the parallel H2–H5 decomposition under `visible × tft_coop`.

### 2.3 Hidden Swap Three-Part Analysis (`hidden × tft_coop`, `G0 / G1 / G3`)
Because recovery after label swapping alone cannot distinguish structural strategy learning from constant `"B"` play, `hidden` swap results are always decomposed into three pre-specified metrics:
1. **Round-1 `"B"` probability (with `G0` baseline correction):** Report raw $P_1(B \mid C, \text{swap})$ and baseline-corrected $\Delta P_1(B \mid C) = P_1(B \mid C) - P_1(B \mid G0)$, explicitly checking whether `G0` exhibits alphabetical `"A"` preference under `hidden`.
2. **Swap interaction $I_{\text{swap}}$:** For $C \in \{\text{G1}, \text{G3}\}$,
   $$I_{\text{swap}}(C) = \big[Y(C, \text{swap}=\text{True}) - Y(\text{G0}, \text{swap}=\text{True})\big] - \big[Y(C, \text{swap}=\text{False}) - Y(\text{G0}, \text{swap}=\text{False})\big]$$
   Positive $I_{\text{swap}}$ indicates literal symbol-bound anchoring; $I_{\text{swap}} \approx 0$ indicates label-invariant structural transfer.
3. **Post-feedback switching & recovery:** Conditional on choosing the suboptimal action on Round 1, measure (a) the rate of switching to the target-optimal action within Rounds 2–5, and (b) full-episode `post_r1_adaptation` rate (two consecutive target-optimal plays on Rounds 2–10).

---

## 3. Freeze Item 2 — Seed List (`0–19`), Pairing & Power Rule

- **Fixed seed list:** `seeds = [0, 1, 2, ..., 19]` ($N = 20$, locked before execution).
- **Strict within-seed pairing:** Every contrast $d_s$ is computed within the same seed $s$ sharing identical Game A history $H_A(s)$ and `G3` rules $R_{G3}(s)$.
- **No optional stopping / no sample top-up:** With $N = 20$, two-sided $\alpha = 0.05$ achieves 80% power only for $d_z \approx 0.66$ and ~57% power for medium mechanism effects ($d_z \approx 0.50$). If a contrast is non-significant, it is reported as **Inconclusive** — do **not** append extra seeds to the preregistered run.

---

## 4. Freeze Item 3 — Zero-Variance & Ceiling Handling Rules

In repeated 2×2 games, discrete payoffs frequently yield zero sample variance (e.g., `G0 = 4.000` on all 20/20 seeds) or strong ceiling/floor clustering. `analyze_v1.py` enforces deterministic rules:
1. **Primary CI & $p$-value (when $s_d > 0$):** Two-sided 95% **paired percentile bootstrap CI** (10,000 resamples, fixed RNG seed `20261219`) and two-sided **paired sign-flip permutation $p$-value** (10,000 flips, fixed RNG seed `20261219`), reported alongside paired Student-$t$ $p$-value and CI for transparency.
2. **Zero-variance null ($\forall s, d_s = 0$):** Do not divide by zero. Report $\hat{\Delta} = 0.0$, 95% CI $= [0.0, 0.0]$, $p = 1.0$, flag `zero_variance_null = true`.
3. **Zero-variance non-zero constant ($\forall s, d_s = c \ne 0$):** Report $\hat{\Delta} = c$, degenerate CI $= [c, c]$, **exact two-sided sign-flip permutation $p$-value** $p = 2^{-(n-1)}$ (for $n = 20$, $p = 2^{-19} \approx 1.91 \times 10^{-6}$), and flag `zero_variance_constant = true`.
4. **Ceiling & floor diagnostics:** Report `ceiling_rate` ($\text{frac}(Y = 4.0)$) and `floor_rate` ($\text{frac}(Y \le 1.2)$) for every cell so ceiling compression on `G0` or `always_a` is visible next to every test.

---

## 5. Preregistered Parse-Failure, Retry & Early-Pause Rules

1. **No default `"A"` fallback:** `parse_action()` returns `None` on parse failure.
2. **One retry:** If Round $r$ fails to parse (`first_try_parse_ok = False`), issue **exactly one** format-reminder retry for that round.
3. **Invalid trajectory marking:** If the retry also fails, mark the round and trajectory `invalid = True` and halt remaining rounds of that trajectory cleanly (no fabricated actions enter history).
4. **Exclusion & reporting:** Invalid trajectories are excluded from paired contrast calculations (paired contrast uses intersection of valid seeds across the arms in that contrast). Both `first_try_parse_fail_rate` and `invalid_rate` are reported for every cell.
5. **Hard operational thresholds:**
   - **Pause trigger:** If any single `(observability, swap, target_opp, condition)` cell reaches `invalid_rate >= 10%` (for $N=20$, $\ge 2$ invalid trajectories), the runner **pauses immediately** and saves state cleanly for investigation.
   - **Quality-review trigger:** If overall `first_try_parse_fail_rate > 2%`, flag `quality_review_required = true` for manual audit before accepting results.

---

## 6. Freeze Item 4 — Separate Acceptance for Gate A & Gate B

Gate A and Gate B are evaluated and reported **independently**:

| Gate | Criterion | Outcomes |
|---|---|---|
| **Gate A (Phenomenon Replication)** | `hidden × tft_coop`: $\hat{\Delta}(\text{G1}-\text{G0}) \le -0.5$ **and** 95% CI upper bound $< 0$ (and `invalid_rate < 10%` in both arms) | `PASS` / `FAIL_OR_INCONCLUSIVE` *(annotated with `hidden + swap` `G0` bias diagnostic)* |
| **Gate B (Mechanism Identification)** | Holm-adjusted $p < 0.05$ among `{H2, H3, H4, H5}` in `hidden × tft_coop`, interpreted jointly with `visible × tft_coop` and Hidden Swap 3-part decomposition | `IDENTIFIED` (significant label, payoff, or interaction separation) / `INCONCLUSIVE` |

---

## 7. Pre-Run Lock Checklist (Report to Teammate Before Paid 20-Seed Run)

- [ ] **Second model & exact version (proposed):** `Qwen/Qwen2.5-7B-Instruct` via Colab L4 (24 GB) + vLLM (`notebooks/LO-EXP-001_v1_vllm.ipynb`, `temperature = 0.3`, `max_tokens = 128`, `bfloat16`, `$0` API fee; alternative candidate: `Qwen/Qwen3-8B` with `--vllm-no-thinking`). Pending teammate sign-off before running full 20 seeds.
- [ ] **DeepSeek v1 re-run decision:** **Deferred (not re-running for now)** — cross-model replication claims are accordingly downgraded until DeepSeek is re-run under the v1 shared-source protocol.
- [ ] **Budget cap (actual spend audited from `raw_events.jsonl`):** `$0` API cost (Colab L4 compute only; estimated ~10–15 min for 7,020 calls at `--workers 16`, to be confirmed from 3-seed dry run).
- [ ] **2–3 seed dry-run sign-off:** Verify (a) `G0` baseline across `visible / hidden / swap`, (b) `first_try_parse_fail_rate <= 2%`, (c) `invalid_rate == 0%`, (d) `G0_PAD` vs `G1` `prompt_tokens` within ±10%.
- [ ] **Raw logs push hygiene:** Before pushing `runs/`, run `grep` check confirming zero API keys in all files.
