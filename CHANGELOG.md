# Changelog

## 0.1.0 — 2026-12-02

First public release. A proof of concept on synthetic data, not a release-ready law-enforcement
system.

- One shared, evidence-cited graph that every Team works on: entities, links and source documents.
- Value-by-value access: every stored value carries one data source, and a reader sees only the
  values of the sources her Team reads.
- Reviewed changes: every change to the graph is a proposal that an eligible approver reviews; the
  operator command `harbor seed` on an empty database is the one exception.
- Screens for the dashboard, entities (Entity 360 and Compare), graph, review, sources, data,
  summaries and dashboards, hypotheses, automation and schema.
- Admin screens for the org chart, users and Team access, with a system-admin API.
- A co-pilot pane that answers with citations, knows the current view and offers next steps that
  run only when clicked.
- A synthetic seed graph (`harbor seed`) with 15 seed data sources.
- Backup to a checksummed archive and restore into an empty database.
- An isolated QA server with scripted providers, so tests and QA never call a real model.
