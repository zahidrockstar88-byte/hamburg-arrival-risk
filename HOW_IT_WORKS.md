# How it works: your interview guide

Read this until you can explain each part in your own words. Interviewers care more about
**why you made each choice** than about the code.

---

## The 30-second pitch

> "I built a dashboard that watches container ships heading to Hamburg using AIS ship data it collects 1 to 3 times a day.
> For each ship it measures the remaining distance along the real sea route, calculates when the ship
> can arrive at its current speed, and compares that with the ETA the crew reported.
> If the gap is large, or the data is old, or the ship is waiting at anchor, it gets a risk flag.
> It also shows chokepoint risks like the Red Sea and Hormuz. It's a risk flag, not a precise
> prediction, and I'm clear about that."

---

## The problem it addresses

- Carrier schedule reliability fell to **29% in August 2026** (Xeneta). Most ships don't arrive on time.
- Importers, forwarders and terminals plan trucks, warehouse staff and berths around the ETA.
- The ETA a ship broadcasts is **typed by the crew** and often not updated. A quick sanity check
  catches ships whose reported ETA no longer fits reality.

## The data: AIS

- Every large ship broadcasts by radio: position, speed, course, destination and ETA.
- **AISStream.io** collects these signals from receivers on land and streams them for free.
- **Limit:** land-based receivers only reach roughly 40–60 nm out to sea, so coverage is strong near Europe
  and weak in the open ocean. That's why the project focuses on the **last part of the journey**, where the
  data is reliable.

## The six steps

**1. Find ships going to Hamburg.**
The destination is free text. The code accepts `HAMBURG` or the UN/LOCODE `DEHAM`, in any spacing.
`NLRTM>DEHAM` means "from Rotterdam to Hamburg", so only the part after `>` counts.
`DEHAM>NLRTM` means the ship is *leaving* Hamburg, so it is ignored.

**2. Measure the distance along the sea route, not a straight line.**
A straight line from Lisbon to Hamburg crosses France. So the code uses waypoints a real ship passes:
Gibraltar → Cape Finisterre → Ushant → Dover Strait → Elbe 1 (river entrance) → Hamburg.
It picks only the waypoints still ahead, based on which sea area the ship is in.

**3. Calculate an ETA.**
- Sea part: distance ÷ the ship's current speed.
- River Elbe (about 75 nm): fixed 10 knots, because of speed limits, pilots and tide.
- Plus 1 hour for pilot boarding and berthing.
- Counted from the time of the ship's **last position**, not from now. Otherwise old data would look fine.

**4. Compare and flag.** The first rule that matches wins. "Arrival" always means **moored at a Hamburg berth**
(see [GLOSSARY.md](GLOSSARY.md) and [ADR 0001](docs/adr/0001-arrival-means-berthing.md)):

