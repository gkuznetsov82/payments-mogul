# Payments Mogul — Specification Index

Specs in this folder define *what* to build; implementation should match these docs or explicitly supersede them via `72-adr/`.

## Reading order

1. `00-overview.md` → `01-principles.md`
2. Domain: `20-` … `23-`
3. Simulation: `30-` … `34-`
4. Config & fixtures: `40-` … `42-`
5. API & validation: `50-` … `52-`
6. UI: `12-ui-ux-spec.md`, `60-` … `62-`
7. Delivery: `70-`, `71-`, `73-`, `74-`, `75-`, and for the editor `97-`, `98-`

## Stack reference (vision)

| Layer        | Technology        |
|-------------|-------------------|
| Simulation  | Mesa (Python)     |
| Validation  | Pydantic          |
| State       | In-memory         |
| Config      | YAML              |
| API         | FastAPI           |
| UI          | React + Tailwind  |
| Charts      | Recharts          |

## Files

| File | Topic |
|------|--------|
| `00-overview.md` | Project overview, glossary, doc map |
| `01-principles.md` | Sterman-style modeling principles |
| `10-player-journey.md` | Session and progression |
| `11-scenarios.md` | Scenario catalog & parameters |
| `12-ui-ux-spec.md` | UI IA and patterns |
| `13-content-style.md` | Copy and number formatting |
| `20-payment-rails.md` | 4-party domain model |
| `21-fee-economics.md` | Fees and constraints |
| `22-regulatory-pressure.md` | Regulation as dynamics |
| `23-metrics-kpis.md` | KPI definitions |
| `30-architecture.md` | Engine and tick architecture |
| `31-agents.md` | Agent behaviors |
| `32-variables-stocks-flows.md` | Stocks, flows, loops |
| `33-transaction-pipeline.md` | Transaction lifecycle |
| `34-events-scheduler.md` | Shocks and schedules |
| `40-yaml-config.md` | Config layout & Pydantic mapping |
| `41-balance-knobs.md` | Tunables table |
| `42-fixtures-and-snapshots.md` | Golden runs |
| `50-validation-rules.md` | Validation catalog |
| `51-api-contract.md` | FastAPI surface |
| `52-realtime-ui-protocol.md` | Streaming to UI |
| `60-screen-specs.md` | Per-screen specs |
| `61-charts-and-metrics.md` | Recharts mapping |
| `62-design-tokens.md` | Industrial UI tokens |
| `70-test-strategy.md` | Testing approach |
| `71-implementation-roadmap.md` | Phases and done criteria |
| `72-adr/README.md` | How to write ADRs |
| `73-transaction-pipeline-handoff.md` | Pipeline delivery handoff contract |
| `74-world-builder-config-designer.md` | World Builder product and API/UX contract |
| `75-world-builder-handoff.md` | World Builder delivery handoff contract |
| `76-tui-reconnect-handoff.md` | TUI manual reconnect handoff |
| `77-channel-routing-stage1-handoff.md` | Channel-directed spend Stage 1 handoff (ADR-0005; ready for implementation) |
| `78-message-patterns-stage2-handoff.md` | Stage 2 handoff: authorization and clearing (ADR-0005; after `77`) |
| `79-funding-and-balances-stage3-handoff.md` | Stage 3 handoff: own funds, balances, load / withdraw (ADR-0005; after `78`) |
| `80-market-at-large-stage4-handoff.md` | Stage 4 handoff: `MAL`, Market At Large (ADR-0005; after `79`) |
| `81-share-of-wallet-stage5-handoff.md` | Stage 5 handoff: share of wallet (ADR-0005; after `80`) |
| `82-tui-bounded-history-stage1-handoff.md` | Stage 1 handoff: bounded history in the TUI (ADR-0006; delivered) |
| `83-event-history-store-stage2-handoff.md` | Stage 2 handoff: server event history store and endpoint (ADR-0006; delivered) |
| `84-tui-history-browse-stage3-handoff.md` | Stage 3 handoff: the TUI reads history from the server (ADR-0006; delivered) |
| `85-funding-rail-settlement-review-handoff.md` | Review note: funding-rail settlement (not a contract) |
| `86-stage5-remediation-handoff.md` | Stage 5 remediation handoff |
| `87-tui-message-flood-and-fee-funding-review-handoff.md` | Review note: message flood and fee funding (not a contract) |
| `88-settlement-message-flood-handoff.md` | Settlement retry and message flood handoff |
| `89-load-cadence-and-funds-share-handoff.md` | Load cadence and funds-share handoff |
| `90-tui-section-layout-handoff.md` | TUI section layout and selected-row detail handoff (delivered) |
| `91-non-payment-consequences-handoff.md` | Non-payment consequences handoff (ADR-0007; delivered) |
| `92-money-storage-handoff.md` | Money storage handoff (ADR-0008; delivered) |
| `93-web-client-handoff.md` | Web client TUI-parity handoff (ADR-0009; delivered and merged) |
| `94-web-client-filters-handoff.md` | Web client filters, World layout and in-app links handoff (ADR-0009; delivered and merged) |
| `95-neighborhood-flows-handoff.md` | Neighborhood flow diagram handoff (ADR-0011; delivered and merged) |
| `96-web-gates-and-container-kinds-handoff.md` | Web gate labels and container kinds handoff (ADR-0009; delivered and merged) |
| `103-flows-navigation-handoff.md` | Flows focus, canvas, layout, layer names, motion and Open in Flows (ADR-0011; ready) |
| `97-world-builder-editor.md` | World Builder editor, kits, and design assistant (ADR-0012; amended 2027-01-02) |
| `98-world-builder-editor-handoff.md` | World Builder editor handoff (delivered and merged; review ruled) |
| `99-world-builder-fee-documents.md` | Local fee-document parsers and templates (ADR-0012) |
| `100-world-builder-fee-documents-handoff.md` | World Builder fee-document handoff (ready; after handoff `105`) |
| `101-world-builder-mcp.md` | World Builder MCP interoperability contract (ADR-0012) |
| `102-world-builder-learning-path.md` | Brief other AI tools read before calling World Builder (ADR-0012) |
| `104-world-builder-views.md` | World Builder views, readable graph, and minimap (ADR-0012 decisions 39–40; ready) |
| `105-world-builder-views-handoff.md` | World Builder views and kit-review handoff (ready) |
