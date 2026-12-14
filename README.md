# Hyderabad Construction Live

**Click any construction in Hyderabad and see everything known about it, live.** Click an orange construction area
or a yellow or red road works line on the map, and the app opens *that* construction: what is being built, every
field its source gives, the plans, agency and progress found on the web, news about it, the aerial photo read by AI,
and a GenAI **AI Site Brief** that names the source of every point. Click any other spot to check what is being built
there. Every spot downloads as a **PDF site report**.

A [maNOWj GeoIntel](https://www.manowj.com) app, at **[hyderabad.manowj.com](https://hyderabad.manowj.com)**, by
Manoj Kumar Gudla.

Built with **Python** (Streamlit, Folium, pydeck, Uber H3, fpdf2, requests) and **GenAI** (Google Gemini by default,
with a thorough tier on Gemini 4 Argon and Gemini 3.1 Pro; OpenAI or Anthropic Claude with one setting).

---

## How to use it

1. **Find a construction.** Orange areas are construction sites and buildings under construction (OpenStreetMap).
   Yellow lines are road works and red lines closed roads or lanes (TomTom, live); dotted ones are planned. Or search
   a place, a project, an address, coordinates, a plus code or a Google Maps link.
2. **Click it.** The app puts the spot on what you clicked (a click near a road works line is moved onto the road),
   zooms in, highlights it, and asks nine live sources at once. The panel says first **what is being built there**;
   **Every detail** opens every field its source gives (all TomTom fields, all OpenStreetMap tags, all RERA columns),
   with the raw answer and a CSV download.
3. **Read the evidence.** The AI brief, then five tabs: **Details** (the construction identified, details read off
   the web, plans and documents sorted by AI relevance, the official portals), **Nearby**, **Building**,
   **Satellite** (with the AI reading of the aerial photo) and **News**.
4. **Keep it or share it.** **Download site report (PDF)**, or **Share** for a link that opens the exact spot.
   **Right-click** any spot on the map (press and hold it on a phone) and press **Copy coordinates** to copy its
   latitude and longitude, like `17.44731, 78.37672`. At the bottom of the page, **every construction in Hyderabad**
   is a list you can filter, download and click.

**How to use** in the top bar repeats this inside the app.

## What is new for accuracy (December 2026)

- **Road works at the click are the construction there.** A click on TomTom road works (within 30 m, a road's
  width) is named as the construction at the spot: "Construction here: road works on NH44", with the stretch
  ("from Paradise Circle to Rasoolpura Junction") and the dates. Nothing reads "0 m away" any more.
- **Sources match the construction.** The web, news and plan searches are built from what was identified at the
  click: road works on NH44 between Paradise and Rasoolpura are searched as that road and those places (with words
  like flyover, elevated corridor, widening, diversion), a named site by its name. Only when nothing at the click
  has a name is the locality searched, and the page then says the results are about the area. No plan search and
  no AI details are run on an unnamed area, so nothing about "Rasoolpura" in general is presented as the project.
- **AI relevance check.** The fast model sorts every web page, story and plan result into *about this construction*,
  *the same area* or *something else*, with a one-line reason (JSON output, checked against a fixed list). Results
  about something else are folded away.

## Search for any spot

The search bar takes anything people paste: a place or POI name, an address with a house number, coordinates in any
common format (`17.4486, 78.3908`, `78.3908, 17.4486`, `17°26'55"N 78°23'27"E`), a Google plus code from a Google
address (`C9XR+C8 Hyderabad`), or a Google Maps link, including short share links. Coordinates, plus codes and links
go straight to the exact point. Names and addresses are looked up in two free OpenStreetMap geocoders (Nominatim and
Photon); when OpenStreetMap doesn't hold a house or plot number, the search steps down to the street, the area or
the PIN code and says which level it matched.

## What is being built here

The panel answers that first, right under the address: a **verdict** (construction here, nearby, signs only, or
none), each construction at the click with its stretch or name and dates, **Every detail**, and the evidence source
by source. The **Details** tab then gives:
- the **project at the spot**, and how the app found it: a construction site the click falls inside, a building
  mapped as under construction, road works at the click, a named site within 150 m, a RERA project within 300 m,
  or the campus or building at the click. Each answer says how sure it is (identified, likely match, not
  identified);
- **construction details from the web** (for a building project: developer, towers, floors, units, land area,
  status, possession, RERA number; for road works: project, agency, length, lanes, cost, contractor, start,
  completion), read by the AI off the pages that name it. Every value is checked against its page's text before it
  is shown, and links to that page;
- the project's **site plan and documents**: plan pictures that name the project first, TG-RERA registration
  numbers (P024…) found on those pages, and pages grouped by topic and sorted by the AI relevance check;
- where the **approved plans** are kept (TG-RERA, BuildNow, HMDA master plan, Bhu Bharati, IGRS);
- links to leave a note for OpenStreetMap mappers, or map it yourself, when something is missing.

## Click a building

Click any building, for example a tower in an IT park, and you get:
- a **site plan sheet** under the map, drawn by the app from the GIS data mapped there: the building highlighted,
  its campus boundary, the buildings around it with their names and floors, roads, parking, entrances and gates,
  with a north arrow, a scale bar and a title block. Switch between **Satellite** (drawn over Esri World Imagery),
  **Blueprint** and **3D**, and download the sheet as an image. It shows what is mapped in OpenStreetMap, not an
  approved plan, and says so on the sheet. When no building is mapped at the spot, it is drawn around the click;
- a **3D model** of the buildings around it, raised to their mapped height or floors (the tooltip says which, so
  missing floors stand out), with the selected building in green and buildings under construction in orange;
- in the **Building** tab, the building outline from OpenStreetMap, drawn on the map, with its footprint
  area (m² and sq ft), floors, height and address where they are mapped, and the named campus around it; download
  the footprint as **GeoJSON** (QGIS, ArcGIS) or **KML** (Google Earth);
- the **access points** mapped around it (entrances and gates within 200 m), with their coordinates and distance
  from the building;
- a live **web search** for the project's site plan, master plan, floor plans, brochures, approvals (RERA,
  environmental clearance, HMDA) and construction progress, on any website, shown in the Details tab (Tavily;
  works without a key, a free `TAVILY_API_KEY` lifts the rate limit);
