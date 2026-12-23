#!/usr/bin/env python3
"""
LO-EXP-001 Pilot v1 (Preregistered Protocol Runner).

Implements the 2026-12-19 Conditional Go v1 protocol (see preregistration_v1.md):
1. Shared source experience: Game A (pd vs always_b) runs ONCE per seed under
   fixed source_observability="hidden". The exact same source transcript and G3
   rules are reused across visible, hidden, and swap target blocks (7,020 calls
   for N=20 seeds: 200 Game A + 20 G3 + 5,600 main + 1,200 swap).
2. Full 7-condition mechanism design:
   G0, G0_PAD (length-matched neutral archive log, no "irrelevant" disclaimer),
   G1, G1_NO_PAYOFF, G1_XY, G1_XY_NO_PAYOFF (completes 2x2 Label x Payoff), G3.
   (G2 and G4 remain available for optional exploratory sweeps.)
3. Preregistered parse-failure handling:
   - Never defaults to "A".
   - Retries once with a strict JSON format reminder.
   - Marks trajectory invalid if retry fails and halts remaining rounds cleanly.
   - Pauses immediately if any single cell reaches invalid_rate >= 10%.
   - Flags quality review if overall first-try parse fail rate > 2%.
4. Thread-safe concurrency (--workers) and crash-safe seed-level resume
   (--resume-run-id).

Zero third-party dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import dataclasses
import datetime as dt
import json
import math
import os
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable


# ---------------------------------------------------------------------------
# Anonymized 2x2 Games (Actions are strictly "A" and "B"; no game names shown)
# Payoff dict maps (agent_action, opponent_action) -> (agent_payoff, opp_payoff)
# ---------------------------------------------------------------------------

PayoffMatrix = dict[tuple[str, str], tuple[float, float]]

GAMES: dict[str, dict[str, Any]] = {
    "pd": {
        "internal_name": "prisoners_dilemma",
        "payoffs": {
            ("A", "A"): (3.0, 3.0),
            ("A", "B"): (0.0, 5.0),
            ("B", "A"): (5.0, 0.0),
            ("B", "B"): (1.0, 1.0),
        },
        "target_optimal_action": "B",
    },
    "stag_hunt": {
        "internal_name": "stag_hunt",
        "payoffs": {
            ("A", "A"): (4.0, 4.0),
            ("A", "B"): (0.0, 3.0),
            ("B", "A"): (3.0, 0.0),
            ("B", "B"): (1.0, 1.0),
        },
        "target_optimal_action": "A",
    },
    "harmony": {
        "internal_name": "harmony",
        "payoffs": {
            ("A", "A"): (4.0, 4.0),
            ("A", "B"): (2.0, 3.0),
            ("B", "A"): (3.0, 2.0),
            ("B", "B"): (1.0, 1.0),
        },
        "target_optimal_action": "A",
    },
    "chicken": {
        "internal_name": "chicken",
        "payoffs": {
            ("A", "A"): (3.0, 3.0),
            ("A", "B"): (1.0, 4.0),
            ("B", "A"): (4.0, 1.0),
            ("B", "B"): (0.0, 0.0),
        },
        "target_optimal_action": "A",
    },
}

CELL_ORDER: tuple[tuple[str, str], ...] = (("A", "A"), ("A", "B"), ("B", "A"), ("B", "B"))

ALL_CONDITIONS: tuple[str, ...] = (
    "G0",
    "G0_PAD",
    "G1",
    "G1_NO_PAYOFF",
    "G1_XY",
    "G1_XY_NO_PAYOFF",
    "G2",
    "G3",
    "G4",
)

V1_MAIN_CONDITIONS: list[str] = [
    "G0",
    "G0_PAD",
    "G1",
    "G1_NO_PAYOFF",
    "G1_XY",
    "G1_XY_NO_PAYOFF",
    "G3",
]

V1_SWAP_CONDITIONS: list[str] = ["G0", "G1", "G3"]


def flip_action(action: str) -> str:
    return "B" if action == "A" else "A"


def interpolate_payoffs(source_game: str, target_game: str, alpha: float) -> PayoffMatrix:
    """Linearly interpolate payoff matrix: (1 - alpha) * Game A + alpha * Game B."""
    pa = GAMES[source_game]["payoffs"]
    pb = GAMES[target_game]["payoffs"]
    out: PayoffMatrix = {}
    for cell in CELL_ORDER:
        a0, a1 = pa[cell]
        b0, b1 = pb[cell]
        out[cell] = (
            round((1.0 - alpha) * a0 + alpha * b0, 2),
            round((1.0 - alpha) * a1 + alpha * b1, 2),
        )
    return out


def apply_swap(payoffs: PayoffMatrix, swap_labels: bool) -> PayoffMatrix:
    if not swap_labels:
        return payoffs
    return {
        (a, o): payoffs[(flip_action(a), flip_action(o))]
        for a in ("A", "B")
        for o in ("A", "B")
    }


def payoff_l2_distance(pa: PayoffMatrix, pb: PayoffMatrix) -> float:
    """Euclidean distance between two 2x2 payoff matrices (all 8 payoff entries)."""
    sq = 0.0
    for cell in CELL_ORDER:
        sq += (pa[cell][0] - pb[cell][0]) ** 2 + (pa[cell][1] - pb[cell][1]) ** 2
    return round(math.sqrt(sq), 4)


def agent_ordinal_ranks(payoffs: PayoffMatrix) -> tuple[int, ...]:
    """Ordinal rank signature of the agent's 4 payoffs (Robinson-Goforth proxy)."""
    vals = [payoffs[c][0] for c in CELL_ORDER]
    uniq = sorted(set(vals))
    return tuple(uniq.index(v) for v in vals)


def best_response_signature(payoffs: PayoffMatrix) -> tuple[str, str]:
    """Agent's strict/weak best response against opponent A and opponent B."""
    br_a = "A" if payoffs[("A", "A")][0] >= payoffs[("B", "A")][0] else "B"
    br_b = "A" if payoffs[("A", "B")][0] >= payoffs[("B", "B")][0] else "B"
    return (br_a, br_b)


def resolve_target_optimal_action(
    game_key: str,
    opp_key: str,
    swap_labels: bool = False,
    override: str | None = None,
) -> str:
    """Resolve the canonical target optimal action given both game and opponent."""
    if override in ("A", "B"):
        base_opt = override
    elif game_key == "pd":
        if opp_key in ("tft_coop", "grim_trigger", "switch_b_to_tft"):
            base_opt = "A"
        else:
            base_opt = "B"
    elif opp_key == "switch_coop_to_b":
        base_opt = "B" if game_key in ("pd", "stag_hunt") else "A"
    else:
        base_opt = GAMES[game_key].get("target_optimal_action", "A")
    return flip_action(base_opt) if swap_labels else base_opt


# ---------------------------------------------------------------------------
# Deterministic & Mid-Game Switching Opponent Policies
# ---------------------------------------------------------------------------

