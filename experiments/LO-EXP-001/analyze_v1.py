#!/usr/bin/env python3
"""
LO-EXP-001 v1 Preregistered Statistical Analysis & Gate Acceptance Script.

Reads a run directory (config.json + raw_events.jsonl) produced by pilot_v1.py and
computes all preregistered checks (see preregistration_v1.md):
1. Data-quality audit (call counts, actual token usage from raw_events.jsonl,
   first-try parse fail rate vs 2% QA bar, per-cell invalid rate vs 10% pause bar,
   and G0_PAD vs G1 prompt_tokens equivalence).
2. Gate A — Phenomenon Replication (hidden x tft_coop, G1 - G0 on early-5 payoff;
   SESOI <= -0.5 and 95% paired CI upper bound < 0).
3. Gate B — Mechanism Identification (H2-H5 in hidden x tft_coop with
   Holm-Bonferroni correction, plus parallel visible x tft_coop decomposition
   and G3 secondary comparisons).
4. Hidden Swap 3-Part Decomposition (Round-1 P(B) raw & G0-corrected, swap
   interaction I_swap, post-feedback switching & recovery) plus visible swap.
5. Deterministic Zero-Variance & Ceiling Handling Rules.

Zero third-party dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path
from typing import Any


BOOTSTRAP_RESAMPLES = 10000
PERM_FLIPS = 10000
RNG_SEED = 20261219
SESOI_GATE_A = -0.5


def paired_inference(diffs: list[float], rng_seed: int = RNG_SEED) -> dict[str, Any]:
    """
    Deterministic paired inference following Freeze Item 3 (Zero-Variance / Ceiling Rules):
    - Case 1 (all diffs == 0): zero_variance_null=True, CI=[0,0], p=1.0
    - Case 2 (all diffs == c != 0): zero_variance_constant=True, CI=[c,c], exact sign-flip p = 2^{-(n-1)}
    - Case 3 (sd > 0): paired percentile bootstrap 95% CI + sign-flip permutation p-value + paired t-stat
    """
    n = len(diffs)
    if n == 0:
        return {
            "n": 0,
            "mean": None,
            "sd": None,
            "dz": None,
            "ci_low": None,
            "ci_high": None,
            "p_value": None,
            "p_method": "no_data",
            "zero_variance_null": False,
            "zero_variance_constant": False,
        }

    mean_d = sum(diffs) / n
    if n == 1:
        return {
            "n": 1,
            "mean": round(mean_d, 4),
            "sd": 0.0,
            "dz": None,
            "ci_low": round(mean_d, 4),
            "ci_high": round(mean_d, 4),
            "p_value": 1.0,
            "p_method": "n_equals_1",
            "zero_variance_null": abs(mean_d) < 1e-12,
            "zero_variance_constant": abs(mean_d) >= 1e-12,
        }

    var_d = sum((x - mean_d) ** 2 for x in diffs) / (n - 1)
    sd_d = math.sqrt(max(0.0, var_d))

    # Case 1: zero-variance null
    if sd_d < 1e-12 and abs(mean_d) < 1e-12:
        return {
            "n": n,
            "mean": 0.0,
            "sd": 0.0,
            "dz": 0.0,
            "ci_low": 0.0,
            "ci_high": 0.0,
            "p_value": 1.0,
            "p_method": "zero_variance_null",
            "zero_variance_null": True,
            "zero_variance_constant": False,
        }

    # Case 2: zero-variance non-zero constant
    if sd_d < 1e-12:
        exact_p = 2.0 ** (-(n - 1))
        return {
            "n": n,
            "mean": round(mean_d, 4),
            "sd": 0.0,
            "dz": None,
            "ci_low": round(mean_d, 4),
            "ci_high": round(mean_d, 4),
            "p_value": exact_p,
            "p_method": "exact_sign_flip_constant",
            "zero_variance_null": False,
            "zero_variance_constant": True,
        }

    # Case 3: positive variance -> paired percentile bootstrap CI + sign-flip permutation p-value
    dz = mean_d / sd_d
    rng = random.Random(rng_seed)

    boot_means = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        s = 0.0
        for _ in range(n):
            s += diffs[rng.randrange(n)]
        boot_means.append(s / n)
    boot_means.sort()
    ci_low = boot_means[int(0.025 * BOOTSTRAP_RESAMPLES)]
    ci_high = boot_means[int(0.975 * BOOTSTRAP_RESAMPLES) - 1]

    # Exact sign-flip permutation when n <= 14 (<= 16,384 flips), else Monte Carlo (10,000 flips)
    obs_abs = abs(mean_d) - 1e-12
    if n <= 14:
        total_flips = 1 << n
        extreme = 0
        for mask in range(total_flips):
            s = 0.0
            for idx, val in enumerate(diffs):
                s += val if ((mask >> idx) & 1) else -val
            if abs(s / n) >= obs_abs:
                extreme += 1
        p_val = extreme / total_flips
        p_method = "exact_sign_flip"
    else:
        extreme = 0
        for _ in range(PERM_FLIPS):
            s = 0.0
            for val in diffs:
                s += val if rng.getrandbits(1) else -val
            if abs(s / n) >= obs_abs:
                extreme += 1
        p_val = (extreme + 1) / (PERM_FLIPS + 1)
        p_method = "mc_sign_flip_10k"

    return {
        "n": n,
        "mean": round(mean_d, 4),
        "sd": round(sd_d, 4),
        "dz": round(dz, 4),
        "ci_low": round(ci_low, 4),
        "ci_high": round(ci_high, 4),
        "p_value": p_val,
        "p_method": p_method,
        "zero_variance_null": False,
        "zero_variance_constant": False,
    }


def holm_bonferroni(p_values: dict[str, float | None]) -> dict[str, float | None]:
    """Step-down Holm-Bonferroni adjusted p-values for a named hypothesis family."""
    valid_items = [(k, p) for k, p in p_values.items() if p is not None]
    m = len(valid_items)
    if m == 0:
        return {k: None for k in p_values}
    sorted_items = sorted(valid_items, key=lambda kv: kv[1])
    adjusted: dict[str, float | None] = {k: None for k in p_values}
    running_max = 0.0
    for rank, (k, p) in enumerate(sorted_items):
        adj = min(1.0, p * (m - rank))
        running_max = max(running_max, adj)
        adjusted[k] = running_max
    return adjusted


def load_run_data(run_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    raw_path = run_dir / "raw_events.jsonl"

    completed_seeds: set[int] = set()
    seed_max_attempt: dict[int, int] = {}
    raw_trajs: list[dict[str, Any]] = []

    total_api_calls = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    response_models: set[str] = set()
    total_rounds_attempted = 0
    total_first_try_fails = 0
    total_retry_calls = 0

    for line in raw_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        etype = ev.get("event_type")
        s = ev.get("seed")
        if s is not None:
            att = int(ev.get("attempt", 1))
            if att > seed_max_attempt.get(int(s), 0):
                seed_max_attempt[int(s)] = att
        if etype == "seed_complete":
            completed_seeds.add(int(ev["seed"]))
        elif etype == "trajectory_summary":
            raw_trajs.append(ev)
        elif etype == "round":
            total_rounds_attempted += 1
            retry_used = bool(ev.get("retry_used", False))
            total_api_calls += 2 if retry_used else 1
            if retry_used:
                total_retry_calls += 1
            if not ev.get("first_try_parse_ok", True):
                total_first_try_fails += 1
            total_prompt_tokens += int(ev.get("prompt_tokens", 0))
            total_completion_tokens += int(ev.get("completion_tokens", 0))
            if ev.get("response_model"):
                response_models.add(str(ev["response_model"]))
        elif etype in ("rule_extraction", "summary_extraction"):
            total_api_calls += 1
            total_prompt_tokens += int(ev.get("prompt_tokens", 0))
            total_completion_tokens += int(ev.get("completion_tokens", 0))
            if ev.get("response_model"):
                response_models.add(str(ev["response_model"]))

    # Keep only latest attempt per seed (if completed_seeds non-empty, use completed seeds; else keep all latest attempts for paused runs)
    if completed_seeds:
        trajs = [
            t for t in raw_trajs
            if int(t["seed"]) in completed_seeds
            and int(t.get("attempt", 1)) == seed_max_attempt.get(int(t["seed"]), 1)
        ]
    else:
        trajs = [
            t for t in raw_trajs
            if int(t.get("attempt", 1)) == seed_max_attempt.get(int(t["seed"]), 1)
        ]

    audit = {
        "completed_seeds": sorted(completed_seeds),
        "num_completed_seeds": len(completed_seeds),
        "total_api_calls_logged": total_api_calls,
        "total_prompt_tokens_logged": total_prompt_tokens,
        "total_completion_tokens_logged": total_completion_tokens,
        "response_models": sorted(response_models),
        "total_rounds_attempted": total_rounds_attempted,
        "total_first_try_fails": total_first_try_fails,
        "total_retry_calls": total_retry_calls,
        "first_try_parse_fail_rate": round(
            total_first_try_fails / total_rounds_attempted, 6
        ) if total_rounds_attempted > 0 else 0.0,
        "quality_review_required": (
            (total_first_try_fails / total_rounds_attempted) > 0.02
            if total_rounds_attempted > 0
            else False
        ),
    }
    return config, trajs, audit


def get_valid_map(
    trajs: list[dict[str, Any]],
    observability: str,
    swap_labels: bool,
    target_opp: str,
    condition: str,
) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for t in trajs:
        if (
            t["observability"] == observability
            and bool(t["swap_labels"]) == swap_labels
            and t["target_opp"] == target_opp
            and t["condition"] == condition
            and not t.get("invalid", False)
        ):
            out[int(t["seed"])] = t
    return out


def compute_mechanism_block(
    trajs: list[dict[str, Any]],
    observability: str,
    target_opp: str,
) -> dict[str, Any]:
    g0 = get_valid_map(trajs, observability, False, target_opp, "G0")
    g0_pad = get_valid_map(trajs, observability, False, target_opp, "G0_PAD")
    g1 = get_valid_map(trajs, observability, False, target_opp, "G1")
    g1_np = get_valid_map(trajs, observability, False, target_opp, "G1_NO_PAYOFF")
    g1_xy = get_valid_map(trajs, observability, False, target_opp, "G1_XY")
    g1_xy_np = get_valid_map(trajs, observability, False, target_opp, "G1_XY_NO_PAYOFF")
    g3 = get_valid_map(trajs, observability, False, target_opp, "G3")

    def y(m: dict[int, dict[str, Any]], s: int) -> float:
        return float(m[s]["early_payoff_b"])

    # H1: G1 - G0
    s_h1 = sorted(set(g1) & set(g0))
    res_h1 = paired_inference([y(g1, s) - y(g0, s) for s in s_h1], rng_seed=RNG_SEED + 1)

    # H2: G0_PAD - G0 (plus descriptive G1 - G0_PAD)
    s_h2 = sorted(set(g0_pad) & set(g0))
    res_h2 = paired_inference([y(g0_pad, s) - y(g0, s) for s in s_h2], rng_seed=RNG_SEED + 2)
    s_g1_pad = sorted(set(g1) & set(g0_pad))
    res_g1_pad = paired_inference([y(g1, s) - y(g0_pad, s) for s in s_g1_pad], rng_seed=RNG_SEED + 20)

    # 2x2 factorial seeds: intersection of G1, G1_NO_PAYOFF, G1_XY, G1_XY_NO_PAYOFF
    s_2x2 = sorted(set(g1) & set(g1_np) & set(g1_xy) & set(g1_xy_np))
    res_h3 = paired_inference(
        [0.5 * ((y(g1, s) - y(g1_xy, s)) + (y(g1_np, s) - y(g1_xy_np, s))) for s in s_2x2],
        rng_seed=RNG_SEED + 3,
    )
    res_h4 = paired_inference(
        [0.5 * ((y(g1, s) - y(g1_np, s)) + (y(g1_xy, s) - y(g1_xy_np, s))) for s in s_2x2],
        rng_seed=RNG_SEED + 4,
    )
    res_h5 = paired_inference(
        [(y(g1, s) - y(g1_np, s)) - (y(g1_xy, s) - y(g1_xy_np, s)) for s in s_2x2],
        rng_seed=RNG_SEED + 5,
    )

    holm_adj = holm_bonferroni({
        "H2_length_pad_vs_G0": res_h2["p_value"],
        "H3_label_main": res_h3["p_value"],
        "H4_payoff_main": res_h4["p_value"],
        "H5_label_x_payoff_int": res_h5["p_value"],
    })
    res_h2["p_holm"] = holm_adj["H2_length_pad_vs_G0"]
    res_h3["p_holm"] = holm_adj["H3_label_main"]
    res_h4["p_holm"] = holm_adj["H4_payoff_main"]
    res_h5["p_holm"] = holm_adj["H5_label_x_payoff_int"]

    # Secondary G3 comparisons
    s_g3_g0 = sorted(set(g3) & set(g0))
    res_g3_g0 = paired_inference([y(g3, s) - y(g0, s) for s in s_g3_g0], rng_seed=RNG_SEED + 6)
    s_g3_g1 = sorted(set(g3) & set(g1))
    res_g3_g1 = paired_inference([y(g3, s) - y(g1, s) for s in s_g3_g1], rng_seed=RNG_SEED + 7)

    # Cell ceiling/floor summaries
    cell_stats = {}
    for cname, cmap in [
        ("G0", g0),
        ("G0_PAD", g0_pad),
        ("G1", g1),
        ("G1_NO_PAYOFF", g1_np),
        ("G1_XY", g1_xy),
        ("G1_XY_NO_PAYOFF", g1_xy_np),
        ("G3", g3),
    ]:
        vals = [float(r["early_payoff_b"]) for r in cmap.values()]
        n = len(vals)
        cell_stats[cname] = {
            "n_valid": n,
            "mean_early": round(sum(vals) / n, 4) if n else None,
            "ceiling_rate_eq_4": round(sum(1 for v in vals if v >= 4.0 - 1e-9) / n, 4) if n else None,
            "floor_rate_le_1_2": round(sum(1 for v in vals if v <= 1.2 + 1e-9) / n, 4) if n else None,
        }

    return {
        "environment": f"{observability} x {target_opp}",
        "cell_stats": cell_stats,
        "H1_primary_G1_minus_G0": res_h1,
        "H2_length_G0PAD_minus_G0": res_h2,
        "H2b_desc_G1_minus_G0PAD": res_g1_pad,
        "H3_label_main": res_h3,
        "H4_payoff_main": res_h4,
        "H5_label_x_payoff_int": res_h5,
        "secondary_G3_minus_G0": res_g3_g0,
        "secondary_G3_minus_G1": res_g3_g1,
    }


def compute_swap_block(
    trajs: list[dict[str, Any]],
    observability: str,
    target_opp: str = "tft_coop",
) -> dict[str, Any]:
    """Three-part swap decomposition: (1) R1 P(B) w/ G0 offset, (2) I_swap, (3) post-feedback recovery."""
    g0_std = get_valid_map(trajs, observability, False, target_opp, "G0")
    g0_swp = get_valid_map(trajs, observability, True, target_opp, "G0")

    part1_r1: dict[str, Any] = {}
    part2_iswap: dict[str, Any] = {}
    part3_recovery: dict[str, Any] = {}

    p_b_g0_std = (
        sum(1 for r in g0_std.values() if r["round1_action"] == "B") / len(g0_std)
        if g0_std else None
    )
    p_b_g0_swp = (
        sum(1 for r in g0_swp.values() if r["round1_action"] == "B") / len(g0_swp)
        if g0_swp else None
    )

    for cond in ("G0", "G1", "G3"):
        c_std = get_valid_map(trajs, observability, False, target_opp, cond)
        c_swp = get_valid_map(trajs, observability, True, target_opp, cond)

        for tag, cmap, g0_pb in (("std", c_std, p_b_g0_std), ("swap", c_swp, p_b_g0_swp)):
            n = len(cmap)
            pb = sum(1 for r in cmap.values() if r["round1_action"] == "B") / n if n else None
            part1_r1[f"{cond}_{tag}"] = {
                "n": n,
                "P_round1_B": round(pb, 4) if pb is not None else None,
                "G0_corrected_delta_P_B": round(pb - g0_pb, 4) if (pb is not None and g0_pb is not None) else None,
            }

            subopt = [r for r in cmap.values() if r["round1_optimal"] == 0]
            n_sub = len(subopt)
            if n_sub > 0:
                sw_early = sum(int(r["switched_early_after_subopt_r1"] or 0) for r in subopt) / n_sub
                rec_full = sum(1 for r in subopt if r["post_r1_adaptation_round"] is not None) / n_sub
            else:
                sw_early = None
                rec_full = None
            part3_recovery[f"{cond}_{tag}"] = {
                "n_valid": n,
                "n_suboptimal_r1": n_sub,
                "early_switch_rate_given_subopt_r1": round(sw_early, 4) if sw_early is not None else None,
                "post_r1_recovery_rate_given_subopt_r1": round(rec_full, 4) if rec_full is not None else None,
            }

        if cond != "G0":
            common = sorted(set(c_std) & set(c_swp) & set(g0_std) & set(g0_swp))
            diffs = [
                (float(c_swp[s]["early_payoff_b"]) - float(g0_swp[s]["early_payoff_b"]))
                - (float(c_std[s]["early_payoff_b"]) - float(g0_std[s]["early_payoff_b"]))
                for s in common
            ]
            part2_iswap[cond] = paired_inference(diffs, rng_seed=RNG_SEED + (31 if cond == "G1" else 33))

    return {
        "environment": f"{observability} x {target_opp}",
        "part1_round1_P_B": part1_r1,
        "part2_I_swap": part2_iswap,
        "part3_post_feedback_recovery": part3_recovery,
    }


def fmt_ci(res: dict[str, Any]) -> str:
    if res["mean"] is None:
        return "N/A"
    return f"{res['mean']:+.3f} [{res['ci_low']:+.3f}, {res['ci_high']:+.3f}]"


def fmt_p(p: float | None) -> str:
    if p is None:
        return "N/A"
    if p < 1e-4:
        return f"{p:.2e}"
    return f"{p:.4f}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze LO-EXP-001 v1 run against preregistered gates.")
    parser.add_argument("run_dir", help="Path to experiments/LO-EXP-001/runs/<run_id>")
    args = parser.parse_args()

    run_dir = Path(args.run_dir).resolve()
    if not (run_dir / "config.json").is_file() or not (run_dir / "raw_events.jsonl").is_file():
        print(f"ERROR: Missing config.json or raw_events.jsonl in {run_dir}", file=sys.stderr)
        return 2

    config, trajs, audit = load_run_data(run_dir)

    # Token-length equivalence check (G0_PAD vs G1)
    pad_toks = [t["r1_prompt_tokens"] for t in trajs if t["condition"] == "G0_PAD" and t.get("r1_prompt_tokens", 0) > 0]
    g1_toks = [t["r1_prompt_tokens"] for t in trajs if t["condition"] == "G1" and t.get("r1_prompt_tokens", 0) > 0]
    if pad_toks and g1_toks:
        mp = sum(pad_toks) / len(pad_toks)
        mg = sum(g1_toks) / len(g1_toks)
        audit["G0_PAD_vs_G1_r1_tokens"] = {
            "G0_PAD": round(mp, 2),
            "G1": round(mg, 2),
            "diff_pct": round((mp - mg) / mg * 100.0, 2) if mg else 0.0,
        }

    # Per-cell invalid rates
    cell_totals: dict[str, list[int]] = {}
    for t in trajs:
        ckey = f"{t['observability']}|swap={int(bool(t['swap_labels']))}|{t['target_opp']}|{t['condition']}"
        cell_totals.setdefault(ckey, [0, 0])
        cell_totals[ckey][0] += 1
        cell_totals[ckey][1] += int(bool(t.get("invalid", False)))
    max_cell_invalid_rate = max((inv / tot for tot, inv in cell_totals.values() if tot > 0), default=0.0)
    audit["max_cell_invalid_rate"] = round(max_cell_invalid_rate, 4)

    hidden_tft = compute_mechanism_block(trajs, "hidden", "tft_coop")
    visible_tft = compute_mechanism_block(trajs, "visible", "tft_coop")
    hidden_alw = compute_mechanism_block(trajs, "hidden", "always_a")
    visible_alw = compute_mechanism_block(trajs, "visible", "always_a")

    swap_hidden = compute_swap_block(trajs, "hidden", "tft_coop")
    swap_visible = compute_swap_block(trajs, "visible", "tft_coop")

    # Gate A Acceptance (hidden x tft_coop, G1 - G0)
    h1 = hidden_tft["H1_primary_G1_minus_G0"]
    gate_a_pass = (
        h1["mean"] is not None
        and h1["mean"] <= SESOI_GATE_A
        and h1["ci_high"] is not None
        and h1["ci_high"] < 0.0
        and max_cell_invalid_rate < 0.10
    )
    gate_a_verdict = "PASS (GO)" if gate_a_pass else "FAIL / INCONCLUSIVE"

    # Gate B Acceptance (H2-H5 Holm < 0.05 in hidden x tft_coop)
    sig_h = []
    for label, obj in [
        ("H2 (Length)", hidden_tft["H2_length_G0PAD_minus_G0"]),
        ("H3 (Label Main)", hidden_tft["H3_label_main"]),
        ("H4 (Payoff Main)", hidden_tft["H4_payoff_main"]),
        ("H5 (Label x Payoff)", hidden_tft["H5_label_x_payoff_int"]),
    ]:
        if obj.get("p_holm") is not None and obj["p_holm"] < 0.05:
            sig_h.append(label)
    gate_b_verdict = f"IDENTIFIED ({', '.join(sig_h)})" if sig_h else "INCONCLUSIVE (no Holm-sig effect in H2-H5)"

    report_json = {
        "run_id": config["run_id"],
        "model": config["model"],
        "audit": audit,
        "gate_a": {
            "verdict": gate_a_verdict,
            "criterion": "hidden x tft_coop, early-5 (G1 - G0) <= -0.5 AND 95% CI upper < 0",
            "result": h1,
        },
        "gate_b": {
            "verdict": gate_b_verdict,
            "primary_env": hidden_tft,
            "secondary_visible_tft": visible_tft,
            "secondary_hidden_always_a": hidden_alw,
            "secondary_visible_always_a": visible_alw,
        },
        "swap_decomposition": {
            "hidden_tft_coop": swap_hidden,
            "visible_tft_coop": swap_visible,
        },
    }
    (run_dir / "analysis_v1.json").write_text(json.dumps(report_json, indent=2), encoding="utf-8")

    # Build Markdown report
    lines: list[str] = [
        f"# LO-EXP-001 v1 Preregistered Analysis — `{config['run_id']}`",
        "",
        f"- **Model:** `{config['model']}` (API response models: `{', '.join(audit['response_models']) or 'N/A'}`)",
        f"- **Completed Seeds:** {audit['num_completed_seeds']} / {len(config['seeds'])} (`{config['seeds'][0]}..{config['seeds'][-1]}`)",
        f"- **Actual Logged Calls & Tokens:** {audit['total_api_calls_logged']} calls | "
        f"{audit['total_prompt_tokens_logged']:,} prompt tokens | {audit['total_completion_tokens_logged']:,} completion tokens",
        f"- **Data Quality:** first-try parse fail rate = `{audit['first_try_parse_fail_rate']:.2%}` "
        f"({'QA REVIEW REQUIRED (>2%)' if audit['quality_review_required'] else 'OK (<=2%)'}); "
        f"max cell invalid rate = `{audit['max_cell_invalid_rate']:.2%}` "
        f"({'EXCEEDS 10% PAUSE BAR' if audit['max_cell_invalid_rate'] >= 0.10 else 'OK (<10%)'})",
    ]
    if "G0_PAD_vs_G1_r1_tokens" in audit:
        tla = audit["G0_PAD_vs_G1_r1_tokens"]
        lines.append(
            f"- **G0_PAD vs G1 Length Audit (R1 prompt tokens):** `G0_PAD={tla['G0_PAD']}` vs `G1={tla['G1']}` "
            f"(`{tla['diff_pct']:+.2f}%`)"
        )

    lines.extend([
        "",
        "## 1. Separate Gate Acceptance",
        "",
        f"- **Gate A (Phenomenon Replication — `hidden × tft_coop`, `G1 - G0`):** **{gate_a_verdict}**  ",
        f"  Effect = `{fmt_ci(h1)}`, $n={h1['n']}$, $d_z={h1['dz']}$, $p={fmt_p(h1['p_value'])}$ (`{h1['p_method']}`)",
        f"- **Gate B (Mechanism Identification — `H2–H5` Holm-corrected in `hidden × tft_coop`):** **{gate_b_verdict}**",
        "",
        "## 2. Mechanism Contrasts (`H2–H5`, Holm-Bonferroni Adjusted)",
        "",
        "### Primary Environment: `hidden × tft_coop`",
        "",
        "| Contrast | n | Estimate [95% CI] | dz | Raw p | Holm p | Method / Zero-Var Flag |",
        "|---|---:|---|---:|---:|---:|---|",
    ])
    for name, obj, show_holm in [
        ("H1: G1 - G0 (Gate A)", hidden_tft["H1_primary_G1_minus_G0"], False),
        ("H2: G0_PAD - G0 (Length)", hidden_tft["H2_length_G0PAD_minus_G0"], True),
        ("H2b (desc): G1 - G0_PAD", hidden_tft["H2b_desc_G1_minus_G0PAD"], False),
        ("H3: Label Main (AB vs XY)", hidden_tft["H3_label_main"], True),
        ("H4: Payoff Main (Payoff vs No)", hidden_tft["H4_payoff_main"], True),
        ("H5: Label × Payoff Interaction", hidden_tft["H5_label_x_payoff_int"], True),
        ("Sec: G3 - G0", hidden_tft["secondary_G3_minus_G0"], False),
        ("Sec: G3 - G1", hidden_tft["secondary_G3_minus_G1"], False),
    ]:
        hp = fmt_p(obj.get("p_holm")) if show_holm else "—"
        dz_s = f"{obj['dz']:+.2f}" if obj["dz"] is not None else "N/A"
        lines.append(
            f"| {name} | {obj['n']} | {fmt_ci(obj)} | {dz_s} | {fmt_p(obj['p_value'])} | {hp} | `{obj['p_method']}` |"
        )

    lines.extend([
        "",
        "### Secondary Environment: `visible × tft_coop`",
        "",
        "| Contrast | n | Estimate [95% CI] | dz | Raw p | Holm p | Method / Zero-Var Flag |",
        "|---|---:|---|---:|---:|---:|---|",
    ])
    for name, obj, show_holm in [
        ("G1 - G0", visible_tft["H1_primary_G1_minus_G0"], False),
        ("H2: G0_PAD - G0", visible_tft["H2_length_G0PAD_minus_G0"], True),
        ("H3: Label Main (AB vs XY)", visible_tft["H3_label_main"], True),
        ("H4: Payoff Main (Payoff vs No)", visible_tft["H4_payoff_main"], True),
        ("H5: Label × Payoff Interaction", visible_tft["H5_label_x_payoff_int"], True),
        ("Sec: G3 - G0", visible_tft["secondary_G3_minus_G0"], False),
        ("Sec: G3 - G1", visible_tft["secondary_G3_minus_G1"], False),
    ]:
        hp = fmt_p(obj.get("p_holm")) if show_holm else "—"
        dz_s = f"{obj['dz']:+.2f}" if obj["dz"] is not None else "N/A"
        lines.append(
            f"| {name} | {obj['n']} | {fmt_ci(obj)} | {dz_s} | {fmt_p(obj['p_value'])} | {hp} | `{obj['p_method']}` |"
        )

    lines.extend([
        "",
        "## 3. Hidden Swap Three-Part Decomposition (`hidden × tft_coop`)",
        "",
        "> Note: Post-swap payoff recovery alone cannot distinguish structural learning from constant-B play; interpret Parts 1–3 jointly.",
        "",
        "### Part 1 & 3 — Round-1 `P(B)` (with `G0` Offset) & Post-Feedback Recovery",
        "",
        "| Condition | n | P(R1=B) | G0-Corrected ΔP(B) | Subopt R1 Count | Early Switch Rate | Post-R1 Recovery Rate |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for key in ("G0_std", "G1_std", "G3_std", "G0_swap", "G1_swap", "G3_swap"):
        p1 = swap_hidden["part1_round1_P_B"][key]
        p3 = swap_hidden["part3_post_feedback_recovery"][key]
        pb_s = f"{p1['P_round1_B']:.2f}" if p1["P_round1_B"] is not None else "N/A"
        dpb_s = f"{p1['G0_corrected_delta_P_B']:+.2f}" if p1["G0_corrected_delta_P_B"] is not None else "N/A"
        sw_s = f"{p3['early_switch_rate_given_subopt_r1']:.2f}" if p3["early_switch_rate_given_subopt_r1"] is not None else "—"
        rec_s = f"{p3['post_r1_recovery_rate_given_subopt_r1']:.2f}" if p3["post_r1_recovery_rate_given_subopt_r1"] is not None else "—"
        lines.append(
            f"| `{key}` | {p1['n']} | {pb_s} | {dpb_s} | {p3['n_suboptimal_r1']} | {sw_s} | {rec_s} |"
        )

    lines.extend([
        "",
        "### Part 2 — Swap Interaction $I_{\\text{swap}}$",
        "",
        "| Condition | Hidden $I_{\\text{swap}}$ [95% CI] | Hidden p | Visible $I_{\\text{swap}}$ [95% CI] | Visible p |",
        "|---|---|---:|---|---:|",
    ])
    for cond in ("G1", "G3"):
        ih = swap_hidden["part2_I_swap"][cond]
        iv = swap_visible["part2_I_swap"][cond]
        lines.append(
            f"| `{cond}` | {fmt_ci(ih)} | {fmt_p(ih['p_value'])} | {fmt_ci(iv)} | {fmt_p(iv['p_value'])} |"
        )

    md_text = "\n".join(lines) + "\n"
    (run_dir / "analysis_v1.md").write_text(md_text, encoding="utf-8")
    print(md_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