- ready-made Google searches (plan PDFs, plan pictures, environmental clearance, TG-RERA, property portals);
- one-click views of the same building in Google Earth 3D, Street View, Apple Maps, Bing aerial, Esri Wayback
  (past satellite pictures, to see the construction year by year), Wikimapia and Mapillary.

The map has **Streets, Satellite, Satellite + labels, Terrain and Dark** styles. Its credit line shows when the map
opens and then folds into an (i) button. Every site, project and road work in the lists has a **Show on map**
button that moves the spot there, and the Satellite tab has a **before/after slider** to wipe between the two
pictures. **About the data** under the search box lists every source, how fresh it is and its licence.

## What a click shows

| Section | Source | How fresh | Key needed |
|---|---|---|---|
| Road works, road closures, lane closures within 1.5 km | TomTom Traffic Incidents API | Live | Free TomTom key |
| Construction mapped within 500 m (buildings, sites, roads, flyovers, metro) | OpenStreetMap via Overpass API | Minutes after volunteers edit | None |
| Satellite pictures (latest vs. about a year ago) and a vegetation / built-up index trend | Copernicus Sentinel-2 (Copernicus Data Space Ecosystem) | New pass about every 5 days | Free Copernicus account |
| TG-RERA registrations (P024…) named on the web pages about the project, plus your own list of registered projects within 1.5 km (`data/rera_projects.csv`, optional) | Tavily web search; your list | Searched the moment you click | None |
| Recent news that mentions the place | GDELT DOC 2.0 API | Indexed within hours | None |
| **Building**: outline, footprint, floors, campus, and a **site plan sheet** with roads, parking, entrances and gates | OpenStreetMap via Overpass API; sheet over Esri World Imagery | Minutes after volunteers edit | None |
| **Plans and documents** for the building: site and floor plans, brochures, approvals, with plan pictures first | Tavily web search | Searched the moment you click | None (a free key lifts the limit) |
| **Approvals**: a live web search for building permissions, layout approvals, RERA, construction and public works named at the place, plus links to the official portals that hold approved plans (TG-RERA, BuildNow, HMDA master plan, Bhu Bharati, IGRS) | Google News search (India edition) | Searched the moment you click | None |
| Address and admin areas | OpenStreetMap Nominatim / Overpass | | None |
| **AI Site Brief**, follow-up questions, AI comparison of the two satellite pictures | Gemini / OpenAI / Claude | | Free Gemini key |

