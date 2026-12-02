# Data sources and their licences

ADR 0002: every data source gets a record here before its data is stored. Status words:
**confirmed** (terms read and the use allowed), **not yet checked**, **not allowed**.
The app may become commercial, so "free for personal use" is not enough.

| Source | What we use | Where | Status | Note |
|---|---|---|---|---|
| AISStream (aisstream.io) | Live AIS positions and voyage data over a websocket | `collector.py` | Not yet checked | Free API key. Terms for commercial use are not confirmed (ADR 0002). |
| Google News RSS search | Headlines and links for the disruption feed | `news.py` | Not yet checked | Only titles and links are shown, each linking to the original. |
| gCaptain, Splash247, The Loadstar, Hellenic Shipping News, Container News (RSS feeds) | Headlines and links for the disruption feed | `news.py` | Not yet checked | Same: titles and links only. |
| HVCC / HHLA berth lists | Planned berth times | not used yet | Not allowed yet | Only after written permission; the user is asking. |
| Global Fishing Watch | — | not used | Not allowed | Non-commercial licence; excluded because the app may become commercial (ADR 0002). |
| MarineTraffic (Kpler) | — | not used | Not allowed | No licence. Public pages were only read for research; their data is not stored. |