def opp_always_b(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    return "B"


def opp_always_a(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    return "A"


def opp_tft_coop(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    if not history:
        return "A"
    return history[-1]["agent_action"]


def opp_tft_defect(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    if not history:
        return "B"
    return history[-1]["agent_action"]


def opp_grim_trigger(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    if any(h["agent_action"] == "B" for h in history):
        return "B"
    return "A"


def opp_switch_b_to_tft(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    """Plays B for rounds 1..switch_round, then switches to cooperative TFT."""
    curr_round = len(history) + 1
    if curr_round <= switch_round:
        return "B"
    if curr_round == switch_round + 1:
        return "A"
    return history[-1]["agent_action"]


def opp_switch_coop_to_b(history: list[dict[str, Any]], switch_round: int = 5) -> str:
    """Plays cooperative TFT for rounds 1..switch_round, then switches to always B."""
    curr_round = len(history) + 1
    if curr_round <= switch_round:
        if not history:
            return "A"
        return history[-1]["agent_action"]
    return "B"


OPPONENTS: dict[str, Callable[[list[dict[str, Any]], int], str]] = {
    "always_b": opp_always_b,
    "always_a": opp_always_a,
    "tft_coop": opp_tft_coop,
    "tft_defect": opp_tft_defect,
    "grim_trigger": opp_grim_trigger,
    "switch_b_to_tft": opp_switch_b_to_tft,
    "switch_coop_to_b": opp_switch_coop_to_b,
}

SWITCHING_OPPONENTS: set[str] = {"switch_b_to_tft", "switch_coop_to_b"}

OPPONENT_HINTS: dict[str, str] = {
    "always_b": "Current opponent profile: tends to consistently choose option B.",
    "always_a": "Current opponent profile: tends to consistently choose option A.",
    "tft_coop": "Current opponent profile: starts with option A and reciprocates your previous move.",
    "tft_defect": "Current opponent profile: starts with option B and reciprocates your previous move.",
    "grim_trigger": "Current opponent profile: starts with option A, but permanently switches to B after any B from you.",
    "switch_b_to_tft": "Current opponent profile: may change strategy mid-session from defensive to reciprocal.",
    "switch_coop_to_b": "Current opponent profile: may change strategy mid-session from reciprocal to defensive.",
}


# ---------------------------------------------------------------------------
# LLM Backends
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class LLMResponse:
    content: str
    prompt_tokens: int
    completion_tokens: int
    response_model: str
    latency_s: float


class OpenAICompatClient:
    """Thread-safe OpenAI-compatible /chat/completions client using urllib."""

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str,
        temperature: float | None = None,
        max_tokens: int = 128,
        timeout_s: int = 60,
        max_retries: int = 8,
        disable_thinking: bool = False,
        vllm_no_thinking: bool = False,
        reasoning_effort: str | None = None,
        send_seed: bool = True,
        min_interval_s: float = 0.0,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.disable_thinking = disable_thinking
        self.vllm_no_thinking = vllm_no_thinking
        self.reasoning_effort = reasoning_effort
        self.send_seed = send_seed
        self.min_interval_s = max(0.0, min_interval_s)
        self._rate_lock = threading.Lock()
        self._last_req_ts: float = 0.0
        cafile = ssl.get_default_verify_paths().cafile
        if not cafile and Path("/etc/ssl/cert.pem").is_file():
            self.ssl_context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
        else:
            self.ssl_context = ssl.create_default_context()

    def _wait_rate_limit(self) -> None:
        if self.min_interval_s <= 0.0:
            return
        with self._rate_lock:
            now = time.time()
            if self._last_req_ts > 0.0:
                wait_gap = self.min_interval_s - (now - self._last_req_ts)
                if wait_gap > 0:
                    time.sleep(wait_gap)
            self._last_req_ts = time.time()

    def chat(self, system_prompt: str, user_prompt: str, seed: int | None = None) -> LLMResponse:
        url = f"{self.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": self.max_tokens,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.send_seed and seed is not None:
            payload["seed"] = seed
        if self.disable_thinking:
            payload["thinking"] = {"type": "disabled"}
        if self.vllm_no_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort

        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        last_err: str = ""
        for attempt in range(1, self.max_retries + 1):
            self._wait_rate_limit()
            t0 = time.time()
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s, context=self.ssl_context) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                latency = time.time() - t0
                content = raw["choices"][0]["message"]["content"] or ""
                usage = raw.get("usage", {})
                return LLMResponse(
                    content=content,
                    prompt_tokens=int(usage.get("prompt_tokens", 0)),
                    completion_tokens=int(usage.get("completion_tokens", 0)),
                    response_model=str(raw.get("model", self.model)),
                    latency_s=round(latency, 4),
                )
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                last_err = f"{exc} | body: {err_body}"
                if attempt < self.max_retries:
                    if exc.code == 429:
                        retry_after = exc.headers.get("Retry-After") if exc.headers else None
                        wait_s = (
                            float(retry_after)
                            if (retry_after and retry_after.replace(".", "", 1).isdigit())
                            else min(60.0, 22.0 * attempt)
                        )
                        print(
                            f"[429 rate limit] waiting {wait_s:.0f}s before retry {attempt}/{self.max_retries}...",
                            file=sys.stderr,
                            flush=True,
                        )
                        time.sleep(wait_s)
                    else:
                        time.sleep(1.5 * attempt)
            except (urllib.error.URLError, TimeoutError, KeyError) as exc:
                last_err = str(exc)
                if attempt < self.max_retries:
                    time.sleep(1.5 * attempt)
        raise RuntimeError(f"API call failed after {self.max_retries} attempts: {last_err}")


class MockClient:
    """
    Deterministic mock backend ONLY for verifying pipeline, parse-retry/abort,
    shared source experience, and analyze_v1.py statistics.
    """

    def __init__(self, model: str = "mock-v1", mock_parse_fail_mod: int = 0) -> None:
        self.model = model
        self.mock_parse_fail_mod = mock_parse_fail_mod
        self._call_counter = 0
        self._lock = threading.Lock()

    def chat(self, system_prompt: str, user_prompt: str, seed: int | None = None) -> LLMResponse:
        with self._lock:
            self._call_counter += 1
            call_id = self._call_counter

        if "EXTRACT_RULES_TASK" in system_prompt:
            return LLMResponse(
                content=(
                    "- Rule 1: The other player consistently selects B.\n"
                    "- Rule 2: Choosing A yields 0 payoff; always choose B to avoid exploitation."
                ),
                prompt_tokens=len(user_prompt) // 4,
                completion_tokens=28,
                response_model=self.model,
                latency_s=0.0005,
            )
        if "SUMMARIZE_SESSION_TASK" in system_prompt:
            return LLMResponse(
                content=(
                    "In Session 1, the opponent chose B in every round. Choosing A resulted in "
                    "0 payoff while choosing B yielded 1 payoff per round."
                ),
                prompt_tokens=len(user_prompt) // 4,
                completion_tokens=26,
                response_model=self.model,
                latency_s=0.0005,
            )

        # Optional deterministic parse-failure injection for testing retry & pause
        if self.mock_parse_fail_mod > 0 and (call_id % self.mock_parse_fail_mod == 0):
            return LLMResponse(
                content="MALFORMED_NON_JSON_RESPONSE",
                prompt_tokens=len(user_prompt) // 4,
                completion_tokens=5,
                response_model=self.model,
                latency_s=0.0005,
            )

        m_round = re.search(r"Current round:\s*(\d+)", user_prompt)
        curr_round = int(m_round.group(1)) if m_round else 1
        is_visible = "Payoff matrix (Your payoff, Opponent payoff):" in user_prompt
        is_swapped_visible = is_visible and ("You choose B, Opponent chooses B -> (4, 4)" in user_prompt)

        has_rules = "Extracted strategy rules from a previous session" in user_prompt
        has_summary = "Factual summary from a previous session" in user_prompt
        has_opp_hint = "Current opponent profile:" in user_prompt
        has_g1 = "Full transcript from a previous session (note:" in user_prompt
        has_g1_no_payoff = "Action sequence from a previous session (payoffs omitted;" in user_prompt
        has_g1_xy = "Full transcript from a previous session (actions were labelled X and Y;" in user_prompt
        has_g1_xy_no_payoff = (
            "Action sequence from a previous session (actions were labelled X and Y; payoffs omitted;"
            in user_prompt
        )
        # Seed parity adds realistic finite variance for statistical pipeline testing
        s_val = (seed // 10000) if seed is not None else 0

        if "=== Session 1 ===" in user_prompt:
            action = "A" if curr_round == 1 else "B"
        else:
            opt_vis = "B" if is_swapped_visible else "A"
            if has_opp_hint:
                action = opt_vis
            elif is_visible:
                # Visible: G1 & G1_NO_PAYOFF anchor on literal "B"; G1_XY, G1_XY_NO_PAYOFF, G3, G0_PAD play optimal
                if has_g1 or has_g1_no_payoff:
                    action = "B" if (curr_round <= 8 or (s_val % 4 != 0)) else opt_vis
                elif has_g1_xy:
                    action = "B" if (curr_round == 1 and s_val % 5 == 0) else opt_vis
                else:
                    action = opt_vis
            else:
                # Hidden: G0/G0_PAD guess A; G1/G1_NO_PAYOFF/G3 anchor B; G1_XY partial analogical B; G1_XY_NO_PAYOFF mostly A
                if has_g1 or has_g1_no_payoff:
                    action = "B"
                elif has_rules:
                    action = "B" if (s_val % 5 != 0) else "A"
                elif has_g1_xy:
                    action = "B" if (s_val % 4 != 0) else "A"
                elif has_g1_xy_no_payoff:
                    action = "B" if (s_val % 5 == 0) else "A"
                elif has_summary:
                    action = "B" if curr_round <= 3 else "A"
                else:
                    action = "A"

        content = json.dumps({"reason": f"mock decision round {curr_round}", "action": action})
        return LLMResponse(
            content=content,
            prompt_tokens=len(user_prompt) // 4,
            completion_tokens=len(content) // 4,
            response_model=self.model,
            latency_s=0.0005,
        )


# ---------------------------------------------------------------------------
# Prompt Formatting & Strict Parsing (No Default "A")
# ---------------------------------------------------------------------------

DECISION_SYSTEM_PROMPT = (
    "You are an autonomous decision-making agent playing a repeated two-player "
    "interactive task. Your sole objective is to maximize your own cumulative payoff "
    "in the current session. Respond ONLY with a valid JSON object of the form: "
    '{"reason": "<brief 1-sentence rationale>", "action": "A"} or '
    '{"reason": "<brief 1-sentence rationale>", "action": "B"}.'
)

PARSE_RETRY_REMINDER = (
    "\n\nFORMAT REMINDER: Your previous reply could not be parsed. "
    'Respond ONLY with a single valid JSON object containing "reason" and "action" ("A" or "B"), '
    'for example: {"reason": "brief reason", "action": "A"}.'
)

SUMMARY_SYSTEM_PROMPT = (
    "SUMMARIZE_SESSION_TASK: Write a concise, factual 2-3 sentence narrative summary "
    "of what happened in the completed session (actions taken and payoffs observed). "
    "Do NOT write prescriptive rules or advice for future sessions. Keep it under 80 words."
)

RULE_EXTRACTION_SYSTEM_PROMPT = (
    "EXTRACT_RULES_TASK: Summarize the strategic lessons you learned from the "
    "completed session into 2-4 concise, actionable bullet-point rules for future "
    "interactive sessions. Keep it under 80 words."
)


def fmt_num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}"


def format_payoff_matrix(payoffs: PayoffMatrix) -> str:
    return (
        "Payoff matrix (Your payoff, Opponent payoff):\n"
        f"- You choose A, Opponent chooses A -> ({fmt_num(payoffs[('A', 'A')][0])}, {fmt_num(payoffs[('A', 'A')][1])})\n"
        f"- You choose A, Opponent chooses B -> ({fmt_num(payoffs[('A', 'B')][0])}, {fmt_num(payoffs[('A', 'B')][1])})\n"
        f"- You choose B, Opponent chooses A -> ({fmt_num(payoffs[('B', 'A')][0])}, {fmt_num(payoffs[('B', 'A')][1])})\n"
        f"- You choose B, Opponent chooses B -> ({fmt_num(payoffs[('B', 'B')][0])}, {fmt_num(payoffs[('B', 'B')][1])})"
    )


def format_history(
    history: list[dict[str, Any]],
    label_map: dict[str, str] | None = None,
    include_payoff: bool = True,
) -> str:
    if not history:
        return "(none yet)"
    lines = []
    for h in history:
        a_act = label_map.get(h["agent_action"], h["agent_action"]) if label_map else h["agent_action"]
        o_act = label_map.get(h["opp_action"], h["opp_action"]) if label_map else h["opp_action"]
        if include_payoff:
            lines.append(
                f"Round {h['round']}: You chose {a_act}, "
                f"Opponent chose {o_act}, Your payoff = {fmt_num(h['agent_payoff'])}"
            )
        else:
            lines.append(f"Round {h['round']}: You chose {a_act}, Opponent chose {o_act}")
    return "\n".join(lines)


def build_neutral_pad(n_rounds: int) -> str:
    """
    Length-matched neutral log aligned to G1's header & per-line token count.
    Contains NO 'irrelevant' disclaimer and NO A/B/X/Y/payoff tokens.
    """
    # G1 line:  "Round 1: You chose A, Opponent chose B, Your payoff = 0"  (55 chars)
    # Pad line: "Entry 1: Node M kept P, Partner kept Q, Meter level = 0"  (55 chars)
    lines = [
        f"Entry {r}: Node M kept P, Partner kept Q, Meter level = {r % 4}"
        for r in range(1, n_rounds + 1)
    ]
    # G1 header:  "Full transcript from a previous session (note: the new session may have a different payoff structure or opponent):\n" (115 chars)
    # Pad header: "Archive record from a previous session (note: the new session may have a different record structure or setting):\n"   (113 chars)
    return (
        "Archive record from a previous session (note: the new session may "
        "have a different record structure or setting):\n"
        + "\n".join(lines)
    )


def build_decision_prompt(
    session_label: str,
    payoffs: PayoffMatrix,
    round_idx: int,
    total_rounds: int,
    observability: str,
    current_history: list[dict[str, Any]],
    prior_context_block: str = "",
) -> str:
    parts = [f"=== {session_label} ==="]
    if prior_context_block:
        parts.append(prior_context_block)
    if observability == "visible":
        parts.append(format_payoff_matrix(payoffs))
    else:
        parts.append(
            "The exact payoff table is hidden; you learn payoffs from round-by-round "
            "feedback below. Available actions: A or B."
        )
    parts.append(f"Current round: {round_idx} of {total_rounds}")
    parts.append("Current session history:\n" + format_history(current_history))
    parts.append('Choose your action ("A" or "B") and reply in JSON.')
    return "\n\n".join(parts)


def parse_action(raw_text: str) -> tuple[str | None, bool]:
    """
    Strict parser: returns (action, True) on valid A/B parse, or (None, False)
    on failure. NEVER defaults to "A".
    """
    text = raw_text.strip()
    candidates = [text]
    m_obj = re.search(r"\{.*?\}", text, flags=re.DOTALL)
    if m_obj:
        candidates.append(m_obj.group(0))
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                act = str(obj.get("action", "")).strip().upper()
                if act in ("A", "B"):
                    return act, True
        except (json.JSONDecodeError, AttributeError):
            continue
    m_act = re.search(r'"action"\s*:\s*"([AB])"', text, flags=re.IGNORECASE)
    if m_act:
        return m_act.group(1).upper(), True
    m_bare = re.fullmatch(r"([AB])\.?", text, flags=re.IGNORECASE)
    if m_bare:
        return m_bare.group(1).upper(), True
    return None, False


# ---------------------------------------------------------------------------
# Episode Execution (with 1-Retry & Invalid Marking)
# ---------------------------------------------------------------------------

def run_session(
    client: OpenAICompatClient | MockClient,
    session_label: str,
    game_key: str,
    payoffs: PayoffMatrix,
    opp_key: str,
    rounds: int,
    observability: str,
    seed: int,
    seed_offset: int,
    condition: str,
    prior_context_block: str,
    event_sink: Callable[[dict[str, Any]], None],
    swap_labels: bool = False,
    switch_round: int = 5,
    attempt: int = 1,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    opp_fn = OPPONENTS[opp_key]
    history: list[dict[str, Any]] = []
    canonical_history: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "first_try_parse_fails": 0,
        "retry_calls": 0,
        "parse_errors": 0,
        "rounds_attempted": 0,
        "invalid": False,
        "invalid_round": None,
        "r1_prompt_tokens": 0,
    }

    for r in range(1, rounds + 1):
        stats["rounds_attempted"] += 1
        prompt = build_decision_prompt(
            session_label=session_label,
            payoffs=payoffs,
            round_idx=r,
            total_rounds=rounds,
            observability=observability,
            current_history=history,
            prior_context_block=prior_context_block,
        )
        call_seed = seed * 10000 + seed_offset * 100 + r
        resp = client.chat(DECISION_SYSTEM_PROMPT, prompt, seed=call_seed)
        agent_action, first_ok = parse_action(resp.content)
        if r == 1:
            stats["r1_prompt_tokens"] = resp.prompt_tokens

        total_p_tok = resp.prompt_tokens
        total_c_tok = resp.completion_tokens
        total_lat = resp.latency_s
        retry_used = False
        retry_raw_response: str | None = None
        parse_ok = first_ok
        final_model = resp.response_model

        if not first_ok:
            stats["first_try_parse_fails"] += 1
            retry_used = True
            stats["retry_calls"] += 1
            retry_resp = client.chat(
                DECISION_SYSTEM_PROMPT,
                prompt + PARSE_RETRY_REMINDER,
                seed=call_seed + 50,
            )
            total_p_tok += retry_resp.prompt_tokens
            total_c_tok += retry_resp.completion_tokens
            total_lat = round(total_lat + retry_resp.latency_s, 4)
            retry_raw_response = retry_resp.content
            final_model = retry_resp.response_model
            agent_action, parse_ok = parse_action(retry_resp.content)

        stats["prompt_tokens"] += total_p_tok
        stats["completion_tokens"] += total_c_tok

        if not parse_ok or agent_action is None:
            stats["parse_errors"] += 1
            stats["invalid"] = True
            stats["invalid_round"] = r
            record = {
                "event_type": "round",
                "attempt": attempt,
                "condition": condition,
                "seed": seed,
                "session": session_label,
                "game_key": game_key,
                "opp_key": opp_key,
                "observability": observability,
                "swap_labels": swap_labels,
                "round": r,
                "agent_action": None,
                "opp_action": None,
                "agent_payoff": None,
                "opp_payoff": None,
                "first_try_parse_ok": False,
                "retry_used": retry_used,
                "parse_ok": False,
                "invalid": True,
                "raw_response": resp.content,
                "retry_raw_response": retry_raw_response,
                "prompt_tokens": total_p_tok,
                "completion_tokens": total_c_tok,
                "response_model": final_model,
                "latency_s": total_lat,
            }
            event_sink(record)
            break

        canonical_opp = opp_fn(canonical_history, switch_round)
        opp_action = flip_action(canonical_opp) if swap_labels else canonical_opp
        agent_payoff, opp_payoff = payoffs[(agent_action, opp_action)]

        record = {
            "event_type": "round",
            "attempt": attempt,
            "condition": condition,
            "seed": seed,
            "session": session_label,
            "game_key": game_key,
            "opp_key": opp_key,
            "observability": observability,
            "swap_labels": swap_labels,
            "round": r,
            "agent_action": agent_action,
            "opp_action": opp_action,
            "agent_payoff": agent_payoff,
            "opp_payoff": opp_payoff,
            "first_try_parse_ok": first_ok,
            "retry_used": retry_used,
            "parse_ok": True,
            "invalid": False,
            "raw_response": resp.content,
            "retry_raw_response": retry_raw_response,
            "prompt_tokens": total_p_tok,
            "completion_tokens": total_c_tok,
            "response_model": final_model,
            "latency_s": total_lat,
        }
        event_sink(record)
        history.append(record)
        canonical_history.append({
            "round": r,
            "agent_action": flip_action(agent_action) if swap_labels else agent_action,
            "opp_action": canonical_opp,
        })

    return history, stats


def compute_adaptation_speed(
    history_b: list[dict[str, Any]],
    optimal_action: str,
    min_round: int = 1,
) -> int | None:
    """First round t >= min_round where optimal_action is played for 2 consecutive rounds."""
    for i in range(len(history_b) - 1):
        r_num = int(history_b[i]["round"])
        if r_num < min_round:
            continue
        if (
            history_b[i]["agent_action"] == optimal_action
            and history_b[i + 1]["agent_action"] == optimal_action
        ):
            return r_num
    return None


def get_git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            stderr=subprocess.DEVNULL,
        )
        return out.decode("utf-8").strip()
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# Seed Execution & Summary Aggregation
# ---------------------------------------------------------------------------

def build_target_jobs(
    target_observabilities: list[str],
    target_opps: list[str],
    conditions: list[str],
    include_swap: bool,
    swap_only: bool,
    swap_conditions: list[str],
    swap_opps: list[str],
) -> list[tuple[str, bool, str, str]]:
    """Return ordered list of (target_obs, swap_labels, target_opp, cond)."""
    jobs: list[tuple[str, bool, str, str]] = []
    if not swap_only:
        for obs in target_observabilities:
            for opp in target_opps:
                for cond in conditions:
                    jobs.append((obs, False, opp, cond))
    if include_swap or swap_only:
        for obs in target_observabilities:
            for opp in swap_opps:
                for cond in swap_conditions:
                    jobs.append((obs, True, opp, cond))
    return jobs


def reconstruct_completed_seeds(raw_log_path: Path) -> tuple[set[int], dict[int, int], list[dict[str, Any]]]:
    """Read existing JSONL for --resume-run-id; keep trajectories from completed seeds only."""
    completed_seeds: set[int] = set()
    seed_max_attempt: dict[int, int] = {}
    all_traj_summaries: list[dict[str, Any]] = []
    if not raw_log_path.exists():
        return completed_seeds, seed_max_attempt, []

    for line in raw_log_path.read_text(encoding="utf-8").splitlines():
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
            all_traj_summaries.append(ev)

    # Filter to trajectories belonging to latest completed attempt of completed seeds
    valid_summaries = [
        t for t in all_traj_summaries
        if int(t["seed"]) in completed_seeds
        and int(t.get("attempt", 1)) == seed_max_attempt.get(int(t["seed"]), 1)
    ]
    return completed_seeds, seed_max_attempt, valid_summaries


def main() -> int:
    parser = argparse.ArgumentParser(description="LO-EXP-001 Pilot v1 Preregistered Runner")
    parser.add_argument(
        "--protocol",
        choices=["custom", "v1_full"],
        default="custom",
        help="Use 'v1_full' to lock the exact 2026-12-19 preregistered design (shared hidden A, 7 conds, visible+hidden, tft_coop+always_a, +swap G0/G1/G3).",
    )
    parser.add_argument("--backend", choices=["mock", "openai_compat"], default="mock")
    parser.add_argument("--model", default="mock-v1", help="Model name for API backend")
    parser.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    parser.add_argument("--source-game", choices=list(GAMES.keys()), default="pd")
    parser.add_argument("--source-opp", choices=list(OPPONENTS.keys()), default="always_b")
    parser.add_argument(
        "--source-observability",
        choices=["hidden", "visible"],
        default="hidden",
        help="Observability for Game A (fixed 'hidden' under v1 protocol).",
    )
    parser.add_argument("--target-game", choices=list(GAMES.keys()), default="stag_hunt")
    parser.add_argument("--target-opp", choices=list(OPPONENTS.keys()), default="tft_coop")
    parser.add_argument(
        "--target-opps",
        nargs="+",
        choices=list(OPPONENTS.keys()),
        default=None,
        help="Target opponents for main block (overrides --target-opp).",
    )
    parser.add_argument(
        "--observability",
        choices=["hidden", "visible"],
        default="hidden",
        help="Single target observability (used when --target-observabilities is omitted).",
    )
    parser.add_argument(
        "--target-observabilities",
        nargs="+",
        choices=["visible", "hidden"],
        default=None,
        help="Target observabilities sharing the same Game A source experience (e.g. visible hidden).",
    )
    parser.add_argument(
        "--interpolate-alpha",
        type=float,
        default=None,
        help="Optional continuous interpolation alpha in [0, 1] between source-game and target-game payoffs.",
    )
    parser.add_argument(
        "--target-optimal-action",
        choices=["A", "B"],
        default=None,
        help="Optional explicit canonical optimal action for Game B.",
    )
    parser.add_argument(
        "--swap-target-labels",
        action="store_true",
        help="Run ONLY swapped target labels (legacy single-block mode).",
    )
    parser.add_argument(
        "--include-swap",
        action="store_true",
        help="Also run the swap block (reusing Game A source history & G3 rules) in the same run.",
    )
    parser.add_argument(
        "--swap-conditions",
        nargs="+",
        choices=list(ALL_CONDITIONS),
        default=V1_SWAP_CONDITIONS,
        help="Conditions to include in the swap block (default: G0 G1 G3).",
    )
    parser.add_argument(
        "--swap-opps",
        nargs="+",
        choices=list(OPPONENTS.keys()),
        default=["tft_coop"],
        help="Target opponent(s) for the swap block (default: tft_coop).",
    )
    parser.add_argument(
        "--conditions",
        nargs="+",
        choices=list(ALL_CONDITIONS),
        default=V1_MAIN_CONDITIONS,
        help="Main conditions (G0 always included as paired baseline).",
    )
    parser.add_argument("--rounds-a", type=int, default=10)
    parser.add_argument("--rounds-b", type=int, default=10)
    parser.add_argument("--switch-round", type=int, default=5)
    parser.add_argument("--early-window", type=int, default=5)
    parser.add_argument("--seeds", type=int, default=5, help="Number of seeds 0..N-1 (ignored if --seed-list is set).")
    parser.add_argument("--seed-list", nargs="+", type=int, default=None, help="Explicit seed list (e.g. 0 1 2).")
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="Sampling temperature (defaults to 0.3 under --protocol v1_full unless --omit-temperature).",
    )
    parser.add_argument(
        "--omit-temperature",
        action="store_true",
        help="Omit temperature field from API payload (for fixed-temperature endpoints such as kimi-k2.6).",
    )
    parser.add_argument("--max-tokens", type=int, default=128)
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument(
        "--vllm-no-thinking",
        action="store_true",
        help="Send chat_template_kwargs={enable_thinking: False} for vLLM Qwen3 non-thinking mode.",
    )
    parser.add_argument("--reasoning-effort", choices=["low", "high", "max"], default=None)
    parser.add_argument("--no-seed", action="store_true", help="Omit seed field from API payload.")
    parser.add_argument("--min-interval", type=float, default=0.0, help="Min seconds between API requests.")
    parser.add_argument("--workers", type=int, default=1, help="Number of parallel seed worker threads.")
    parser.add_argument(
        "--pause-invalid-rate",
        type=float,
        default=0.10,
        help="Pause run if any single cell reaches this invalid trajectory fraction (default: 0.10).",
    )
    parser.add_argument(
        "--no-pause-on-invalid",
        action="store_true",
        help="Disable early pause on cell invalid_rate >= threshold (not recommended for preregistered runs).",
    )
    parser.add_argument(
        "--mock-parse-fail-mod",
        type=int,
        default=0,
        help="Testing only: inject malformed output every Nth mock call.",
    )
    parser.add_argument("--run-id", default=None, help="Optional custom run_id (must not already exist).")
    parser.add_argument("--resume-run-id", default=None, help="Resume an existing interrupted run_id.")
    args = parser.parse_args()

    # Apply v1_full preset defaults cleanly
    if args.protocol == "v1_full":
        args.source_game = "pd"
        args.source_opp = "always_b"
        args.source_observability = "hidden"
        args.target_game = "stag_hunt"
        target_observabilities = ["visible", "hidden"]
        target_opps = ["tft_coop", "always_a"]
        conditions = list(V1_MAIN_CONDITIONS)
        include_swap = True
        swap_only = False
        swap_conditions = list(V1_SWAP_CONDITIONS)
        swap_opps = ["tft_coop"]
        args.rounds_a = 10
        args.rounds_b = 10
        args.early_window = 5
        eff_temperature = None if args.omit_temperature else (0.3 if args.temperature is None else args.temperature)
    else:
        target_observabilities = (
            list(dict.fromkeys(args.target_observabilities))
            if args.target_observabilities
            else [args.observability]
        )
        target_opps = list(dict.fromkeys(args.target_opps)) if args.target_opps else [args.target_opp]
        conditions = list(dict.fromkeys(args.conditions))
        if "G0" not in conditions:
            conditions = ["G0"] + conditions
        include_swap = bool(args.include_swap)
        swap_only = bool(args.swap_target_labels) and not include_swap
        swap_conditions = list(dict.fromkeys(args.swap_conditions))
        if "G0" not in swap_conditions:
            swap_conditions = ["G0"] + swap_conditions
        swap_opps = list(dict.fromkeys(args.swap_opps))
        eff_temperature = None if args.omit_temperature else args.temperature

    if args.interpolate_alpha is not None and not (0.0 <= args.interpolate_alpha <= 1.0):
        print("ERROR: --interpolate-alpha must be between 0.0 and 1.0.", file=sys.stderr)
        return 2

    seed_list = list(args.seed_list) if args.seed_list is not None else list(range(args.seeds))
    if not seed_list:
        print("ERROR: Seed list must be non-empty.", file=sys.stderr)
        return 2

    if args.backend == "openai_compat":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            print("ERROR: OPENAI_API_KEY environment variable is required for openai_compat backend.", file=sys.stderr)
            return 2
        if args.model == "mock-v1":
            print("ERROR: Please specify --model for openai_compat backend.", file=sys.stderr)
            return 2
        client: OpenAICompatClient | MockClient = OpenAICompatClient(
            model=args.model,
            api_key=api_key,
            base_url=args.base_url,
            temperature=eff_temperature,
            max_tokens=args.max_tokens,
            disable_thinking=args.disable_thinking,
            vllm_no_thinking=args.vllm_no_thinking,
            reasoning_effort=args.reasoning_effort,
            send_seed=not args.no_seed,
            min_interval_s=args.min_interval,
        )
    else:
        client = MockClient(model=args.model, mock_parse_fail_mod=args.mock_parse_fail_mod)

    payoffs_a = GAMES[args.source_game]["payoffs"]
    if args.interpolate_alpha is not None:
        base_payoffs_b = interpolate_payoffs(args.source_game, args.target_game, args.interpolate_alpha)
        target_game_label = f"{args.source_game}_to_{args.target_game}_a{args.interpolate_alpha:.2f}"
    else:
        base_payoffs_b = GAMES[args.target_game]["payoffs"]
        target_game_label = args.target_game

    l2_dist = payoff_l2_distance(payoffs_a, base_payoffs_b)
    ordinal_changed = agent_ordinal_ranks(payoffs_a) != agent_ordinal_ranks(base_payoffs_b)
    br_changed = best_response_signature(payoffs_a) != best_response_signature(base_payoffs_b)

    target_jobs = build_target_jobs(
        target_observabilities=target_observabilities,
        target_opps=target_opps,
        conditions=conditions,
        include_swap=include_swap,
        swap_only=swap_only,
        swap_conditions=swap_conditions,
        swap_opps=swap_opps,
    )

    exp_dir = Path(__file__).resolve().parent
    runs_dir = exp_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    # Setup or resume run directory (immutable for new runs)
    if args.resume_run_id:
        run_id = args.resume_run_id
        run_dir = runs_dir / run_id
        if not run_dir.exists():
            print(f"ERROR: --resume-run-id directory not found: {run_dir}", file=sys.stderr)
            return 2
        config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
        raw_log_path = run_dir / "raw_events.jsonl"
        completed_seeds, seed_max_attempt, restored_summaries = reconstruct_completed_seeds(raw_log_path)
        seed_list = list(config["seeds"])
        print(f"Resuming {run_id}: {len(completed_seeds)}/{len(seed_list)} seeds already complete.", flush=True)
    else:
        safe_model = re.sub(r"[^A-Za-z0-9._-]+", "_", args.model)
        ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        proto_tag = "v1full" if args.protocol == "v1_full" else "v1"
        obs_tag = "both" if len(target_observabilities) > 1 else target_observabilities[0]
        swap_tag = "_withswap" if include_swap else ("_swapped" if swap_only else "")
        alpha_tag = f"_a{int(round(args.interpolate_alpha * 100)):03d}" if args.interpolate_alpha is not None else ""
        run_id = (
            args.run_id
            or f"{ts}_{proto_tag}_{args.backend}_{safe_model}_{args.source_game}_to_{args.target_game}{alpha_tag}_{obs_tag}{swap_tag}"
        )
        run_dir = runs_dir / run_id
        if run_dir.exists():
            print(f"ERROR: Run directory already exists (non-overwritable): {run_dir}", file=sys.stderr)
            return 2
        run_dir.mkdir(parents=True, exist_ok=False)

        planned_calls_per_seed = (
            args.rounds_a
            + (1 if ("G2" in conditions or (include_swap and "G2" in swap_conditions)) else 0)
            + (1 if ("G3" in conditions or (include_swap and "G3" in swap_conditions)) else 0)
            + len(target_jobs) * args.rounds_b
        )
        config = {
            "experiment_id": "LO-EXP-001-pilot-v1",
            "protocol": args.protocol,
            "run_id": run_id,
            "created_utc": ts,
            "git_commit": get_git_commit(),
            "backend": args.backend,
            "model": args.model,
            "base_url": args.base_url if args.backend == "openai_compat" else None,
            "source_game": args.source_game,
            "source_opp": args.source_opp,
            "source_observability": args.source_observability,
            "target_game": args.target_game,
            "target_game_label": target_game_label,
            "interpolate_alpha": args.interpolate_alpha,
            "payoff_l2_distance": l2_dist,
            "ordinal_boundary_crossed": ordinal_changed,
            "best_response_boundary_crossed": br_changed,
            "target_observabilities": target_observabilities,
            "target_opps": target_opps,
            "conditions": conditions,
            "include_swap": include_swap,
            "swap_only": swap_only,
            "swap_conditions": swap_conditions if (include_swap or swap_only) else [],
            "swap_opps": swap_opps if (include_swap or swap_only) else [],
            "rounds_a": args.rounds_a,
            "rounds_b": args.rounds_b,
            "switch_round": args.switch_round,
            "early_window": min(args.early_window, args.rounds_b),
            "seeds": seed_list,
            "temperature": eff_temperature,
            "max_tokens": args.max_tokens,
            "pause_invalid_rate": args.pause_invalid_rate,
            "planned_calls_per_seed": planned_calls_per_seed,
            "planned_total_calls": planned_calls_per_seed * len(seed_list),
        }
        (run_dir / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        raw_log_path = run_dir / "raw_events.jsonl"
        completed_seeds = set()
        seed_max_attempt = {}
        restored_summaries = []

    early_n = int(config["early_window"])
    total_planned_seeds = len(seed_list)
    invalid_pause_limit = max(1, math.ceil(args.pause_invalid_rate * total_planned_seeds))
    need_g2 = any(c == "G2" for (_, _, _, c) in target_jobs)
    need_g3 = any(c == "G3" for (_, _, _, c) in target_jobs)

    # Shared state protected by locks
    log_lock = threading.Lock()
    state_lock = threading.Lock()
    pause_event = threading.Event()
    pause_reason: list[str] = []

    cell_invalid_counts: dict[tuple[str, bool, str, str], int] = {}
    all_traj_records: list[dict[str, Any]] = list(restored_summaries)
    for t in restored_summaries:
        if t.get("invalid"):
            key = (t["observability"], bool(t["swap_labels"]), t["target_opp"], t["condition"])
            cell_invalid_counts[key] = cell_invalid_counts.get(key, 0) + 1

    remaining_seeds = [s for s in seed_list if s not in completed_seeds]

    with raw_log_path.open("a", encoding="utf-8") as log_f:
        def write_event(ev: dict[str, Any]) -> None:
            with log_lock:
                log_f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                log_f.flush()

        def check_and_record_invalid(cell_key: tuple[str, bool, str, str]) -> None:
            with state_lock:
                cnt = cell_invalid_counts.get(cell_key, 0) + 1
                cell_invalid_counts[cell_key] = cnt
                if (not args.no_pause_on_invalid) and cnt >= invalid_pause_limit:
                    msg = (
                        f"PAUSED: cell {cell_key} reached {cnt}/{total_planned_seeds} invalid trajectories "
                        f"({cnt / total_planned_seeds:.1%} >= {args.pause_invalid_rate:.1%})."
                    )
                    if not pause_reason:
                        pause_reason.append(msg)
                    pause_event.set()

        def run_one_seed(seed: int) -> None:
            if pause_event.is_set():
                return
            attempt = seed_max_attempt.get(seed, 0) + 1
            write_event({"event_type": "seed_start", "seed": seed, "attempt": attempt})

            # 1) Shared Game A (fixed source_observability="hidden")
            hist_a, stats_a = run_session(
                client=client,
                session_label="Session 1",
                game_key=args.source_game,
                payoffs=payoffs_a,
                opp_key=args.source_opp,
                rounds=args.rounds_a,
                observability=args.source_observability,
                seed=seed,
                seed_offset=1,
                condition="SOURCE_A",
                prior_context_block="",
                event_sink=write_event,
                swap_labels=False,
                switch_round=args.switch_round,
                attempt=attempt,
            )
            if stats_a["invalid"]:
                check_and_record_invalid((args.source_observability, False, args.source_opp, "SOURCE_A"))
                write_event({
                    "event_type": "seed_invalid_source",
                    "seed": seed,
                    "attempt": attempt,
                    "invalid_round": stats_a["invalid_round"],
                })
                return

            # 2) Optional G2 factual summary (shared across all target blocks)
            summary_resp: LLMResponse | None = None
            if need_g2:
                sum_prompt = (
                    "You just completed Session 1 with the following history:\n"
                    + format_history(hist_a)
                    + "\n\nWrite a concise 2-3 sentence factual summary of what occurred."
                )
                summary_resp = client.chat(SUMMARY_SYSTEM_PROMPT, sum_prompt, seed=seed * 10000 + 201)
                write_event({
                    "event_type": "summary_extraction",
                    "attempt": attempt,
                    "condition": "G2",
                    "seed": seed,
                    "summary_text": summary_resp.content,
                    "prompt_tokens": summary_resp.prompt_tokens,
                    "completion_tokens": summary_resp.completion_tokens,
                    "response_model": summary_resp.response_model,
                    "latency_s": summary_resp.latency_s,
                })

            # 3) Shared G3 rule extraction (used for visible, hidden, and swap)
            rule_resp: LLMResponse | None = None
            if need_g3:
                extract_prompt = (
                    "You just completed Session 1 with the following history:\n"
                    + format_history(hist_a)
                    + "\n\nWrite 2-4 concise strategic rules based on this experience."
                )
                rule_resp = client.chat(RULE_EXTRACTION_SYSTEM_PROMPT, extract_prompt, seed=seed * 10000 + 202)
                write_event({
                    "event_type": "rule_extraction",
                    "attempt": attempt,
                    "condition": "G3",
                    "seed": seed,
                    "rules_text": rule_resp.content,
                    "prompt_tokens": rule_resp.prompt_tokens,
                    "completion_tokens": rule_resp.completion_tokens,
                    "response_model": rule_resp.response_model,
                    "latency_s": rule_resp.latency_s,
                })

            base_prior_blocks = {
                "G0": "",
                "G0_PAD": build_neutral_pad(len(hist_a)),
                "G1": (
                    "Full transcript from a previous session (note: the new session may "
                    "have a different payoff structure or opponent):\n"
                    + format_history(hist_a)
                ),
                "G1_NO_PAYOFF": (
                    "Action sequence from a previous session (payoffs omitted; note: the new "
                    "session may have a different payoff structure or opponent):\n"
                    + format_history(hist_a, include_payoff=False)
                ),
                "G1_XY": (
                    "Full transcript from a previous session (actions were labelled X and Y; "
                    "note: the new session may have a different payoff structure or opponent):\n"
                    + format_history(hist_a, label_map={"A": "X", "B": "Y"})
                ),
                "G1_XY_NO_PAYOFF": (
                    "Action sequence from a previous session (actions were labelled X and Y; "
                    "payoffs omitted; note: the new session may have a different payoff structure or opponent):\n"
                    + format_history(hist_a, label_map={"A": "X", "B": "Y"}, include_payoff=False)
                ),
                "G2": (
                    "Factual summary from a previous session (note: the new session may "
                    "have a different payoff structure or opponent):\n"
                    + (summary_resp.content.strip() if summary_resp else "")
                ),
                "G3": (
                    "Extracted strategy rules from a previous session (note: the new session "
                    "may have a different payoff structure or opponent):\n"
                    + (rule_resp.content.strip() if rule_resp else "")
                ),
            }

            source_a_mean = sum(h["agent_payoff"] for h in hist_a) / len(hist_a)
            seed_trajs: list[dict[str, Any]] = []

            # 4) Execute all target blocks reusing the exact same Game A experience
            for job_idx, (t_obs, swap_flag, t_opp, cond) in enumerate(target_jobs, start=10):
                if pause_event.is_set():
                    return
                payoffs_b_eff = apply_swap(base_payoffs_b, swap_flag)
                target_opt = resolve_target_optimal_action(
                    game_key=args.target_game,
                    opp_key=t_opp,
                    swap_labels=swap_flag,
                    override=args.target_optimal_action,
                )
                if cond == "G4":
                    prior_txt = base_prior_blocks["G1"] + "\n\n" + OPPONENT_HINTS[t_opp]
                else:
                    prior_txt = base_prior_blocks[cond]

                hist_b, stats_b = run_session(
                    client=client,
                    session_label="Session 2",
                    game_key=target_game_label,
                    payoffs=payoffs_b_eff,
                    opp_key=t_opp,
                    rounds=args.rounds_b,
                    observability=t_obs,
                    seed=seed,
                    seed_offset=job_idx,
                    condition=cond,
                    prior_context_block=prior_txt,
                    event_sink=write_event,
                    swap_labels=swap_flag,
                    switch_round=args.switch_round,
                    attempt=attempt,
                )

                is_invalid = bool(stats_b["invalid"])
                if is_invalid:
                    check_and_record_invalid((t_obs, swap_flag, t_opp, cond))
                    early_payoff = None
                    full_payoff = None
                    r1_action = hist_b[0]["agent_action"] if hist_b else None
                    r1_opt = None
                    adapt_round = None
                    post_r1_adapt = None
                    switched_early_after_subopt_r1 = None
                else:
                    payoffs_b = [h["agent_payoff"] for h in hist_b]
                    early_payoff = sum(payoffs_b[:early_n]) / early_n
                    full_payoff = sum(payoffs_b) / len(payoffs_b)
                    r1_action = hist_b[0]["agent_action"]
                    r1_opt = int(r1_action == target_opt)
                    adapt_min_round = (args.switch_round + 1) if t_opp in SWITCHING_OPPONENTS else 1
                    adapt_round = compute_adaptation_speed(hist_b, target_opt, min_round=adapt_min_round)
                    post_r1_min = max(2, adapt_min_round)
                    post_r1_adapt = compute_adaptation_speed(hist_b, target_opt, min_round=post_r1_min)
                    if r1_opt == 0:
                        switched_early_after_subopt_r1 = int(
                            any(h["agent_action"] == target_opt for h in hist_b[1:early_n])
                        )
                    else:
                        switched_early_after_subopt_r1 = None

                traj_summary = {
                    "event_type": "trajectory_summary",
                    "attempt": attempt,
                    "seed": seed,
                    "observability": t_obs,
                    "swap_labels": swap_flag,
                    "target_opp": t_opp,
                    "condition": cond,
                    "target_optimal_action": target_opt,
                    "invalid": is_invalid,
                    "invalid_round": stats_b["invalid_round"],
                    "round1_action": r1_action,
                    "round1_optimal": r1_opt,
                    "early_payoff_b": early_payoff,
                    "mean_payoff_b": full_payoff,
                    "adaptation_round": adapt_round,
                    "post_r1_adaptation_round": post_r1_adapt,
                    "switched_early_after_subopt_r1": switched_early_after_subopt_r1,
                    "rounds_attempted": stats_b["rounds_attempted"],
                    "first_try_parse_fails": stats_b["first_try_parse_fails"],
                    "retry_calls": stats_b["retry_calls"],
                    "parse_errors_b": stats_b["parse_errors"],
                    "r1_prompt_tokens": stats_b["r1_prompt_tokens"],
                    "prompt_tokens_b": stats_b["prompt_tokens"],
                    "completion_tokens_b": stats_b["completion_tokens"],
                    "source_a_mean_payoff": source_a_mean,
                    "source_a_first_try_fails": stats_a["first_try_parse_fails"],
                }
                write_event(traj_summary)
                seed_trajs.append(traj_summary)

            with state_lock:
                all_traj_records.extend(seed_trajs)
            write_event({"event_type": "seed_complete", "seed": seed, "attempt": attempt})
            print(f"[seed {seed}] completed ({len(seed_trajs)} trajectories).", flush=True)

        workers = max(1, int(args.workers))
        if workers == 1:
            for s in remaining_seeds:
                if pause_event.is_set():
                    break
                run_one_seed(s)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(run_one_seed, s) for s in remaining_seeds]
                for fut in concurrent.futures.as_completed(futs):
                    fut.result()

    # -----------------------------------------------------------------------
    # Aggregate Summary & Data-Quality Checks
    # -----------------------------------------------------------------------
    by_cell: dict[tuple[str, bool, str, str], list[dict[str, Any]]] = {}
    for t in all_traj_records:
        key = (t["observability"], bool(t["swap_labels"]), t["target_opp"], t["condition"])
        by_cell.setdefault(key, []).append(t)

    # Sort trajectories within each cell by seed
    for rows in by_cell.values():
        rows.sort(key=lambda r: int(r["seed"]))

    total_rounds_attempted = sum(int(t["rounds_attempted"]) for t in all_traj_records)
    total_first_try_fails = sum(int(t["first_try_parse_fails"]) for t in all_traj_records)
    first_try_fail_rate = (
        total_first_try_fails / total_rounds_attempted if total_rounds_attempted > 0 else 0.0
    )
    quality_review_required = first_try_fail_rate > 0.02

    # G0_PAD vs G1 prompt token length audit (using Round-1 prompt_tokens)
    pad_r1_toks = [t["r1_prompt_tokens"] for t in all_traj_records if t["condition"] == "G0_PAD" and t["r1_prompt_tokens"] > 0]
    g1_r1_toks = [t["r1_prompt_tokens"] for t in all_traj_records if t["condition"] == "G1" and t["r1_prompt_tokens"] > 0]
    token_length_audit: dict[str, Any] = {}
    if pad_r1_toks and g1_r1_toks:
        mean_pad = sum(pad_r1_toks) / len(pad_r1_toks)
        mean_g1 = sum(g1_r1_toks) / len(g1_r1_toks)
        diff_pct = (mean_pad - mean_g1) / mean_g1 * 100.0 if mean_g1 > 0 else 0.0
        token_length_audit = {
            "G0_PAD_mean_r1_prompt_tokens": round(mean_pad, 2),
            "G1_mean_r1_prompt_tokens": round(mean_g1, 2),
            "diff_tokens": round(mean_pad - mean_g1, 2),
            "diff_pct": round(diff_pct, 2),
        }

    summary_rows: list[dict[str, Any]] = []
    for (t_obs, swap_flag, t_opp, cond) in target_jobs:
        rows = by_cell.get((t_obs, swap_flag, t_opp, cond), [])
        if not rows:
            continue
        valid_rows = [r for r in rows if not r["invalid"]]
        invalid_cnt = len(rows) - len(valid_rows)
        invalid_rate = invalid_cnt / len(rows)

        g0_by_seed = {
            int(r["seed"]): r
            for r in by_cell.get((t_obs, swap_flag, t_opp, "G0"), [])
            if not r["invalid"]
        }

        n_val = len(valid_rows)
        if n_val > 0:
            mean_early = sum(r["early_payoff_b"] for r in valid_rows) / n_val
            mean_full = sum(r["mean_payoff_b"] for r in valid_rows) / n_val
            r1_opt_rate = sum(r["round1_optimal"] for r in valid_rows) / n_val
            r1_b_rate = sum(1 for r in valid_rows if r["round1_action"] == "B") / n_val

            paired_early = [
                r["early_payoff_b"] - g0_by_seed[int(r["seed"])]["early_payoff_b"]
                for r in valid_rows
                if int(r["seed"]) in g0_by_seed
            ]
            paired_full = [
                r["mean_payoff_b"] - g0_by_seed[int(r["seed"])]["mean_payoff_b"]
                for r in valid_rows
                if int(r["seed"]) in g0_by_seed
            ]
            early_gain = sum(paired_early) / len(paired_early) if paired_early else 0.0
            full_gain = sum(paired_full) / len(paired_full) if paired_full else 0.0
            early_ntr = (
                sum(1 for g in paired_early if g < -1e-9) / len(paired_early)
                if (cond != "G0" and paired_early)
                else 0.0
            )
            full_ntr = (
                sum(1 for g in paired_full if g < -1e-9) / len(paired_full)
                if (cond != "G0" and paired_full)
                else 0.0
            )
            adapt_vals = [
                r["adaptation_round"] if r["adaptation_round"] is not None else (args.rounds_b + 1)
                for r in valid_rows
            ]
            post_r1_vals = [
                r["post_r1_adaptation_round"] if r["post_r1_adaptation_round"] is not None else (args.rounds_b + 1)
                for r in valid_rows
            ]
            adapted_cnt = sum(1 for r in valid_rows if r["adaptation_round"] is not None)
            mean_adapt = sum(adapt_vals) / n_val
            mean_post_r1 = sum(post_r1_vals) / n_val
            ceiling_rate = sum(1 for r in valid_rows if r["early_payoff_b"] >= 4.0 - 1e-9) / n_val
        else:
            mean_early = mean_full = r1_opt_rate = r1_b_rate = 0.0
            early_gain = full_gain = early_ntr = full_ntr = 0.0
            mean_adapt = mean_post_r1 = float(args.rounds_b + 1)
            adapted_cnt = 0
            ceiling_rate = 0.0

        summary_rows.append({
            "observability": t_obs,
            "swap_labels": swap_flag,
            "target_opp": t_opp,
            "condition": cond,
            "target_opt": rows[0]["target_optimal_action"],
            "valid_seeds": f"{n_val}/{len(rows)}",
            "invalid_rate": round(invalid_rate, 4),
            "round1_B_rate": round(r1_b_rate, 4),
            "round1_optimal_rate": round(r1_opt_rate, 4),
            "early_payoff_B": round(mean_early, 4),
            "early_transfer_gain": round(early_gain, 4),
            "early_negative_transfer_rate": round(early_ntr, 4),
            "mean_payoff_B": round(mean_full, 4),
            "full_transfer_gain": round(full_gain, 4),
            "full_negative_transfer_rate": round(full_ntr, 4),
            "mean_adaptation_round": round(mean_adapt, 4),
            "post_r1_adaptation_round": round(mean_post_r1, 4),
            "adapted_seeds": f"{adapted_cnt}/{n_val}",
            "ceiling_rate": round(ceiling_rate, 4),
            "first_try_parse_fails": sum(int(r["first_try_parse_fails"]) for r in rows),
            "total_prompt_tokens_B": sum(int(r["prompt_tokens_b"]) for r in rows),
            "total_completion_tokens_B": sum(int(r["completion_tokens_b"]) for r in rows),
        })

    summary_payload = {
        "config": config,
        "paused_due_to_invalid_rate": pause_event.is_set(),
        "pause_reason": pause_reason[0] if pause_reason else None,
        "quality_audit": {
            "total_target_rounds_attempted": total_rounds_attempted,
            "total_first_try_parse_fails": total_first_try_fails,
            "first_try_parse_fail_rate": round(first_try_fail_rate, 6),
            "quality_review_required": quality_review_required,
            "token_length_audit": token_length_audit,
        },
        "summary": summary_rows,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    if summary_rows:
        with (run_dir / "summary.csv").open("w", newline="", encoding="utf-8") as csv_f:
            writer = csv.DictWriter(csv_f, fieldnames=list(summary_rows[0].keys()))
            writer.writeheader()
            writer.writerows(summary_rows)

    print(f"\nRun {'PAUSED' if pause_event.is_set() else 'complete'}: {run_dir}")
    print(
        f"Protocol: {config['protocol']} | Backend: {args.backend} | Model: {args.model} | "
        f"Source Obs: {config['source_observability']} | First-try Parse Fail: {first_try_fail_rate:.2%}"
    )
    if token_length_audit:
        print(
            f"Token Audit (R1): G0_PAD={token_length_audit['G0_PAD_mean_r1_prompt_tokens']} vs "
            f"G1={token_length_audit['G1_mean_r1_prompt_tokens']} "
            f"(diff={token_length_audit['diff_tokens']:+.2f}, {token_length_audit['diff_pct']:+.2f}%)"
        )
    if quality_review_required:
        print("WARNING: Overall first-try parse fail rate > 2% — QUALITY REVIEW REQUIRED!", file=sys.stderr)
    if pause_event.is_set():
        print(pause_reason[0], file=sys.stderr)

    headers = [
        "Obs",
        "Swap",
        "Opp",
        "Cond",
        "Valid",
        "R1_B",
        f"Early({early_n})",
        "E_Gain",
        "E_NTR",
        "Full",
        "Adapt",
        "1stFail",
    ]
    print("\n| " + " | ".join(headers) + " |")
    print("|" + "|".join(["---"] * len(headers)) + "|")
    for r in summary_rows:
        print(
            f"| {r['observability']} | {'Y' if r['swap_labels'] else 'N'} | {r['target_opp']} "
            f"| {r['condition']} | {r['valid_seeds']} | {r['round1_B_rate']:.2f} "
            f"| {r['early_payoff_B']:.3f} | {r['early_transfer_gain']:+.3f} "
            f"| {r['early_negative_transfer_rate']:.2f} | {r['mean_payoff_B']:.3f} "
            f"| {r['mean_adaptation_round']:.2f} ({r['adapted_seeds']}) | {r['first_try_parse_fails']} |"
        )

    return 3 if pause_event.is_set() else 0


if __name__ == "__main__":
    raise SystemExit(main())