The map also shows **every construction feature in OpenStreetMap across Hyderabad** and **every live TomTom road
work or closure in the city**, so it is useful before you click anything. Above the map, a **city pulse** counts the
road works, closures and planned works active right now, and the panel lists the **busiest stretches of road**
(grouped from the same TomTom feed, so the numbers match the map). Click one to open it.

Approved site plans are not open data anywhere, so the app does not pretend to have them. It draws its own site
plan sheet from what is mapped (and labels it as that), searches the live web for plans, approvals and works at the
place, and links to the official portals where the approved plans are kept.

### The AI in this app

| Task | Model tier | How it is checked |
|---|---|---|
| **AI Site Brief**, streamed as it is written | Fast (Gemini 3.8 Flash, falling back to 3.6 Flash and 3.5 Flash-Lite) | Every figure is looked up in the source data; every point needs a source tag |
| **Relevance check** of every web, news and plan result | Fast, JSON output | Only the verdicts *this*, *area* and *other* are accepted; it only sorts what it is given |
| **Details off web pages** | Fast, JSON output | A value is kept only if its own page's text carries every number and most words |
| **Aerial photo reading**: is construction visible, the stage, the evidence | Thorough (Gemini 4 Argon, then Gemini 3.1 Pro, then the fast models), multimodal, JSON output | Stage and confidence must come from fixed lists; always shown with the photo's capture date from Esri's metadata (for example "taken 25 May 2026 by Vantor (WorldView-3), 31 cm per pixel") |
| **Site intelligence note**: stage and timeline, approvals, effect on the area, conflicts between sources, what to check on site | Thorough, thinking "high" | The same figure and source-tag check as the brief, over every section |
| Questions about a spot; the two satellite pictures compared | Fast | Answers only from the spot's data, with source tags |

A key without access to the thorough models (or past their lower free limits) falls through to the fast models, and
the page names the model that actually answered.

### How the AI is kept honest
- The model only receives the data fetched for the spot, as JSON. No outside knowledge is allowed.
- Every point must end with a source tag: `[TomTom]`, `[OSM]`, `[Sentinel-2]`, `[RERA]`, `[News]` or `[Web]`.
- An **automatic check** under the brief compares every figure in the AI text with the source data and flags any
  figure it cannot find, plus any point without a source tag.
- Empty sources are reported under *Data gaps*. They never count as proof that nothing is there.
- The satellite reading compares the same months a year apart, so monsoon greening is not mistaken for construction,
  and it is labelled as a signal, not a confirmation. The AI picture comparison is labelled as an interpretation.

### What "real time" means here
Only the TomTom feed is minute-by-minute. OpenStreetMap is as current as its mappers, Sentinel-2 passes every few
days (clouds permitting), news is indexed within hours, and the RERA list is as current as you keep it. Every
section in the app shows when it was checked and, where the source says, how old its data is.

---

## 1. Get the free keys (about 15 minutes)

1. **Gemini (GenAI)**: sign in at <https://aistudio.google.com/apikey> and create an API key.
   The free tier is enough for a demo. Google may use free-tier prompts to improve its products. This app only sends
   public data, but never paste client or office data into it.