| Flag | Rule | Why it matters |
|---|---|---|
| Arrived | Inside the Port of Hamburg area and moored, or not moving (under 0.5 kn) and not at anchor | Treated as the arrival (the area is a rough, provisional box, so we can't yet check it is at a berth); if the position is older than the position limit, 24 h by default, the status says how long ago we last saw it: it may have left |
| Arriving | Within 15 nm of Hamburg, still moving, or stopped outside the Port of Hamburg area (e.g. on the Elbe off Wedel) | Final approach, nothing left to judge (old positions labelled the same way as for Arrived) |
| 🟡 Waiting (near Hamburg) | At anchor within 15 nm of Hamburg | Not arrived until moored: waiting for a berth, tide or pilot |
| 🟡 Data too old | Position older than the position limit (24 h by default, a sidebar setting) | Can't trust anything else |
| In another port | Moored at a berth elsewhere (e.g. Rotterdam) | Working cargo before sailing to Hamburg: normal, departure time unknown |
| 🟡 Waiting | At anchor, or under 1 kn at sea | Waiting for berth, tide or pilot: a real delay signal |
| 🟡 No ETA sent | Crew entered no valid ETA | Nothing to compare |
| 🔴 Likely late | Calculated ETA is more than the late limit (12 h by default) after reported ETA | Reported ETA looks unrealistic |
| 🟡 Reported ETA passed, under the late limit | Reported ETA had already passed at the last position, but the delay is within the late limit | Out of date, but not by much |
| 🟢 On track | Everything else | |

The 12-hour limit is a setting you can change in the sidebar.

**5. Add route context.**
If the ship was seen off West Africa, it probably came around the Cape of Good Hope instead of through Suez
(the Routes from Asia view gives the extra days from Asia; the Red Sea note quotes the same range). If it was seen in the Mediterranean, it came via Suez or a Med port.
Chokepoint notes (Red Sea, Hormuz, port congestion) come from a file updated by hand at least every 14 days; the weekly health check warns when it has not been reviewed.

**6. Guess which ships are container ships, and which shipping line runs them.**
AIS only says "cargo ship" (types 70–79). It never says what is on board. So the code makes an educated guess:
- **By name:** most big container ships carry their line's name: `MSC SINDY`, `MAERSK SEOUL`, `CMA CGM GEMINI`,
  `EVER GREET`. A list of about 15 container lines is in `config.py`. Whole words only, so `EVERGREEN SPIRIT`
  does not count as Evergreen.
- **By berth:** a cargo ship (or a ship with no reported type) moored at Waltershof (Burchardkai / Eurogate),
  Altenwerder or Tollerort is almost certainly a container ship. This catches feeder ships with no line name.
  The berth does **not** tell us the shipping line, so those ships show "—".
- Weak words that other ships also use (`EXPRESS`, `ONE`) only count when the ship reports a cargo type.
- A reported non-cargo type (tug, ferry, tanker) gives "Unlikely", even if the name contains a line's word.
  It says "unlikely", not "no", because the crew sets the type and it can be wrong.
- The table shows the clue: `Likely, by name` (with the line in the next column) or `Likely, berth at Waltershof`.

---

## Questions you will get, and honest answers

**"How accurate is it?"**
"It's not trying to predict the exact arrival. It flags ETAs that don't fit the distance and speed.
Ships slow down to save fuel, wait for berths and follow tides, so a calculated ETA is a sanity check."
*(After your first real collection runs, compare 3 ships with their real arrival and quote the result. Much stronger answer.)*

**"Did you use machine learning?"**
"Yes, as an experiment, and I measure it honestly. A GitHub Action saves a snapshot a few times a day (it is
scheduled every 3 hours, but GitHub runs it only 1 to 3 times a day), and git keeps every version, so I rebuild which ships were on their way and when they really arrived. A straight-line model
learns how far off the calculated ETA usually is. I test it with 'leave one ship out': each ship is predicted
by a model that never saw it. At first it was *not* better than the plain calculation (about 9 h average error
for both), because it learned from the wrong moment: the first sighting near Hamburg instead of berthing. Once I
defined arrival as 'moored at the berth' everywhere, it beat the calculation (6.6 h against 9.1 h on 49 ships
when I last checked, 13 Nov 2026; the dashboard always shows the latest figures, because it retrains after every
collection). It's still labelled experimental and the calculated ETA stays the main number. Companies like project44 and Kpler use years of history; this shows I understand the method and
its limits."

**"Where does the news come from?"**
"Public RSS feeds: maritime news sites (gCaptain, Splash247, The Loadstar, Hellenic Shipping News,
Container News) and Google News searches in English and German for the Port of Hamburg, the Elbe and nearby
waters. A headline is kept only if it names a place on the way to Hamburg, a disruption (storm, strike,
closure, congestion, accident, attack) and is clearly about ships, from the last 7 days. The exception is the
Red Sea and Hormuz: news about ships there is kept even without a disruption word, labelled 'Route
update', because conflict there changes routes. Social-media posts (titles with a hashtag, and the site NewsBreak) are
left out. Disruptions near Hamburg are shown first, because they can delay ships arriving in the next days. I chose no AI on purpose:
keyword matching can't invent facts, and the reader clicks through to the original article."

**"Why only Hamburg?"**
"To keep it focused and reliable. Adding ports is easy in the code, but one port done well is better."

