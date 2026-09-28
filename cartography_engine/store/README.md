# Cartography Product Store (P2)

Active templates live in `../templates/*.json` (production generate).

This directory holds per-template:

- `draft.json` — work in progress (Studio)
- `versions/vNNNN.json` — published / baseline snapshots
- `meta.json` — counters and audit fields

Preview and draft never change active until `POST .../publish`.
