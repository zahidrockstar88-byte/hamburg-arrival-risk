# Data sources and their licences

ADR 0002: every data source gets a licence record. Status words:
**confirmed** (terms read and the use allowed), **not yet checked**, **not allowed**.
The app may become commercial, so "free for personal use" is not enough.

| Source | What we use | Where | Status | Note |
|---|---|---|---|---|
| AISStream (aisstream.io) | Live AIS positions and voyage data over a websocket | `config.py`, `collector.py` | Not yet checked | Free API key. Terms for commercial use are not confirmed (ADR 0002). |
| Google News RSS search | Headlines and links for the disruption feed | `news.py` | Not yet checked | Only titles and links are shown, each linking to the original. |
| gCaptain, Splash247, The Loadstar, Hellenic Shipping News, Container News (RSS feeds) | Headlines and links for the disruption feed | `news.py` | Not yet checked | Same: titles and links only. |
| Google Fonts (Barlow, Barlow Condensed, Source Serif 4) | Typefaces of the dashboard | `.streamlit/config.toml`, `assets/theme.css` | Confirmed | SIL Open Font License. Loaded from fonts.googleapis.com, which shares visitors' IP addresses with Google; self-hosting the fonts would avoid that (a German court found the remote loading unlawful in 2022). |
| Chart texture | Background drawing on the first screen | `assets/chart-texture.svg` | Confirmed | Original drawing made for this project. |
| CARTO basemaps | Background map tiles on the dashboard map | `app.py` (pydeck `map_provider="carto"`) | Not yet checked | Shown in the browser only; nothing is stored. |
| HVCC / HHLA berth lists | Planned berth times | not used | Not allowed | Only with written permission, which the project owner plans to request. |
| Global Fishing Watch | — | not used | Not allowed | Its data is for non-commercial use; excluded because the app may become commercial (ADR 0002). |
| MarineTraffic (Kpler) | — | not used | Not allowed | No licence. Its public pages were read once for research; none of its data is stored. |
