# Decision Log

One entry per decision. A decision is recorded when it is made, with its date, context, and status. Research-direction decisions require human approval.

## Template

- **ID:** SD-XXX
- **Date:**
- **Decision:**
- **Context:**
- **Status:** proposed / approved / superseded
- **Approved by:**

---

## SD-001 — Research theme: general-purpose agents through strategic interaction

- **Date:** 2026-11-17
- **Decision (proposed):** Study general-purpose agents' decision-making through strategic interaction, rather than asking which model is stronger. Theme: *Understanding General-Purpose Agents Through Strategic Interaction*. Five candidate directions (A–E); preferred main-line candidate: A1 cross-game transfer (conditions and boundaries), with A2 adaptation cost as an evaluation dimension and A3 memory as a mechanism variable. Pilot LO-EXP-001: H1 transfer helps, H2 negative transfer; 4 games (Prisoner's Dilemma, Stag Hunt, Chicken, Battle of the Sexes); 5 experience conditions (G0–G4); metrics Adaptation Speed and Negative Transfer Rate.
- **Context:** Proposed by the AI research commander (ChatGPT) in the Loop & Orbit planning conversation. Warns against treating "general beats specialized" as an established hypothesis — it must be broken into falsifiable questions.
- **Status:** proposed — pending human decision. Novelty Gate check required before adoption. Independent pre-screen (2026-11-17) verdict: MODIFY — narrow to in-context, memory-mediated transfer in repeated 2×2 games, with structural similarity as a continuous variable.

## SD-002 — Organization type, repo openness, publishing policy

- **Date:** 2026-11-17
- **Decision:** Organization type = independent; GitHub openness = mixed (knowledge base public, unpublished research and sensitive experiments private for now); WeChat publishing = selective (curated).
- **Status:** approved by the user.

## SD-003 — Issue 002 teaser wording

- **Date:** 2026-11-17
- **Decision:** The next-issue teaser in issue 001 uses the transfer framing ("Can a strategy learned in one game carry over to an unfamiliar game?") instead of the cooperation framing.
- **Status:** approved by the user; applied in the WeChat editor. Exact wording as edited by the user (not recorded verbatim here).

## SD-004 — Governance Charter v1.0

- **Date:** 2026-11-17
- **Decision (proposed):** Governance Charter v1.0 — independent organization; mixed openness (public by default, private by necessity); selective publishing (quality over quantity); decision table (direction and hypotheses unanimous, experiment design 2/3 majority); AI commander has no legal identity, voting rights, or asset ownership.
- **Status:** proposed — takes effect only after unanimous approval by all members.

## SD-005 — research-hub file structure

- **Date:** 2026-11-17
- **Decision:** This repository follows the detailed research-hub structure from the 2026-11-17 planning reply (governance/, research/, literature/, experiments/, seminars/, publications/, templates/). A simplified alternative structure appears in the Governance Charter reply; the team is asked to confirm which structure stands.
- **Status:** proposed — pending team confirmation.

## SD-006 — Muse may push directly to main

- **Date:** 2026-11-17
- **Decision:** From now on, Muse pushes routine changes directly to `main` instead of going through branches and Pull Requests. Research-direction changes, core-hypothesis changes, and publication claims still require human approval first; experiment results and data files are still not pushed directly to `main`.
- **Context:** Team approval given by the user on 2026-11-17 (translated from Chinese: "From now on, you can make changes directly on main. We approve."). This supersedes the Charter draft rule that AI agents cannot merge to `main`.
- **Status:** approved.