2. **TomTom (live road works)**: create an account at <https://my.tomtom.com>, open **API & SDK Keys**
   (<https://my.tomtom.com/keys>) and copy **My first API key**. No card is needed. The free plan gives 2,500 traffic-incident requests a month, so the app fetches
   the whole city in one request at most every 5 minutes and answers every click from that copy.
3. **Copernicus (satellite)**: register at <https://dataspace.copernicus.eu>. Then open
   <https://shapps.dataspace.copernicus.eu/dashboard/#/account/settings>, go to **User settings > OAuth clients >
   Create**, and copy the client ID and secret straight away (the secret is shown only once).
4. **Contact email**: any email you read. OpenStreetMap's services ask every app to identify itself.
5. **Tavily (optional)**: sign up at <https://app.tavily.com> for a free key (1,000 credits a month, no card). The
   plans and documents search works without it, but keyless searches are rate-limited.

## 2. Run it on your laptop

```bash
git clone https://github.com/ManojGudla/hyderabad-construction-live.git
cd hyderabad-construction-live
python -m venv .venv
# Windows: .venv\Scripts\activate     Mac/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
copy .streamlit\secrets.toml.example .streamlit\secrets.toml     # Mac/Linux: cp ...
# open .streamlit/secrets.toml and paste your keys
python -m streamlit run app.py
```

The app opens at <http://localhost:8501>. Without keys it still runs: OpenStreetMap, news and RERA work, and the
other sections tell you which key is missing. Run `python -m pytest` for the automatic tests.

Updates are pushed to GitHub, so start every session with `git pull`, then
`python -m pip install -r requirements.txt` (a new version can add libraries). Git refuses to push your own
changes until your copy has the newer ones.

## 3. Put it online for free (Streamlit Community Cloud)

1. The code is already in the GitHub repository `ManojGudla/hyderabad-construction-live`.
   **Never upload `.streamlit/secrets.toml`** (it is in `.gitignore`; push with Git, not the website's upload).
2. Go to <https://share.streamlit.io>, sign in with GitHub and click **Create app**.
3. Choose the repository, branch `main` and main file `app.py`.
4. Open **Advanced settings**, pick Python 3.13 (3.12 also works), and paste the contents of your `secrets.toml`
   into **Secrets**.
5. Click **Deploy**. You get a link like `https://<name>.streamlit.app`. Each push to `main` updates the app; if it
   shows an error after an update, reboot it from **Manage app**.

A shared link can open a spot directly: the address bar updates to `?lat=…&lon=…` when you click.

**Keeping it awake.** Streamlit Community Cloud puts a free app to sleep after 12 hours with no visitors, and the
next visitor has to press "Yes, get this app back up!". The workflow `.github/workflows/keep-awake.yml` opens the
app in a headless browser every 4 hours (a plain web request does not count as a visit) and presses that button if
the app is asleep. Run it by hand from GitHub: **Actions › Keep the app awake › Run workflow**. GitHub pauses
scheduled workflows in a public repository after 60 days with no commits; if that happens, press **Enable workflow**
on the same page.

## 4. Fill your RERA list

Open `data/rera_projects.csv` (Excel or Google Sheets work) and add one row per project from the
[TG-RERA portal](https://rera.telangana.gov.in/):

| Column | Example |
|---|---|
| `rera_number` | the registration number shown on the portal |
| `project_name` | project name |
| `promoter` | builder / promoter |
| `project_type` | Residential, Commercial, Mixed, Plotted |
| `locality` | Kokapet |
| `latitude`, `longitude` | click the site in this app and copy the coordinates shown under the place name |
| `proposed_completion` | date from the portal |
| `status` | as shown on the portal |
| `rera_url` | link to the project page (optional) |
| `checked_on` | the date you checked the portal, e.g. 2026-12-02 |

Rows without a RERA number, name or coordinates inside Hyderabad are skipped. To edit the list without redeploying,
keep it in a Google Sheet, share it as *Anyone with the link can view*, and set
`RERA_CSV_URL = "https://docs.google.com/spreadsheets/d/<sheet id>/export?format=csv"` in the secrets.

## 5. A five-minute demo

1. Open the app. Point out the city pulse numbers, the orange construction areas and the amber/red road works.
2. Click a **yellow road works line** (or an orange area). The toast says "Opening road works on NH44", the map zooms
   in and highlights it, and the panel says at once what is being built there. Press **Every detail**.
3. Read the **AI Site Brief** as it writes itself, then point at the source tags and the automatic check line.
4. Open **Details**: how the construction was identified, the details read off the web (each linked to its page),
   and the results the AI marked as about this construction, with its reasons.
5. Open **Satellite**: drag the before/after slider, then **Read this photo with AI** for the stage of construction
   on the dated aerial photo.
6. Press **Deeper analysis with the thorough AI model** for the site intelligence note.
7. Click **Download site report (PDF)** and open it.
8. Scroll to **Every construction in Hyderabad**: filter the list, click a row, then **Where the city is building**
   for the 3D H3 hexagon view.
9. Open the sidebar (top-left arrow) for the system status and what each AI task does.

## 6. Open it at hyderabad.manowj.com

Streamlit Community Cloud gives an app a `*.streamlit.app` address only; it cannot serve your own domain. So the
`docs/` folder holds a small page that shows the app full screen (Streamlit's supported `?embed=true` way), passes a
shared spot (`?lat=…&lon=…`) on to it, and keeps the address bar in step with the spot that is open. It also has a
loading card for when the app is waking up, a social preview picture for WhatsApp and LinkedIn, and a link to open
the app directly. Host it next to maNOWj GeoIntel on Vercel (nothing in the GeoIntel project changes):

1. In Vercel, **Add New > Project**, import `ManojGudla/hyderabad-construction-live`, set **Root Directory** to
   `docs`, Framework Preset **Other**, and **Deploy**.
2. In that new project, **Settings > Domains > Add Existing** `hyderabad.manowj.com`. If manowj.com's DNS is
   managed by Vercel, the record is added for you; otherwise add the CNAME record Vercel shows (name `hyderabad`,
   a value unique to the project) where the domain's DNS is managed, plus the `_vercel` TXT record if Vercel asks
   to verify the domain. Wait for **Valid Configuration**.
3. Check that `APP` at the top of the script in `docs/index.html` is your app's address on Streamlit Cloud (the
   address also appears in the page's two fallback links).

GitHub Pages works too: **Settings > Pages > Deploy from a branch > main, /docs** (the `CNAME` file is already
there), and a CNAME record `hyderabad` pointing to `manojgudla.github.io`. Inside the app, **Share** links use
hyderabad.manowj.com when the app is opened through it (set `PUBLIC_URL` to change that).

---

## Project layout

```
app.py                     Streamlit page: map, details panel, AI brief, city-wide list
docs/                      The page for hyderabad.manowj.com (embeds the app; Vercel or GitHub Pages)
hcl/explore.py             Every construction in the city as a list, and the H3 hexagon density
hcl/pdfreport.py           The PDF site report (fpdf2, set in Barlow)
hcl/ai/relevance.py        The AI sorting web, news and plan results by whether they are about the construction
hcl/ai/vision.py           The AI reading of the aerial photo (stage of construction), checked against fixed lists
hcl/sources/imagery.py     When and by which satellite the Esri aerial photo was taken (its metadata layers)
hcl/config.py              Hyderabad bounds, search radii, settings
hcl/spot.py                Fetches all sources for one point in parallel
hcl/live.py                Runs those checks and the AI brief in the background, so the page fills in as answers come
hcl/project.py             Names the project at a spot, the construction verdict, TG-RERA numbers on web pages
hcl/model3d.py             The 3D model of the buildings around a spot (pydeck)
hcl/ai/details.py          Construction details the AI reads off web pages, each checked against its page
hcl/layers.py              City-wide map layers, loaded in the background
hcl/sources/               One module per data source (place, osm, building, plans, roadworks, satellite, news, rera, web)
hcl/city.py                City pulse: live counts and the busiest stretches from the TomTom city feed
hcl/siteplan.py            The site plan sheet drawn from OpenStreetMap, over Esri imagery or as a blueprint
hcl/portals.py             Official portals that hold approved site plans, and the maNOWj GeoIntel link
hcl/report.py              The site report as plain text (the PDF's text version)
hcl/locate.py              The search bar: coordinates, plus codes, Google links, names and addresses
hcl/ai/llm.py              Gemini / OpenAI / Claude behind one small interface
hcl/ai/brief.py            Facts for the model, prompts, Q&A, picture comparison, grounding check
hcl/present.py             Formatting and the crosshair / scale bar drawn on satellite pictures
data/rera_projects.csv     Your TG-RERA list
tests/                     Offline tests for every parser, the city pulse, the report and the AI fallback (run: pytest)
```

## Settings (secrets or environment variables)

| Name | Needed for |
|---|---|
| `GEMINI_API_KEY` | AI brief (default provider) |
| `AI_PROVIDER` | `gemini`, `openai` or `anthropic` when you have more than one key |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | other providers |
| `GEMINI_MODEL`, `OPENAI_MODEL`, `ANTHROPIC_MODEL` | model override (defaults: `gemini-3.8-flash` with fallbacks, `gpt-5.4-mini`, `claude-haiku-5-5`) |
| `GEMINI_DEEP_MODEL`, `OPENAI_DEEP_MODEL`, `ANTHROPIC_DEEP_MODEL` | thorough tier override (defaults: `gemini-4-argon`, then `gemini-3.1-pro-preview`, then the fast models; `claude-sonnet-5-5`) |
| `TAVILY_API_KEY` | optional: lifts the rate limit of the plan and project web search |
| `PUBLIC_URL` | optional: the address Share links use (default: hyderabad.manowj.com inside that page, else the address in use) |
| `TOMTOM_API_KEY` | live road works |
| `CDSE_CLIENT_ID`, `CDSE_CLIENT_SECRET` | satellite |
| `CONTACT_EMAIL` | identifies the app to OpenStreetMap services |
| `RERA_CSV_URL` | optional Google Sheet CSV instead of the file in the repo |

## Notes and limits
- Reliability: every part of the page is drawn separately, so if one source or one part fails, it says so in one
  line and the rest of the page carries on. Library versions are pinned, and `tests/test_app.py` runs the whole
  page with sample answers (landing page, a clicked spot while loading and when everything is in, the AI brief and
  the details read off the web).
- Speed: a click shows the address in about a second and fills in each part as its source answers; nothing waits
  for the slowest source. A busy Overpass server is not waited out: after 4 seconds the next server is asked too.
  The AI brief starts once every source is in, or after 12 seconds with the rest marked as not in yet, and
  Gemini is asked to think "low" so the text starts sooner.
- Public OpenStreetMap tile and Overpass servers are for light use. For heavy use, switch to a paid tile and
  Overpass provider.
- TomTom's coverage of road works in India depends on its data partners; an empty result means TomTom reports
  nothing, not that the road is clear.
- Sentinel-2 pixels are 10 m, so it sees large sites, cleared land and new roads, not single houses.
- Licences: OpenStreetMap data is ODbL; Sentinel-2 data is free and open (attribution included); the satellite
  picture on the site plan sheet is Esri World Imagery (credited on the sheet); TomTom and news content stay with
  their owners. Don't copy data from this app into a client's map database.
- The site plan sheet is only as complete as OpenStreetMap is at that spot: unmapped entrances, gates or buildings
  don't appear on it.
- The web search reads Google News search feeds, which are for light use; results are cached for 10 minutes.
- Fonts: Barlow, Barlow Condensed and IBM Plex Mono (SIL Open Font License), bundled in `static/fonts`; the PDF
  uses Barlow and a subset of DejaVu Sans for characters Barlow lacks (licences in `hcl/fonts`).
- The density view groups constructions into Uber H3 hexagons at resolution 8 (about 0.74 km² each), so parts of
  the city compare fairly; its basemap is CARTO's.
- The aerial photo is Esri World Imagery: sharp (about 30 cm in the city) but taken on one day, which the app shows
  from Esri's own metadata. The AI's reading of it describes that day.

Built by Manoj Kumar Gudla. Hyderabad Construction Live is a [maNOWj GeoIntel](https://www.manowj.com) app.
