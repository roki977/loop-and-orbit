# Loop & Orbit — Research Hub

Research hub for studying how general-purpose agents make decisions, form strategies, adapt to opponents, and fail in interactive environments. The main instrument is games: they provide a controlled setting for observing decision-making, memory, planning, and adaptation, and a bridge toward embodied settings.

## Status

The main research line is **not yet decided**. The [research questions](research/research-questions.md) record five candidate directions from the 2026-11-17 planning conversation.

- **A — Strategy formation and opponent adaptation.** How does a general LLM agent form a strategy from an opponent's history, and can it adapt in time when the opponent changes strategy?
- **B — Reward vs. true goals.** Does a high reward mean the agent actually completed the task? (Reward hacking, specification gaming.)
- **C — General strategy transfer.** Can decision experience learned in one game help in an unfamiliar game?
- **D — What are agent scaffolds for?** When do planning, memory, reflection, and opponent modelling help?
- **E — Multi-agent games and cooperation.** What cooperation, competition, coordination, and group behaviour emerge when several general agents interact?

The preferred candidate is **A1, conditions and boundaries of cross-game strategy transfer**, with A2 (cost of adaptation) as an evaluation dimension and A3 (the effect of memory) as a mechanism variable. Candidates must pass the [Novelty Gate](research/novelty-assessment.md) before adoption. The [LO-EXP-001 pilot](experiments/LO-EXP-001/README.md) contains the initial runs and links to their logs.

## Structure

| Directory | Contents |
| --- | --- |
| [Research](research/) | Research questions, roadmap, novelty assessments, open problems, and ideas |
| [Experiments](experiments/) | Experiment registry, protocols, pilot results, and run logs |
| [Literature](literature/) | Bibliography, literature matrix, reading notes, and related work |
| [Seminars](seminars/) | Weekly seminar notes |
| [Publications](publications/) | Papers, technical reports, and WeChat articles |
| [Notebooks](notebooks/) | Colab notebook conventions |
| [Governance](governance/) | Decision rules, AI agent charter, contribution workflow, and decision log |
| [Templates](templates/) | Templates for paper reading, experiments, meeting minutes, and research ideas |
| [Demo](demo/) | Interactive reference for the mathematical background |

## Interactive Math Atlas

The atlas is a supporting reference for the mathematics used in the literature. It includes 41 interactive modules, a concept map, and five guided learning paths. It opens in English on a first visit and remembers the selected language on subsequent visits.

The [live demo](https://raw.githack.com/roki977/loop-and-orbit/main/demo/index.html) may show a confirmation on the first visit. The [demo README](demo/README.md) covers local use, hosting, and known limitations.

## Working rules

See [Contributing](CONTRIBUTING.md) for the review workflow.

1. **No fabrication.** No invented papers, citations, results, or benchmark numbers. Every citation must be verifiable; every result must trace to an experiment record.
2. **Check prior work first.** Before proposing a question, search directly related and neighbouring work and record what is established and what is still open.
3. **Label facts, hypotheses, and recommendations.** Keep them distinct in every document.
4. **Report negative and inconclusive results honestly.** A null result is a result.
5. **Humans decide.** Changes of research direction, final experimental conclusions, and any public claim require human approval.
6. **Routine changes may be pushed directly to `main` by Muse with team approval (SD-006).** Research-direction changes, core-hypothesis changes, and publication claims still require human approval first. AI contributors do not change core hypotheses on their own and do not delete raw data.
7. **Secrets stay out of the repo.** API keys live in environment variables or GitHub Secrets only — never commit them. Raw experiment logs are kept in non-overwritable versions; large data uses Git LFS or external storage, with version, checksum, and download instructions recorded here.
