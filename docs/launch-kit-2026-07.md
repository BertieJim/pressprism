# Press Prism — Launch Kit

*Prepared 2026-07-15. Companion to `growth-proposal-2026-07.md` §5 — that doc says
where and why; this one is the ammunition: who the customer is, and copy ready to
paste into every channel. All examples below are real, pulled from the live DB on
2026-07-15 (event #2165, "US plan to seize Iran uranium": 93 countries, tone split
95 negative / 31 neutral / 5 positive).*

**The one framing rule** (from the proposal's HN launch-history research): sell the
*instrument and the dataset*, never "unbiased news" or "fighting misinformation."
Banned words in every post below: unbiased, bias, misinformation, AI-powered.

---

## 1. Who the customer is

Not "people who read news." Four specific groups, in order of conversion likelihood:

| Segment | Who they are | Where they live | What converts them | First asset to show them |
|---|---|---|---|---|
| **Geopolitics & OSINT hobbyists** | Follow conflicts and diplomacy as a hobby; already compare sources by hand | HN, r/geopolitics, r/anime_titties, r/CredibleDefense, Bluesky OSINT packs, lobste.rs | "One story, 93 countries, side by side" — the thing they do manually, automated | The event map + a divergence screenshot pack |
| **Expats & diaspora** | Live in country A, care about country B; suspicious of both countries' coverage | Country subreddits (r/korea, r/brasil, r/india…), expat forums | "See what your home papers say vs. where you live" — deeply personal | Their country page (`/country/XX` now has shareable SEO titles) |
| **Data journalists & researchers** | Need cross-national media data; currently wrestle GDELT | Data Is Plural, Nightingale/DVS, Nieman Lab, IJNet, j-school Slacks | A citable dataset + a finding they can build a story on | The open daily CSV teaser + one finding |
| **Educators** (slow burn) | Teach media literacy / IR; want lesson material | AllSides-for-schools audience, .edu | Free educator access + a ready lesson plan | "Compare two countries' front pages" exercise |

The paying customer at $49/yr comes almost entirely from segments 1–3: they are the
ones who hit the 7-day wall and want the archive ("what did Japan obsess over in
June?"). Segment 2 is the largest but converts slower — they anchor the free tier
and word-of-mouth.

## 2. Trust — what earns it (mostly already built)

Trust for a data instrument ≠ trust for a news brand. It comes from **showing your
work**, and most of it is already on the site — the job is to *point at it* in
every post:

- ✅ **Every headline links to its source outlet** — nothing is asserted, everything is checkable.
- ✅ **The about page explains the method** (Collect → Understand → Compare) in plain language.
- ✅ **Freshness is visible** (20-minute refresh, "updated N min ago") — a live instrument, not a curated blog.
- ✅ **Honest limitations, stated proudly** (see the HN comment below): ~1–2 outlets per country, archive starts mid-June 2026, tone scores are model judgments. Admitting these is what separates an instrument from a purity crusade — and HN rewards it.
- ⬜ **Open daily dataset** (Phase 3): a public country × event × tone CSV on GitHub makes Press Prism *citable* — the strongest trust asset available to an indie project. Pitch it to Data Is Plural (below).
- ⬜ **Engineering war stories as blog posts** (the Cloudflare TLS-fingerprint relay, scraping 180 outlets, SQLite at 270k rows): builders trust builders. Each is a non-launch HN/lobste.rs shot.
- ⬜ **Self-labeled Bluesky bot** ("automated account, method linked") — transparency as branding.

## 3. Ready-to-fire copy

### 3a. Show HN (the main event — Tue–Thu, 9:00–12:00 ET)

**Title (pick one):**

> Show HN: I scrape 100+ countries' front pages every 20 minutes and compare them
>
> Show HN: A live map of what every country's newspapers are cheering and scowling at

**URL:** `https://pressprism.com`

**Maker comment (post immediately after submitting):**

> I got curious whether the news I was reading was the news, or just my country's
> version of it. So I built a scraper that pulls the front pages of ~180 mainstream
> outlets across 160 countries every 20 minutes, translates every headline to
> English, and scores tone and framing so the same story can be laid side by side.
>
> Last week the US–Iran strikes were covered in 93 of those countries. 95% of them
> framed it negatively — but Kazakhstan's papers covered it as a *currency story*
> (the tenge strengthened on Trump's statement), and Israel's ran "I danced and
> sang." Same event, completely different realities. That's the thing I wanted to
> make visible.
>
> Tech: Python + FastAPI + SQLite (~270k analyzed headlines and counting), an LLM
> pipeline for translation/tone/entities, and a residential-IP relay I had to build
> after several outlets' CDNs started blocking my server's datacenter IP — happy to
> go into the TLS-fingerprinting rabbit hole in the comments.
>
> Honest limitations: it's 1–2 mainstream outlets per country, so "what Germany's
> media says" really means "what Der Spiegel and friends say"; the archive only
> goes back to mid-June 2026; and tone scores are model judgments — I publish them
> so you can check them against the source links, not so you take them on faith.
>
> Everything is free right now. Ask me anything.

*If it stalls under ~10 points in the first hour, email hn@ycombinator.com and ask
for a second-chance pool slot — routinely granted.*

### 3b. r/InternetIsBeautiful (same week — MUST go out while free & no-signup)

**Title:**

> A live map showing what every country's newspapers are cheering and scowling at right now, updated every 20 minutes

**Comment:** one paragraph, the Kazakhstan example, link to the method on /about.

### 3c. Product Hunt (same day as Show HN)

- **Name:** Press Prism
- **Tagline:** *The same news, refracted through every nation's newsroom*
- **Description:** Live front pages from ~180 outlets in 160 countries, collected
  every 20 minutes — every headline translated to English, tone-scored, and laid
  side by side so you can see how differently the same story reads in Tehran,
  Tokyo, and Toronto.
- **First comment:** condensed version of the HN maker comment (keep the Kazakhstan
  example and the limitations paragraph — they read as confidence).

### 3d. Bluesky (start now, before launch — the OSINT community lives here)

**Pinned intro post:**

> I scrape the front pages of 160 countries' newspapers every 20 minutes,
> translate them, and compare how they cover the same story. Live map:
> pressprism.com
>
> This account posts the most divergent story of the day. Automated + hand-checked;
> method: pressprism.com/about

**Daily divergence template (manual now, bot later):**

> 📰 Most divergent story today: {event title}
> Covered in {N} countries: {X} negative, {Y} neutral, {Z} positive.
> The outliers: {country} framed it as {angle}.
> {screenshot of the event's country spread}
> pressprism.com

*Ask 2–3 OSINT starter-pack curators for inclusion after ~2 weeks of consistent posting.*

### 3e. Email pitches (Phase 3 — send launch week, they have long lead times)

**Data Is Plural** (jsvine@gmail.com — the dataset newsletter every data journalist reads):

> Subject: Dataset: how 160 countries' front pages covered the same stories
>
> Hi Jeremy — I run Press Prism (pressprism.com), which scrapes ~180 mainstream
> outlets across 160 countries every 20 minutes and translates + tone-scores every
> headline. I've started publishing a free daily CSV: country × story × tone, one
> row per (country, event) pair. Example finding: the July US–Iran strikes were
> covered in 93 countries — 95% negatively, but Kazakhstan's press covered them as
> a currency story. Data + docs: {GitHub link}. Happy to answer anything.

**IJNet** (ijnet.org/en/pitch-to-ijnet — they explicitly solicit tools and pay $200):

> Pitch: "A free tool that shows journalists how 160 countries' front pages are
> covering any story right now" — 400 words on using Press Prism for
> international-angle research, with the method and its limits stated plainly.

**Nieman Lab / FlowingData:** pitch a *finding*, not the product. Lead candidate:
"We measured which countries' front pages ignored {major event} entirely" or the
divergence chart of the week. FlowingData = one short personal email to Nathan Yau
with a single arresting graphic attached.

### 3f. Reddit [OC] formulas (per major news event, ongoing)

- r/dataisbeautiful: `[OC] How {N} countries' front pages covered {event}, by tone`
  (US-politics topics only on Thursdays ET; source + tool in a top comment, plain
  descriptive title, no editorializing).
- r/MapPorn: `Tone of newspaper coverage of {event}, by country` (map screenshot).
- Country subreddits during their national moments: "Here's how {M} other countries'
  papers covered {your event}" — the diaspora hook.

## 4. The calendar

| When | What | Gate |
|---|---|---|
| **This week (by Fri Jul 17)** | Owner: Cloudflare AI-crawler unblock + Crawler Hints; deploy the SEO layer + billing; Stripe webhook + test-mode checkout; submit sitemap to GSC + Bing WMT | deploy is the gate for everything |
| **This week** | Start the Bluesky account (3d) — trust needs a visible track record before launch day | none |
| **Before launch** | Scraper watchdog + external freshness probe (proposal §6) — a frozen map on launch day is fatal | code, ~half day |
| **Tue Jul 21, 9:00–12:00 ET** | Show HN (3a) + Product Hunt (3c) same morning; be present in comments all day | all of the above |
| **Wed–Thu Jul 22–23** | r/InternetIsBeautiful (3b) while momentum is visible; free directories (Uneed, Peerlist, Microlaunch, Fazier, Indie Hackers) | still free, no signup |
| **Launch week** | Send Data Is Plural + IJNet + FlowingData pitches (3e) | open dataset CSV published |
| **Weeks 2–6, ~2–4 h/wk** | Event screenshot packs (3f) on every major news moment; daily Bluesky divergence post; first engineering blog post | none |
| **After the spike settles** | Flip `PAYWALL_ENABLED=1`, founding-member $39–49/yr, grandfathered | launch traffic captured |

**The loop that compounds:** every major world event → one screenshot pack + one
[OC] chart + one Bluesky thread → each links to the event page (which now has real
SEO heads) → search + AI crawlers index it → the archive gets deeper and the paid
tier more valuable. Distribution is not a launch; it's this loop, run weekly.