**"Why not track ships from Asia?"**
"Free AIS from land receivers doesn't cover the open ocean. Satellite AIS covers it but is paid.
Focusing on the European approach uses the data where it's reliable."

**"What would you improve next?"**
"Log every flagged ship and check later whether it really arrived late. That measures how often
the flag is right, and lets me tune the 12-hour limit with data instead of a guess."

**"Can you see who owns the containers or the cargo?"**
"No, and that's on purpose. Containers are often leased from companies like Triton or Textainer, and the
cargo owner is only in the bill of lading, which is confidential. AIS never carries that. What I *can* show
is whether it's likely a container ship (from its name or its berth) and the shipping line running it
(from its name), and I label both as guesses."

**"Is it secure?"**
"Ship names are typed by crews and sent by radio, so anyone can send anything. I treat all AIS text as
untrusted: the collector keeps only characters the AIS standard allows and checks numbers are in their
AIS range, saved data is checked again whenever it's loaded, and the dashboard escapes every ship value
so it can't turn into a link. There are tests for both.
The API key is never in the code, and the GitHub Action is pinned to exact versions."

**"How does this cover procurement, warehousing and costs?"**
"Three additions. A shipping-line scorecard: from the saved history I rebuild which cargo ships really berthed and check
each one against the ETA it promised, with a 24-hour tolerance; a buyer uses that to pick and negotiate with
shipping lines. After the berth: from the ship's length I estimate its size, how long unloading takes with
typical crane rates, and when containers could leave by train or reach a warehouse by truck. And the cost of a
delay: the ship's charter rate from the New ConTex index plus the capital tied up in the cargo, using
Sea-Intelligence's $40,000-per-TEU benchmark. I left demurrage and detention out on purpose: they're fees for
containers left at the terminal or returned late, so a late ship doesn't cause them. Everything is a range, and
every assumption is written down in config.py."

**"How does it cover network design and sustainability?"**
"A Routes from Asia view: for 25 Asian ports I compare the sea route to Hamburg through the Suez Canal with the
detour around the Cape of Good Hope. Distances come from searoute, which uses Eurostat's shipping-lane network,
and they match published Shanghai–Rotterdam figures to within 0.4 % (I first forgot to block the Panama Canal,
so ships from Japan "went around Africa" via Panama; a code review caught it). For each route it shows days, fuel, CO2, the
EU ETS cost (50 % of emissions for voyages into the EU), ship time and the Suez toll, plus a 'Red Sea closed'
switch and how many extra ships a weekly service needs. From Shanghai the Cape adds about 3,240 nm and 8.4 days
at 16 knots; from west India (Mumbai, Mundra), Pakistan and the Gulf about 4,400-4,700 nm and 11.5-12.3 days,
because they sit right next to the Red Sea (east India and Bangladesh, e.g. Chennai, about 3,600 nm and 9.5 days). I also show that sailing 2 knots slower cuts fuel and CO2 by about a fifth, because fuel per mile grows with
the square of speed."

**"How accurate is the shipping-line score?"**
"We only look a few times a day (typically about 9 hours apart), so I never know the exact berthing time, only
a window. I only call a ship on
time or late when the whole window agrees; otherwise it's 'unclear'. And a line needs at least three judged
arrivals before it gets a percentage."

**"Who would use this?"**
"A forwarder or importer planning trucks and warehouse slots, or a terminal planning berths.
Anyone who needs an early warning that an ETA is unrealistic."

---

## Words to know

| Word | Meaning |
|---|---|
| AIS | Automatic Identification System: radio signals ships send with their position and details |
| ETA | Estimated time of arrival |
| MMSI | A ship's 9-digit radio ID |
| IMO number | A ship's permanent 7-digit ID |
| Knot (kn) | 1 nautical mile per hour (about 1.85 km/h) |
| Nautical mile (nm) | 1,852 metres |
| UN/LOCODE | Standard port code. Hamburg = DEHAM |
| Chokepoint | Narrow sea passage many ships must use (Suez, Hormuz, Dover Strait) |
| Elbe 1 | The point where ships enter the River Elbe towards Hamburg |
