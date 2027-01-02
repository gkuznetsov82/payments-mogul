# Charts & Metrics (Recharts)

**Status:** Draft

## Purpose

Which charts support which feedback loops; axes, units, alerts.

## Neighborhood diagram (ADR-0011)

**Binding:** required when handoff `95` is delivered.

The first visual of stocks and flows is the neighborhood diagram in `60-screen-specs.md` §Neighborhood flows. It is a picture of the current snapshot and the committed tick. It is not a time series.

- Node figures are snapshot stocks.
- Edge figures are sums of the committed tick.
- The hop count chooses how much of the world is drawn. The default is one hop.
- Time-series charts, axes and alert thresholds stay in the contents below and are not part of handoff `95`.
- Handoff `103` adds canvas navigation, a layered layout, the layer names Transfers and Payments, and motion along a committed-tick edge. It does not add a time series.

## Contents (to complete)

- Chart inventory mapped to `23-metrics-kpis.md` and loops in `32-variables-stocks-flows.md`
- Performance budget for realtime updates
- Alert styling (high-contrast accents for critical thresholds)
