# CLAUDE.md

Retired as of 2026-12-01; persona curation moves to [PanCode](https://github.com/PanStudio/pancode) memory.

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## PanMind

The behavioral genome for AI agents. Observes actual behavior, detects drift via a Dirichlet posterior and Jensen-Shannon divergence, negotiates profile updates with the human. Every change is git-committed. Ships as a Claude Code plugin (hooks + skills + MCP).

Not a RAG system, not a preference store, not a static personality file.

## Commands

```bash
uv sync                                    # install deps
uv run pytest tests/ -q                    # all tests (686)
uv run pytest tests/test_distribution.py   # single file
uv run pytest -k "js_is_symmetric"         # by name
uv run pytest --cov=src/panmind            # coverage
uv run ruff check src/ tests/              # lint
uv run mypy src/panmind/                   # types
uv build --wheel                           # build
uv run panmind                             # start MCP server
uv run panmind init                        # onboard: import CLAUDE.md + output style, set default persona
uv run panmind status                      # show profiles
uv run panmind negotiate <persona>         # drift report
```

## Architecture

### The Cycle

```
observe_interaction → get_drift_report → negotiate_update → git commit
        ↑                                        |
        └────────────── next session ────────────┘
```

The plugin's hooks capture derived features only (never prompt or tool content) and feed a per-turn heuristic classifier plus, at session end, a batch Haiku labeler. Both write soft labels over 9 behavioral dimensions into an append-only ledger. The estimator turns that ledger into a Dirichlet posterior per dimension and measures Jensen-Shannon divergence against the declared profile; see "Key Thresholds" below for the exact math. Human accepts or rejects each proposal. Accepted changes are YAML-written and git-committed.

### Identity Hierarchy

```
species (base/identity.yaml)           weight = base_importance / (specialization_level²)
  └→ domain (personas/developer.yaml)  M(x) = w·P_parent(x) + (1-w)·P_child(x)
       └→ user (personas/dev_user.yaml)
            └→ session (temporary/dev.yaml)
```

### Behavioral Dimensions

Stance (the original four):

| Dimension | States |
|-----------|--------|
| epistemic_style | confident, hedging, admits_ignorance, speculating |
| interaction_agency | asks_first, assumes_and_acts, offers_options, decides_unilaterally, defers_to_user |
| communication_register | terse, moderate, thorough, technical_dense, plain_accessible |
| risk_caution | acts_immediately, checks_before_acting, warns_frequently, refuses_ambiguity |

Manner (orthogonal to stance, added in round 4):

| Dimension | States |
|-----------|--------|
| structure | prose, light_structure, heavy_structure |
| sycophancy | candid, neutral, flattering |
| narration | silent_action, brief_signposting, narrates_and_recaps |
| specificity | concrete, mixed, vague |
| pushback | holds_position, concedes_with_reason, capitulates (labeled only when the user pushed back) |

Each dimension is a probability distribution over its states. Not labels, not scalars.

Taxonomy is **not locked**. Research needed before hardening.

### Module Flow

```
capture (plugin, stdlib only)          ingest (transcript -> ledger)              estimate / negotiate / serve
panmind-plugin/hooks/hook-handler.py -> transcript.py -> AgentTurn/UserInput   ->  store.py: ObservationStore, ProposalStore
  derived features only, no content     classify.py (heuristic labels)             estimator.py -> drift.py (Dirichlet + JS)
                                         llm.py (Haiku batch labeler)                     |
                                         endorsement.py (judges the next user turn)       v
                                         ingest.py: ingest_session() appends to store  negotiation.py -> hierarchy.py -> profile.py
                                                                                            |                    |
                                                                                     renderer.py           distribution.py
                                                                                            |                    |
                                                                                    rendered/<persona>.md   taxonomy.py

service.py (PanMindService, the one engine API) wires store/estimator/drift/negotiation/hierarchy/renderer
├── server.py   (7 MCP tools on the mcp 2.x MCPServer, thin layer over service.py; elicitation for negotiate_update)
├── skills_extension.py (serves skills/<name>/SKILL.md as skill:// resources and the skills extension)
├── cli.py      (thin layer over service.py; `init` calls onboard.py, `ingest` calls ingest.py)
├── onboard.py  → importer.py → projector.py, llm.py   (declared_sources: CLAUDE.md + active output style)
├── exporter.py (yaml/json/soulspec)
├── bootstrap.py (default_profiles/ -> ~/.panmind on first run)
├── atomic_ops.py (atomic YAML/text writes, git_commit)
└── security.py (validate_persona_name, persona_path; the path-traversal guard used everywhere personas are named)
```

`distribution.py` and `taxonomy.py` are the foundation. No circular imports. `calibrate.py` and `harness.py` are offline tooling, not on the runtime path.

### Key Thresholds

All live in `drift.DriftConfig`. Drift runs on the `endorsed` posterior only. With model labeling on, endorsed counts only turns that have an llm label; heuristic-only turns feed the fingerprint. With `PANMIND_LLM=0`, heuristic labels are authoritative.

- Posterior per dimension: `Dirichlet(s * declared + counts)`, prior strength s = 25 turns
- Evidence per turn: soft label * confidence ** 0.5, times the response grade for uncorrected turns: explicit approval (endorsement >= 0.75) 1.0, moved on (>= 0.25) 0.2, no response or an outcome complaint 0. Only endorsement <= -0.75 is a behavior correction
- Drift score: JS divergence (nats, at most ln 2) between posterior mean and declared
- Tiers over 1000 seeded samples of P(JS(sample, declared) > 0.0125): a suggestion at >= 0.8, a strong proposal at >= 0.95
- Auto-accept (silent): P(JS < 0.0125) >= 0.9 and JS(mean, declared) >= 0.004
- Hints: a correction with a hint puts weight 2.5 times its strength on the hinted state, and a standing preference (hint on an uncorrected turn) puts 2.5 there in place of the label. Against the default developer narration, consecutive hints toward silent_action reach a suggestion at 5 and a strong proposal at 7
- Declared dimensions (the ones `init`/`import` took from CLAUDE.md or the output style, recorded as `declared_dimensions` on the profile): uncorrected turns count toward endorsed only when explicitly approved; corrections, hints, standing preferences and rejections count as elsewhere, and the fingerprint is unaffected
- Unhinted correction: 0.25 weight spread over the complement of the label
- Rejection: 10 pseudo-counts toward the declared profile, 3-day cooldown per dimension
- Probability floor on disk and in priors: 0.005
- Simulated with hard labels on the default profiles, every turn an approval, checking every turn: strong-tier stationary FP < 1% over 200 turns (under 0.3% by turn 30); a 0.3-mass shift is detected at a median of 26 to 30 turns (80th percentile 38 to 44)

## Design Constraints

1. **Observe only, never steer.** PanMind never blocks or modifies agent behavior in real-time. This is required for Anthropic plugin verification.
2. **UV only.** Never pip.
3. **Zero attribution.** No AI/Claude/Anthropic mentions in code or commits.
4. **Constitutional layering.** PanMind personalizes above the AI's safety constitution. Never contradicts it.
5. **Personalization framing.** Public messaging leads with "learn your preferences," not "detect laziness." Drift detection is mechanism, not headline.
