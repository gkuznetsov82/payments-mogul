# Architecture Decision Records

**Status:** Draft

## Purpose

Short ADRs for costly-to-reverse choices. Keep one decision per file.

## Naming

Use `NNNN-title-in-kebab-case.md` (e.g., `0001-mesa-as-abm-engine.md`).

Current ADRs: `0001` SSE, `0002` pipeline `v3_runtime`, `0003` agent-owned intents, `0004` pause completes the tick, `0005` channel-directed spend (closed 2026-12-27), `0006` bounded client history (closed 2026-12-27), `0007` non-payment consequences (accepted; handoff `91` delivered 2026-12-27), `0008` money storage (accepted; handoff `92` ready), `0009` web client as primary UI (accepted; handoff `93` ready), `0010` pop lifecycle and cohort vintages (proposed), `0011` neighborhood flow diagram (accepted; handoff `95` delivered and merged; handoff `103` ready), `0012` World Builder editor, design assistant, and local fee-document tools (accepted; review fixes of handoff `98` ready on `world-builder`, `100` follows).

## Template (copy into new ADR)

- **Status:** Proposed | Accepted | Closed | Superseded
- **Context:** What forced a decision?
- **Decision:** What we chose.
- **Consequences:** Positives, negatives, follow-ups.
- **Structural exception:** If the decision departs from a structural rule, name the rule, the exception, the integrity it compromises, and what would remove it. The owner accepts that exception knowingly before the handoff is marked ready (`01-principles.md`).
