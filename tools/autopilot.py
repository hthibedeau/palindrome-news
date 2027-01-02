#!/usr/bin/env python3
"""Autopilot: the code runs the page, not Claude (Hannah, Tue Oct 27, 2026: "I dont want to rely on claude to run my
site. I want the code to do it" and "everything that we have built should be put into the code").

Called by tools/autoupdate.py every 10 minutes on GitHub Actions. Adds to live/auto.json:

  auto    The two biggest stories right now, built with no one at the keyboard: ranked by tools/lead_check.py (National
          Newswatch order, CBC's front page, how many newsrooms carry it). For each: the newest report's own headline
          and summary, credited and linked; "First reported by"; the newest photo with its own caption and credit;
          every newsroom carrying it, newest first. "Breaking" for an hour after the newest report, then "Developing".
          takeover = true when the hand-written top story has had no development for TAKEOVER_HOURS: the page then
          shows the auto top story in its place, so the top of the page is never stale.
  clips   New uploads (last 36 hours) from the networks' official YouTube channels, checked against the channel's own
          name on YouTube, Canadian and U.S. networks first. The page adds them to Watch with a "New" badge.
  ledes   "What America's newsrooms are leading with": the top story in each U.S. newsroom's top-stories feed, with
          its own headline, picture and time.

Nothing is written or guessed: every headline, summary, caption, time and picture is the outlet's own, credited.
"""
import hashlib
import html as _h
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wire_scan as w  # noqa: E402
import photo_scan as ps  # noqa: E402

TAKEOVER_HOURS = 3      # hand-written top story with nothing new for this long gives way to the auto top story
BREAKING_MIN = 60       # newest report within this many minutes: "Breaking"; otherwise "Developing"
CANADIAN_WEIGHT = 8    # a Canadian story's edge over a story from abroad of the same size
MIN_OUTLETS = 3         # an auto story needs at least this many INDEPENDENT newsrooms (wire copies count once)
BREAKING_INDEPENDENT = 4  # "Breaking" also needs at least this many independent newsrooms
SIX_SOURCES = 6          # the house standard (six independent newsrooms); see canada_leads()
CANDIDATES = 8          # top-story candidates built each run; the two shown are picked by pick_by_canada()
# A third top story (Hannah, Fri Oct 30, 2026: "the Canada EU story should be up in the top along with the two current
# breaking news stories. It is okay to have three as well ... not just for today, but other days as well"). The top of
# the page holds two stories, and a third when one more is big enough on its own: see third_worthy().
TOP_MAX = 3
THIRD_FRESH_HOURS = 3   # the third story needs a report this recent ...
THIRD_WEIGHT = 0.6      # ... and either a live event, Breaking-level coverage, or this share of the second story's weight
MIN_THEME_OUTLETS = 2   # a running event Hannah named (lead_check.THEMES, e.g. the Canada-EU summit): two newsrooms
# Stories Hannah is working on, kept at the top of the page until the time given (Eastern), whatever the ranking says,
# as long as there is reporting on them (Hannah, Fri Oct 30, 2026: "I was working on the EU story and I can't see it
# now"). Key: a running event's name in lead_check.THEMES. Add one to keep a story up; it lets go by itself.
KEEP_TOP = {}  # e.g. {"Canada and the EU": "2026-10-30T23:59:00-04:00"}; normally empty: top_rule() decides
# THE RULE FOR THE TOP OF THE PAGE (Hannah, Fri Oct 30, 2026: "If it's Canadian and it's breaking, it should be on the
# top. If it's big international that is landing on every page, it should be the top news story. There has to be a
# rule in the code for what makes it the top news story.") One place, in order; see top_rule(). It gathers the rules
# built over the week (Canadian ties first, Oct 28; a Breaking U.S. election story can go in the top two, Oct 28;
# the newest development on top, Oct 29; live events, Oct 29-30; a third story, Oct 30).
BIG_WORLD_INDEPENDENT = 7   # "big international": at least this many independent newsrooms ...
BIG_WORLD_CARRIERS = 15     # ... carried by at least this many newsrooms in all (it is on every front page) ...
BIG_WORLD_FRESH_HOURS = 2   # ... with a report this recent
CANADIAN_FRESH_HOURS = 6    # a Canadian story still developing: a report this recent
TOP_RULES = [  # (number, name) shown in live/auto.json "considered", so it is always clear why a story is where it is
    (0, "Today is the day of a major scheduled event (election day, budget day): it leads all day, with its Canadian angle"),
    (0.5, "Leading other newsrooms' front pages (Canadian ones among them): the story everyone is leading with"),
    (1, "Canadian and breaking"),
    (1.5, "Canadian, leading the most Canadian front pages: the story Canada's newsrooms are leading with"),
    (1.8, "Big Canadian exclusive: a major newsroom's interview or scoop, shown as Exclusive with the newsroom credited; ahead of any story from abroad"),
    (2, "Big international story, on every front page"),
    (3, "Breaking news from abroad that Canadian newsrooms are carrying"),
    (5, "Breaking U.S. election story (with its Canadian angle)"),
    (6, "Canadian, with a live event coming up"),
    (7, "Canadian, still developing"),
    (7.5, "Canadian and breaking, but one region's story: after national Canadian news"),
    (8, "From abroad, tied to Canada"),
    (8.5, "Canadian, but one region's story: on no front page or most-read list, under six newsrooms"),
    (9, "Canadian, older"),
    (10, "No Canadian tie"),
]
# Rule 3 (Hannah, Sat Oct 31, 2026: "why is the Trump lawsuit not at the top? It's the latest breaking news"): a story
# from abroad, just reported (newest report under BREAKING_ABROAD_MINUTES) by BREAKING_INDEPENDENT_ABROAD newsrooms or
# more on their own, with Canadian newsrooms among those carrying it. It leads while it is fresh, then drops back.
CANADIAN_OUTLET = re.compile(r"^(CBC|CTV|Global News|Toronto Star|The Star|National Post|Financial Post|The Canadian Press|CP24|CityNews|BNN|"
                             r"The Globe|Ottawa Citizen|Montreal Gazette|Vancouver Sun|Calgary Herald|Edmonton Journal|Toronto Sun|Winnipeg Free Press|"
                             r"Times Colonist|The Hub|iPolitics|Maclean|Canada's National Observer|The Logic|Radio-Canada|La Presse)", re.I)
BREAKING_ABROAD_MINUTES = 60
BREAKING_INDEPENDENT_ABROAD = 3
# A big story from abroad leads for at least BIG_ABROAD_HOURS from the moment it broke, even when no new report has
# come in (Hannah, Sat Oct 31, 2026: "news from abroad, if it's big, can lead for at least an hour or two. If it's big
# news and the public is learning something important from it, including Canadians"). Big: the news judgment calls it
# national (it matters to many people and newsrooms across the country carry it), with BIG_ABROAD_INDEPENDENT
# newsrooms reporting it on their own.
BIG_ABROAD_HOURS = 2
BIG_ABROAD_INDEPENDENT = 3
# BIG CANADIAN EXCLUSIVES (Hannah, Fri Oct 30, 2026, on Politico's Carney interview: "how do we ensure in the code that
# big news like that ends up in breaking"). One newsroom's own interview or scoop is not Breaking (several newsrooms
# reporting on their own: Hannah, Oct 29), so it goes at the top labelled "Exclusive", credited to the newsroom that
# has it, until others report it (then it is an ordinary story) or SCOOP_HOURS pass. It qualifies when all of these hold:
#   - a major newsroom (SCOOP_OUTLETS) has it, published in the last SCOOP_HOURS;
#   - it is an interview or a scoop (SCOOP_SIGNAL, in the headline, the address or the summary);
#   - it is about someone at the top of Canadian public life (SCOOP_WHO) or the Canada-U.S. relationship.
SCOOP_HOURS = 8
SCOOP_OUTLETS = {"Politico", "CBC News", "CTV News", "Global News", "Toronto Star", "National Post", "The Canadian Press", "Reuters",
                 "Associated Press", "Bloomberg", "BNN Bloomberg", "The New York Times", "The Wall Street Journal", "The Washington Post",
                 "Axios", "BBC News", "Financial Times", "The Hill", "Radio-Canada", "La Presse", "Maclean's", "The Logic"}
SCOOP_SIGNAL = re.compile(r"\b(exclusive|interview|interviewed|told (?:POLITICO|CBC|CTV|Global|the Star|Reuters|Bloomberg|The Canadian Press)|"
                          r"tells (?:POLITICO|CBC|CTV|Global|the Star|Reuters|Bloomberg)|in an interview|sources say|sources tell|"
                          r"documents (?:show|obtained|reveal)|obtained by|has learned|learned that|first reported)\b", re.I)
# Headlines that end ": sources" or ": source", "CBC has confirmed", "according to sources" (Hannah, Wed Nov 11, 2026:
# CTV's "Carney government actively involved in talks leading to Stellantis plant sale: sources" was not seen as a scoop)
# (Dec 31, 2026: "the Workers Compensation Board has confirmed" is an announcement, not a scoop: the newsroom must be the one confirming)
SCOOP_SIGNAL_MORE = re.compile(r":\s*sources?\b|\bsources?\s+(?:say|says|said|tell|tells|told|confirm|confirms)\b|\baccording to (?:a |two |three |four |several |multiple |senior |government |federal )*(?:sources?|officials?)\b|"
                               r"\b(?:CBC(?: News)?|CTV(?: News)?|Global News|the Star|POLITICO|Reuters|Bloomberg|The Canadian Press|Radio-Canada|La Presse) (?:has|have) confirmed\b|\bconfirmed to (?:CBC|CTV|Global|the Star|POLITICO|The Canadian Press|Reuters)\b|\bobtained by\b|\bscoop\b", re.I)


def is_scoop_text(text):
    return bool(SCOOP_SIGNAL.search(text) or SCOOP_SIGNAL_MORE.search(text))


SCOOP_WHO = re.compile(r"\b(Carney government|federal government|Liberal government|cabinet|Carney|prime minister|Poilievre|Freeland|Anand|Champagne|LeBlanc|Joly|McGuinty|Hoekstra|"
                       r"Danielle Smith|Doug Ford|David Eby|Eby|Legault|Plamondon|Wab Kinew|Houston|premiers?)\b", re.I)
SCOOP_CANUS = re.compile(r"\b(Canada|Canadian|Ottawa)\b.*\b(Trump|U\.?S\.?|Washington|tariffs?|trade deal|CUSMA|USMCA)\b|"
                         r"\b(Trump|U\.?S\.?|Washington|tariffs?|trade deal|CUSMA|USMCA)\b.*\b(Canada|Canadian|Ottawa)\b", re.I)
# feeds whose items carry the article's own summary and picture, for newsrooms whose pages refuse automated reading
RICH_FEEDS = ["https://rss.politico.com/canada.xml", "https://rss.politico.com/politics-news.xml", "https://rss.politico.com/congress.xml"]
CLIP_HOURS = 36
WEAK = set("""here's here’s what what's why how who when watch live breaking update updates opinion analysis says said new
canada canadian canadians ottawa u.s us america american trump carney the a this that it's state states department
president minister government police city court federal provincial premier mayor report reports""".split())
SPORT = re.compile(r"football|basketball|baseball|soccer|hockey|\bNHL\b|\bNFL\b|\bNBA\b|\bMLB\b|\bMLS\b|\bCFL\b|\bNCAA\b|\bPWHL\b|\bWNBA\b|"
                   r"World Series|Stanley Cup|Grey Cup|Blue Jays|Maple Leafs|Raptors|quarterback|"
                   # Canadian teams by their full names, and coaching news (Hannah, Wed Nov 11, 2026: the Edmonton Elks' new head coach was a clock's story)
                   r"(?:Edmonton|Calgary|Saskatchewan|Winnipeg|Hamilton|Toronto|Montreal|Ottawa|B\.?C\.?|Vancouver) (?:Elks|Stampeders|Roughriders|Blue Bombers|Tiger-Cats|Argonauts|Argos|Alouettes|Redblacks|Lions|Oilers|Flames|Jets|Senators|Canadiens|Canucks|Whitecaps|Wolfpack|Rogue|Victoire|Fleet|Frost|Charge|Sceptres)\b|"
                   # games and leagues that got through (Sat Jan 2, 2027: an SEC game, the World Juniors and the Premier League)
                   r"\bWorld Juniors?\b|World Junior (?:Hockey )?Championship|\bIIHF\b|\bPremier League\b|\bMan(?:chester)? (?:United|City)\b|\bHeisman\b|\bNFL Draft\b|"
                   r"\bSEC (?:heavyweights|matchup|game|rivals?|title)\b|early season matchup|\b(?:gold|bronze)[- ]medal game\b|\bpower-play\b|\bquarter-?finals?\b|\bsemi-?finals?\b|\bRose Bowl\b(?! Game cancel)|\bUFC\b|\bGrand Slam\b|"
                   r"\bhead coach\b|\bgeneral manager\b.*\b(?:team|club|franchise)\b|"
                   # game stories that name no sport (Hannah, Sat Oct 31, 2026: "Cabana's long TD run, Kelly's 3 FGs" reached the top)
                   r"\bTDs?\b|touchdowns?|\bFGs?\b|field goals?|rushing yards|\binnings?\b|home runs?|hat trick|power play|"
                   r"\b(?:semifinal|quarterfinal|playoff|bowl) (?:game|win|loss)|\bwins? (?:\d+-\d+|in overtime)|\b\d+-\d+ (?:win|loss|victory)|/sports?/", re.I)
FRENCH_TEXT = re.compile(r"\b(les|des|une|pour|avec|dans|sur|qui|est|au|aux|du)\b.*\b(les|des|une|pour|avec|dans|sur|qui|est|au|aux|du)\b", re.I)
PARTY = set("liberal liberals conservative conservatives ndp bloc green greens party parties caucus".split())
VIDEO = re.compile(r"/videos?/|/player/|/watch|^Watch:|^WATCH:|^Video:", re.I)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# Official YouTube channels: (network as shown on Palindrome, address, region). The channel's own name on its page
# must match OFFICIAL in tools/network_youtube.py, or the channel is skipped (protects against a wrong address).
CHANNELS = [
    ("CBC News", "@CBCNews", "ca"), ("CTV News", "@CTVNews", "ca"), ("Global News", "@globalnews", "ca"),
    ("CityNews", "@CityNews", "ca"), ("CP24", "@CP24", "ca"), ("CPAC", "@CPAC", "ca"), ("APTN News", "@APTNNews", "ca"),
    ("CBS News", "@CBSNews", "us"), ("NBC News", "@NBCNews", "us"), ("ABC News", "@ABCNews", "us"),
    ("PBS NewsHour", "@PBSNewsHour", "us"), ("CNN", "channel/UCupvZG-5ko_eiXAupbDfxWw", "us"), ("Fox News", "@FoxNews", "us"),
    ("CNBC", "@CNBCtelevision", "us"), ("C-SPAN", "@cspan", "us"), ("Associated Press", "@AssociatedPress", "us"),
    ("Bloomberg", "channel/UCIALMKvObZNtJ6AmdCLP7Lg", "us"),
    ("BBC News", "@BBCNews", "world"), ("Reuters", "@Reuters", "world"), ("Sky News", "@SkyNews", "world"),
    ("DW News", "@dwnews", "world"), ("Al Jazeera", "@aljazeeraenglish", "world"),
]
CLIPS_PER_NET = 2
SKIP_CLIP = re.compile(r"#shorts|\blive\b.*\b24/7\b|lottery|horoscope|\bNFL\b|\bNBA\b|\bNHL\b|\bMLB\b|highlights|recipe|full game", re.I)

US_FEEDS = [
    ("CBS News", "https://www.cbsnews.com/latest/rss/main"),
    ("ABC News", "https://abcnews.go.com/abcnews/topstories"),
    ("NBC News", "https://feeds.nbcnews.com/nbcnews/public/news"),
    ("PBS News", "https://www.pbs.org/newshour/feeds/rss/headlines"),
    ("Fox News", "https://moxie.foxnews.com/google-publisher/latest.xml"),
    ("NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("The Hill", "https://thehill.com/homenews/feed/"),
    ("Politico", "https://rss.politico.com/politics-news.xml"),
]


def curl(url, timeout=25):
    r = subprocess.run(["curl", "-sL", "-m", str(timeout), "-A", UA, "-H", "Accept-Language: en-CA,en;q=0.9", "--", url], capture_output=True)
    return r.stdout.decode("utf-8", "ignore") if r.returncode == 0 else ""


def clean(s):
    return " ".join(_h.unescape(s or "").split())


# Same owner counts as one newsroom (house rule 1); identical wire headlines count once too.
OWNERS = {"CTV News": "Bell", "CP24": "Bell", "BNN Bloomberg": "Bell", "CityNews": "Rogers", "Global News": "Corus",
          "National Post": "Postmedia", "Toronto Sun": "Postmedia", "Ottawa Citizen": "Postmedia", "Calgary Herald": "Postmedia",
          "Edmonton Journal": "Postmedia", "Vancouver Sun": "Postmedia", "The Province": "Postmedia", "Financial Post": "Postmedia",
          "Toronto Star": "Torstar", "Times Colonist": "Glacier", "Winnipeg Free Press": "FP", "The Canadian Press": "CP",
          "Canada's National Observer": "Observer", "Canada’s National Observer": "Observer", "National Observer": "Observer",
          "CTV": "Bell", "Bell Media": "Bell", "iHeartRadio": "Bell", "CityTV": "Rogers", "680 NEWS": "Rogers", "Sportsnet": "Rogers",
          "Global ": "Corus", "Montreal Gazette": "Postmedia", "Leader-Post": "Postmedia", "StarPhoenix": "Postmedia",
          "Windsor Star": "Postmedia", "London Free Press": "Postmedia", "Hamilton Spectator": "Torstar", "Waterloo Region Record": "Torstar",
          "Medicine Hat News": "Alta Newspaper", "Lethbridge Herald": "Alta Newspaper", "CKOM": "Rawlco", "CJME": "Rawlco", "paNOW": "Rawlco",
          "CBC": "CBC", "Radio-Canada": "CBC"}
INFO_CACHE = {}


def owner(outlet):
    o = re.sub(r" \(.*\)$", "", outlet)
    for k, v in OWNERS.items():
        if o.startswith(k):
            return v
    return o


def _words(t):
    return set(re.findall(r"[a-z0-9]+", t.lower().replace("’", "'"))) - {"the", "a", "an", "s", "of", "to", "in", "on", "as", "and", "for"}


def same_report(t1, t2):
    """Two headlines that are the same wire report republished (punctuation, curly quotes or a word or two changed)."""
    if re.sub(r"\W", "", t1.lower()) == re.sub(r"\W", "", t2.lower()):
        return True
    a, b = _words(t1), _words(t2)
    if not (a and b):
        return False
    # short headlines on the same news share most of their words even when written separately ("Star Trek actor
    # Patrick Stewart dead at 86" at CBC, "Patrick Stewart, 'Star Trek: The Next Generation' actor, dead at 86" at
    # Global): they must match almost exactly to count as one report
    need = 0.9 if min(len(a), len(b)) < 9 else 0.75
    return len(a & b) / len(a | b) >= need


WIRE_NAMES = {"The Canadian Press", "The Associated Press", "Reuters", "AFP", "Bloomberg News"}

# SUBSCRIPTION PAGES GO LATER (Hannah, Mon Nov 9, 2026: "If you have to subscribe to the page, put it later"; first said
# for The Globe and Mail; then "Change to hard paywalls"). A report behind a hard paywall (no free articles: subscribe
# to read) is never the headline's link or the first report under a story when a free one exists: free reports first,
# hard-paywall reports after them, still one tap away for subscribers. Metered sites that give some free articles (the
# Toronto Star, Postmedia papers, The New York Times, The Washington Post) are treated as free.
PAYWALL = re.compile(r"(?:^|//|\.)(theglobeandmail\.com|thelogic\.co|hilltimes\.com|wsj\.com|ft\.com|economist\.com|"
                     r"bloomberg\.com|barrons\.com|theathletic\.com|thetimes\.co\.uk|thetimes\.com|politico\.com/pro|ipolitics\.ca)(?:/|$)", re.I)


def paywalled(url):
    return bool(PAYWALL.search(url or ""))


def free_first(rows, url_of=lambda r: r[3]):
    """The same list, free reports first, subscription reports after (each keeping its order)."""
    return [r for r in rows if not paywalled(url_of(r))] + [r for r in rows if paywalled(url_of(r))]
# primary sources: the people and institutions themselves, not a newsroom's account of them
PRIMARY = re.compile(r"https?://(?:[\w-]+\.)*(?:pm\.gc\.ca|canada\.ca|gc\.ca|parl\.ca|ourcommons\.ca|sencanada\.ca|bankofcanada\.ca|"
                     r"elections\.ca|ontario\.ca|alberta\.ca|quebec\.ca|gov\.[a-z]{2}\.ca|gnb\.ca|novascotia\.ca|gov\.nl\.ca|"
                     r"princeedwardisland\.ca|manitoba\.ca|saskatchewan\.ca|yukon\.ca|gov\.nu\.ca|toronto\.ca|montreal\.ca|"
                     r"whitehouse\.gov|state\.gov|[a-z]+\.gov|europa\.eu|consilium\.europa\.eu|gov\.uk|un\.org|nato\.int|"
                     r"newswire\.ca|elysee\.fr|bundesregierung\.de)(?:/|$)", re.I)
PRIMARY_NAME = re.compile(r"Prime Minister|Government of|Office of|White House|European Commission|European Council|Bank of Canada|"
                          r"House of Commons|Elections |City of |Ministry|Department of", re.I)


def is_primary(r):
    return bool(PRIMARY.search(r[3]) or PRIMARY_NAME.search(r[1]))


def norm_url(u):
    """An article link without tracking codes, #fragment, trailing slash or www/amp: the same article is one link."""
    u = (u or "").split("#")[0]
    base, _, q = u.partition("?")
    keep = [p_ for p_ in q.split("&") if p_ and re.match(r"(?:id|p|story|article|v)=", p_)]
    base = re.sub(r"^https?://(?:www\.|amp\.|m\.)?", "https://", base).rstrip("/")
    return base + ("?" + "&".join(keep) if keep else "")


def report_groups(reps):
    """The reports grouped by who really wrote them (Hannah, Wed Oct 28 and Thu Oct 29, 2026: one Canadian Press story
    run by the Times Colonist, CKOM, the Toronto Star and Global News under different headlines is ONE report; CTV News,
    CP24 and BNN Bloomberg running CTV's page is ONE report). Two reports are the same when they have the same source
    (the wire named in the page's byline, else the owner: Bell, Postmedia, Corus ...), the same headline, or the same
    opening sentence. Returns a list of groups (lists of reps), in the order of their first report."""
    seen_u, uniq = set(), []
    for r in reps:  # the same article twice (tracking codes): once
        k_ = norm_url(r[3])
        if k_ not in seen_u:
            seen_u.add(k_); uniq.append(r)
    reps = uniq
    n = len(reps)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    src = [source_of(r) for r in reps]
    # a wire's reporter under a newsroom's name (Global News ran David Baxter's Canadian Press story with only his name)
    wire_people = {}
    for r, sr in zip(reps, src):
        if sr in WIRE_NAMES:
            for nm in (INFO_CACHE.get(r[3]) or {}).get("people", []):
                wire_people[nm] = sr
    for i, r in enumerate(reps):
        if src[i] not in WIRE_NAMES and not is_primary(r):
            hit = [wire_people[nm] for nm in (INFO_CACHE.get(r[3]) or {}).get("people", []) if nm in wire_people]
            if hit:
                src[i] = hit[0]
                (INFO_CACHE.setdefault(r[3], {}))["wire"] = hit[0]
    desc = [_words((INFO_CACHE.get(r[3]) or {}).get("desc", "")) for r in reps]
    for i in range(n):
        for j in range(i + 1, n):
            same = src[i] == src[j] or same_report(reps[i][2], reps[j][2])
            if not same and len(desc[i]) >= 8 and len(desc[j]) >= 8:
                same = len(desc[i] & desc[j]) / len(desc[i] | desc[j]) >= 0.6  # the same opening sentence: one report
            if same:
                parent[find(j)] = find(i)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(reps[i])
    # Hannah, Thu Oct 29, 2026: of the repeats, the one posted first leads ("take the one that was posted first"),
    # and a primary source (the Prime Minister's site, a government, the EU) comes first in the list.
    out = [sorted(g, key=lambda r: r[0]) for g in groups.values()]
    # Hannah, Mon Nov 2, 2026: "Top news should overtake an old press release from the department." A primary source
    # leads only while it is news: within 12 hours of the newest news report. An older release takes its place by time.
    news_t = [r[0] for r in reps if not is_primary(r)]
    newest_news = max(news_t) if news_t else None

    def leads_as_primary(g):
        prim = [r[0] for r in g if is_primary(r)]
        return bool(prim) and (newest_news is None or (newest_news - max(prim)).total_seconds() <= 12 * 3600)
    out.sort(key=lambda g: (not leads_as_primary(g), -max(r[0] for r in g).timestamp()))
    for g in out:
        g.sort(key=lambda r: (not is_primary(r), paywalled(r[3]), r[0]))  # a free copy leads its group
    out.sort(key=lambda g: all(paywalled(r[3]) for r in g))  # subscription-only reports after the free ones (stable)
    return out


def dedupe_reports(reports):
    """A list of report dicts ({outlet, title, url, iso, ...}) with repeats folded into the first-posted one ("copies"),
    primary sources first."""
    tup = [(datetime.fromisoformat(r["iso"]), r["outlet"], r["title"], r["url"], r) for r in reports if r.get("iso")]
    if len(tup) < 2:
        return reports
    out = []
    for g in report_groups(tup):
        d = dict(g[0][4])
        d["primary"] = is_primary(g[0])
        if len(g) > 1:
            d["copies"] = [{"outlet": x[1], "url": x[3]} for x in g[1:]]
        out.append(d)
    return out


def independent(reps):
    """How many independent reports: wire copies and same-owner outlets count once (report_groups)."""
    return len(report_groups(list(reps)))


WIRE_NAME = [("The Canadian Press", re.compile(r"\bThe Canadian Press\b|\bCanadian Press\b|La Presse Canadienne")),
             ("The Associated Press", re.compile(r"\bAssociated Press\b|\bThe AP\b")),
             ("Reuters", re.compile(r"\bReuters\b")), ("AFP", re.compile(r"\bAgence France-Presse\b|\bAFP\b")),
             ("Bloomberg News", re.compile(r"\bBloomberg News\b"))]


OWN_STAFF = re.compile(r"\b(?:[A-Z][\w.]+\.(?:ca|com) )?(?:journalist|reporter|correspondent|producer|anchor|staff writer|bureau chief|editor)\b", re.I)


def people_of_page(x):
    """The names in the page's author fields ("David Baxter, The Canadian Press" -> "david baxter")."""
    out = set()
    for m in re.finditer(r'"(?:author|creator|byline)"\s*:\s*', x):
        for n in re.findall(r'"name"\s*:\s*"([^"]{3,80})"|^"([^"]{3,80})"$', _json_value(x, m.end())):
            n = (n[0] or n[1]).split(",")[0].strip().lower()
            if re.fullmatch(r"[a-zà-ÿ'’.-]+(?: [a-zà-ÿ'’.-]+){1,3}", n) and not re.search(r"press|news|staff|reuters|agence|wire|desk", n):
                out.add(n)
    v = ps.meta(x, "author")
    for n in re.split(r",| and ", v or ""):
        n = n.strip().lower()
        if re.fullmatch(r"[a-zà-ÿ'’.-]+(?: [a-zà-ÿ'’.-]+){1,3}", n) and not re.search(r"press|news|staff|reuters|agence|wire|desk", n):
            out.add(n)
    return sorted(out)


def _json_value(x, i, limit=1500):
    """The JSON value starting at x[i] (a string, object or array), just that value, so text after it never counts."""
    if i >= len(x):
        return ""
    if x[i] == '"':
        j = i + 1
        while j < len(x) and j - i < limit and not (x[j] == '"' and x[j - 1] != "\\"):
            j += 1
        return x[i: j + 1]
    if x[i] not in "{[":
        return ""
    depth, j, in_str = 0, i, False
    while j < len(x) and j - i < limit:
        c = x[j]
        if in_str:
            if c == '"' and x[j - 1] != "\\":
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
            if depth == 0:
                return x[i: j + 1]
        j += 1
    return x[i: j]


def wire_of_page(x, why=None):
    """The wire service that wrote this article, from the page's own author / byline / source / credit fields and the
    wire's own sign-off (every Canadian Press story ends "This report by The Canadian Press was first published ..."),
    never from a quote in the body: 'The Canadian Press', 'The Associated Press', ... or ''. `why` (a list) gets the text
    that decided it, for the record in live/auto.json."""
    fields = []
    for m in re.finditer(r'"(?:author|creator|sourceOrganization|provider|copyrightHolder|byline)"\s*:\s*', x):
        fields.append(re.sub(r'"(?:image|logo|url|sameAs)"\s*:\s*("[^"]*"|\{[^}]*\})', "", _json_value(x, m.end())))
    for name in ("author", "article:author", "byl", "byline", "dc.creator", "parsely-author", "sailthru.author", "cXenseParse:author", "article:publisher_source"):
        v = ps.meta(x, name)
        if v:
            fields.append(v)
    fields += [re.sub(r"<[^>]+>", " ", f_) for f_ in re.findall(r'class="[^"]*(?:byline|author|source|credit|attribution)[^"]*"[^>]*>(.{0,400}?)</(?:div|p|span|a|li)>', x, re.S)[:10]]
    signoff = re.search(r"This (?:report|story) (?:by|from) The Canadian Press was first published|\(The Canadian Press\)\s*</p>|^\s*[A-Z][A-Z .]+\s+[—–-]\s+.{0,40}\(AP\)", x, re.M)
    text = " ".join(fields)
    if OWN_STAFF.search(text) and not re.search(r"^\W*(?:\[?\{?\W*\"@type\W+\w+\W+name\W+)?(?:The Canadian Press|The Associated Press|Reuters|AFP)\b", text):
        if why is not None:
            why.append("own staff: " + OWN_STAFF.search(text).group(0))
        return ""  # its own journalists wrote it, with wire material added: the newsroom's own report
    for name, rx in WIRE_NAME:
        m = rx.search(text)
        if m:
            if why is not None:
                why.append(text[max(0, m.start() - 40): m.end() + 20].strip())
            return name
    if signoff:
        if why is not None:
            why.append(signoff.group(0)[:80])
        return "The Associated Press" if "(AP)" in signoff.group(0) else "The Canadian Press"
    if why is not None:
        why.append(re.sub(r"\s+", " ", text)[:120])
    return ""


def source_of(r):
    """Who really reported this: the wire service when the page says it is a wire story, otherwise the owner group."""
    o = r[1]
    m = re.search(r"\((?:via )?(The Canadian Press|Canadian Press|The Associated Press|Associated Press|AP|Reuters|AFP)\)|^(The Canadian Press|The Associated Press|Reuters|AFP) via ", o)
    if m:
        return {"Canadian Press": "The Canadian Press", "Associated Press": "The Associated Press", "AP": "The Associated Press"}.get(m.group(1) or m.group(2), m.group(1) or m.group(2))
    # the wire's own address on a newsroom's site (ABC News runs AP copy at /wireStory/, Yahoo at /ap-..., the Star's
    # and CP24's wire sections) or the wire's own site
    u = r[3]
    if re.search(r"apnews\.com/|/wireStory/|/ap-[a-z0-9-]+|[?&]src=ap\b", u):
        return "The Associated Press"
    if re.search(r"reuters\.com/", u):
        return "Reuters"
    if re.search(r"thecanadianpress\.com/", u):
        return "The Canadian Press"
    info = INFO_CACHE.get(r[3]) or {}
    return info.get("wire") or owner(o)


def page_info(url):
    if url in INFO_CACHE:
        return INFO_CACHE[url]
    INFO_CACHE[url] = got = _page_info(url)
    return got


def _page_info(url):
    """The article's own summary, picture (with caption and credit if it states them) and site name."""
    x = curl(url)
    if not x:
        return {}
    info = {"site": clean(ps.meta(x, "og:site_name")), "title": clean(ps.meta(x, "og:title")),
            # a bot wall's text ("px-captcha", "Access denied") is never a summary (Hannah, Sun Nov 29, 2026)
            "desc": _no_wall(clean(ps.meta(x, "og:description") or ps.meta(x, "description"))),
            "img": clean(ps.meta(x, "og:image")), "alt": clean(ps.meta(x, "og:image:alt")), "caption": "", "credit": ""}
    # the article's own time, latest first (a front-page headline is used only with the time its newsroom gives it)
    tm = ps.meta(x, "article:modified_time") or ps.meta(x, "article:published_time")
    if not tm:
        mt = re.search(r'"date(?:Modified|Published)"\s*:\s*"([^"]+)"', x)
        tm = mt.group(1) if mt else ""
    info["time"] = clean(tm)
    why = []
    info["wire"] = wire_of_page(x, why)
    info["by"] = (why[0] if why else "")[:120]
    info["people"] = people_of_page(x)
    if CRIME_HEAD.search(info["title"] or ""):
        info["more"] = _article_photos(x, info["img"])
    acc = []
    for b in ps.ld_blocks(x):
        ps.walk(b, acc)
    for a in acc:
        if a.get("caption") and a.get("src") and ps.key(ps.best_src(a["src"])) == ps.key(ps.best_src(info["img"] or "")):
            info["caption"] = clean(a.get("caption"))
            info["credit"] = clean(a.get("credit")) if isinstance(a.get("credit"), str) else ""
            break
    if not info["caption"] and info["img"]:
        info["caption"] = _near_caption(x, info["img"])
    return info


def _article_photos(x, main):
    """The other captioned photos inside the article itself: [(picture, caption)]. Never a teaser for another story (a
    figure holding a link, or a caption that is a headline with a byline or "6 hours ago")."""
    out, seen = [], {ps.key(ps.best_src(main or ""))}
    for m in re.finditer(r"(?is)<figure\b.*?</figure>", x):
        f = m.group(0)
        c = re.search(r"(?is)<figcaption[^>]*>(.*?)</figcaption>", f)
        i = re.search(r'(?is)<img\b[^>]*?\bsrc="(https?://[^"]+)"', f)
        if not c or not i or re.search(r"(?i)<a\b[^>]*href", f):
            continue
        cap, img = clean(re.sub(r"<[^>]+>", " ", c.group(1))), clean(i.group(1))
        k = ps.key(ps.best_src(img))
        if len(cap.split()) < 3 or k in seen or re.search(r"\bago\b|\bBy [A-Z]", cap):
            continue
        seen.add(k)
        out.append((img, cap[:400]))
    return out[:6]


def _near_caption(x, img):
    """The caption printed with the article's main picture when the page doesn't tie the two together in its data
    (CityNews, APTN and others; Dec 30, 2026): the <figcaption> of the figure holding the same picture file, the caption
    in the same data block as the file, then the picture's own alt text."""
    stem = re.sub(r"(?:-\d+x\d+)?\.\w{3,4}$", "", re.sub(r"[?#].*$", "", img).rsplit("/", 1)[-1])
    if len(stem) < 5 or stem == "default":
        return ""
    for m in re.finditer(r"(?is)<figure\b.*?</figure>", x):
        if stem in m.group(0):
            c = re.search(r"(?is)<figcaption[^>]*>(.*?)</figcaption>", m.group(0))
            if c and "<a " not in c.group(1):
                c = clean(re.sub(r"<[^>]+>", " ", c.group(1)))
                if len(c.split()) >= 3:
                    return c[:400]
    for m in re.finditer(r"\{[^{}]*" + re.escape(stem) + r"[^{}]*\}", x):
        c = re.search(r'"caption"\s*:\s*"((?:[^"\\]|\\.)+)"', m.group(0))
        if c:
            try:
                return clean(json.loads('"' + c.group(1) + '"'))[:400]
            except ValueError:
                pass
    for m in re.finditer(r"(?is)<img\b[^>]*>", x):
        if stem in m.group(0):
            c = re.search(r'\balt="([^"]*)"', m.group(0))
            if c and len(c.group(1).split()) >= 3:
                return clean(c.group(1))[:400]
    return ""


# ===== A FRESH PICTURE ON A BREAKING STORY (Hannah, Tue Nov 3, 2026, U.S. Election Night: "should also try to change
# the photograph in the top picture periodically in a breaking news story.")
# Every top story's photo is chosen by pick_photo(). It keeps a photo for PHOTO_ROTATE_MINUTES, then moves to another
# real news photo from the story's own reports: a newer report's photo first, then one not shown recently, so readers
# see the story change through the day. Each photo keeps its own caption and credit, linked to its newsroom. Branded
# graphics and logos (GENERIC_IMG) are never used. With only one usable photo, it stays.
PHOTO_ROTATE_MINUTES = 30
PHOTO_SEEN_KEEP = 60  # every photo a story has shown, so none comes back
PHOTO_LOOK = 14  # reports whose photos are considered


def pick_photo(key, rows, old, imgdir, now, first_info=None):
    """rows: the story's reports, best first (row[1] outlet, row[2] title, row[3] url). Returns (photo, seen list)."""
    import autoupdate as au
    old = old or {}
    cur = old.get("photo") or None
    seen = list(old.get("photo_seen") or ([cur["orig"]] if cur and cur.get("orig") else []))
    cands = []
    for i, r in enumerate(rows[:PHOTO_LOOK]):
        pi = (first_info if i == 0 and first_info else None) or page_info(r[3]) or {}
        img = pi.get("img")
        if not img or GENERIC_IMG.search(img) or any(c[2] == img for c in cands):
            continue
        if unfit_photo(pi.get("caption"), pi.get("alt"), img) or other_event(clean(rows[0][2]), pi.get("caption"), pi.get("alt")):
            continue  # NO UNSUITABLE PICTURES (Nov 4, 2026), no other event (Jan 2, 2027)
        cands.append((r, pi, img))
    if not cands:
        return cur, seen
    since = None
    try:
        since = datetime.fromisoformat(cur.get("since")) if cur and cur.get("since") else None
    except Exception:
        since = None
    cur_ok = bool(cur and cur.get("src") and os.path.exists(os.path.join(imgdir, os.path.basename(cur["src"]))) and not GENERIC_IMG.search(cur.get("orig") or "") and not unfit_photo(cur.get("caption"), cur.get("alt"), cur.get("orig"))
                  and not (rows and other_event(clean(rows[0][2]), cur.get("caption"), cur.get("alt"))))
    due = not cur_ok or since is None or (now - since).total_seconds() >= PHOTO_ROTATE_MINUTES * 60
    if not due:
        if not cur.get("since"):
            cur["since"] = now.isoformat()
        return cur, seen
    # the next photo: only one never shown on this story (Hannah, Nov 3, 2026: "that new photo you picked is one that
    # I've already seen tonight"). The same picture at another size counts as shown. No new one: the current one stays.
    pkey = lambda u: re.sub(r"\?.*$", "", ps.key(ps.best_src(u)) if u else "").lower()
    shown = {pkey(u) for u in seen}
    order = [c for c in cands if pkey(c[2]) not in shown]
    if not order:
        if cur_ok:
            return cur, seen  # checked again next update
        order = cands
    for r, pi, img in order:
        src = save_photo(img, imgdir, key)
        if not src:
            continue
        o = au.clean_outlet(r[1])
        cap, credit = pi.get("caption") or pi.get("alt") or "", pi.get("credit") or ""
        # no caption from the newsroom: say which report the photo is from, so readers know what they are looking at
        photo = {"src": src, "orig": img, "caption": (cap.rstrip(".") + "." if cap else "From: " + clean(r[2]).rstrip(".") + ".") + (f" ({credit})" if credit else "") + f" — via {o}",
                 "alt": cap[:160] or r[2], "outlet": o, "url": r[3], "since": now.isoformat()}
        seen = [x for x in seen if x != img] + [img]
        return photo, seen[-PHOTO_SEEN_KEEP:]
    return (cur if cur_ok else None), seen


# ===== THE PHOTO REEL (Hannah, Wed Nov 4, 2026: "In the top photo, could it ... dissolve" from one photo to another
# "if there are multiple photos ... I also like the slow move ... But it would still have to have the source").
# pick_reel() gives each top story up to REEL_SIZE real news photos from its own reports: THE HEADLINE'S OWN PHOTO
# FIRST, then photos of people the headline names, then one per newsroom, newest reports first. Each keeps its own caption, credit and newsroom. The page (PAL_reel in
# index.html) dissolves from one to the next, each with its slow move, and changes the caption and credit with it.
REEL_SIZE = 4
ORG_NOUNS = {"bank", "nation", "first", "council", "band", "party", "university", "college", "hospital", "school", "company",
             "corporation", "group", "ministry", "department", "agency", "service", "force", "court", "city", "county", "province",
             "association", "union", "federation", "foundation", "institute", "club", "credit", "commission", "board", "authority",
             "government", "office", "police", "army", "navy", "airline", "airport", "railway", "pipeline", "news", "network"}
PARTY_WORDS = {"democrats", "democrat", "democratic", "republicans", "republican", "gop", "liberals", "liberal", "conservatives",
               "conservative", "ndp", "bloc", "greens", "house", "senate", "congress", "parliament", "commons", "speaker", "minister",
               "premier", "president", "prime", "mayor", "leader", "midterm", "midterms", "budget", "election", "elections"}

# ===== NO UNSUITABLE PICTURES (Hannah, Wed Nov 4, 2026: "That photo of the boys wearing camouflage and Trump in the
# background is inappropriate. You need to make sure pictures like that don't make it into the scroll.")
# A photo is checked by what its newsroom's caption and alt text say is in it. It is never used, in the reel or as the
# story's main photo, when it shows: children (boys, girls, kids, students, babies ...); weapons, uniforms on
# civilians or militia, or soldiers on parade; bodies, blood, the wounded, coffins or graves; or propaganda staging
# (caricatures, effigies, burning flags, chanting crowds at a rally against a country). And because a picture with no
# description cannot be checked, only the headline's own photo may lack one; every other photo in the reel needs a
# real caption from its newsroom (its headline repeated as alt text does not count). The page applies the same check
# (PAL_photoUnfit in index.html) as a second safety net.
UNFIT_PHOTO = re.compile(
    r"\b(boys?|girls?|child(?:ren)?|kids?|toddlers?|bab(?:y|ies)|infants?|minors?|teen(?:ager)?s?|schoolchildren|pupils|"
    r"students?|youths?|juveniles?|son|daughter|(?:[1-9]|1[0-7])[- ]years?[- ]old|"
    r"camouflage|militia|militants?|fighters?|paramilitary|berets?|rifles?|guns?|gunmen|weapons?|armed|ammunition|grenades?|"
    r"military parade|parade of|troops march|"
    r"bod(?:y|ies)|corpses?|dead|killed|blood(?:y|ied)?|wounded|injured|casualt(?:y|ies)|coffins?|graves?|morgue|gore|"
    r"caricatures?|effig(?:y|ies)|burn(?:s|ed|ing)? (?:a |an |the )?(?:u\.?s\.?|american|israeli|canadian)? ?flags?|"
    r"death to|chant(?:s|ed|ing)? slogans|anti-(?:u\.?s\.?|american|israeli) rally|rally marking|hostages?|execution)\b",
    re.I)


# A CRIME OR DEATH HEADLINE CARRIES ONLY ITS OWN PHOTO (Hannah, Wed Dec 30, 2026: a boy who died of cancer was pictured
# over a murder charge). A face beside a headline like this reads as the accused or the victim, so the only photo ever
# used is the one that newsroom ran on that very report, and only when its caption says who or what it shows: that day
# the Toronto Sun's own photo was a man with no caption, and nobody could tell the accused from the victim. Otherwise
# there is no photo. A headline about deaths with no crime
# in it (a flood, a war) may still show other photos in the reel, but only ones whose newsroom's own caption says what
# they show. The page checks it all again (PAL_photoFits in index.html).
CRIME_HEAD = re.compile(
    r"['’]s killing\b|\b(murder\w*|homicides?|manslaughter|killers?|killing of|of killing|suspected (?:of|in)|slaying|slain|slaying|stabb\w+|shoot(?:s|ing|ings)?|shot|gunman|"
    r"accused|charged|charges|arrest\w*|suspects?|convicted|guilty|sentenced|trial|assault\w*|abus\w+|rap(?:e|ed|ist)|"
    r"sex(?:ual)? (?:offen\w+|crimes?|exploitation)|kidnapp\w*|abduct\w*|traffick\w*|fraud\w*|terror\w*|hate crimes?|extremis\w+)\b", re.I)
DEATH_HEAD = re.compile(r"\b(kill(?:s|ed|ing|ings)?|bod(?:y|ies)|dead|dies|died|deaths?|fatal(?:ly)?|overdos\w*)\b", re.I)


# close kin for EVERY PHOTO MATCHES THE HEADLINE: a headline word in one group matches a photo with any word of it
TOPIC_KIN = [{"tariff", "trade", "duti", "cusma", "usmca", "export", "import", "steel", "aluminum", "lumber"},
             {"wildfire", "fire", "blaze", "firefighter", "evacuation", "evacuee"},
             {"flood", "flooding", "storm", "hurricane", "rain"},
             {"budget", "deficit", "spending", "finance"},
             {"vote", "ballot", "election", "poll", "voter", "referendum"}]


def unfit_photo(*texts):
    """True when a photo's caption or alt text says it shows something not suitable for the top photo."""
    return bool(UNFIT_PHOTO.search(" ".join(t or "" for t in texts)))


# A PHOTO OF SOME OTHER EVENT NEVER GOES AT THE TOP (Hannah, Sat Jan 2, 2027: "Big mistake is showing a photo of the
# world leaders at G20 as a lead photo"). Fox News illustrated its Iran story with an undated file photo, "World leaders at
# G20"; it joined the reel because the headline said "Supreme Leader" and "leader" is a shared word. The same morning a
# Brampton collision joined through "following". So: (1) a summit, a group photo or leaders shaking hands is used only
# when the headline is about that meeting, even if it is the headline's own photo; (2) titles, war words and everyday
# words (PHOTO_STOP) never tie a photo to a headline: it takes a name, a place or the real subject.
GATHERING = re.compile(r"\b(G-?7|G-?8|G-?20|summits?|world leaders|family photo|group photo|APEC|Davos|World Economic Forum|General Assembly|"
                       r"European Political Community|shak(?:es?|ing) hands|handshake|leaders (?:pose|gather|meet|attend|arrive))\b", re.I)
PHOTO_STOP = set("""leader supreme world president prime minister secretary following follow after before during amid over under about
says said tell told call calls killed kill dead death died strike struck attack round force military operation war news report
update live latest major massive week month year today saturday sunday monday tuesday wednesday thursday friday first second
third people official country nation state government conference speak speaks statement video photo image against between
their they them with from that this will would could should have been were into than then more most best weapon""".split())


def other_event(head, *texts):
    """True when the picture shows a summit or a meeting of leaders and the headline is not about one."""
    t = " ".join(x or "" for x in texts)
    return bool(GATHERING.search(t)) and not GATHERING.search(head or "") and not re.search(r"\b(?:meets?|meeting|talks with|visit(?:s|ing)?)\b", head or "", re.I)


FILE_PHOTO_DAYS = 3
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"


def file_photo(cap, now=None):
    """Does the caption date the picture more than FILE_PHOTO_DAYS before today ("June 16, 2026", "in 2023", "file photo")?"""
    if not cap:
        return False
    now = now or datetime.now(timezone.utc)
    if re.search(r"\b(?:file|archive) (?:photo|image|picture)\b|\(file\)|\bfile\b\s*\)", cap, re.I):
        return True
    for m in re.finditer(r"\b(" + _MONTHS + r")\.? (\d{1,2}),? (20\d\d)\b", cap):
        try:
            d = datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {m.group(3)}", "%b %d %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if (now - d).days > FILE_PHOTO_DAYS:
            return True
    # a day with no year ("at a news conference in Ottawa on Dec. 16"): the last time that day came around
    for m in re.finditer(r"\b(?:on|taken) (?:[A-Z][a-z]+day,? )?(" + _MONTHS + r")\.? (\d{1,2})\b(?!,? ?20\d\d)", cap):
        try:
            d = datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {now.year}", "%b %d %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if (d - now).days > 1:
            d = d.replace(year=now.year - 1)
        if (now - d).days > FILE_PHOTO_DAYS:
            return True
    y = re.search(r"\b(?:in|on|from) (20\d\d)\b", cap)  # "Bella Coola, B.C., in 2023."
    return bool(y and int(y.group(1)) < now.year)


# ===== CRIME PICTURES IN THREE STEPS, IN EVERY SECTION (Hannah, Wed Dec 30, 2026: "Is there a better solution instead of
# having no photo?" ... "built in the 3 steps"). Any story with a crime headline gets, in this order:
#   1. its own photo, when the newsroom's caption says who or what it shows;
#   2. a photo of the SCENE (police tape, a cruiser, the building) from another newsroom's report on the same case, with a
#      caption that describes the scene and names or mentions no person: never a face;
#   3. a designed Palindrome card with the place and the newsroom's name (drawn by PAL_crimeCard in index.html).
# (Step 1 and 2 were widened later that night: see FEWER CARDS below.) Never a screen grab (it carries the same face) and never a stock picture.
SCENE = re.compile(r"\b(police (?:tape|cruisers?|cars?|vehicles?|station|headquarters|detachment|presence)|cruisers?|caution tape|crime scene|the scene|"
                   r"aftermath|courthouse|court house|courtroom|law courts|detachment|patrol (?:cars?|vehicles?)|"
                   r"apartment|building|house|home|residence|street|road|avenue|intersection|highway|parking lot|plaza|mall|exterior)\b", re.I)
SCENE_PERSON = re.compile(r"\b(man|men|woman|women|person|people|accused|suspects?|victims?|mugshots?|portrait|selfie|handout|facebook|instagram|"
                          r"officers?|constables?|const|sgt|det|chief|supt|insp|mayor|premier|minister|lawyers?|judge|family|families|relatives?|"
                          r"mother|father|mom|dad|wife|husband|brother|sister|friends?|neighbou?rs?|residents?|mourners?|crowds?|"
                          r"he|she|his|her|him|who|speaks?|poses?|smiles?|pictured|surveillance|screen ?(?:grab|capture|shot)|video)\b", re.I)
SCENE_PROPER = re.compile(r"\b(Police|Service|RCMP|OPP|SPVM|Street|St|Road|Rd|Avenue|Ave|Drive|Boulevard|Blvd|Highway|Hwy|Court|Courthouse|Courts|Square|"
                          r"Centre|Center|Mall|Plaza|Park|Station|Hospital|University|School|Building|Provincial|Superior|Regional|Region|Division|"
                          r"Lake|River|Bay|Beach|Island|City|County|North|South|East|West|Ontario|Ont|Quebec|Que|Alberta|Alta|Sask|Saskatchewan|"
                          r"Manitoba|Man|British|Columbia|Nova|Scotia|Brunswick|Newfoundland|Labrador|Yukon|Nunavut|Territories|Canada|Toronto|"
                          r"New|San|Los|United|States)\b")


def told(cap, title):
    """The newsroom's caption really says what the picture shows (not empty, not just its headline again)."""
    k = lambda t: re.sub(r"\W+", "", (t or "").lower())
    return bool(k(cap)) and k(cap) != k(title) and len((cap or "").split()) >= 3


def scene_caption(cap):
    """A caption that describes a place or scene and mentions no person at all: no person word and no personal name."""
    c = re.sub(r"\([^)]*\)\s*\.?\s*$", "", cap or "").strip()  # the photographer's credit at the end
    if len(c.split()) < 4 or not SCENE.search(c) or SCENE_PERSON.search(c) or unfit_photo(c) or file_photo(cap):
        return False
    for m in re.finditer(r"\b[A-Z][a-zà-ÿ'’-]+(?: [A-Z][a-zà-ÿ'’-]+)+", c):  # "Gary Wells" is a person; "Toronto Police" is not
        if not SCENE_PROPER.search(m.group(0)):
            return False
    return True


def same_case(a, b):
    """Two crime headlines about one case: the same report, or three shared words with one specific to the case."""
    if same_report(a, b):
        return True
    stock = {re.sub(r"(?<=[a-z]{3})s$", "", x) for x in STOCK_WORDS}
    both = _link_words(clean(a)) & _link_words(clean(b))
    return len(both) >= 3 and any(x not in stock and not is_place(x) for x in both)


CRIME_PLACES = [(n, p) for p, ns in {
    "Ont.": "Scarborough,North York,Etobicoke,Mississauga,Brampton,Hamilton,Toronto,Ottawa,Windsor,Barrie,Kingston,Sudbury,Thunder Bay,Oshawa,Markham,Vaughan,Kitchener,Waterloo,Guelph,Peterborough",
    "Que.": "Montreal,Laval,Longueuil,Gatineau,Quebec City,Sherbrooke", "B.C.": "Vancouver,Surrey,Burnaby,Richmond,Kelowna,Kamloops,Nanaimo,Prince George,Abbotsford,Langley",
    "Alta.": "Calgary,Edmonton,Red Deer,Lethbridge,Medicine Hat,Fort McMurray", "Sask.": "Saskatoon,Regina,Prince Albert,Moose Jaw,Pelican Narrows,Christopher Lake",
    "Man.": "Winnipeg,Brandon,Thompson,The Pas", "N.S.": "Halifax,Dartmouth,Sydney,Truro", "N.B.": "Moncton,Fredericton,Saint John",
    "N.L.": "St. John's,Corner Brook", "P.E.I.": "Charlottetown", "N.W.T.": "Yellowknife,Hay River,Wrigley", "Yukon": "Whitehorse", "Nunavut": "Iqaluit,Rankin Inlet",
}.items() for n in ns.split(",")]


def crime_place(title, region=""):
    t = (title or "").replace("’", "'")
    for n, p in CRIME_PLACES:
        if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", t):
            return f"{n}, {p}"
    return {"National": "", "North": "The North"}.get(region or "", region or "")


def crime_key(t):
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


# FEWER CARDS, BY LOOKING AT THE PICTURE (Hannah, Wed Dec 30, 2026: "I dont want a lot of palindrome cards. How do we fix
# this"). Ten of eleven crime stories had a card because their photos had no caption the code could read, yet half of
# those photos were a police badge, a building or an aerial view. people_in() looks at the picture itself
# (tools/people/check.cjs, on GitHub's own machine; it identifies nobody): with no face in it, the photo is safe with or
# without a caption. With a face, a caption is not enough either (CityNews captioned the victim "Gary Wells, 64, of
# Toronto" under a headline about the accused): the caption must be about the headline (tied()). Cut-offs were set on
# 280 real news photos, checked by eye. If the check cannot run, every photo counts as having a face in it.
PEOPLE_DIR = os.path.join(HERE, "people")
PEOPLE_MODS = os.path.join(os.path.expanduser("~"), ".cache", "palindrome-people")
_PEOPLE, _PEOPLE_LOCK = {}, __import__("threading").Lock()


def _people_ready():
    with _PEOPLE_LOCK:
        if "ready" not in _PEOPLE:
            ok = os.path.exists(os.path.join(PEOPLE_MODS, "node_modules", "@vladmandic", "human", "package.json"))
            if not ok:
                try:
                    import shutil
                    os.makedirs(PEOPLE_MODS, exist_ok=True)
                    shutil.copy(os.path.join(PEOPLE_DIR, "package.json"), PEOPLE_MODS)
                    ok = subprocess.run(["npm", "install", "--silent", "--no-audit", "--no-fund", "--ignore-scripts"], cwd=PEOPLE_MODS, capture_output=True, timeout=240).returncode == 0
                except Exception as e:
                    print("people check not installed:", e)
            _PEOPLE["ready"] = ok
        return _PEOPLE["ready"]


def people_in(path):
    """Is anyone's face (or a person) in this picture? True when there is, or when it can't be checked."""
    if path in _PEOPLE:
        return _PEOPLE[path]
    res = True
    try:
        if _people_ready():
            import tempfile
            from PIL import Image
            im = Image.open(path).convert("RGB")
            im.thumbnail((800, 800))
            with tempfile.NamedTemporaryFile(suffix=".rgb") as fh:
                fh.write(im.tobytes())
                fh.flush()
                out = subprocess.run(["node", os.path.join(PEOPLE_DIR, "check.cjs"), os.path.join(PEOPLE_MODS, "node_modules"), fh.name, str(im.size[0]), str(im.size[1])],
                                     capture_output=True, text=True, timeout=90).stdout
            v = json.loads(out.strip().splitlines()[-1])
            res = not (v["face"] < 0.55 and v["part"] < 0.70 and v["person"] < 0.15)
            if res and v["face"] < 0.65 and v["face2"] < 0.30 and v["part2"] < 0.40 and v["person"] < 0.31:
                res = "crest"  # looks like a face at first, has no face's features: a police crest or badge, nearly always
    except Exception as e:
        print("people check failed:", e)
    _PEOPLE[path] = res
    return res


_PLACE_WORDS = {w.lower() for n, _ in CRIME_PLACES for w in n.split()}


VIOLENT = re.compile(r"\b(murder\w*|homicides?|manslaughter|kill\w*|sla(?:in|ying)|stabb\w+|shoot\w*|shot|assault\w*|abus\w+|rap(?:e|ed|ist)|sex\w*|"
                     r"kidnapp\w*|abduct\w*|traffick\w*|terror\w*|dead|died|dies|deaths?|bod(?:y|ies)|child\w*|boys?|girls?|teens?|youths?)\b", re.I)


def tied(cap, title):
    """Is this caption, with a person in the picture, plainly about the headline? It names someone the headline names, or
    shares two specific words with it (never a place, "Toronto", or a word every crime story uses, "charged")."""
    # "their daughter Christie" in a caption about a fraud is an adult as often as not; in a violent crime it stays out
    c = cap if VIOLENT.search(title) else re.sub(r"\b(?:son|daughter)s?\b", "", cap, flags=re.I)
    if not told(cap, title) or unfit_photo(c):
        return False
    t = clean(title)
    for m in re.finditer(r"\b[A-Z][a-zà-ÿ'’-]+(?: [A-Z][a-zà-ÿ'’-]+)+", cap):
        last = m.group(0).split()[-1]
        if not SCENE_PROPER.search(m.group(0)) and last.lower() not in _PLACE_WORDS and re.search(r"\b" + re.escape(last) + r"\b", t):
            return True
    stock = {re.sub(r"(?<=[a-z]{3})s$", "", x) for x in STOCK_WORDS} | {"rcmp", "opp", "spvm", "officer", "man", "men", "woman", "women"}
    return len({x for x in _link_words(clean(cap)) & _link_words(t) if x not in stock and x not in _PLACE_WORDS and not is_place(x)}) >= 2


GORE = re.compile(r"\b(blood\w*|corpses?|coffins?|morgue|gore|remains)\b", re.I)


def _case_search(title):
    """Other newsrooms' reports on one crime case from the last week, by a news search on its place and main words."""
    ws = [w_ for w_ in re.findall(r"[A-Za-zÀ-ÿ'’-]{4,}", title) if w_.lower() not in WEAK and w_.lower() not in {"after", "with", "from", "says", "their", "alleged"}]
    week = datetime.now(timezone.utc) - timedelta(days=7)
    out = []
    for q in dict.fromkeys([" ".join(ws[:6]), (crime_place(title).split(",")[0] + " " + " ".join(w_ for w_ in ws if CRIME_HEAD.search(w_) or w_.lower() in {"police", "rcmp"})).strip()]):
        out += [r_ for r_ in _news_search(q) if r_[0] > week and r_[3] not in {o_[3] for o_ in out}]
    return out


def _flat(path):
    """A logo or flat graphic; a black-and-white picture (a night camera) has few colours but is a real photo."""
    if not _graphic(path):
        return False
    try:
        from PIL import Image
        px = list(Image.open(path).convert("RGB").resize((64, 64)).getdata())
        return not (sum(1 for p in px if max(p) - min(p) < 14) > 0.95 * len(px) and len({p[0] // 8 for p in px}) >= 20
                    and sum(1 for p in px if min(p) > 235) < 0.4 * len(px))
    except Exception:
        return True


def crime_picture(title, url, items, imgdir, search=False):
    """One crime headline's picture: {"how": "own"|"scene", "src" (saved file), "orig", "credit", "caption", "url"} or None
    (the card). 1. The report's own photo, when nobody is in it, or its caption is about the headline. 2. A photo with
    nobody in it from another newsroom's report on the same case. 3. None: the card."""
    import autoupdate as au

    def judge(img, cap, own, outlet, u):
        if not img or GENERIC_IMG.search(img) or GORE.search(cap):
            return None
        src = au.save_thumb(img, imgdir)
        if not src:
            return None
        path = os.path.join(imgdir, os.path.basename(src))
        about = own and tied(cap, title)
        who = None if about else people_in(path)
        if not about and (_flat(path) or (who and not (who == "crest" and re.search(r"\b(police|RCMP|OPP|SPVM|Mounties)\b", title, re.I)))):
            return None
        return {"how": "own" if own else "scene", "src": src, "orig": img, "credit": "" if own else outlet, "url": u,
                "caption": cap if told(cap, title) and (about or not SCENE_PERSON.search(cap)) else ""}

    def look(u, own, outlet):
        pi = page_info(u) or {}
        if not pi.get("img"):  # the page did not load earlier in this run (a busy moment): ask once more
            pi = INFO_CACHE[u] = _page_info(u) or pi
        got = judge(pi.get("img"), pi.get("caption") or pi.get("alt") or "", own, outlet, u)
        for img, cap in ([] if got else pi.get("more") or []):  # another photo inside the same article
            got = judge(img, cap, own, outlet, u)
            if got:
                break
        return got
    got = look(url, True, "")
    if got:
        return got
    seen = 0
    near = [r for r in items if r[3] != url and same_case(title, clean(r[2]))]
    if search:  # a wider news search for the same case, beyond the newsrooms the page reads every run
        have = {r[3].split("?")[0] for r in near} | {url.split("?")[0]}
        try:
            near += [r for r in _case_search(title) if r[3].split("?")[0] not in have and same_case(title, clean(r[2]))]
        except Exception as e:
            print("crime search failed:", e)
    for r in sorted(near, key=lambda r: r[0], reverse=True):
        seen += 1
        if seen > 8:
            break
        got = look(r[3], False, au.clean_outlet(r[1]))
        if got:
            return got
    return None


def crime_pictures(out, items, imgdir):
    """Applies the three steps to every section's rows and records what was decided in out["crime_pics"], which the page
    checks before it draws any picture beside a crime headline (no record: the card)."""
    import autoupdate as au
    rows = []
    for name in ("canada", "desks", "smaller", "ledes", "blogs_auto", "reads", "bds"):
        rows += [(name, r) for r in out.get(name) or [] if isinstance(r, dict)]
    rows += [("hill", r) for r in (out.get("hill") or {}).get("stories") or [] if isinstance(r, dict)]
    head = lambda r: r.get("title") or r.get("h") or r.get("hed") or ""
    link = lambda r: r.get("url") or r.get("u") or r.get("href") or ""
    rows = [(n, r) for n, r in rows if CRIME_HEAD.search(clean(head(r)))]
    news = [(d, o, t, l) for d, o, t, l, *_ in items if CRIME_HEAD.search(t or "") or DEATH_HEAD.search(t or "")]

    def one(nr):
        n, r = nr
        if n == "bds":  # built by build_story(), which has already taken the steps
            return {"how": "own", "src": r["img"], "credit": "", "caption": "", "done": True} if r.get("img") else None
        try:
            return crime_picture(clean(head(r)), link(r), news, imgdir, search=True)
        except Exception as e:  # any doubt: the card
            print("crime picture failed:", e)
            return None
    with ThreadPoolExecutor(5) as ex:
        picks = list(ex.map(one, rows))
    pics, files = {}, set()
    for (n, r), p in zip(rows, picks):
        who = re.split(r",| \+ | \(", str(r.get("outlet") or r.get("o") or r.get("net") or ""))[0]
        rec = {"how": "card", "img": "", "credit": "", "place": crime_place(clean(head(r)), r.get("region") or ""), "outlet": who}
        if p:
            rec.update(how=p["how"], img=p["src"], credit=p["credit"], caption=p["caption"][:240])
            files.add(os.path.basename(p["src"]))
        if rec["how"] == "card":  # why, so it is always clear
            pi = INFO_CACHE.get(link(r)) or {}
            rec["why"] = ("report could not be read" if not pi else "no picture on the report" if not pi.get("img") else
                          "someone is in its photo and the caption does not tie them to the headline (or the photo could not be checked)") + "; no safe photo elsewhere"
        r["img"] = rec["img"]
        pics[crime_key(head(r))] = rec
    out["crime_pics"] = pics
    print("crime pictures (people check " + ("on" if _PEOPLE.get("ready") else "OFF") + "):", {h: sum(1 for x in pics.values() if x["how"] == h) for h in ("own", "scene", "card")})
    return files


def pick_reel(key, rows, photo, imgdir, first_info=None):
    """rows: the story's reports, the HEADLINE'S OWN REPORT FIRST (row[1] outlet, row[2] title, row[3] url).
    THE HEADLINE'S PICTURE ALWAYS LEADS THE REEL (Hannah, Wed Nov 4, 2026: the headline said "LeBlanc says U.S. midterm
    results won't change Ottawa's plans to diversify trade" but "you never show the image of LeBlanc. That has to be in
    the carousel ... it has to be written in the code"). So, in this order:
      1. the photo of the report the headline comes from;
      2. any photo whose caption names someone in the headline (e.g. LeBlanc);
      3. the story's rotating photo (pick_photo), then the other reports' photos, newest first.
    Only reports about the headline's own subject give photos (two shared subject words, or the event's own test), and
    the same picture run by two newsrooms (same caption) appears once."""
    if not rows:
        return []
    import autoupdate as au
    crime = bool(CRIME_HEAD.search(clean(rows[0][2])))
    death = bool(DEATH_HEAD.search(clean(rows[0][2])))
    if crime:  # A CRIME HEADLINE'S PICTURE COMES FROM crime_picture() (own photo or scene photo with nobody in it), or none
        p = crime_picture(clean(rows[0][2]), rows[0][3], rows[1:PHOTO_LOOK], imgdir)
        if not p:
            return []
        o = p["credit"] or au.clean_outlet(rows[0][1])
        return [{"src": p["src"], "orig": p["orig"], "caption": (p["caption"].rstrip(".") + ". — via " if p["caption"] else "Photo: ") + o,
                 "alt": p["caption"][:160] or "News photo", "outlet": o, "url": p["url"], "checked": True}]
    pkey = lambda u: re.sub(r"\?.*$", "", ps.key(ps.best_src(u)) if u else "").lower()
    capkey = lambda c: re.sub(r"\W+", "", re.sub(r"\s*[—-]\s*via\s+.*$", "", c or "").lower())[:90]
    head = clean(rows[0][2])
    hsub = _subject(head)
    # EVERY PHOTO MATCHES THE HEADLINE (Hannah, Wed Nov 4, 2026: under "Tariff relief for Canada not guaranteed after
    # Democrats sweep U.S. midterm elections" the reel showed a rally in Iran: "it just simply doesn't match the
    # headline"). Belonging to the same big story is not enough. A photo joins only when the headline's DISTINCTIVE
    # words (not the words most of the story's reports share, like "midterm" or "Democrats") are in its caption, which
    # says what the picture shows (the report's headline alone is not enough), counting close kin (TOPIC_KIN: a tariff headline matches "trade"), or its caption names
    # someone the headline names. With fewer than two photos that match, the headline's own photo stands alone.
    from collections import Counter
    titles = [_subject(clean(r[2])) for r in rows]
    # the words every report on a big EVENT shares ("midterm", "Democrats") say nothing about this headline; on an
    # ordinary story they are its subject, so they count (Nov 4, 2026: "Mississaugas" matched nothing otherwise)
    common = {w for w, n in Counter(w for t in titles for w in t).items() if len(titles) >= 4 and n >= 0.3 * len(titles)} if key in STORY_MATCH else set()
    stem = lambda w: re.sub(r"(?:ies|es|s)$", "", w.lower())
    distinct = {stem(w) for w in hsub - common if len(w) > 3 and not COUNTRY.fullmatch(w)} - {stem(x) for x in PHOTO_STOP}
    for grp in TOPIC_KIN:
        if distinct & grp:
            distinct |= grp
    people_named = set()  # filled once the headline's people are known (below)
    phrase = {}  # each word of a capitalized name of several words -> that whole name
    for m in re.finditer(r"[A-Z][\w'’.-]*(?:(?:\s+(?:of|the|de|du|la|and|&))*\s+[A-Z][\w'’.-]*)+", head):
        for w in re.findall(r"[A-Za-z\u00C0-\u00FF'’-]{3,}", m.group(0)):
            phrase[stem(w)] = m.group(0).lower()
    war = war_region(head, [clean(r[2]) for r in rows])

    def matches(*texts):
        t = " ".join(x or "" for x in texts)
        if war and war[1].search(t) and WAR_WORDS.search(t):
            return True  # a war headline: a photo its newsroom says shows the fighting there, or what it did (Jan 2, 2027)
        words = {stem(w) for w in re.findall(r"[A-Za-zÀ-ÿ'’-]{3,}", t)}
        return bool(distinct & words) or any(re.search(r"\b" + re.escape(n) + r"\b", t.lower()) for n in people_named)
    # the people and names in the headline: capitalized words that are not places, countries or everyday words
    names = {w.lower() for w in re.findall(r"\b[A-Z][A-Za-zÀ-ÿ'’-]{2,}", head)
             if not is_place(w) and not COUNTRY.fullmatch(w) and w.lower() not in GENERIC and w.lower() not in WEAK}
    names = {re.sub(r"['’]s$", "", n) for n in names}
    # a PERSON the headline names always counts, even when every report names them (Hannah, Wed Nov 4, 2026: "what
    # happened to the scroll?" Mike Johnson's photos were dropped because "Johnson" is in most of the story's reports).
    # People: capitalized words after the first word that are not parties, chambers or common words of the story.
    first = (re.findall(r"[A-Za-zÀ-ÿ'’-]+", head) or [""])[0].lower()
    # a word inside the name of an organization, a nation or a place ("First Nations Bank", "Mississaugas of the
    # Credit") is not a person (Nov 4, 2026: a pipeline photo joined the First Nations Bank story through "Nations")
    org_words = {stem(w) for ph in set(phrase.values()) if ORG_NOUNS & {stem(x) for x in ph.split()} for w in ph.split()}
    people = {n for n in names if n not in PARTY_WORDS and stem(n) not in ORG_NOUNS and stem(n) not in org_words
              and not (n == first and n in {c.lower() for c in common} and n not in hsub)}
    names = {n for n in names if n not in {c.lower() for c in common}} | {n for n in people if len(n) > 3}
    people_named |= {n for n in people if len(n) > 3}
    cands = []  # (rank, order, entry, imgkey, capkey)

    def add(rank, order, img, pi, r):
        if not img or GENERIC_IMG.search(img):
            return
        o = au.clean_outlet(r[1])
        cap, credit = pi.get("caption") or pi.get("alt") or "", pi.get("credit") or ""
        if unfit_photo(cap, pi.get("alt"), img) or other_event(head, cap, pi.get("alt")):
            return  # NO UNSUITABLE PICTURES, and no picture of some other event
        if file_photo(cap):
            # NO OLD FILE PHOTOS AT THE TOP (Hannah, Wed Nov 4, 2026: the midterm results led with a photo of Carney and
            # Trump "at the G7 summit ... on Tuesday, June 16, 2026"). A photo whose caption dates it days before today
            # is a file photo: it never joins the reel, and even the headline's own goes behind any photo from today.
            if rank > 0:
                return
            rank = 5
        if rank > 0 and re.sub(r"\W+", "", cap.lower()) in ("", re.sub(r"\W+", "", clean(r[2]).lower())):
            if death:
                return  # a headline about deaths: no picture nobody has described
            # no description of the picture: it may join only when its report is plainly about the same thing as the
            # headline (two of the headline's distinctive words, or a person the headline names, in its headline) and
            # nothing in that headline or the photo's address says it is unsuitable (Nov 4, 2026: the scroll came back)
            t = clean(r[2])
            tw = {stem(w) for w in re.findall(r"[A-Za-z\u00C0-\u00FF'’-]{3,}", t)}
            # a name of several words ("First Nations Bank") counts once: a pipeline story sharing only "First
            # Nations" is not about the First Nations Bank (Nov 4, 2026)
            if not (len({phrase.get(w, w) for w in distinct & tw}) >= 2 or any(re.search(r"\b" + re.escape(n) + r"\b", t.lower()) for n in people_named)) or unfit_photo(t):
                return
        src = save_photo(img, imgdir, key)
        if not src or _graphic(os.path.join(imgdir, os.path.basename(src))):
            return  # a logo or flat graphic is never a slide, not even the headline's own
        full = (cap.rstrip(".") + "." if cap else "From: " + clean(r[2]).rstrip(".") + ".") + (f" ({credit})" if credit else "") + f" — via {o}"
        if rank > 0 and people_named and any(re.search(r"\b" + re.escape(n) + r"\b", (cap + " " + (pi.get("alt") or "")).lower()) for n in people_named):
            rank = 1  # the photo shows someone the headline names
        cands.append((rank, order, {"src": src, "orig": img, "caption": full, "alt": cap[:160] or clean(r[2]), "outlet": o, "url": r[3]}, pkey(img), capkey(cap)))

    for i, r in enumerate(rows[:PHOTO_LOOK]):
        pi = (first_info if i == 0 and first_info else None) or page_info(r[3]) or {}
        # what the PICTURE shows must match the headline (its caption), not only the report it came with
        if i and not matches(pi.get("caption"), pi.get("alt"), "" if pi.get("caption") else clean(r[2])) and not (
                people_named and any(re.search(r"\b" + re.escape(n) + r"\b", ((pi.get("caption") or "") + " " + (pi.get("alt") or "")).lower()) for n in people_named)):
            continue  # EVERY PHOTO MATCHES THE HEADLINE
        add(0 if i == 0 else 3, i, pi.get("img"), pi, r)
    # MORE PHOTOS FOR THE REEL (Hannah, Wed Nov 4, 2026: "what happened to the scroll you created?"): beyond the
    # story's own reports, any article read this run whose photo caption matches the headline (the same person, the
    # same subject) can join, credited to its own newsroom and linked to its article.
    if len([c for c in cands if c[0] < 9]) < REEL_SIZE:
        mine = {r[3] for r in rows}
        for url, pi in list(INFO_CACHE.items()):
            if url in mine or not pi or not pi.get("img") or not pi.get("caption"):
                continue
            if not matches(pi.get("caption"), pi.get("alt")):
                continue
            site = pi.get("site") or re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*", r"\1", url))
            add(4, 99, pi["img"], pi, (None, site, pi.get("title") or pi.get("caption"), url))
    if photo and photo.get("src") and not other_event(head, photo.get("caption"), photo.get("alt")) and matches(photo.get("caption"), photo.get("alt")) and not unfit_photo(photo.get("caption"), photo.get("alt"), photo.get("orig")) and not (photo.get("caption") or "").startswith("From: "):
        cands.append((2, -1, dict((k, photo.get(k)) for k in ("src", "orig", "caption", "alt", "outlet", "url")), pkey(photo.get("orig") or ""),
                      capkey(re.sub(r"^From: .*", "", photo.get("caption") or ""))))
    reel, ik, ck, outlets, looks = [], set(), set(), {}, []
    for rank, order, e, k, c in sorted(cands, key=lambda x: (x[0], x[1])):
        if len(reel) >= REEL_SIZE:
            break
        if k in ik or (c and c in ck) or (rank >= 2 and outlets.get(e["outlet"], 0) >= 1):
            continue
        # the same wire photo run by several newsrooms at other sizes: compared by how it looks, shown once
        h = _look(os.path.join(imgdir, os.path.basename(e["src"])))
        if h is not None and any(bin(h ^ x).count("1") <= 8 for x in looks):
            continue
        if h is not None:
            looks.append(h)
        reel.append(e)
        ik.add(k)
        if c:
            ck.add(c)
        outlets[e["outlet"]] = outlets.get(e["outlet"], 0) + 1
    return reel


def _graphic(path):
    """True for a logo, wordmark or other flat graphic rather than a news photo: mostly plain white or a handful of
    colours (Hannah, Wed Nov 4, 2026: the carousel showed the First Nations Bank of Canada's logo)."""
    try:
        from PIL import Image
        px = list(Image.open(path).convert("RGB").resize((64, 64)).getdata())
    except Exception:
        return False
    white = sum(1 for r, g, b in px if r > 235 and g > 235 and b > 235) / len(px)
    colours = len({(r // 16, g // 16, b // 16) for r, g, b in px})
    return white > 0.5 or colours < 90


def _look(path):
    """A 64-bit picture fingerprint (average hash), so the same photo at another size or crop counts once."""
    try:
        from PIL import Image
        im = Image.open(path).convert("L").resize((8, 8))
        px = list(im.getdata())
        avg = sum(px) / 64
        return sum(1 << i for i, v in enumerate(px) if v > avg)
    except Exception:
        return None


def save_photo(src, outdir, tag):
    fn = f"{tag}-{hashlib.md5(src.encode()).hexdigest()[:10]}.jpg"
    if os.path.exists(os.path.join(outdir, fn)):
        return "live/img/" + fn  # already saved: no need to download it again
    try:
        from PIL import Image
        import io
    except ImportError:
        return None
    data = subprocess.run(["curl", "-sL", "-m", "25", "-A", UA, "--", src], capture_output=True).stdout
    try:
        im = Image.open(io.BytesIO(data))
    except Exception:
        return None
    if im.size[0] < 600:
        return None
    if im.size[0] > 1280:
        im = im.resize((1280, round(im.size[1] * 1280 / im.size[0])))
    fn = f"{tag}-{hashlib.md5(src.encode()).hexdigest()[:10]}.jpg"
    path = os.path.join(outdir, fn)
    if not os.path.exists(path):
        im.convert("RGB").save(path, quality=82)
    return "live/img/" + fn


def _ok(outlet, link, title):
    import autoupdate as au
    return au.ok_item(outlet, link) and not au.OPINION.search(title + " " + link) and not au.FRENCH.search(outlet)


def core_rows(g):
    """The reports in a ranked group that are really this one story (newest first), or [] if it isn't one story."""
    import gap_check as gc
    from collections import Counter
    rows = sorted({r[3].split("?")[0]: r for r in g["rows"] if _ok(r[1], r[3], r[2]) and not SPORT.search(r[2] + " " + r[3])}.values(), reverse=True)
    if g.get("theme") and g["theme"] not in SPLIT_THEMES and rows:
        # a theme kept whole (one event, e.g. the Canada-EU summit): only reports that name the event's other side.
        # A Montreal murder story was grouped in through "Montreal" and became the summit's headline (Thu Oct 29, 2026).
        try:
            import lead_check as lc
            rb = next(t[3] for t in lc.THEMES if t[0] == g["theme"])
            rows = [r for r in rows if rb.search(r[2])]
        except StopIteration:
            pass
    if g.get("theme") and rows:  # one story split out of a running theme (_split_themes): its reports already agree
        kc = Counter(x for r in rows for x in gc.keys(r[2]) | gc.names(r[2]) if x not in WEAK)
        return rows, {x for x, n in kc.most_common(6) if n >= 2} or {x for x, n in kc.most_common(3)}
    # a city is not a story, and neither is an everyday word: "Wall Street" and "Oxford Street" are not one story
    # (Hannah, Sat Oct 31, 2026: a Halifax fire was grouped into the Trump-Wall Street Journal lawsuit)
    freq = Counter(x for r in rows for x in gc.names(r[2]) if x not in WEAK and not is_place(x) and x not in ANGLE_COMMON and x not in OCCASION)
    if not freq or freq.most_common(1)[0][1] < 3:
        # no person or organization in enough headlines ("Trump imposes 15% tariff on refined copper imports"): the
        # story is the reports whose headlines share its own words (one_story), three newsrooms or more
        same = one_story(rows) if rows else []
        if len({r[1] for r in same}) < (1 if RELAXED else 3):
            return None
        kc = Counter(x for r in same for x in _link_words(clean(r[2])) if x not in STOCK_WORDS and not is_place(x) and len(x) > 3 and x not in {"starting", "start", "sign", "signs", "signed", "enter", "impose", "imposes", "import", "hundred", "hundreds", "year"})
        return same, {x for x, n in kc.most_common(5) if n >= max(1, len(same) * 0.4)} or {x for x, n in kc.most_common(3)}
    anchor = freq.most_common(1)[0][0]
    co = Counter(x for r in rows if anchor in gc.names(r[2]) for x in gc.names(r[2]) if x not in WEAK and not is_place(x) and x not in ANGLE_COMMON and x not in OCCASION)
    core = {anchor} | {x for x, n in co.items() if n >= 2}
    return [r for r in rows if anchor in gc.names(r[2]) or len({x for x in gc.names(r[2]) if not is_place(x) and x not in OCCASION} & core) >= 2], core


# EVERY REPORT IN A TOP STORY IS ABOUT THAT STORY (Hannah, Wed Dec 30, 2026: the photo of a 12-year-old boy who died of
# cancer over a murder headline: "This does not jive and could cause massive problems"). Sharing one word is not enough.
# Reports are linked only when their headlines share two real words, at least one of them specific to the story: not a
# place, a holiday, or a word every crime or death story uses. The largest linked set is the story; the rest are dropped,
# along with their photos. Two different killings in one city are never joined by "man charged with murder".
STOCK_WORDS = set("""accused charged charges charge murder homicide manslaughter killed killing kills dies died dead death deaths
found body arrested arrest suspect suspected police investigation investigate investigating shooting stabbing assault victim
second-degree first-degree identified young teen boxing-day remember remembered family crash collision injured hospital
everything know need heading prepare prepares coming busy calls""".split())


def _link_words(t):
    out = set()
    for x in _subject(t):
        x = re.sub(r"(?<=[a-z]{3})s$", "", re.sub(r"['’]s$", "", x.strip("'’.-")))
        if len(x) > 2:
            out.add(x)
    return out


def one_story(rows):
    """The largest set of reports whose headlines are really about one story (see above), in the order given."""
    stock = {re.sub(r"(?<=[a-z]{3})s$", "", x) for x in STOCK_WORDS}
    words = [_link_words(clean(r[2])) for r in rows]
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i in range(len(rows)):
        for j in range(i):
            both = words[i] & words[j]
            if (len(both) >= 2 and any(x not in stock and not is_place(x) for x in both)) or same_report(rows[i][2], rows[j][2]):
                parent[root(i)] = root(j)
    sets = {}
    for i in range(len(rows)):
        sets.setdefault(root(i), []).append(rows[i])
    if not sets:
        return []
    best = max(sets.values(), key=lambda s: (len({r[1] for r in s}), max(r[0] for r in s)))
    # a big story told many ways (U.S. strikes on Cuba): a report that names what nearly every other report names belongs
    if len({r[1] for r in best}) >= 5:
        n = {}
        for r in best:
            for x in _link_words(clean(r[2])):
                n[x] = n.get(x, 0) + 1
        main = {x for x, c in n.items() if c >= 0.7 * len(best) and x not in stock and not is_place(x)}
        best = [r for r in rows if r in best or main & _link_words(clean(r[2]))]
    return best


# a government page that is the event itself, not a story about it: speeches, statements, readouts, news releases
OFFICIAL_DOC = re.compile(r"pm\.gc\.ca/.*/(speeches|statements|readouts|news-releases|news)/|canada\.ca/.*/news/|news\.ontario\.ca|"
                          r"gov\.bc\.ca/.*/news|alberta\.ca/release|quebec\.ca/.*/nouvelles|whitehouse\.gov/(briefings|remarks|presidential-actions)", re.I)
# a site's stock sharing graphic, not a photo of the event (the PM site's grey "Speech" card, logos, placeholders)
GENERIC_IMG = re.compile(r"overlay-base64|PM_Speech|PM_Statement|PM_Readout|PM_News|default[-_]?(share|social|og)|og[-_]?default|"
                         r"social[-_]?share[-_]?default|placeholder|/logos?[/_.-]|logo\.(png|jpg|svg)|fallback", re.I)


WHY = ""  # why the last build_story() returned nothing (recorded for live/auto.json "considered")
RELAXED = False  # set by auto_stories() for the never-stale fallback (see NEVER A MONTH-OLD HEADLINE there)


def build_story(g, now, imgdir, prev):
    import autoupdate as au
    import gap_check as gc
    from collections import Counter
    global WHY
    got = core_rows(g)
    if not got or not got[0]:
        WHY = "its headlines don't share a name often enough to be sure they are one story"
        return None
    rows, core = got
    if not rows:
        WHY = "no usable reports"
        return None
    if not g.get("theme"):  # a named theme's reports already match both sides of it
        rows = one_story(rows)  # EVERY REPORT IN A TOP STORY IS ABOUT THAT STORY
        seen_w = {x for r in rows for x in gc.names(r[2])}
        core = {x for x in core if x in seen_w} or core
    per = {}
    for r in rows:  # newest report from each newsroom
        per.setdefault(au.clean_outlet(r[1]), r)
    reps = free_first(sorted(per.values(), reverse=True))  # newest first, subscription pages after the free ones
    if len(reps) >= MIN_OUTLETS:
        with ThreadPoolExecutor(8) as ex:  # each report's own page: who wrote it, its opening sentence
            list(ex.map(lambda r: page_info(r[3]), reps[:14]))
    # a running event already named in lead_check.THEMES (one event, kept whole) is known news: two independent
    # newsrooms are enough to keep it a candidate (the Canada-EU summit fell off the top with two, Fri Oct 30, 2026)
    need = MIN_THEME_OUTLETS if g.get("theme") and g["theme"] not in SPLIT_THEMES else MIN_OUTLETS
    if RELAXED:
        need = 1  # the fallback: the story Canada's front pages lead with, even on one report (shown as "Top story")
    if len(reps) < need or independent(reps) < need:
        WHY = f"only {independent(reps)} independent report(s) ({len(reps)} sites)"
        return None  # one wire report republished by several sites is one report, not a top story
    first = min(rows)
    names = sorted(core or g["n"], key=len, reverse=True)[:6]
    key = "auto-" + hashlib.md5(first[3].encode()).hexdigest()[:8]
    old = next((s for s in prev if s.get("first", {}).get("url") == first[3]), None)
    # headline and summary: the newest report that has its own summary. A speech, statement, readout or news release
    # from a government site is the primary source, listed first under the story, but the headline, summary and photo
    # come from a newsroom's story built out of it (Hannah, Fri Oct 30, 2026: "when there is a speech, take a story
    # built out of it. the screen shot is dull ... grey screen with speech written on it").
    lead, info = reps[0], {}
    news_reps = [x for x in reps if not OFFICIAL_DOC.search(x[3]) and not is_primary(x)] or reps
    # A NATIONAL HEADLINE FOR A NATIONAL STORY (Hannah, Fri Nov 6, 2026: the federal budget was led by "Federal budget
    # promises: what does it mean for B.C.?", CityNews Vancouver's local angle, then by CBC North's N.W.T. angle). When a
    # story has SIX_SOURCES independent newsrooms or more, its headline comes from a national desk if one has a summary;
    # the city and regional angles stay in its list of reports.
    looks = [x for x in news_reps if not VIDEO.search(x[3] + " " + x[2])]
    if independent(reps) >= SIX_SOURCES:
        nat = [x for x in looks if NATIONAL_DESK.search(x[3]) and not LOCAL_DESK.search(x[3])]
        looks = nat[:5] + [x for x in looks if x not in nat]
    # A WAR IS ONE STORY (Hannah, Sat Jan 2, 2027): its headline is the war itself, newest first, not another front or
    # another country's reaction. Canada's own response is the Canadian angle on it (lead_check.war_headline())
    import lead_check as lc
    if g.get("theme") in lc.WAR_NAMES:
        # every report on the war can give the headline, not only each newsroom's newest
        itself = [x for x in rows if lc.war_headline(g["theme"], x[2]) and not CAN_TIE.search(x[2]) and not VIDEO.search(x[3] + " " + x[2]) and not OFFICIAL_DOC.search(x[3])]
        itself = lc.war_lead_order(itself, rows) if itself else []

        def has_picture(x):  # so the top of the page is not left without one
            pi = page_info(x[3]) or {}
            return bool(pi.get("img")) and len(pi.get("desc", "")) >= 40 and not other_event(clean(x[2]), pi.get("caption"), pi.get("alt")) and not unfit_photo(pi.get("caption"), pi.get("alt"))
        withpic = next(([x] for x in itself[:8] if has_picture(x)), [])
        itself = withpic + [x for x in itself if x not in withpic]
        looks = itself[:6] + [x for x in looks if x not in itself and not CAN_TIE.search(x[2])] or looks
    for r in looks[:8]:
        pi = page_info(r[3])
        if len(pi.get("desc", "")) >= 40:
            lead, info = r, pi
            break
    # A FRESH PICTURE ON A BREAKING STORY: a new photo from the story's reports every PHOTO_ROTATE_MINUTES
    # A CRIME OR DEATH HEADLINE CARRIES ONLY ITS OWN PHOTO (Dec 30, 2026): never one borrowed from another report
    grave = bool(CRIME_HEAD.search(clean(lead[2])) or DEATH_HEAD.search(clean(lead[2])))
    if grave and old and ((old.get("photo") or {}).get("url") != lead[3]):
        old = dict(old, photo=None, photo_seen=[])
    photo, photo_seen = pick_photo(key, [lead] + ([] if grave else [x for x in news_reps if x is not lead]), old, imgdir, datetime.now(timezone.utc), info)
    photos = pick_reel(key, [lead] + [x for x in news_reps if x is not lead], photo, imgdir, info)
    if CRIME_HEAD.search(clean(lead[2])) and not photos:
        photo = None  # a crime headline with no captioned photo of its own shows no photo
    # the main photo is the reel's first: the headline's own picture (EVERY PHOTO MATCHES THE HEADLINE, Nov 4, 2026)
    if photos:
        photo = dict(photos[0], since=(photo or {}).get("since") if (photo or {}).get("src") == photos[0]["src"] else datetime.now(timezone.utc).isoformat())
    newest = max(r[0] for r in reps)
    # What each newsroom reports: every outlet's own lead sentence (og:description), side by side
    with ThreadPoolExecutor(6) as ex:
        infos = list(ex.map(lambda r: page_info(r[3]), reps[:8]))
    descs, seen_d = {}, set()
    for r, pi in zip(reps[:8], infos):
        d = (pi or {}).get("desc", "")
        k = re.sub(r"\W", "", d.lower())[:80]
        if len(d) >= 40 and k not in seen_d:
            seen_d.add(k)
            descs[r[3]] = d if len(d) <= 300 else d[:300].rsplit(" ", 1)[0] + "…"
    return {
        "key": key, "place": crime_place(clean(lead[2])), "words": names, "score": g["score"], "outlets": independent(reps), "carriers": len(per),
        # Breaking only when several newsrooms are reporting it on their own and the newest is under an hour old
        "tag": "Breaking" if independent(reps) >= BREAKING_INDEPENDENT and (now - newest).total_seconds() < BREAKING_MIN * 60 else "Developing",
        "title": clean(lead[2]), "url": lead[3], "outlet": au.clean_outlet(lead[1]), "t": w.eastern(lead[0]), "iso": lead[0].isoformat(),
        "summary": info.get("desc", ""),
        "first": {"outlet": au.clean_outlet(first[1]), "url": first[3], "t": w.eastern(first[0]), "title": clean(first[2]), "iso": first[0].isoformat()},
        "newest": newest.isoformat(), "photo": photo, "photo_seen": photo_seen, "photos": photos,
        "independent": independent(reps),
        "reports": [{"t": w.eastern(r[0]), "iso": r[0].isoformat(), "outlet": au.clean_outlet(r[1]), "title": clean(r[2]), "url": r[3],
                     "desc": descs.get(r[3], "")} for r in reps[:14]],
        # one entry per independent report; copies listed under it ("also run by")
        "sources": [{"t": w.eastern(g_[0][0]), "primary": is_primary(g_[0]), "outlet": au.clean_outlet(g_[0][1]), "title": clean(g_[0][2]), "url": g_[0][3],
                     "desc": descs.get(g_[0][3], "") or (INFO_CACHE.get(g_[0][3]) or {}).get("desc", ""),
                     "wire": source_of(g_[0]) if source_of(g_[0]) in [n_ for n_, _ in WIRE_NAME] else "",
                     "by": [{"outlet": au.clean_outlet(x[1]), "src": source_of(x), "byline": (INFO_CACHE.get(x[3]) or {}).get("by", "")} for x in g_],
                     "copies": [{"outlet": au.clean_outlet(x[1]), "url": x[3]} for x in g_[1:]]} for g_ in report_groups(reps[:14])],
    }


SPLIT_THEMES = {"Canada and the U.S."}
# the Canada-U.S. trade talks themselves: one story inside the Canada-U.S. theme, whatever the headline's wording
TALKS = re.compile(r"\b(trade (?:talks|deal|negotiations?|agreement)|(?:a|the|new) deal\b|very close|good conversation|re-?engage\w*|negotiat\w+|Lutnick|LeBlanc|Hoekstra|Greer|CUSMA|USMCA|Keystone)", re.I)  # running themes made of many separate stories


def _split_themes(groups):
    """A running theme (e.g. Canada and the U.S.) is ranked as one group but holds many separate stories. Split it into
    its own stories (reports with near-identical headlines), biggest first, each keeping the theme's rank, so the
    Canada-U.S. stories of the day can be top stories (Hannah, Wed Oct 28: "so much coming out about the Canada-US
    relationship"). Only stories that name Canada are kept from a Canada theme."""
    import gap_check as gc
    out = []
    for g in groups:
        if g.get("one") or not g.get("theme") or g["theme"] not in SPLIT_THEMES:
            out.append(g)  # an ordinary story, or a theme that is one event (the Canada-EU summit): kept whole
            continue
        clusters = []
        # Hannah, Mon Nov 2, 2026: the Carney-Trump call, Trump's "very close to a deal" and the Lutnick report are one
        # story (the trade talks) told in different words; they are kept together, not split into one-outlet pieces.
        talks = {"rows": [], "k": set(), "t": "__talks__"}
        clusters.append(talks)
        for r in sorted(g["rows"], reverse=True):
            k = gc.keys(r[2])
            if TALKS.search(r[2]):
                talks["rows"].append(r); talks["k"] |= k
                continue
            for c in clusters:
                if len(k & c["k"]) >= 3 or re.sub(r"\W", "", r[2].lower()) == c["t"]:
                    c["rows"].append(r)
                    c["k"] |= k
                    break
            else:
                clusters.append({"rows": [r], "k": set(k), "t": re.sub(r"\W", "", r[2].lower())})
        subs = []
        for c in clusters:
            if not c["rows"] or not any(CAN_TIE.search(r[2]) for r in c["rows"]):
                continue
            subs.append({"rows": c["rows"], "n": set().union(*(gc.names(r[2]) for r in c["rows"])), "score": g["score"], "theme": g["theme"]})
        subs.sort(key=lambda c: len({r[1] for r in c["rows"]}), reverse=True)
        out += subs[:3]
    return out


# THE TARIFFS ON CANADA ARE ONE STORY (Thu Dec 31, 2026: the day before Trump's 50% tariffs on Canadian cars and steel,
# six newsrooms' reports were split into one-outlet pieces by their wording, so none qualified, and a street-racing crash
# and teens on the Lions Gate Bridge led the page). Every report on U.S. tariffs on Canada's goods is one story, like the
# trade talks. Tariffs on something else (copper from everywhere, China) stay their own story.
CA_TARIFFS = re.compile(r"(?=.*\btariffs?\b)(?=.*(?:\bCanad|\bauto(?:s|makers?)?\b|\bcars?\b|\bsteel\b|\balumin|\blumber\b|\bfurniture\b|\bOntario\b|\bWindsor\b))"
                        r"(?!.*\b(?:copper|China|Chinese|EU|Europe\w*|Mexic\w*|Japan\w*|India\w*|Brazil\w*|Korea\w*)\b)", re.I)


def _tariff_group(groups):
    """Pull every report on the U.S. tariffs on Canada out of the groups it was scattered in, into one group."""
    got, rest, score = {}, [], 0
    for g in groups:
        hit = [r for r in g["rows"] if CA_TARIFFS.search(r[2])]
        for r in hit:
            got.setdefault(r[3].split("?")[0], r)
        if hit:
            score = max(score, g.get("score") or 0)
        keep = [r for r in g["rows"] if r not in hit]
        if keep:
            rest.append(dict(g, rows=keep) if hit else g)
    rows = sorted(got.values(), reverse=True)
    if len({r[1] for r in rows}) < MIN_OUTLETS or not any(CAN_TIE.search(r[2]) for r in rows):
        return groups
    import gap_check as gc
    return [{"rows": rows, "n": set().union(*(gc.names(r[2]) for r in rows)), "score": score, "theme": "Canada and the U.S.", "one": True}] + rest


def auto_stories(groups, page, breaking, now, imgdir, prev):
    """The two biggest stories, built from the outlets' own reports. Skips a story already in the Breaking segment
    unless the hand-written top story is stale (then the auto version replaces it)."""
    m = re.search(r'data-lastdev="([^"]*)"', page)
    lastdev = ps.to_utc(m.group(1)) if m else None
    stale = lastdev is None or (now - lastdev).total_seconds() > TAKEOVER_HOURS * 3600
    rxs = []
    for st, words in breaking:
        if words:
            rxs.append((st, re.compile("|".join(re.escape(x) for x in words), re.I)))
    out, considered = [], []
    groups = _tariff_group(groups)
    for g in _split_themes(groups[:16]):
        lead_t = (g.get("lead") or [""])[0] if g.get("lead") else (sorted(g.get("rows") or [], reverse=True)[:1] or [("", "", "")])[0][2]
        hits = [st for st, rx in rxs if sum(1 for r in g["rows"] if rx.search(r[2])) >= 2]
        on_top = any(st["where"].startswith("Top") for st in hits)
        events = [st["where"].split("UPNEXT ")[-1].rstrip(")") for st in hits if not st["where"].startswith("Top")]
        if on_top and not stale:
            considered.append({"title": lead_t, "score": g.get("score"), "why": "already the hand-written top story"})
            continue  # the page already carries it, kept current by hand
        # A story with its own Breaking event stays a candidate: the page drops it from the top pair only while that
        # event is actually showing (otherwise the biggest story could vanish from the top of the page altogether).
        try:
            s = build_story(g, now, imgdir, prev)
        except Exception as e:
            print("auto story failed:", e)
            s = None
        if not s:
            considered.append({"title": lead_t, "score": g.get("score"), "why": "not built: " + (WHY or "error")})
        if s:
            s["replaces_top"] = on_top
            s["events"] = events
            s["theme"] = g.get("theme") or ""
            s["on_canada"] = bool(g.get("one"))  # the tariffs on Canada: Canadian, whatever the headline's wording
            out.append(s)
        if len(out) >= CANDIDATES:
            break  # more than two: pick_by_canada() keeps the two with Canadian ties first
    # NEVER A MONTH-OLD HEADLINE (Hannah, Sat Nov 28, 2026: "it has old news as the headline about the bc dog rescuer
    # killed in ukraine"). On a quiet night no story reaches MIN_OUTLETS independent newsrooms, so nothing was built and
    # the page fell back to the hand-written top story from Oct. 27. When the hand-written story is stale and nothing
    # qualified, the biggest story on the front pages right now still leads: built from the outlets' own reports with
    # the bar lowered to one report, and labelled "Top story", never "Breaking" (one wire report is not breaking news).
    global RELAXED
    if stale and not out:
        RELAXED = True
        try:
            for g in _split_themes(groups[:16]):
                try:
                    s = build_story(g, now, imgdir, prev)
                except Exception as e:
                    print("fallback story failed:", e)
                    s = None
                if s:
                    s.update(tag="Top story", replaces_top=True, events=[], theme=g.get("theme") or "", fallback=True)
                    out.append(s)
                if len(out) >= 2:
                    break
        finally:
            RELAXED = False
    return {"takeover": bool(stale and out), "stale_since": lastdev.isoformat() if lastdev else None, "stories": out, "considered": considered}


def yt_uploads(addr):
    x = curl("https://www.youtube.com/" + addr + "/videos")
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', x)
    name = clean(ps.meta(x, "og:title"))
    if not m:
        return name, []
    d = json.loads(m.group(1))
    out = []

    def walk(o):
        if isinstance(o, dict):
            if "lockupViewModel" in o:
                v = o["lockupViewModel"]
                md = v.get("metadata", {}).get("lockupMetadataViewModel", {})
                parts = [p.get("text", {}).get("content", "") for row in md.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
                         for p in row.get("metadataParts", [])]
                dur = ""
                for b in re.findall(r'"thumbnailBadgeViewModel":\{"text":"([^"]+)"', json.dumps(v))[:1]:
                    dur = b
                out.append((v.get("contentId"), md.get("title", {}).get("content", ""), parts, dur))
            for y in o.values():
                walk(y)
        elif isinstance(o, list):
            for y in o:
                walk(y)
    walk(d)
    return name, out


def age_minutes(parts):
    for p in parts:
        m = re.match(r"(?:Streamed )?(\d+)\s*(second|sec|minute|min|hour|h|day|d|week|w)s?\b\.? ago", (p or "").replace("\xa0", " "), re.I)
        if m:
            n, u = int(m.group(1)), m.group(2).lower()
            return n * {"second": 0, "sec": 0, "minute": 1, "min": 1, "hour": 60, "h": 60, "day": 1440, "d": 1440, "week": 10080, "w": 10080}[u]
    return None


# Hannah, Wed Oct 28, 2026: "I went to watch the BBC News, but it says the uploader wouldn't allow this in our country.
# If that is the case, don't make it available on the website." Every YouTube clip and live stream is checked against
# the countries its uploader allows (YouTube's own availableCountries list on the video's page). Not allowed in Canada:
# never shown. Readers are in Canada; these runs are not, so the list is what decides, never this run's own access.
GEO_CACHE = {"-NabWfv-VdA": "blocked"}  # BBC News live stream: Hannah found it blocked in Canada (Wed Oct 28, 2026)


def yt_check(vid):
    """Will this YouTube video actually play for a reader in Canada? (Hannah, Wed Oct 28, 2026: "in the code, check the
    video to make sure it will run before you put it on the site.") Read from the video's own YouTube page:
      ok         plays (status OK, not private or removed, no sign-in or age gate, allowed in Canada)
      blocked    the uploader does not allow it in Canada
      unplayable removed, private, members-only, age-restricted (needs a sign-in) or otherwise won't play
      unknown    YouTube's page could not be read this run
    Also records, in YT_INFO[vid]: live (on air now), offline (a stream that is not on air), embed (can play inside our page)."""
    if vid in GEO_CACHE:
        return GEO_CACHE[vid]
    x = ""
    for _ in range(2):
        x = curl(f"https://www.youtube.com/watch?v={vid}&hl=en&gl=CA")
        if '"playabilityStatus"' in x:
            break
    res = "unknown"
    info = {}
    if '"playabilityStatus"' in x:
        m = re.search(r'"availableCountries":\[([^\]]*)\]', x)
        ps_ = re.search(r'"playabilityStatus":\{"status":"(\w+)"(?:,"reason":"([^"]*)")?', x)
        status, reason = (ps_.group(1), ps_.group(2) or "") if ps_ else ("", "")
        info = {"live": '"isLiveNow":true' in x or '"isLive":true' in x, "offline": status == "LIVE_STREAM_OFFLINE",
                "embed": '"playableInEmbed":false' not in x, "status": status, "reason": reason}
        if m and m.group(1).strip() and '"CA"' not in m.group(1):
            res = "blocked"
        elif re.search(r"country", reason, re.I) or re.search(r"not (?:made this video )?available in your country|blocked it in your country", x, re.I):
            res = "blocked"
        elif BOT_WALL.search(reason) or BOT_WALL.search(x[:400000]) and status in ("LOGIN_REQUIRED", "ERROR", ""):
            res = "unknown"  # YouTube asked THIS run to prove it is not a bot; says nothing about the video
        elif status in ("ERROR", "UNPLAYABLE", "LOGIN_REQUIRED", "AGE_CHECK_REQUIRED", "CONTENT_CHECK_REQUIRED") and DEAD_REASON.search(reason):
            res = "unplayable"  # removed, private, members-only or age-restricted: a reader can't play it either
        elif status in ("OK", "LIVE_STREAM_OFFLINE"):
            res = "ok"
    if res == "unknown":
        res = oembed_check(vid)
        info = info or {}
        info.setdefault("embed", res != "noembed")
        if res == "noembed":
            res = "ok"
    YT_INFO[vid] = info
    GEO_CACHE[vid] = res
    return res


YT_INFO = {}
BOT_WALL = re.compile(r"confirm (?:you(?:'|’)re|that you(?:'|’)re|you are) not a bot|unusual traffic|Sign in to confirm", re.I)
DEAD_REASON = re.compile(r"private|removed|no longer available|terminated|deleted|members|age|inappropriate|copyright|does not exist|unavailable", re.I)


def oembed_check(vid):
    """When YouTube won't show this run the video page, its oEmbed answer still says whether the video exists and may be
    played in other sites: 200 ok, 401/403 exists but not embeddable, 404/400 gone. Country limits are not in it, so a
    video only this says is fine stays 'unknown' for the country check (see geo_filter)."""
    r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-m", "15", "-A", UA, "-w", "%{http_code}",
                        f"https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v={vid}"], capture_output=True, text=True)
    code = r.stdout.strip()
    return {"200": "unknown", "401": "noembed", "403": "noembed", "404": "unplayable", "400": "unplayable"}.get(code, "unknown")


yt_in_canada = yt_check  # older name, used by tools/network_youtube.py


def geo_filter(items, key, label, keep_unknown=None):
    """Keep only the videos that will play: never one that is blocked in Canada or removed, private or gated. A video
    whose page YouTube walled off from this run is kept only when oEmbed confirms it exists and plays."""
    ids = [key(i) for i in items]
    with ThreadPoolExecutor(8) as ex:
        verdicts = dict(zip(ids, ex.map(lambda v: yt_check(v) if v else "ok", ids)))
    kept = []
    for i in items:
        v = verdicts.get(key(i))
        if v == "ok" or v == "unknown":  # unknown = exists and plays elsewhere; country could not be read this run
            kept.append(i)
        else:
            why = {"blocked": "not available in Canada", "unplayable": "won't play: " + (YT_INFO.get(key(i), {}).get("reason") or YT_INFO.get(key(i), {}).get("status") or "")}.get(v, "could not be checked yet")
            print(f"{label}: held back ({why}): {i.get('o') or i.get('net')}: {(i.get('t') or i.get('title') or '')[:70]}")
    return kept


UPLOADS = []  # every upload in the last 24 hours from the networks' official channels (for videos on top stories)


def clips(page, prev_clips, now):
    import network_youtube as ny
    have = set(re.findall(r"youtube\.com/watch\?v=([A-Za-z0-9_-]{11})", page))
    prev = {c["id"]: c for c in prev_clips}
    out = []

    def one(ch):
        net, addr, region = ch
        try:
            name, ups = yt_uploads(addr)
        except Exception:
            return []
        if name.lower() not in [n.lower() for n in ny.OFFICIAL.get(net, [])] and name.lower() != net.lower():
            print(f"clips: skipped {net}: channel page says {name!r}")
            return []
        got = []
        for vid, title, parts, dur in ups:
            mins = age_minutes(parts)
            if vid and mins is not None and mins <= 24 * 60 and not SKIP_CLIP.search(title):
                UPLOADS.append({"o": net, "u": f"https://www.youtube.com/watch?v={vid}", "id": vid, "t": clean(title), "img": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                                "rec": bool(re.match(r"\s*(?:🔴\s*)?(?:LIVE|Live|WATCH LIVE|Watch live)\b", title)), "mins": mins})
            if not vid or mins is None or mins > CLIP_HOURS * 60 or SKIP_CLIP.search(title) or vid in have or len(got) >= CLIPS_PER_NET:
                continue  # Watch shows CLIPS_PER_NET per network; the rest still count for videos on top stories (UPLOADS)
            if re.fullmatch(r"\d+:\d\d:\d\d", dur or "") and int(dur.split(":")[0]) >= 3:
                continue  # a long livestream recording, not a clip
            up = now - timedelta(minutes=mins)
            p = prev.get(vid, {})
            rec = bool(re.match(r"\s*(?:🔴\s*)?(?:LIVE|Live|WATCH LIVE|Watch live)\b\s*(?:@[^:|]*)?[:|\-–—]", title))
            if rec:  # "Live: …" on a finished upload is a recording of a stream that has ended, not live
                title = re.sub(r"^\s*(?:🔴\s*)?(?:LIVE|Live|WATCH LIVE|Watch live)\b\s*(?:@[^:|]*)?[:|\-–—]\s*", "", title)
            got.append({"id": vid, "r": region, "o": net, "t": clean(title), "rec": rec, "d": dur if re.fullmatch(r"\d{1,2}:\d\d(:\d\d)?", dur or "") else "",
                        "u": f"https://www.youtube.com/watch?v={vid}", "img": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "up": (up - timedelta(hours=4 if _dst(up) else 5)).date().isoformat(),
                        "added": p.get("added") or now.isoformat(), "pic": "globe"})
        return got

    with ThreadPoolExecutor(8) as ex:
        for got in ex.map(one, CHANNELS):
            out += got
    for c in out:  # a clip already checked on an earlier run keeps its verdict
        if prev.get(c["id"], {}).get("geo") in ("ok", "blocked"):
            GEO_CACHE.setdefault(c["id"], prev[c["id"]]["geo"])
    out = geo_filter(out, lambda c: c["id"], "clips", keep_unknown=lambda c: prev.get(c["id"], {}).get("geo") == "ok")
    for c in out:
        c["geo"] = GEO_CACHE.get(c["id"], "unknown")
    order = {"ca": 0, "us": 1, "world": 2}
    out.sort(key=lambda c: (order[c["r"]], c["added"]), reverse=False)
    return out


def _dst(dt):
    import autoupdate as au
    return au._dst(dt)


def ledes(now, prev):
    prevm = {l["u"]: l for l in prev}
    out = []

    def one(f):
        outlet, url = f
        for dt, o, title, link in w.rss(outlet, url)[:6]:
            if not dt or (now - dt).total_seconds() > 18 * 3600 or re.search(r"/opinion|/video/|/podcast|/sports?/|/entertainment|/outkick|-betting/", link):
                continue
            # no sports, and no promo for the newsroom's own show ("This week on 'Sunday Morning'" was CBS's "top story", Jan 2, 2027)
            if SPORT.search(title) or re.search(r"^(?:this week on|tonight on|coming up on|how to watch|full (?:episode|transcript|broadcast)|transcript:)", clean(title), re.I):
                continue
            if link in prevm:
                return prevm[link]
            info = page_info(link)
            return {"o": outlet, "h": clean(title), "u": link, "img": info.get("img", ""), "w": w.eastern(dt), "iso": dt.isoformat()}
        return None

    with ThreadPoolExecutor(7) as ex:
        out = [x for x in ex.map(one, US_FEEDS) if x]
    return out


# ===== Think tanks & white papers: newest publications from institutes across the spectrum (their own titles and
# summaries), at most 2 per institute, last 14 days.
THINK_TANKS = [
    ("C.D. Howe Institute", "Toronto", "https://cdhowe.org/feed/"), ("Fraser Institute", "Vancouver", "https://www.fraserinstitute.org/rss.xml"),
    ("Macdonald-Laurier Institute", "Ottawa", "https://macdonaldlaurier.ca/feed/"),
    ("Canadian Centre for Policy Alternatives", "Ottawa", "https://www.policyalternatives.ca/feed/"),
    ("Public Policy Forum", "Ottawa", "https://ppforum.ca/feed/"), ("Broadbent Institute", "Ottawa", "https://www.broadbentinstitute.ca/feed"),
    ("Frontier Centre for Public Policy", "Winnipeg", "https://fcpp.org/feed/"), ("IRPP", "Montreal", "https://irpp.org/feed/"),
    ("Montreal Economic Institute", "Montreal", "https://www.iedm.org/feed/"), ("CIGI", "Waterloo", "https://www.cigionline.org/rss/"),
    ("AEI", "Washington", "https://www.aei.org/feed/"), ("Heritage Foundation", "Washington", "https://www.heritage.org/rss"),
    ("Brookings", "Washington", "https://www.brookings.edu/feed/"), ("CSIS", "Washington", "https://www.csis.org/rss.xml"),
    ("Atlantic Council", "Washington", "https://www.atlanticcouncil.org/feed/"), ("Peterson Institute", "Washington", "https://www.piie.com/rss/update.xml"),
    ("Pew Research Center", "Washington", "https://www.pewresearch.org/feed/"), ("Bruegel", "Brussels", "https://www.bruegel.org/rss.xml"),
    ("Lowy Institute", "Sydney", "https://www.lowyinstitute.org/the-interpreter/rss.xml"),
]
NOT_PAPER = re.compile(r"^(Test|Session \d|\d{4}$|Podcast|Event|Webinar|Watch|Video|Lines that landed)|/events?/|/podcasts?/|/video/|/media-coverage/|/in-the-media/", re.I)


def rss_desc(url):
    """Items with their own descriptions: [(dt, title, link, description)]."""
    x = curl(url)
    out = []
    for it in re.findall(r"<item\b.*?</item>|<entry\b.*?</entry>", x, re.S):
        g = lambda tag: (re.search(r"<%s\b[^>]*>(.*?)</%s>" % (tag, tag), it, re.S) or [None, ""])[1]
        title = clean(re.sub(r"<!\[CDATA\[|\]\]>", "", g("title")))
        link = clean(re.sub(r"<!\[CDATA\[|\]\]>", "", g("link"))) or (re.search(r'<link[^>]+href="([^"]+)"', it) or [None, ""])[1]
        desc = re.sub(r"<[^>]+>", " ", _h.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", g("description") or g("summary"))))
        dt = w.to_utc(g("pubDate") or g("published") or g("updated") or g("dc:date"))
        if title and link:
            out.append((dt, title, link, clean(desc)))
    return out


def papers(page, now):
    def one(t):
        inst, place, url = t
        got = []
        for dt, title, link, desc in rss_desc(url):
            if not dt or (now - dt).days > 14 or NOT_PAPER.search(title) or NOT_PAPER.search(link) or link in page or FRENCH_TEXT.search(title):
                continue
            g = desc if len(desc) >= 40 else ""
            if len(g) > 320:
                g = g[:320].rsplit(" ", 1)[0] + "…"
            day = dt - timedelta(hours=4 if _dst(dt) else 5)
            got.append({"inst": inst, "place": place, "kind": "Publication", "by": "", "date": day.strftime("%b. ") + str(day.day) + day.strftime(", %Y"),
                        "d": day.date().isoformat(), "pic": "chart", "u": link, "t": title, "g": g, "auto": True})
            if len(got) >= 2:
                break
        return got
    out = []
    with ThreadPoolExecutor(10) as ex:
        for got in ex.map(one, THINK_TANKS):
            out += got
    out.sort(key=lambda p: p["d"], reverse=True)
    return out[:14]


# ===== Editorials: the day's editorials and columns, one per outlet, left and right, Canadian first. Their own headlines.
OPINION_FEEDS = [
    ("Toronto Star", "https://www.thestar.com/search/?f=rss&t=article&c=opinion*&l=50&s=start_time&sd=desc"),
    ("National Post", "https://nationalpost.com/category/opinion/feed"), ("Toronto Sun", "https://torontosun.com/category/opinion/feed"),
    ("Ottawa Citizen", "https://ottawacitizen.com/category/opinion/feed"), ("Calgary Herald", "https://calgaryherald.com/category/opinion/feed"),
    ("Edmonton Journal", "https://edmontonjournal.com/category/opinion/feed"), ("Vancouver Sun", "https://vancouversun.com/category/opinion/feed"),
    ("The Globe and Mail (subscribers)", "https://www.theglobeandmail.com/arc/outboundfeeds/rss/category/opinion/editorials/"),
    ("The Hub", "https://thehub.ca/feed/"),
    ("The New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/Opinion.xml"), ("Fox News", "https://moxie.foxnews.com/google-publisher/opinion.xml"),
    ("The Wall Street Journal (subscribers)", "https://feeds.content.dowjones.io/public/rss/RSSOpinion"),
    ("Washington Examiner", "https://www.washingtonexaminer.com/section/opinion/feed/"), ("The Guardian", "https://www.theguardian.com/commentisfree/rss"),
]


def editorials(page, now):
    def one(f):
        outlet, url = f
        best = None
        for dt, o, title, link in w.rss(outlet, url):
            if not dt or (now - dt).total_seconds() > 30 * 3600 or re.search(r"/video/|/podcast|Lines that landed|letters?\b", link + " " + title, re.I):
                continue
            ed = bool(re.search(r"/editorials?/|^Editorial|The Guardian view|^Opinion \| The Post’s View|Star editorial", link + " " + title, re.I))
            m = re.match(r"^([A-Z][\w.'’-]+(?: [A-Z][\w.'’-]+)?):\s+(.*)$", title)
            if m and m.group(1).lower() in ("editorial", "opinion", "analysis", "letters"):
                ed = ed or m.group(1).lower() == "editorial"
                kind, head = ("Editorial" if ed else m.group(1).title()), m.group(2)
            elif m:
                kind, head = "Column · " + m.group(1).title(), m.group(2)
            else:
                kind, head = ("Editorial" if ed else "Opinion"), re.sub(r"\s*\|\s*Opinion$", "", title)
            row = [outlet, kind, clean(head), link, dt.isoformat()]
            if ed:
                return row
            best = best or row
        return best
    with ThreadPoolExecutor(8) as ex:
        out = [x for x in ex.map(one, OPINION_FEEDS) if x and x[3] not in page]
    return out[:10]


# ===== Canada and the U.S.: the newest reports on the relationship, and how U.S. newsrooms are covering Canada.
CANUS = re.compile(r"CUSMA|USMCA|tariff|softwood|Hoekstra|LeBlanc|trade (?:talks|deal|war)|51st state|Canada-U\.S\.|Canada–U\.S\.|"
                   r"Canadian (?:steel|aluminum|lumber|dairy)|Keystone|NORAD|border", re.I)
CANADA_WORD = re.compile(r"\bCanad(?:a|ian|ians|a's|a’s)\b|\bCarney\b|\bOttawa\b|\bAlberta\b|\bQuebec\b|\bOntario\b|\bToronto\b|\bB\.C\.\b|British Columbia")
# (Sun Nov 8, 2026: the list found nothing for days, so "How U.S. media see Canada" sat on Oct. 24-27 cards; more U.S. newsrooms)
US_OUTLETS = re.compile(r"^(CBS News|ABC News|NBC News|PBS News\w*|Fox News|Fox Business|The Hill|NPR|Axios|CNN|CNBC|The Associated Press|"
                        r"Politico|Bloomberg|The Washington Post|Washington Post|The New York Times|New York Times|The Wall Street Journal|"
                        r"Wall Street Journal|USA Today|Newsweek|MS NOW|MSNBC|NewsNation|The Atlantic|Time|Deseret News|Washington Examiner|"
                        r"The Daily Beast|Semafor|Breitbart|National Review|The Free Press)\b", re.I)


def canus_all(items, now, prev):
    c = canus(items, now)
    every = c.pop("every", None) or c["talks"]
    for name, f in (("changes", lambda: canus_changes(every, prev)), ("dates", lambda: canus_dates(every, now, prev))):
        try:
            c[name] = f()
        except Exception as e:
            print("canus", name, "failed:", e)
            c[name] = (prev or {}).get(name) or []
    return c


# THE CANADA-U.S. SECTION KEEPS ITSELF CURRENT (Hannah, Sat Jan 2, 2027: "yes please" to current tariffs and coming dates,
# kept up by the code; its figures had been sitting since Oct. 27). Three things run on every update:
#   changes: a headline that gives a new tariff rate goes under the figure it is about ("Newer: ..."), newest first, and is
#            kept for CHANGE_DAYS, so a figure is never left standing after the news has moved on;
#   notices: the U.S. Federal Register, where a tariff legally starts, is read for new notices on Canada; one with a start
#            date joins "What comes next" by itself;
#   dates:   a coming date written in a Canada-U.S. trade headline joins "What comes next", credited and linked.
# index.html (canusLive) places them. Nothing is written by the code: every line is the newsroom's or the notice's own.
CHANGE_DAYS = 60
RATE = re.compile(r"\b\d{1,3}(?:\.\d+)?(?:\s*[-–]?\s*(?:%|per ?cent|percent))", re.I)
CANUS_TOPICS = [("lumber", re.compile(r"\b(lumber|softwood|cabinets?|vanit(?:y|ies)|furniture|copper)\b", re.I)),
                ("autos", re.compile(r"\b(autos?|cars?|vehicles?|automotive|auto parts)\b", re.I)),
                ("metals", re.compile(r"\b(steel|alumin(?:i)?um)\b", re.I)),
                ("counter", re.compile(r"\b(counter-?tariffs?|retaliat\w+|Canada'?s? (?:imposes?|raises?|hits? back))\b", re.I)),
                ("cusma", re.compile(r"\b(CUSMA|USMCA)\b")), ("goods", re.compile(r"\b(Canadian goods|dairy|alcohol|tariff list|section 338)\b", re.I))]
MEASURE = re.compile(r"\b(raises?|rais(?:ed|ing)|hikes?|cuts?|lowers?|lifts?|impos\w+|announc\w+|signs?|signed|takes? effect|in effect|begins?|starts?|delays?|pauses?|"
                     r"suspends?|scraps?|drops?|doubles?|to hit|hits|sets?|slaps?|new)\b", re.I)


def canus_changes(talks, prev):
    got = []
    for x in talks:
        t = x["title"]
        topic = next((n for n, rx in CANUS_TOPICS if rx.search(t)), "")
        if topic and MEASURE.search(t) and (RATE.search(t) or topic == "cusma") and not re.search(r"\b(threat\w*|could|may|might|if|would|calls? for|urges?|should|demands?)\b|\?", t, re.I):
            got.append(dict(x, topic=topic))
    have = {x["url"] for x in got}
    got += [x for x in ((prev or {}).get("changes") or []) if x.get("url") not in have]
    lim = (datetime.now(timezone.utc) - timedelta(days=CHANGE_DAYS)).isoformat()
    got = sorted((x for x in got if x.get("iso", "") > lim), key=lambda x: x["iso"], reverse=True)
    out, n = [], {}
    for x in got:
        if n.get(x["topic"], 0) < 3 and not any(same_report(x["title"], y["title"]) for y in out):
            out.append(x)
            n[x["topic"]] = n.get(x["topic"], 0) + 1
    return out


def title_date(title, pub):
    """A coming date written in a headline ("... on Jan. 12", "... starting March 4, 2027"), within six months, or None."""
    m = re.search(r"\b(?:on|by|from|until|starting|effective|begins?|set for|due)\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:,?\s*(20\d\d))?\b", title, re.I)
    if not m:
        return None
    try:
        y = int(m.group(3) or pub.year)
        d = datetime(y, MONTHS[m.group(1).lower()], int(m.group(2)), tzinfo=timezone.utc)
        if not m.group(3) and (pub - d).days > 180:
            d = d.replace(year=y + 1)  # "Jan. 12" in a December headline
    except ValueError:
        return None
    return d if 0 <= (d - pub).days <= 183 else None


def canus_dates(talks, now, prev):
    import urllib.parse
    out = []
    for x in talks:
        d = title_date(x["title"], datetime.fromisoformat(x["iso"]))
        if d:
            out.append({"date": d.date().isoformat(), "title": x["title"], "outlet": x["outlet"], "url": x["url"]})
    ok = False
    for term in ('"Canada" tariff automobile', '"products of Canada" duty', '"Canada" "joint review" USMCA'):
        q = urllib.parse.urlencode([("conditions[term]", term), ("conditions[publication_date][gte]", (now - timedelta(days=45)).date().isoformat()), ("order", "newest"),
                                    ("per_page", "20")] + [("fields[]", f) for f in ("title", "publication_date", "effective_on", "html_url", "abstract")])
        try:
            j = json.loads(curl("https://www.federalregister.gov/api/v1/documents.json?" + q, 20) or "")
            ok = True
        except Exception:
            continue
        for r in j.get("results") or []:
            t = (r.get("title") or "") + " " + (r.get("abstract") or "")
            if not re.search(r"\bCanad", t) or not re.search(r"tariff|dut(?:y|ies)|imports?|USMCA", t, re.I) or re.search(r"antidumping|countervailing|administrative review", t, re.I):
                continue
            d = r.get("effective_on") or r.get("publication_date")
            if d and d >= (now - timedelta(days=1)).date().isoformat():
                out.append({"date": d, "title": clean(r["title"]), "outlet": "U.S. Federal Register", "url": r["html_url"], "official": True})
    if not ok:
        out += [x for x in ((prev or {}).get("dates") or []) if x.get("official")]
    today = (now - timedelta(hours=5)).date().isoformat()
    keep = {x["url"] for x in out}
    out += [x for x in ((prev or {}).get("dates") or []) if x["url"] not in keep and x["date"] >= today]  # a date found earlier stays until it passes
    done, res = set(), []
    for x in sorted(out, key=lambda x: (x["date"], not x.get("official"))):
        if x["date"] >= today and not any(x["date"] == y["date"] and len(_link_words(x["title"]) & _link_words(y["title"])) >= 3 for y in res):
            res.append(x)
    return res[:6]


def canus(items, now):
    import autoupdate as au
    talks, usm, seen = [], [], set()
    for dt, outlet, title, link, k in items:
        if (now - dt).total_seconds() > 4 * 86400 or not au.ok_item(outlet, link) or au.OPINION.search(title + " " + link):
            continue
        t = re.sub(r"\W", "", title.lower())
        if t in seen:
            continue
        if US_OUTLETS.search(au.clean_outlet(outlet)) and CANADA_WORD.search(title) and not SPORT.search(title + " " + link):
            seen.add(t)
            usm.append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": au.clean_outlet(outlet), "title": clean(title), "url": link})
        elif CANUS.search(title) and (CANADA_WORD.search(title) or "Hoekstra" in title or "CUSMA" in title) and not au.FRENCH.search(outlet):
            seen.add(t)
            talks.append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": au.clean_outlet(outlet), "title": clean(title), "url": link})
    return {"talks": talks[:8], "usmedia": usm[:8], "every": talks + usm}


# ===== The 60-second brief, by itself: the biggest stories now, each attributed to the newsroom whose headline it reads.
DATELINE = re.compile(r"^\s*(?:[A-Z][A-Z .'’-]{2,40}(?:,\s*[A-Z][\w.]+)?\s*(?:\((?:AP|CP|Reuters|AFP)\)\s*)?[—–-]+\s*)")
LIVE_HEAD = re.compile(r"^(?:LIVE(?: UPDATES)?|Live updates?|Live|WATCH|Watch|Video|Analysis|Opinion)\s*[:|—–-]\s*|\s*[:|—–-]\s*(?:live updates?|live)\s*$|\.?\s*Live updates? here\.?$|\blive updates?:\s*", re.I)
SAYS = re.compile(r"\b(?:says?|said|reports?|reported|according to|told)\b", re.I)


def spoken_line(rows, group):
    """One brief line as Hannah would say it on air (Hannah, Thu Oct 29, 2026: "It still doesn't sound like my voice"):
    a full sentence from the newsroom's own opening line, not a headline, credited at the end the way a newsreader
    does ("..., The Canadian Press reports."), to the wire that wrote it when it is a wire story."""
    import autoupdate as au
    r = max(group, key=lambda x: x[0])  # the newest copy: wire stories are updated through the day
    credit = source_of(group[0]) if source_of(group[0]) in WIRE_NAMES else source_of(r)
    credit = credit if credit in WIRE_NAMES else au.clean_outlet(r[1]).split(" / ")[0]
    info = page_info(r[3]) or {}
    desc = DATELINE.sub("", info.get("desc") or "").strip()
    first = re.split(r"(?<=[.?!])\s+(?=[A-Z“\"])", desc)[0] if desc else ""
    words_ = len(first.split())
    import gap_check as gc
    on_topic = len((gc.keys(first) | gc.names(first)) & (gc.keys(r[2]) | gc.names(r[2]))) >= 2  # news, not a teaser
    if 8 <= words_ <= 38 and on_topic and not re.search(r"\?$|^(?:Here|This|Watch|Listen|Read|Click|Sign|Get|Subscribe)\b", first):
        sent = first.rstrip(" .")
    else:
        # the news headline the other newsrooms agree with, not a feature or teaser headline
        pool = [x for x in (rows or group) if not LIVE_HEAD.search(x[2])] or list(rows or group)
        kk = lambda t: {k_ for k_ in gc.keys(t) | gc.names(t) if k_ not in WEAK}
        best = max(pool, key=lambda x: (sum(len(kk(x[2]) & kk(y[2])) for y in pool if y is not x), -len(x[2])))
        sent = LIVE_HEAD.sub("", clean(best[2])).strip(" .:")
        r = best
        credit = source_of(best) if source_of(best) in WIRE_NAMES else au.clean_outlet(best[1]).split(" / ")[0]
        sent = re.sub(r"(^|[\s(“\"])'", r"\1‘", sent).replace("'", "’")
        return f"{sent}, {credit} reports."
    sent = re.sub(r"(^|[\s(“\"])'", r"\1‘", sent).replace("'", "’")  # opening single quotes the right way round
    closing = ""
    m = re.search(r'[.,]?\s*(["”])$', sent)
    if m:
        sent, closing = sent[: m.start()].rstrip(" .,"), "”"
    elif sent.count('"') % 2 or sent.count("“") > sent.count("”"):
        closing = "”"  # a quote the summary cut off: close it
    sent = sent.replace('"', "“", 1) if sent.count('"') == 1 else sent
    if SAYS.search(sent[-40:]):
        return sent + "." + closing
    return f"{sent},{closing} {credit} reports."


def brief(groups, now):
    import autoupdate as au
    loc = now - timedelta(hours=4 if _dst(now) else 5)
    part = "morning" if loc.hour < 12 else ("afternoon" if loc.hour < 17 else ("evening" if loc.hour < 21 else "night"))
    edition = f"{loc:%A} {part}, {loc:%B} {loc.day}"
    ca, other = [], []
    for g in groups[:16]:
        got = core_rows(g)
        rows = [r for r in (got[0] if got else []) if not VIDEO.search(r[3] + " " + r[2])]
        if len(rows) < MIN_OUTLETS:
            continue
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(lambda r: page_info(r[3]), rows[:10]))
        groups_ = report_groups(rows[:10])
        if len(groups_) < MIN_OUTLETS:
            continue
        # the most widely carried report (the wire story run everywhere, else the first posted)
        lead = max(groups_, key=lambda x: (len(x), -x[0][0].timestamp()))
        line = spoken_line(rows, lead)
        (ca if au.CANADA.search(" ".join(x[2] for x in rows[:4])) else other).append(line)
    stories = (ca[:4] + other[:3])[:6]
    if len(stories) < 3:
        return None
    lines = [{"morning": "Good morning.", "afternoon": "Good afternoon."}.get(part, "Good evening.") + " I’m Hannah Thibedeau, and this is your Palindrome News brief."]
    lines += stories
    lines.append("That’s your brief. We’ll keep watching, so you don’t have to.")
    return {"edition": edition, "lines": lines}


def ledes_from_fronts(res, now):
    """WHAT AMERICA'S NEWSROOMS ARE REALLY LEADING WITH (Sat Jan 2, 2027: it showed each newsroom's newest item, so CBS
    "led" with a book excerpt and Fox with a football preview on the day of the Iran war). The first real story on the
    newsroom's own front page takes the card. A newsroom whose front page can't be read shows its newest report."""
    fr = {re.sub(r"\W|news(?:hour)?$", "", f["o"].lower()): f for f in FRONTS or []}
    def good(t, u):
        return bool(u) and not SPORT.search(t + " " + u) and not NOT_NEWS.search(t + " " + u) and not re.search(r"/(?:video|videos|opinion|opinions|podcasts?|sports?|entertainment|lifestyle|shopping|games)/|live-?updates-?page$", u)
    for i, l in enumerate(res.get("ledes") or []):
        f = fr.get(re.sub(r"\W|news(?:hour)?$", "", l["o"].lower()))
        if not f:
            continue
        pick = next(((t, u) for t, u in zip(f["h"], f.get("u") or []) if good(t, u) and _same_site(u, l["u"])), None)
        if not pick or pick[1].split("?")[0] == l["u"].split("?")[0]:
            continue
        info = page_info(pick[1]) or {}
        res["ledes"][i] = {"o": l["o"], "h": clean(pick[0]), "u": pick[1], "img": info.get("img", "") or "", "w": "top of its front page", "iso": now.isoformat(), "front": True}


def _same_site(a, b):
    from urllib.parse import urlparse
    k = lambda u: re.sub(r"^(?:www|abcnews|feeds)\.", "", urlparse(u).netloc).split(".")[0]
    return k(a) == k(b) or "abcnews" in a and "abcnews" in b or "abcnews" in a and "abc" in b


def brief_top(res):
    """THE BRIEF LEADS WITH THE TOP STORY (Sat Jan 2, 2027: the brief opened on trade and never mentioned the war at the top of
    the page). Once the page's top stories are chosen, the brief opens with them, each credited, then goes on to the
    rest. A photo gallery or a video title is never read out as news."""
    b, a = res.get("brief"), res.get("auto") or {}
    if not b or len(b.get("lines") or []) < 3:
        return
    body = [x for x in b["lines"][1:-1] if not re.match(r"\W*(?:photos?|in pictures|video|watch|gallery|live)\b", x, re.I)]
    tops = []
    for s in (a.get("stories") or [])[:a.get("top_n") or 1]:
        t = clean(s.get("summary") or "")
        m = re.match(r"(.{40,260}?(?<!\bU\.S)(?<!\b[A-Z])[.!?])(?:\s|$)", t)
        say = (m.group(1) if m else clean(s.get("title") or "")).rstrip(".!?… ")
        if len(say) > 20:
            tops.append((f"{say}, {s.get('outlet')} reports.", _link_words(s.get("title") or "") | _link_words(say)))
    for line, words in reversed(tops):
        body = [x for x in body if len(_link_words(x) & words) < 3]
        body.insert(0, line)
    b["lines"] = [b["lines"][0]] + body[:6] + [b["lines"][-1]]


# ===== The breakdown, by itself: any story carried by 6 or more independent newsrooms (house rule 1) gets a breakdown
# built from what each newsroom reports, in its own words, each line credited and linked. Never the top stories.
BD_MAX = 4


def auto_breakdowns(groups, page, now, imgdir, skip_urls, prev):
    import autoupdate as au
    out = []
    for g in groups[:20]:
        if any(r[3] in skip_urls for r in g.get("rows", [])):
            continue
        rows = (core_rows(g) or [[]])[0]
        if independent(rows) < 6 or any(r[3].split("?")[0].rstrip("/") in page for r in rows[:3]):
            continue
        try:
            s = build_story(g, now, imgdir, prev)
        except Exception as e:
            print("auto breakdown failed:", e)
            s = None
        if not s or s.get("independent", 0) < 6:
            continue
        reps = [r for r in s["reports"] if r.get("desc")]
        if len(reps) < 3:
            continue
        src = [[r["outlet"], r["title"], r["url"]] for r in s["reports"]]
        idx = {r["url"]: i + 1 for i, r in enumerate(s["reports"])}
        canada = au.CANADA.search(" ".join(r["title"] for r in s["reports"][:5]))
        usa = au.USA.search(" ".join(r["title"] for r in s["reports"][:5]))
        out.append({
            "id": "bd-" + s["key"], "auto": True, "desk": "Canada" if canada else ("United States" if usa else "World"),
            "status": "Developing" if (now - datetime.fromisoformat(s["newest"])).total_seconds() < 6 * 3600 else "Ongoing",
            "at": s["newest"], "exact": True, "img": s["photo"]["src"] if s.get("photo") else "", "credit": ("via " + s["photo"]["outlet"]) if s.get("photo") else "",
            "pic": "globe", "h": s["title"], "lede": s["summary"], "newl": f"Now carried by {s['independent']} independent newsrooms.",
            "rows": [[r["outlet"], r["desc"], [idx[r["url"]]]] for r in reps[:6]], "src": src, "lead": idx.get(s["url"], 1),
        })
        if len(out) >= BD_MAX:
            break
    return out


# ===== On the record, by itself: statements from official sources the code can read (no X, Instagram or LinkedIn,
# which block automated reading). Each card links to the statement itself.
OFFICIAL_FEEDS = [
    ("Mark Carney", "Prime Minister of Canada", "pm", "MC", "https://www.pm.gc.ca/en/news.rss"),
    ("Government of Canada", "Official news releases", "mp", "GC", "https://api.io.canada.ca/io-server/gc/news/en/v2?type=newsreleases&sort=publishedDate&orderBy=desc&pick=20&format=atom"),
    ("Government of Ontario", "Premier Doug Ford’s government", "premier", "ON", "https://news.ontario.ca/newsroom/en/rss/allnews.rss"),
    ("Government of Alberta", "Premier Danielle Smith’s government", "premier", "AB", "https://www.alberta.ca/news.rss"),
    ("Government of B.C.", "Provincial government news", "premier", "BC", "https://news.gov.bc.ca/feed"),
    ("The White House", "President of the United States", "us", "WH", "https://www.whitehouse.gov/feed/"),
    ("United Nations", "UN News", "intl", "UN", "https://news.un.org/feed/subscribe/en/news/all/rss.xml"),
]


def on_the_record(page, now):
    def one(f):
        name, role, cat, ini, url = f
        got = []
        for dt, title, link, desc in rss_desc(url):
            if not dt or (now - dt).total_seconds() > 48 * 3600 or link in page or re.search(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), \w+ \d|Fine for|Fined|Injury Results|\bTribunal\b|Regulations and Statutes|baby names?|Consultations?\b", title):
                continue
            day = dt - timedelta(hours=4 if _dst(dt) else 5)
            g = desc if len(desc) >= 30 else ""
            if len(g) > 240:
                g = g[:240].rsplit(" ", 1)[0] + "…"
            got.append({"cat": cat, "media": "none", "initials": ini, "name": name, "role": role, "date": day.strftime("%b ") + str(day.day),
                        "platform": "Official statement", "handle": re.sub(r"^https?://(www\.)?", "", link).split("/")[0], "hed": clean(title),
                        "summary": g, "href": link, "report": False, "iso": dt.isoformat(), "auto": True})
            if len(got) >= 2:
                break
        return got
    out = []
    with ThreadPoolExecutor(7) as ex:
        for got in ex.map(one, OFFICIAL_FEEDS):
            out += got
    out.sort(key=lambda p: p["iso"], reverse=True)
    return out[:8]


# ===== Live video, by itself (Hannah: "the new television of this century"): streams that are live NOW on the networks'
# official YouTube channels, and the ones they have scheduled, named by story. 24-hour channel streams go in one line.
ROLLING_HOURS = 3
# a title that is a rundown of several stories: three or more items in a list, or one ending "... and more" / "latest"
ROLLING_TITLE = re.compile(r"(?:[^,]+,){2,}[^,]*\b(?:more|latest)\b\s*$|(?:[^,]+,){3,}", re.I)
ALWAYS_ON = re.compile(r"24/7|🔴|English \| Live|English Live|News NOW\b|^Watch .* live\b|News Live\b|LIVE:? Latest|live stream of|livestream|Live News|Breaking News Live|news channel", re.I)


EVENT = re.compile(r"news conference|press conference|briefing|address|speech|speaks|statement|"
                   r"(?:leaders['’]?|candidates['’]?|mayoral|Senate|gubernatorial|governor['’]?s?|presidential|vice[- ]presidential|leadership|televised|French-language|English-language) debate|debate night|"
                   r"Question Period|hearing|testif|vote|results|election|announce|funeral|memorial|summit|ceremony|rally|town hall|update on", re.I)
# Commentary is not live news (Hannah, Thu Oct 29, 2026: "what is news nation and why did you decide it should be
# breaking?" - a NewsNation panel, "Is criticism of Abdul El-Sayed Islamophobic? Debate with ..." became the Breaking event).
COMMENTARY = re.compile(r"\?\s*(?:[|:–—-].*)?$|\bdebate with\b|\bpanel\b|\breacts?\b|\breaction\b|\bpodcast\b|\bexplained\b|\bexplainer\b|"
                        r"\bdiscuss(?:es|ion)?\b|\banalysis\b|\bopinion\b|\bQ&A\b|\byour questions\b|\bcall-in\b|\bshow\b|\bepisode\b|"
                        r"\bfull episode\b|\bmonologue\b|\binterview with\b|\bsits down with\b|\bweighs in\b|\bwatch party\b|\bpreview\b", re.I)
# A scheduled stream may become the Breaking event only when it is news a Canadian reader is waiting for: an official
# Canadian event (the Prime Minister, a premier, a minister, the Bank of Canada, police, the House outside routine
# Question Period), or the live event of a story already at the top (promote_live marks those).
OFFICIAL_EVENT = re.compile(r"news conference|press conference|statement|announce|address|briefing|results|"
                            r"(?:leaders['’]?|candidates['’]?) debate|update on|testif|hearing", re.I)


def yt_streams(addr):
    x = curl("https://www.youtube.com/" + addr + "/streams")
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', x)
    if not m:
        return []
    out = []

    def walk(o):
        if isinstance(o, dict):
            if "lockupViewModel" in o:
                v = o["lockupViewModel"]
                j = json.dumps(v)
                md = v.get("metadata", {}).get("lockupMetadataViewModel", {})
                title = clean(md.get("title", {}).get("content", ""))
                state = "live" if "BADGE_STYLE_LIVE" in j else ("upcoming" if "Scheduled for" in j or '"Upcoming"' in j else "")
                if not state:
                    ago = re.search(r'Streamed (\d+) (minute|hour)s? ago', j)
                    if ago and (int(ago.group(1)) if ago.group(2) == "minute" else int(ago.group(1)) * 60) <= 12 * 60:
                        state = "ended"
                watching = (re.search(r'"content": ?"([\d.,K]+) watching"', j) or [None, ""])[1]
                sched = (re.search(r'Scheduled for ([0-9/]+, [0-9:]+(?:\\u202f|\s)?[AP]M)', j) or [None, ""])[1].replace("\\u202f", " ")
                if state:
                    out.append({"id": v.get("contentId"), "title": title, "state": state, "watching": watching, "sched": sched})
            for y in o.values():
                walk(y)
        elif isinstance(o, list):
            for y in o:
                walk(y)
    walk(json.loads(m.group(1)))
    return out


def start_time(vid):
    x = curl(f"https://www.youtube.com/watch?v={vid}")
    m = re.search(r'"startTimestamp":"([^"]+)"', x) or re.search(r'"scheduledStartTime":"(\d+)"', x)
    if not m:
        return None
    v = m.group(1)
    return datetime.fromtimestamp(int(v), timezone.utc) if v.isdigit() else w.to_utc(v)


def sched_time(txt):
    """YouTube shows an anonymous visitor scheduled times in U.S. Pacific time ("Scheduled for 10/28/26, 11:15 AM" for
    CBC's 2:15 p.m. ET Question Period). Returns UTC, or None."""
    from zoneinfo import ZoneInfo
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2}), (\d{1,2}):(\d{2}) ?([AP])M", (txt or "").strip())
    if not m:
        return None
    mo, d, y, h, mi, ap_ = m.groups()
    h = int(h) % 12 + (12 if ap_ == "P" else 0)
    return datetime(2000 + int(y), int(mo), int(d), h, int(mi), tzinfo=ZoneInfo("America/Los_Angeles")).astimezone(timezone.utc)


def name_story(title, named):
    for nm in named:
        name, rx, need = (nm + (1,))[:3]
        if len({m.group(0).lower() for m in rx.finditer(title)}) >= need:
            return name
    t = re.sub(r"^(LIVE|WATCH LIVE|LIVE NOW)\s*(@\s*[\d:]+\s*(?:a\.?m\.?|p\.?m\.?)?\s*[EPMCA]T)?\s*[:|-]\s*", "", title, flags=re.I)
    t = re.split(r"\s+[|–—]\s+", t)[0]
    return t[:70]


# Live-only channels, besides CHANNELS: U.S. live-event networks, government channels (each checked against the
# channel's own name on YouTube; the PM's is the one pm.gc.ca links to) and more world networks.
LIVE_EXTRA = [
    ("Prime Minister of Canada", "@CanadianPM", "ca"), ("BNN Bloomberg", "@BNNBloomberg", "ca"),
    ("Bank of Canada - Banque du Canada", "channel/UCY4EvEbIox0M4JuEsu5OKnQ", "ca"), ("Federal Reserve", "@federalreserve", "us"),
    ("LiveNOW from FOX", "@LiveNOWFOX", "us"), ("NewsNation", "@NewsNation", "us"), ("MS NOW", "@MSNOW", "us"),
    ("Scripps News", "@ScrippsNews", "us"), ("Forbes Breaking News", "@ForbesBreakingNews", "us"),
    ("The White House", "@WhiteHouse", "us"), ("U.S. Department of State", "@StateDept", "us"),
    ("FRANCE 24 English", "channel/UCQfwfsi5VrQ8yKZ-UWmAEFg", "world"), ("euronews", "@euronews", "world"),
    ("ABC News (Australia)", "@abcnewsaustralia", "world"), ("CNA", "channel/UC83jt4dlz1Gjl58fzQrrKZg", "world"),
    ("10 Downing Street", "@10DowningStreet", "world"), ("NATO", "@NATO", "world"),
]


ENDED = []  # streams that ended in the last 12 hours (recordings)


def live_video(page, named, now):
    import network_youtube as ny
    res = {"now": [], "upcoming": [], "always": [], "rolling": []}

    def one(ch):
        net, addr, region = ch
        try:
            if ch in LIVE_EXTRA:
                x = curl("https://www.youtube.com/" + addr)
                if clean(ps.meta(x, "og:title")).lower() != net.lower():
                    print(f"live: skipped {net}: not the official channel name")
                    return net, region, []
            return net, region, yt_streams(addr)
        except Exception:
            return net, region, []
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(one, CHANNELS + LIVE_EXTRA))
    for net, region, streams in got:
        for st in streams[:12]:
            if re.search(r"#shorts|\bNFL\b|\bNBA\b|\bNHL\b|\bMLB\b|\bWNBA\b|highlights", st["title"], re.I):
                continue
            if COMMENTARY.search(re.sub(r"\s*[|–—-]\s*(?:LIVE|Live).*$", "", st["title"])) and not ALWAYS_ON.search(st["title"]):
                continue  # a talk show or panel, not a live news event
            item = {"net": net, "r": region, "title": st["title"], "url": f"https://www.youtube.com/watch?v={st['id']}",
                    "img": f"https://i.ytimg.com/vi/{st['id']}/hqdefault.jpg", "story": name_story(st["title"], named)}
            if st["state"] == "ended":
                ENDED.append(dict(item, rec=True, o=net, u=item["url"], t=re.sub(r"^\s*(?:🔴\s*)?(?:WATCH LIVE|LIVE NOW|LIVE)\s*[:|\-–—]\s*", "", st["title"], flags=re.I)))
                continue
            if st["state"] == "live":
                item["watching"] = st["watching"]
                # A ROLLING NEWS STREAM IS NOT ONE EVENT (Hannah, Mon Nov 9, 2026: "In live coverage now, it says Trump
                # gives White House briefing, but it's really Hakeem Jeffries now up. Why is that wrong?"). LiveNOW from
                # FOX titled its all-evening stream with the rundown it started with ("LIVE: Trump gives White House
                # briefing, Iran war, ... more"); the briefing had ended hours before. A stream whose title lists a
                # rundown, or that has been on air for over ROLLING_HOURS, is rolling coverage: it goes with the 24-hour
                # channels (watch the channel live), never named as the event on air now.
                rolling = bool(ROLLING_TITLE.search(st["title"]))
                # (a long hearing, debate, trial or sitting is one event however long it runs)
                if not rolling and not ALWAYS_ON.search(st["title"]) and not re.search(
                        r"hearing|testif|debate|sitting|session|Question Period|House of Commons|Senate|trial|vote|funeral|ceremony", st["title"], re.I):
                    try:
                        began = start_time(st["id"])
                        rolling = bool(began and (now - began).total_seconds() > ROLLING_HOURS * 3600)
                    except Exception:
                        pass
                if rolling:
                    # (Hannah, Mon Nov 9, 2026: "I like having that live video in there though") the stream stays among
                    # the live videos, with its picture, but says only what it is: the network's rolling live coverage
                    print(f"live: rolling coverage, not one event: {net}: {st['title'][:70]}")
                    res["rolling"].append(dict(item, title="Rolling live news coverage, as it happens",
                                               story="Live news, as it happens", rolling=True))
                    continue
                (res["always"] if ALWAYS_ON.search(st["title"]) else res["now"]).append(item)
            elif st["state"] == "upcoming" and len(res["upcoming"]) < 24 and (EVENT.search(st["title"]) or any(nm[1].search(st["title"]) for nm in named)):
                t = sched_time(st.get("sched", ""))
                if t and 0 < (t - now).total_seconds() < 36 * 3600:
                    item["when"] = t.isoformat()
                    item["breaking"] = bool(region == "ca" and CAN_TIE.search(st["title"] + " " + net) and OFFICIAL_EVENT.search(st["title"])
                                            and not re.search(r"Question Period", st["title"], re.I))
                    res["upcoming"].append(item)
    try:
        for ev in ctv_events(now):
            ev["story"] = name_story(ev["title"], named)
            res["now" if ev.get("live") and not ev.get("when") else "upcoming"].append(ev)
    except Exception as e:
        print("live: CTV events failed:", e)
    vid_of = lambda i: (re.search(r"[?&]v=([A-Za-z0-9_-]{11})", i.get("url", "")) or [None, None])[1]
    for k in ("now", "always", "upcoming"):  # only streams that will play in Canada
        res[k] = geo_filter(res[k], vid_of, "live")
    for k in ("now", "always"):  # "live" must mean on air right now
        keep = []
        for i in res[k]:
            inf = YT_INFO.get(vid_of(i) or "", {})
            if vid_of(i) and inf and inf.get("offline"):
                print(f"live: dropped (not on air): {i['net']}: {i['title'][:70]}")
                continue
            if inf and not inf.get("embed", True):
                i["noembed"] = True  # plays on YouTube, but not inside our page: the page links to it instead
            keep.append(i)
        res[k] = keep
    res["rolling"] = geo_filter(res["rolling"], vid_of, "live")
    res["now"] = group_events(res["now"], live=True) + res.pop("rolling")  # rolling streams: never grouped with an event
    res["upcoming"] = group_events(res["upcoming"], live=False)
    order = {"ca": 0, "us": 1, "world": 2}
    res["now"].sort(key=lambda i: (-len(i.get("also", [])), order[i["r"]]))
    res["upcoming"].sort(key=lambda i: i["when"])
    seen_net, alw = set(), []
    for i in res["always"]:
        if i["net"] not in seen_net:
            seen_net.add(i["net"])
            alw.append({"net": i["net"], "url": i["url"]})
    res["always"] = alw[:10]
    return res


# ===== Coming up: the Prime Minister's public events with media from his own itinerary (pm.gc.ca), times as announced.
PM_MEDIA = re.compile(r"media availability|news conference|press conference|statement|address|remarks|announcement|"
                      r"will speak|will deliver|will make", re.I)


def pm_itinerary(now):
    out = []
    for dt, title, link, desc in rss_desc("https://www.pm.gc.ca/en/news.rss")[:6]:
        m = re.match(r"(?:UPDATE\s*[–-]\s*)?(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\w+ \d{1,2}, \d{4})", title)
        if not m:
            continue
        try:
            day = datetime.strptime(m.group(1), "%B %d, %Y")
        except ValueError:
            continue
        if "National Capital Region" not in desc:
            continue  # times are local wherever he is; only Ottawa days are certain to be Eastern time
        for hh, mm, ap_, what in re.findall(r"(\d{1,2}):(\d{2}) (a|p)\.m\. (The Prime Minister will .*?)(?=\s\d{1,2}:\d{2} [ap]\.m\. |$)", desc):
            if not PM_MEDIA.search(what):
                continue
            h = int(hh) % 12 + (12 if ap_ == "p" else 0)
            loc = day.replace(hour=h, minute=int(mm))
            off = timedelta(hours=4 if _dst(loc.replace(tzinfo=timezone.utc)) else 5)
            when = (loc + off).replace(tzinfo=timezone.utc)
            if (when - now).total_seconds() < -3600:
                continue
            sentence = re.split(r"(?<=\.)\s", what)[0]
            out.append({"story": "Prime Minister Mark Carney", "net": "Prime Minister’s Office", "what": sentence,
                        "where": "From the Prime Minister’s itinerary", "when": when.isoformat(), "url": link})
    return out[:6]


# ===== Related stories (Hannah, Tue Oct 27: "for the top stories, find other stories that would tie to that one and
# add it in"): for each top story, the newest reports on the people, places and issues that run through it, which are
# not the story itself. One per related story, newest first, plus analysis and opinion that names it.
PLACES = re.compile(r"^(canada|ottawa|toronto|montreal|vancouver|calgary|edmonton|winnipeg|halifax|quebec|ontario|alberta|manitoba|"
                    r"saskatchewan|nova|scotia|brunswick|newfoundland|labrador|yukon|nunavut|regina|saskatoon|victoria|hamilton|"
                    r"london|paris|berlin|brussels|rome|madrid|washington|york|chicago|california|texas|florida|beijing|moscow|"
                    r"kyiv|ukraine|russia|china|india|israel|gaza|iran|europe|european|america|american|africa|asia|north|south|"
                    r"east|west|central|island|islands|city|county|province|state|states)$", re.I)


def is_place(t):
    """A city, province, country or region: never enough on its own to connect two stories."""
    t = t.replace("’s", "").replace("'s", "")
    return bool(PLACES.match(t) or COUNTRY.fullmatch(t) or CAN_TIE.fullmatch(t[:1].upper() + t[1:]))


# ===== ONE STORY, ITS OWN SUBJECT (Hannah, Tue Nov 3, 2026, U.S. Election Night: The Hub's opinion piece "'There are
# no consequences': Why Jewish Canadians are leaving for the U.S." showed under the midterms story. "That story has
# nothing to do with the election. Why is it pulled into the big election story? Fix the code for something like this.")
# The election's match words were "U.S.", "midterm", "elections": the country's name alone pulled it in.
# THE RULE, for every story and above all on a big news day, when one story is huge and everything seems to touch it:
#   1. A country, place or nationality (U.S., America, Americans, Canada, Canadians, Washington, Ottawa ...) is never
#      a match word. Two stories that share only a country are not the same story.
#   2. Everyday words (election, elections, budget, live, news ...) are never a match word on their own either.
#   3. A big scheduled event (BIG_EVENTS) matches only by its own two-part test: the event itself (midterms, Election
#      Day, ballots, Senate races ...) AND its country, the same test that builds its coverage. STORY_MATCH holds it.
#   4. Opinion, analysis and think-tank papers join a story only when their headline is about that story's subject,
#      by the same tests. A column that merely mentions the country is left in Editorials, where it belongs.
COUNTRY = re.compile(r"(?i)(U\.?S\.?A?\.?|United States|America|Americans?|Canad(?:a|ian|ians)|Britain|British|U\.?K\.?|"
                     r"Europe|European|EU|China|Chinese|Mexico|Mexican|Washington|Ottawa|Beijing|London|Paris)")
STORY_MATCH = {}  # story key -> (topic regex, country regex) for a big event: set by event_day_stories()


def subject_words(words):
    """A story's match words without countries, places and everyday words (THE RULE above). If nothing is left,
    the words without countries and places; never an empty list when the story had a real word."""
    keep = [x for x in words if x and not is_place(x.strip(".")) and not COUNTRY.fullmatch(x) and not COUNTRY.fullmatch(x.strip("."))]
    strong = [x for x in keep if x.lower() not in GENERIC and x.lower() not in WEAK]
    return strong or keep


def on_subject(key, words):
    """A test for one story: True when a headline is about that story's own subject (THE RULE above)."""
    if key in STORY_MATCH:
        ra, rb = STORY_MATCH[key]
        return lambda t: bool(ra.search(t) and rb.search(t))
    ws = subject_words(words)
    if not ws:
        return lambda t: False
    rx = re.compile(r"\b(" + "|".join(re.escape(x) for x in ws) + r")(?!\w)", re.I)
    return lambda t: bool(rx.search(t))


# not news for "Connected to this story": games and scores, entertainment, sponsored and promotional posts
NOT_NEWS = re.compile(r"\b(beats?|beat|defeats?|edges?|blanks?|exhibition|worlds|playoffs?|hockey|NHL|NBA|MLB|NFL|MLS|WNBA|PWHL|soccer|"
                      r"goals?|score[sd]?|rocker|songs?|albums?|concerts?|movies?|films?|actors?|actress|singers?|celebrit\w+|trolls?|horror|"
                      r"Top Pick|Investment Conference|sponsored|partner content|press release|newswire)\b|/sports?/|/entertainment/|/sponsored", re.I)


def related(items, stories, now, eds, papers, groups=()):
    import autoupdate as au
    import gap_check as gc
    from collections import Counter
    out = {}
    gidx = {r[3]: i for i, g in enumerate(groups) for r in g.get("rows", [])}
    recent = [x for x in items if (now - x[0]).total_seconds() < 48 * 3600 and au.ok_item(x[1], x[3]) and not au.FRENCH.search(x[1])]
    import lead_check
    themes = {t[0]: (t[2], t[3]) for t in lead_check.THEMES}
    for st_ in stories:
        key, words, own = st_[:3]
        name = st_[3] if len(st_) > 3 else ""
        if not words:
            continue
        if name in themes:
            # a running theme (e.g. Canada and the U.S.): everything on both sides of it is connected
            ra, rb = themes[name]
            rx0 = re.compile("|".join(re.escape(x) for x in words), re.I)
            own_n = {norm_url(u) for u in own}
            own_rows = [x for x in recent if norm_url(x[3]) in own_n]
            picked, used = [], set()
            for dt, outlet, title, link, k in recent:
                if not (ra.search(title) and rb.search(title)) or au.OPINION.search(title + " " + link) or VIDEO.search(link) or SPORT.search(title) or NOT_NEWS.search(title + " " + link):
                    continue
                if norm_url(link) in own_n or any(same_report(title, x[2]) or len(gc.keys(title) & gc.keys(x[2])) >= 4 for x in own_rows):
                    continue  # the story's own reports, or the same report from another newsroom: already listed under it
                # one entry per report: the same wire story or same-owner copy under another newsroom's name is skipped
                if any(same_report(title, p_["title"]) or len(gc.keys(title) & gc.keys(p_["title"])) >= 4
                       or (owner(au.clean_outlet(outlet)) == owner(p_["outlet"]) and len(gc.keys(title) & gc.keys(p_["title"])) >= 3) for p_ in picked):
                    continue
                g_ = gidx.get(link)
                if g_ is not None and g_ in used:
                    continue
                if g_ is not None:
                    used.add(g_)
                if any(re.sub(r"\W", "", p_["title"].lower()) == re.sub(r"\W", "", title.lower()) for p_ in picked):
                    continue
                picked.append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": au.clean_outlet(outlet), "title": clean(title), "url": link, "tie": name})
                if len(picked) >= 8:
                    break
            views = [{"outlet": e[0], "kind": e[1], "title": e[2], "url": e[3]} for e in (eds or []) if ra.search(e[2]) and rb.search(e[2])][:2]
            views += [{"outlet": p_["inst"], "kind": "Think tank", "title": p_["t"], "url": p_["u"]} for p_ in (papers or []) if ra.search(p_["t"]) and rb.search(p_["t"])][:2]
            if picked or views:
                out[key] = {"ties": [name], "stories": picked, "views": views}
            continue
        # its own subject only: never a country, a place or an everyday word (ONE STORY, ITS OWN SUBJECT, above)
        about = on_subject(key, words)
        sw = subject_words(words) or ["\x00"]
        rx = re.compile("|".join(re.escape(x) for x in sw), re.I)
        # an auto story is exactly its own reports; a hand-written story is every report naming it
        mine = [x for x in recent if x[3] in own] if own else [x for x in recent if about(x[2])]
        if own and key not in STORY_MATCH:
            sw3 = subject_words(words[:3]) or sw
            rx = re.compile("|".join(re.escape(x) for x in sw3), re.I)
            about = lambda t, _r=rx: bool(_r.search(t))
        co = Counter(n.replace("’s", "").replace("'s", "") for x in mine for n in gc.names(x[2]))
        co = Counter({n: c for n, c in co.items() if n not in WEAK and n not in PARTY and not rx.search(n)})
        def proper(n):  # capitalized somewhere other than the first word: a name, not "Drone kills…"
            cap = n[:1].upper() + n[1:]
            return any(re.search(r"[a-z,]\s+" + re.escape(cap) + r"\b", x[2]) for x in mine)
        ties = [n for n, c in co.most_common(10) if c >= 2 and len(n) > 3 and proper(n)][:5]
        own_groups = {gi for x in mine for gi in [gidx.get(x[3])] if gi is not None}
        topkeys = {k_ for k_, c in Counter(k_ for x in mine for k_ in gc.keys(x[2])).items() if c >= 2}
        topnames = {n for n, c in co.most_common(3)}
        if not ties:
            continue
        trx = re.compile(r"\b(" + "|".join(re.escape(t[:1].upper() + t[1:]) for t in ties) + r")\b")
        # Hannah, Thu Oct 29, 2026: "All the 'Connected to this story' do not actually connect to canada eu." The summit
        # is in Montreal, so "Montreal" was a tie and every Montreal story (a strike vote, a car crash) was "connected".
        # A connected story must share a person, organization or issue with this one, not just a place, and share at
        # least one more of its names or key words.
        story_words = {x for x in topkeys | set(co) | {k_ for x in mine for k_ in gc.keys(x[2])} if x not in WEAK}
        def connected(title):
            found = {m_.group(1).lower() for m_ in trx.finditer(title)}
            people = {t for t in found if not is_place(t)}
            if not people:
                return False
            extra = ({n.replace("’s", "").replace("'s", "") for n in gc.names(title)} | gc.keys(title)) & story_words
            return len(found) >= 2 or len(extra - found) >= 1
        picked, seen, used_groups = [], [], set()
        for dt, outlet, title, link, k in recent:
            if about(title) or link in own or au.OPINION.search(title + " " + link) or SPORT.search(title + " " + link) or VIDEO.search(link):
                continue
            m = trx.search(title)
            if not m or not connected(title):
                continue
            m = next((m_ for m_ in trx.finditer(title) if not is_place(m_.group(1).lower())), m)
            if gidx.get(link) in own_groups or gidx.get(link) in used_groups:
                continue
            if len(gc.keys(title) & topkeys) >= 2 or len({n.replace("’s", "").replace("'s", "") for n in gc.names(title)} & topnames) >= 2:
                continue  # the story itself, told another way
            n = gc.names(title) | gc.keys(title)
            if any(len(n & s_) >= 3 for s_ in seen):
                continue
            seen.append(n)
            if gidx.get(link) is not None:
                used_groups.add(gidx[link])
            picked.append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": au.clean_outlet(outlet), "title": clean(title), "url": link, "tie": m.group(1)})
            if len(picked) >= 5:
                break
        # opinion and analysis: about this story's own subject, never just its country (Hannah, Nov 3, 2026)
        views = [{"outlet": e[0], "kind": e[1], "title": e[2], "url": e[3]} for e in (eds or []) if about(e[2]) or connected(e[2])][:2]
        views += [{"outlet": p_["inst"], "kind": "Think tank", "title": p_["t"], "url": p_["u"]} for p_ in (papers or []) if about(p_["t"]) or connected(p_["t"])][:2]
        if picked or views:
            out[key] = {"ties": [t for t in ties if not is_place(t)] or ties, "stories": picked, "views": views}
    return out


# ===== The Canadian angle (Hannah, Wed Oct 28, 2026: "when there is a top headline from another country, if there is
# canadian angle that can be tied to it somehow …add it into it by putting it in a sidebar ... make sure this is written
# into the code"). For every top story that is about another country, the newest reports that tie it to Canada:
# Canadians caught up in it, Ottawa's response, the Prime Minister and Global Affairs, the effect on Canadian trade,
# travel or communities, and official Canadian statements. Each line is the outlet's own headline, credited and linked;
# nothing is written or guessed. No Canadian angle in the news: no sidebar.
CAN_TIE = re.compile(r"\b(Canad(?:a|ian|ians|a's|a’s)|Ottawa|Carney|Anand|Global Affairs|Poilievre|RCMP|CSIS|Canadian Armed Forces|"
                     r"Ontario|Quebec|Québec|Alberta|British Columbia|B\.C\.|Manitoba|Saskatchewan|Nova Scotia|New Brunswick|"
                     r"P\.E\.I\.|Newfoundland|Yukon|Nunavut|N\.W\.T\.|Toronto|Montreal|Vancouver|Calgary|Edmonton|Winnipeg|Halifax|"
                     r"Doug Ford|Legault|David Eby|Danielle Smith|Olivia Chow|Hoekstra|"
                     # more Canadian places and institutions (Hannah, Tue Nov 10, 2026: the Stellantis Brampton plant sale was
                     # marked "from abroad" because Brampton, Unifor and Joly were missing; ambiguous names like Windsor,
                     # Hamilton, London and Surrey stay out)
                     r"Brampton|Mississauga|Oshawa|Kitchener|Waterloo, Ont|Windsor, Ont|Regina|Saskatoon|Kelowna|Gatineau|Sudbury|"
                     r"Thunder Bay|Moncton|Fredericton|Charlottetown|Iqaluit|Yellowknife|Whitehorse|Unifor|Mélanie Joly|Joly|"
                     r"Parliament Hill|Queen's Park|Queen’s Park|Bloc Québécois|NDP|UCP|United Conservative|Parti Québécois|Forever Canadian|"
                     r"Lethbridge|Red Deer|Medicine Hat|Grande Prairie|Fort McMurray|Kamloops|Nanaimo|Prince George|Abbotsford|"
                     r"Chilliwack|Sherbrooke|Trois-Rivières|Laval|Longueuil|Markham|Vaughan|Guelph|Barrie|Sault Ste\. Marie|Timmins)(?!\w)")
CAN_OUTLET = re.compile(r"^(CBC|CTV|Global News|The Canadian Press|Toronto Star|National Post|CityNews|CP24|APTN|CPAC|"
                        r"Ottawa Citizen|Calgary Herald|Edmonton Journal|Vancouver Sun|Winnipeg Free Press|Times Colonist|"
                        r"The Tyee|Hill Times|iPolitics|BNN|Financial Post|Prime Minister|Government of Canada)", re.I)
FOREIGN_SRC = re.compile(r"/(world|international|us-news|us|europe|asia|africa|middle-east|americas|global-news-world)/|bbc\.|aljazeera|euronews|apnews\.com/article|reuters\.com/world", re.I)
FOREIGN_SHARE = 0.4  # a story is "from another country" when at least this share of its reports run on world desks or foreign newsrooms
ANGLE_MAX = 5
# Air travel stops (Hannah, Fri Nov 13, 2026, the FAA's nationwide ground stop): see _angle().
AIR_STOP = re.compile(r"\bground ?-?stops?\b|\b(?:flights?|planes?|departures?|air traffic) (?:\w+ )?(?:halted|suspended|stopped|grounded)\b|"
                      r"\bgrounds? all flights\b|\bairspace (?:closed|closure|shut)\b|\bclos(?:es|ed|ing) (?:its )?airspace\b", re.I)
CAN_AIR = re.compile(r"\b(Air Canada|WestJet|Porter|Flair|Air Transat|Sunwing|Jazz|Nav ?Canada|NAV CANADA|Pearson|YYZ|YVR|YUL|YYC|YEG|YOW|"
                     r"Billy Bishop|Trudeau airport|Montr[ée]al-Trudeau|Vancouver (?:International )?airport|Calgary (?:International )?airport|"
                     r"Ottawa airport|Halifax (?:Stanfield )?airport|Edmonton (?:International )?airport|Winnipeg (?:Richardson )?airport|"
                     r"Canadian (?:airports?|airlines?|travell?ers|passengers|flights)|Canadians? (?:travell?ing|flying|stranded)|"
                     r"Transport Canada|Canada's airports|airports? in Canada|flights? (?:to|from|in) Canada|cross-border flights?)\b", re.I)
AIR_INTEL = re.compile(r"\bground ?-?stops?\b|\bnational(?:wide)? stop\b|\bFAA\b|\bU\.S\.-bound\b|"
                       r"\b(?:flights?|travel) (?:to|from|between)[^.]{0,40}\b(?:U\.S\.|United States)\b", re.I)
AIR_WORDS = re.compile(r"\b(ground ?-?stops?|grounded|grounds|delays?|delayed|cancell?ed|cancell?ations?|FAA|stranded|halt\w*|disrupt\w*|outages?|air traffic)\b", re.I)
AIR_OFFICIAL = [
    ("FAA", "National Airspace System status: live U.S. ground stops and delays", "https://nasstatus.faa.gov/"),
    ("Toronto Pearson", "Pearson departures and arrivals", "https://www.torontopearson.com/en/departures"),
    ("Calgary airport", "YYC travel notice", "https://www.yyc.com/"),
    ("Edmonton airport", "YEG travel notice", "https://www.flyyeg.com/"),
    ("Montréal-Trudeau", "YUL travel notice", "https://www.admtl.com/en"),
    ("Vancouver airport", "YVR flights", "https://www.yvr.ca/en/passengers/flights"),
    ("Air Canada", "Air Canada travel advisories", "https://www.aircanada.com/ca/en/aco/home/fly/travel-info/travel-advisories.html"),
    ("WestJet", "WestJet travel advisories", "https://www.westjet.com/en-ca/travel-info/travel-advisories"),
    ("Porter", "Porter travel advisories", "https://www.flyporter.com/en-ca/travel-information/travel-advisories"),
    ("Nav Canada", "Nav Canada news releases", "https://www.navcanada.ca/en/news/news-releases.aspx"),
    ("Transport Canada", "Transport Canada news", "https://tc.canada.ca/en/news"),
]
# the FAA's status page is drawn by script; its own feed says what is stopped right now
FAA_FEED = "https://nasstatus.faa.gov/api/airport-status-information"


# CHECK A SOURCE BEFORE IT GOES UP (Hannah, Fri Nov 13, 2026: Nav Canada's news page was in the Canadian angle on
# the FAA ground stop, "but there's nothing on the American stoppage. Is there a way to ensure that we check these
# sites ahead of time to see if there is intel before putting them on the site?"). Every fixed official link (an
# agency, airline or airport page that is the same address every day) is opened first, on every update. It goes on
# the page only when the page itself says something about the story right now, and that line is shown with the link
# so the reader knows what is there before tapping. A page with nothing on the story, or that won't open, stays off.
_INTEL = {}


_END = re.compile(r"(?<!\bU\.S)(?<!\b[A-Z])[.!?](?=\s+[A-Z\"“])")
_JUNK = re.compile(r"^(?:(?:Skip to (?:main )?content|Home|Passengers|Menu|Search|Close|YYC|YEG|YUL|YVR|YYZ)\s+)+")


def _sentence(text, rx, limit=220):
    """The whole sentence on the page that mentions the story (not a menu or a cut-off half)."""
    for m in rx.finditer(text):
        ends = [e.end() for e in _END.finditer(text, max(0, m.start() - 300), m.start())]
        a = ends[-1] if ends else max(0, m.start() - 120)
        e = _END.search(text, m.end())
        b = e.end() if e and e.end() - m.end() < 300 else m.end() + 160
        line = _JUNK.sub("", text[a:b].strip())
        # a notice headline run into its text ("FAA ground stop Due to the FAA ground stop, ..."): keep the text
        hm = re.match(r"^(.{3,60}?)\s+((?:Due|Because|As|Flights|All|U\.S\.|Passengers|Travell?ers)\b.*)$", line)
        if hm and rx.search(hm.group(2)):
            line = hm.group(2)
        if len(line) >= 25:
            return line if len(line) <= limit else line[:limit].rsplit(" ", 1)[0] + "…"
    return ""


def _faa_now():
    """What the FAA's own feed lists as stopped right now, in a line, or ""."""
    x = curl(FAA_FEED, 15)
    if "<AIRPORT_STATUS_INFORMATION" not in x:
        return ""
    gs = re.findall(r"<Program><ARPT>(\w+)</ARPT>.*?<End_Time>([^<]*)</End_Time>", x, re.S)
    nat = sorted(set(re.findall(r"<ARPT>(\w+)</ARPT><Reason>[^<]*(?:NATIONAL STOP|NAS GS|STOP:NAS)[^<]*</Reason>", x)))
    bits = []
    if nat:
        bits.append("nationwide stop holding departures at " + ", ".join(nat[:6]) + (" and more" if len(nat) > 6 else ""))
    if gs:
        bits.append("ground stop for flights to " + ", ".join(a + (" until " + e if e else "") for a, e in gs[:4]))
    return ("FAA status now: " + "; ".join(bits)) if bits else ""


def source_intel(url, rx):
    """The line on this page about the story right now, or "" when it says nothing about it (cached ten minutes)."""
    now = datetime.now(timezone.utc).timestamp()
    key = (url, rx.pattern)
    if key in _INTEL and now - _INTEL[key][0] < 600:
        return _INTEL[key][1]
    if url.startswith("https://nasstatus.faa.gov"):
        line = _faa_now()
    else:
        page = curl(url, 15)
        page = re.sub(r"(?s)<(script|style|noscript)[^>]*>.*?</\1>", " ", page)
        text = " ".join(_h.unescape(re.sub(r"<[^>]+>", " ", page)).split())
        line = _sentence(text, rx)
    _INTEL[key] = (now, line)
    return line


def checked_sources(cands, rx, keep=6):
    """Only the official pages that really have something on the story, each with what it says (`what`)."""
    with ThreadPoolExecutor(6) as ex:
        lines = list(ex.map(lambda c: source_intel(c[2], rx), cands))
    return [{"outlet": o, "title": t, "url": u, "t": "", "what": ln, "checked": True}
            for (o, t, u), ln in zip(cands, lines) if ln][:keep]
# everyday words that never tie a story to another on their own
ANGLE_COMMON = set("""street road avenue city town wall journal post times news press herald star sun mail globe report reports
world national park lake river hill bay north south east west new old first last fire police court house home school
centre center hospital office board council market bank group company family man woman people""".split())
# holidays and seasons: a day on the calendar is not a story. "Halloween" tied a Quebec needles-in-chocolate story to
# Heidi Klum's costume, Martha Stewart and U.S. shootings, then pulled an Al Jazeera anniversary video into it
# (Hannah, Sun Nov 1, 2026: "whatever is in the code that did that needs to come out")
OCCASION = set("""halloween christmas easter thanksgiving hanukkah diwali ramadan eid passover new-year year's canada-day
remembrance labour labor victoria family-day valentine valentine's mother's father's holiday holidays weekend summer winter
spring fall autumn season festive boxing eve year’s valentine’s mother’s father’s""".split())
# words that say nothing about which story a video is about ("marks 30 years", "East")
CLIP_GENERIC = ANGLE_COMMON | OCCASION | set("""years year marks mark anniversary decades decade months days hours watch video
clip full latest""".split())


# U.S. stories: the Canadian angle is also the Canada-U.S. relationship itself (Hannah, Wed Oct 28: "there are many
# canada angles to the US relationship today"). A U.S. political, election or trade story gets, after any reports tying
# that exact story to Canada, the newest Canada-U.S. reports (trade talks, tariffs, Hoekstra, the border, U.S. media on Canada).
US_STORY = re.compile(r"\b(Trump|Vance|Rubio|Hegseth|Bessent|Lutnick|Greer|White House|Congress|Senate|House Republicans|GOP|Republicans?|"
                      r"Democrats?|midterms?|governor's race|governor’s race|Pentagon|U\.S\.|US|America|American|Washington)\b")
US_POLITICS = re.compile(r"\b(Trump|Vance|Rubio|Bessent|Lutnick|Greer|White House|Congress|Senate|GOP|Republicans?|Democrats?|midterms?|"
                         r"election|campaign|rally|tariffs?|trade|border|administration|Pentagon|NATO|Golden Dome)\b", re.I)
US_TIE = re.compile(r"\b(U\.S\.|U\.S|US|United States|America|American|Americans|Washington|Trump|Vance|Hoekstra|White House|Congress|"
                    r"Senate|midterms?|Republicans?|Democrats?|CUSMA|USMCA)\b")
GENERIC = set("""united states arab north south east west new farm workers debate senate house budget election elections live news
world national party government minister president latest updates update video watch dozens least percent people officials
city state county court day week year today""".split())
TOPIC = re.compile(r"\b(midterms?|elections?|tariffs?|trade (?:deal|talks|war)|border|steel|aluminum|autos?|softwood|dairy|energy|oil|"
                   r"defen[cs]e|NATO|Golden Dome|fentanyl|immigration|CUSMA|USMCA)\b", re.I)


# Party and political labels never tie two stories together on their own (Hannah, Sun Nov 1, 2026: the Michigan
# Senate race story, "Stevens endorses Rogers amid rift with El-Sayed", got "Leader of Alberta Republican Party resigns,
# remains committed to pro-independence" as its Canadian angle. "Why, oh why ... That has nothing to do with the
# American story". The only thing shared was the word "Republican"). A Canadian angle must share the story's actual
# subject: one of its people, places or issues, never just a party name, a title or a campaign word.
ANGLE_LABELS = set("""republican republicans democrat democrats democratic gop party parties liberal liberals conservative
conservatives progressive ndp bloc green greens libertarian independent independents caucus leader leaders leadership
candidate candidates campaign campaigns race primary primaries nominee nomination endorse endorses endorsed endorsement
rift feud split resign resigns resigned resignation join joins joined vote votes voters poll polls senator senators
congressman congresswoman representative governor mayor premier member members seat seats
prime minister ministers chancellor""".split())
# Hannah, Fri Dec 11, 2026: Netanyahu's ouster pulled in Carney's intelligence strategy, a Manitoba dean's extradition
# "in hands of French prime minister", Wind West and a Modi rally - all because they said "prime minister". A title is
# a label, never the tie between a story and Canada.
# a party in Canada (the Alberta Republican Party, the Republican Party of Alberta, the Ontario NDP ...) is never the
# American party, whatever its name
CAN_PARTY = re.compile(r"\b(?:(?:Alberta|Canadian|Canada|Ontario|Quebec|Québec|B\.?C\.?|British Columbia|Manitoba|Saskatchewan|Nova Scotia|"
                       r"New Brunswick|Newfoundland|P\.?E\.?I\.?|Maverick|Wildrose|Buffalo)\s+(?:Republican|Democratic|Conservative|Liberal|"
                       r"Independence|Prosperity|United|Party)|(?:Republican|Democratic|Conservative|Liberal|Independence)\s+Party\s+of\s+"
                       r"(?:Alberta|Canada|Ontario|Quebec|B\.?C\.?|British Columbia|Manitoba|Saskatchewan))\b", re.I)
# the U.S. tie without the party words: "Republican" alone doesn't make a Canadian headline about the United States
US_TIE_STRICT = re.compile(r"\b(U\.S\.|U\.S|US|United States|America|American|Americans|Washington|Trump|Vance|Hoekstra|White House|"
                           r"Congress|Senate|midterms?|CUSMA|USMCA)\b")


def angle_subjects(name, mine):
    """The story's actual subject: the people, places and things named in its own headline and its reports, minus
    labels and everyday words. "Stevens endorses Rogers amid rift with El-Sayed" -> stevens, rogers, el-sayed, michigan."""
    import gap_check as gc
    from collections import Counter
    co = Counter(n.replace("’s", "").replace("'s", "") for x in mine for n in gc.names(x[2]))
    subj = {n.replace("’s", "").replace("'s", "") for n in gc.names(name)}
    subj |= {n for n, c in co.most_common(8) if c >= 2}
    return {n for n in subj if len(n) > 2 and n not in ANGLE_LABELS and n not in GENERIC and n not in ANGLE_COMMON
            and n not in WEAK and n not in PARTY and n not in OCCASION}


def shares_subject(title, subjects):
    """True when a headline names one of the story's own subjects (a person, place or thing), not just a label."""
    if not subjects:
        return False
    import gap_check as gc
    t = title.lower()
    nm = {n.replace("’s", "").replace("'s", "") for n in gc.names(title)}
    return bool(nm & subjects) or any(re.search(r"\b" + re.escape(x) + r"\b", t) for x in subjects if len(x) >= 5)


# a U.S. story about a person's own affairs (a lawsuit, a scandal, a trial, a health scare) is not about Canada-U.S. relations
PERSONAL_US = re.compile(r"\b(lawsuit|sues|sued|defamation|libel|Epstein|indicted|indictment|trial|verdict|scandal|affair|divorce|"
                         r"health|hospital|birthday|memoir|book|pardon(?:s|ed)?)\b", re.I)


# A WAR ABROAD HAS ITS OWN CANADIAN ANGLE (Hannah, Sat Jan 2, 2027: "The Canadian's angle on the top story is not
# correct"). The top story was the renewed U.S.-Israeli war with Iran; its Canadian angle was "LeBlanc says Canada won't
# accept bad trade deal despite new U.S. tariff threat". Two causes: a Canada-U.S. story moved off the top on a big news
# day went into the big story's box with no check that it was about it (see angle_fits()), and "Canada raises travel
# risk for Middle Eastern countries" was missed because it names the region, not Iran or Israel. Now, for a war or
# attack abroad, the Canadian angle is what Canada says and does about it and the Canadians caught up in it: Ottawa's
# own travel advisories for that region first, then Canadian reports that name the region AND say one of those things.
# Canada-U.S. trade stories never go in it.
WAR_WORDS = re.compile(r"\b(wars?|(?:air ?)?strikes?|attack(?:s|ed)?|missiles?|drones?|bomb(?:s|ed|ing|ings)?|invasion|invades?|offensive|"
                       r"ceasefire|hostilities|troops|retaliat\w+|shell(?:ing|ed)|combat|airstrikes?)\b", re.I)
WAR_REGIONS = [
    ("Middle East", re.compile(r"\b(Iran(?:ian|ians)?|Tehran|Israel(?:i|is)?|Gaza|Palestin\w+|West Bank|Leban(?:on|ese)|Hezbollah|Hamas|Houthis?|"
                               r"Iraq(?:i|is)?|Karbala|Syria(?:n|ns)?|Yemen(?:i|is)?|Mid-?east|Middle East(?:ern)?|(?:Persian )?Gulf (?:states?|countries|region)|"
                               r"across (?:the )?Gulf|Qatar|Kuwait|Bahrain|U\.?A\.?E\.?|Dubai|Emirates|Saudi|Strait of Hormuz|Hormuz|Khamenei)(?!\w)", re.I),
     ["Iran", "Israel and Palestine", "Israel", "Lebanon", "Iraq", "Syria", "Yemen", "Jordan", "Saudi Arabia", "Qatar", "Kuwait", "Bahrain",
      "United Arab Emirates", "Oman", "Cyprus"]),
    ("Ukraine", re.compile(r"\b(Ukrain\w+|Kyiv|Russian?s?|Moscow|Kremlin|Putin|Zelensk\w+|Kharkiv|Odesa|Donetsk|Crimea)\b", re.I),
     ["Ukraine", "Russia", "Belarus", "Moldova"]),
    ("Cuba", re.compile(r"\b(Cubans?|Cuba|Havana)\b", re.I), ["Cuba"]),
    ("Venezuela", re.compile(r"\b(Venezuela(?:n|ns)?|Caracas|Maduro)\b", re.I), ["Venezuela"]),
    ("Taiwan", re.compile(r"\b(Taiwan(?:ese)?|Taipei)\b", re.I), ["Taiwan"]),
]
# what makes a Canadian headline about the war: what Ottawa says or does, and Canadians in it or hit by it
WAR_CANADA = re.compile(r"\b(travel|advisor(?:y|ies)|avoid|warns?|warning|evacuat\w+|consular|embass(?:y|ies)|stranded|shelter|airspace|flights?|"
                        r"Canadians (?:in|from|abroad|told|urged|stuck|trapped|killed|injured)|Global Affairs|Anand|Carney|Ottawa|Poilievre|McGuinty|"
                        r"Armed Forces|troops|soldiers|warship|frigate|condemns?|statement|de-?escalat\w+|diplomacy|ceasefire|sanctions?|aid|"
                        r"Iranian[- ]Canadians?|Ukrainian[- ]Canadians?|Lebanese[- ]Canadians?|diaspora|protest\w*|rall(?:y|ies)|oil|gas(?:oline)? prices?|"
                        r"refugees?|killed|dead)\b", re.I)
TRADE_ONLY = re.compile(r"\b(tariffs?|trade (?:deal|talks|war)|CUSMA|USMCA|softwood|dairy|LeBlanc)\b", re.I)
WAR_ANGLE_HOURS = 36
WAR_ADVISORIES = "https://travel.gc.ca/travelling/advisories"


def war_region(name, titles):
    """(region, its pattern, its countries) when the story is a war or attack abroad, else None: its own headline names
    the region, most of its reports do, and the fighting is in the headline or in at least two reports."""
    titles = [t for t in titles if t]
    if not (WAR_WORDS.search(name) or sum(1 for t in titles if WAR_WORDS.search(t)) >= 2):
        return None
    for reg in WAR_REGIONS:
        if reg[1].search(name) and (not titles or sum(1 for t in titles if reg[1].search(t)) * 2 >= len(titles)):
            return reg
    return None


def war_angle_ok(title, reg):
    """A Canadian headline about this war: it names Canada and the region, and says what Canada or Canadians are doing."""
    return bool(CAN_TIE.search(title) and reg[1].search(title) and WAR_CANADA.search(title) and not TRADE_ONLY.search(title))


def parse_advisories(page, reg, now):
    """Ottawa's travel advisories for the region, from its own table, in one line; only when some of them changed in
    the last three days, so an old standing warning is never shown as news. None otherwise."""
    from zoneinfo import ZoneInfo
    east, rows = ZoneInfo("America/Toronto"), []
    for tr in re.findall(r"<tr\b.*?</tr>", page or "", re.S):
        m = re.search(r'href="[^"]*/destinations/[^"]+"[^>]*>([^<]+)</a>', tr)
        lv = re.search(r"Avoid (?:all|non-essential) travel", tr)
        ts = re.search(r"(\d{4}-\d\d-\d\d \d\d:\d\d)", tr)
        if m and lv and ts and _h.unescape(m.group(1)).strip() in reg[2]:
            rows.append((_h.unescape(m.group(1)).strip(), lv.group(0), datetime.strptime(ts.group(1), "%Y-%m-%d %H:%M").replace(tzinfo=east)))
    if not rows or (now - max(r[2] for r in rows)).total_seconds() > 72 * 3600:
        return None
    rows.sort(key=lambda r: reg[2].index(r[0]))
    bits = []
    for level in ("Avoid all travel", "Avoid non-essential travel"):
        c = [r[0] for r in rows if r[1] == level]
        if c:
            bits.append(level + ": " + ", ".join(c))
    return {"outlet": "Government of Canada", "title": "Travel advisories", "url": WAR_ADVISORIES, "t": "", "checked": True,
            "what": "; ".join(bits) + f" (updated {w.eastern(max(r[2] for r in rows).astimezone(timezone.utc))})"}


_ADV = {}


def war_advisories(reg, now):
    if reg[0] not in _ADV:
        try:
            _ADV[reg[0]] = parse_advisories(curl(WAR_ADVISORIES, 20), reg, now)
        except Exception as e:
            print("travel advisories failed:", e)
            _ADV[reg[0]] = None
    return _ADV[reg[0]]


def angle_fits(story, big):
    """May this Canada-U.S. story go in the big story's Canadian angle box? Only when the big story is that event (a
    U.S. election), is itself about Canada-U.S. business (trade, tariffs, the border), or shares its actual subject.
    Otherwise it goes to the Canada desk."""
    t, bt = story.get("title") or "", big.get("title") or ""
    reps = [r.get("title") or "" for r in big.get("reports") or []]
    reg = war_region(bt, reps)
    if reg:
        return war_angle_ok(t, reg)
    if big.get("event_us") or big.get("us_election"):
        return True
    if US_STORY.search(bt) and US_POLITICS.search(bt) and not PERSONAL_US.search(bt):
        a, b = ({m.group(1).lower().rstrip("s") for m in TOPIC.finditer(x)} for x in (t, bt))
        if a & b:
            return True
    return shares_subject(t, angle_subjects(bt, [(None, "", x, "") for x in reps]) - {"trump"})


def _angle(name, words, mine, recent, eds, papers, otr, pool, anchor_words=None):
    """The Canadian angle for one story from another country, or None. `mine` = the story's own reports."""
    import autoupdate as au
    import gap_check as gc
    from collections import Counter
    if CAN_TIE.search(name + " " + " ".join(words)):
        return None  # a Canadian story already
    # A CANADIAN STORY NEVER GETS A CANADIAN ANGLE (Hannah, Sun Nov 29, 2026: "why in the top story does it have
    # 'canadian angle' it IS a canadian story"). "Federalists sweep UCP board elections as Smith faces resistance to
    # calls for unity" names no Canadian place in its own headline, and "elections" made it look like the U.S. election.
    # Now a story is Canadian when most of its own reports name Canada (Alberta, Danielle Smith, the UCP ...), and an
    # election headline counts as American only when something in it, or in its reports, is about the United States.
    if mine and sum(1 for x in mine if CAN_TIE.search(x[2])) * 2 >= len(mine):
        return None
    us_reports = sum(1 for x in mine if US_TIE_STRICT.search(x[2]))
    is_us = bool(US_STORY.search(name) or (US_ELECTION.search(name) and (US_TIE_STRICT.search(name) or us_reports * 2 >= max(1, len(mine)))))
    if not is_us:
        if len(mine) < 2 or sum(1 for x in mine if FOREIGN_SRC.search(x[3]) or au.US.search(x[1]) or au.WORLDO.search(x[1])) / len(mine) < FOREIGN_SHARE:
            return None  # a story from another country runs on world desks and foreign newsrooms; this one doesn't
    co = Counter(n.replace("’s", "").replace("'s", "") for x in mine for n in gc.names(x[2]))
    # the story's six most-named subjects; party and campaign labels never take a place (they crowded out "Rogers")
    top = set([n for n, c in co.most_common() if c >= 2 and n not in GENERIC and n not in ANGLE_LABELS and (n not in WEAK or (n == "trump" and "trump" in name.lower()))
               and not CAN_TIE.search(n[:1].upper() + n[1:])][:6])
    aw = [x for x in (anchor_words or words) if x and x.lower() not in GENERIC and x.lower() not in ANGLE_LABELS]
    subjects = angle_subjects(name, mine)
    anchor = re.compile(r"\b(" + "|".join(re.escape(x) for x in aw) + r")\b", re.I) if aw else None
    topics = {m.group(1).lower().rstrip("s") for m in TOPIC.finditer(name + " " + " ".join(x[2] for x in mine[:6]))}

    head = name.lower()
    war = war_region(name, [x[2] for x in mine])

    def about(title):
        if war:  # A WAR ABROAD HAS ITS OWN CANADIAN ANGLE
            return war_angle_ok(title, war)
        # a Canadian party ("Alberta Republican Party") is not the American one, and a label is not a subject:
        # the headline must name something the story is actually about (one of its people, places or issues)
        if is_us and CAN_PARTY.search(title) and not US_TIE_STRICT.search(title):
            return False
        nm = {n.replace("’s", "").replace("'s", "") for n in gc.names(title)}
        # tied to the story by its key words only when two of them are in the headline, or one that is in the story's
        # own headline and is not an everyday word (Hannah, Sat Oct 31, 2026: a Halifax fire on "Oxford Street" was the
        # Canadian angle on the Trump-Wall Street Journal lawsuit because "street" was one of the story's key words)
        hits = {m.group(1).lower() for m in anchor.finditer(title)} if anchor else set()
        hits -= ANGLE_COMMON | ANGLE_LABELS
        if (len(hits) >= 2 or any(len(h) >= 5 and re.search(r"\b" + re.escape(h) + r"\b", head) for h in hits)) and shares_subject(title, subjects):
            return True
        if len(nm & top) >= 2:
            return not is_us or bool(US_TIE_STRICT.search(title))
        # the same U.S. issue (tariffs, the border, the election): the headline must really be about the United States
        return is_us and bool(US_TIE_STRICT.search(title)) and any(re.search(r"\b" + re.escape(t) + r"s?\b", title, re.I) for t in topics)

    picked, seen, used = [], [], set()

    def add(dt_iso, t, outlet, title, link, tie=""):
        n = gc.names(title) | gc.keys(title)
        base = re.sub(r"^(CityNews|CTV News|Global News|CBC News)\b.*", r"\1", outlet)  # one per network
        kk = {k_ for k_ in gc.keys(title) | gc.names(title) if k_ not in WEAK}
        if base in used or any(len(n & s_) >= 4 for s_ in seen) or any(re.sub(r"\W", "", p_["title"].lower()) == re.sub(r"\W", "", title.lower()) for p_ in picked) \
                or any(same_report(title, p_["title"]) or len(kk & {k_ for k_ in gc.keys(p_["title"]) | gc.names(p_["title"]) if k_ not in WEAK}) >= 3 for p_ in picked):
            return  # one line per story: "Ontario deficit hits record $16.9B" from three newsrooms is one line
        seen.append(n)
        used.add(base)
        picked.append({"t": t, "iso": dt_iso, "outlet": outlet, "title": clean(title), "url": link, "ca": bool(CAN_OUTLET.search(outlet)), "tie": tie})

    for dt, outlet, title, link, k in recent:
        if len(picked) >= ANGLE_MAX:
            break
        if not CAN_TIE.search(title) or not about(title):
            continue
        if war and (datetime.now(timezone.utc) - dt).total_seconds() > WAR_ANGLE_HOURS * 3600:
            continue
        if au.OPINION.search(title + " " + link) or SPORT.search(title + " " + link) or VIDEO.search(link + " " + title):
            continue
        add(dt.isoformat(), w.eastern(dt), au.clean_outlet(outlet), title, link)
    specific = len(picked)
    # the Canada-U.S. relationship today, only for a U.S. story that touches it: trade, tariffs, the border, defence,
    # energy, immigration, the election (Hannah, Sat Oct 31, 2026: "there isn't really a Canadian angle to the Trump
    # lawsuit. Why would that be pulled in?" A story is not about Canada because Trump's name is in it)
    if not war and is_us and (US_ELECTION.search(name) or (US_POLITICS.search(name) and TOPIC.search(name))) and not PERSONAL_US.search(name):
        for x in pool:  # the Canada-U.S. relationship today, newest first
            if len(picked) >= ANGLE_MAX:
                break
            if US_TIE.search(x["title"]) or re.search(r"CUSMA|USMCA|Hoekstra|Washington", x["title"]):  # really about the U.S.
                add(x["iso"], x["t"], x["outlet"], x["title"], x["url"], "Canada and the U.S.")
    official = [{"outlet": p_["name"], "title": p_["hed"], "url": p_["href"], "t": p_["date"]} for p_ in (otr or [])
                if p_.get("cat") in ("pm", "mp") and about(p_["hed"] + " " + p_.get("summary", ""))][:2]
    views = [{"outlet": e[0], "kind": e[1], "title": e[2], "url": e[3]} for e in (eds or []) if about(e[2]) and CAN_TIE.search(e[2])][:2]
    views += [{"outlet": p_["inst"], "kind": "Think tank", "title": p_["t"], "url": p_["u"]} for p_ in (papers or []) if about(p_["t"]) and CAN_TIE.search(p_["t"])][:2]
    if war:
        adv = war_advisories(war, datetime.now(timezone.utc))
        official = ([adv] if adv else []) + official
    # A STOP TO AIR TRAVEL (Hannah, Fri Nov 13, 2026: the FAA's nationwide ground stop "needs the Canadian angle").
    # When the story is flights grounded or halted, the Canadian angle is what it means for Canadians flying: Canadian
    # newsrooms' reports on Canadian airlines, airports and travellers, newest first, plus the official places to check
    # a flight (the FAA's own status page, Nav Canada, the big Canadian airlines and airports), so it is never empty.
    air_text = name + " " + " ".join(x[2] for x in mine[:8])
    if AIR_STOP.search(air_text):
        now_ = datetime.now(timezone.utc)
        for dt, outlet, title, link, k in recent:
            if len(picked) >= ANGLE_MAX:
                break
            if (now_ - dt).total_seconds() > 12 * 3600:
                continue
            if CAN_AIR.search(title) and AIR_WORDS.search(title) and not SPORT.search(title + " " + link) and not au.OPINION.search(title + " " + link):
                add(dt.isoformat(), w.eastern(dt), au.clean_outlet(outlet), title, link, "Flying from Canada")
        if not any(o["url"] in {u for _, _, u in AIR_OFFICIAL} for o in official):
            # each page opened first: only those that say something about the stop right now go up, with that line
            official = (official + checked_sources(AIR_OFFICIAL, AIR_INTEL))[:6]
    if not (picked or official or views):
        return None
    return {"story": name or (words[0] if words else ""), "us": is_us and not war, "specific": specific, "stories": picked, "official": official, "views": views}


def _recent(items, now):
    import autoupdate as au
    return [x for x in items if (now - x[0]).total_seconds() < 72 * 3600 and au.ok_item(x[1], x[3]) and not au.FRENCH.search(x[1])]


def _pool(canus_):
    c = canus_ or {}
    return sorted((c.get("talks") or []) + (c.get("usmedia") or []), key=lambda x: x.get("iso", ""), reverse=True)


def canadian_angle(items, stories, now, eds, papers, otr, canus_=None):
    """{story key: {...}} for the top stories (hand-written, Breaking events and auto top stories) from another country."""
    out, recent, pool = {}, _recent(items, now), _pool(canus_)
    for st_ in stories:
        key, words, own = st_[:3]
        name = st_[3] if len(st_) > 3 else ""
        if not words:
            continue
        rx = re.compile(r"\b(" + "|".join(re.escape(x) for x in words) + r")\b", re.I)
        mine = [x for x in recent if x[3] in own] if own else [x for x in recent if rx.search(x[2]) and (now - x[0]).total_seconds() < 24 * 3600]
        if not mine:
            continue
        nm = name or (mine[0][2] if own else "")
        got = _angle(nm, words, mine, recent, eds, papers, otr, pool, words[:4] if own else words)
        if got:
            out[key] = got
    return out


def canadian_angle_live(items, now, res):
    """The same sidebar for the other headline spots: live coverage (live blogs and live video, now and coming up) and
    What America's newsrooms are leading with. Keyed by the item's own link."""
    import autoupdate as au
    import gap_check as gc
    recent, pool = _recent(items, now), _pool(res.get("canus"))
    targets = [(x.get("title", ""), x.get("url", "")) for x in (res.get("blogs_auto") or [])]
    lv = res.get("live") or {}
    targets += [(x.get("title", ""), x.get("url", "")) for x in (lv.get("now") or []) + (lv.get("upcoming") or [])]
    targets += [(x.get("h", ""), x.get("u", "")) for x in (res.get("ledes") or [])]
    out = {}
    for title, url in targets:
        if not title or not url or url in out or SPORT.search(title + " " + url):
            continue
        t = re.sub(r"^\s*(LIVE|WATCH LIVE|LIVE NOW|LIVE UPDATES)\s*[:|-]\s*", "", title, flags=re.I)
        words = sorted({n.replace("’s", "").replace("'s", "") for n in gc.names(t)
                        if len(n) > 3 and n not in PARTY and n not in GENERIC and (n not in WEAK or n == "trump")}, key=len, reverse=True)[:5]
        if not words:
            continue
        rx = re.compile(r"\b(" + "|".join(re.escape(x) for x in words) + r")\b", re.I)
        mine = [x for x in recent if (now - x[0]).total_seconds() < 24 * 3600 and len({m.lower() for m in rx.findall(x[2])}) >= min(2, len(words))]
        got = _angle(t, words, mine, recent, res.get("eds"), res.get("papers"), res.get("otr"), pool)
        if got:
            out[url] = got
    return out


def canada_tie(s, items, now, eds, papers, otr, canus_):
    """'canadian' (a Canadian story), 'tie' (from another country, with a Canadian angle in the news) or 'none'."""
    import autoupdate as au
    title = s.get("title", "")
    if CAN_TIE.search(title + " " + s.get("summary", "")):
        return "canadian"
    recent = _recent(items, now)
    own = {r["url"] for r in s.get("reports", [])}
    mine = [x for x in recent if x[3] in own]
    if mine and sum(1 for x in mine if CAN_TIE.search(x[2])) * 2 >= len(mine):
        return "canadian"
    ang = _angle(title, s.get("words") or [], mine, recent, eds, papers, otr, _pool(canus_), (s.get("words") or [])[:4])
    if ang:
        # how much Canadian angle it has: Canadian newsrooms' own reports on it, and official Canadian statements
        # (strong_ca_angle(): a big story from abroad with a lot of it keeps the lead on a big news day)
        s["ca_angle"] = {"specific": ang.get("specific") or 0, "official": len(ang.get("official") or [])}
        return "tie"
    foreign = US_STORY.search(title) or (mine and sum(1 for x in mine if FOREIGN_SRC.search(x[3]) or au.US.search(x[1]) or au.WORLDO.search(x[1])) / len(mine) >= FOREIGN_SHARE)
    # a story that names no Canadian person, place or institution is not Canadian, even when only Canadian newsrooms
    # carry it (Patrick Stewart's death was labelled and ranked as Canadian, Thu Oct 29, 2026): "general", no Canadian edge
    return "none" if foreign else "general"


# ===== A Canadian event happening live is the top news (Hannah, Thu Oct 29, 2026: "the breaking news is still not
# focussing on canada. The european commission president was speaking in montreal and there was news that could have
# been built around that"). After the live streams are found: an event on air now, or due within LIVE_SOON_HOURS, that
# is Canadian (names Canada, a Canadian place or leader) or belongs to a Canadian running theme (Canada and the EU) and
# matches a top-story candidate lifts that story: on air now -> Breaking and LIVE_NOW_BOOST; coming up -> LIVE_SOON_BOOST
# (an announced statement on the top story is the top news until it happens). The story then carries the live link:
# what is on, who is carrying it, the picture, and every other place carrying it.
LIVE_NOW_BOOST, LIVE_SOON_BOOST, LIVE_SOON_HOURS = 20, 8, 3
ROUTINE_LIVE = re.compile(r"Question Period|Top Headlines|News Live|24/7|Daily Briefing|Morning Brief|spacewalk|weather|traffic", re.I)


def _live_theme(title):
    """The running theme a live stream belongs to: its other side named (EU, von der Leyen...) plus Canada, a Canadian
    leader OR a Canadian place ("Von der Leyen, Costa arrive in Montreal" is the Canada-EU summit)."""
    try:
        import lead_check as lc
        for tname, _, ra, rb in lc.THEMES:
            if rb.search(title) and (ra.search(title) or CAN_TIE.search(title)):
                return tname
    except Exception:
        pass
    return ""


def promote_live(res, now):
    if not LAST_PICK:
        return
    auto, cands, tier = LAST_PICK
    lv = res.get("live") or {}
    events = [(e, "now") for e in lv.get("now") or [] if not e.get("rolling")]  # rolling coverage is not a story's event
    for e in lv.get("upcoming") or []:
        try:
            t = datetime.fromisoformat(e["when"])
        except Exception:
            continue
        if 0 < (t - now).total_seconds() < LIVE_SOON_HOURS * 3600:
            events.append((e, "soon"))
    hits = []
    for e, state in events:
        title = e.get("title", "")
        theme = _live_theme(title)
        us_ev = any(c.get("event_us") for c in cands) and bool(US_ELECTION.search(title))  # election night coverage
        # a big scheduled event's own coverage (Hannah, Mon Dec 7, 2026: "The live coverage of the byelection should be
        # in the breaking news section"): a stream naming the event's distinctive words (its match pattern: byelection,
        # the ridings) belongs to that story, even with no other Canadian word ("Special coverage of 6 federal byelections")
        ev_hit = None
        for c in cands:
            if c.get("event_day") and c.get("match"):
                try:
                    if re.search(c["match"][0], title, re.I):
                        ev_hit = c
                        break
                except re.error:
                    pass
        if ROUTINE_LIVE.search(title) or not (CAN_TIE.search(title) or theme or us_ev or ev_hit):
            continue
        ew = event_words(title) - EVENT_KIND_STOP
        ev_urls = {r["url"] for r in e.get("reports") or []}
        best, best_n = None, 0
        for s in cands:
            if s["canada"] == "none":
                continue
            if s is ev_hit:
                n = 10
            elif theme and s.get("theme") == theme:
                n = 10
            elif us_ev and s.get("event_us"):
                n = 10
            else:
                text = s["title"] + " " + " ".join(r["title"] for r in s.get("reports", []))
                tw = event_words(text) - EVENT_KIND_STOP
                # a leader's name alone never ties a stream to a story (Hannah, Tue Nov 10, 2026: "Carney holds news
                # conference in Montreal", an arts-centre announcement, was hung on the Stellantis story through
                # "Carney"): when the stream names its subject (Montreal, Stellantis ...), the story must share it
                core = ew - LEADER_NAMES
                if core and not (core & tw):
                    continue
                n = len(ew & tw) + 3 * len(ev_urls & {r["url"] for r in s.get("reports", [])})
            if n > best_n:
                best, best_n = s, n
        if best is None or best_n < 2:
            continue
        hits.append((best, e, state))
    # every stream on the story (Hannah, Thu Oct 29, 2026: "there are live videos that should be attached to the canada
    # eu summit"): on air now first, then coming up; the first is the big live bar, the rest are listed under it
    for s in cands:
        s.pop("live", None); s.pop("live_more", None)
    for s, e, state in hits:
        if state == "soon" and s in auto.get("stories", [])[:auto.get("top_n") or 2] + [x for x in cands if x.get("live")]:
            e["breaking"] = True  # the live event of a top story
    for s, e, state in sorted(hits, key=lambda h: (h[2] != "now", h[1].get("when") or "")):
        item = {"state": state, "net": e.get("net", ""), "url": e.get("url", ""),
                "title": re.sub(r"^\s*(?:🔴\s*)?(?:WATCH LIVE|LIVE NOW|LIVE)\s*[:|\-–—]\s*", "", e.get("title", ""), flags=re.I).replace(" | LIVE", ""),
                "img": e.get("img", ""), "when": e.get("when", ""), "also": e.get("also", [])[:6]}
        if not s.get("live"):
            s["live"] = item
        elif item["url"] != s["live"]["url"]:
            s.setdefault("live_more", []).append(item)
    pool, seen_u = [], set()
    for c in ENDED + UPLOADS + (res.get("clips") or []):
        if c.get("u") and c["u"] not in seen_u:
            seen_u.add(c["u"]); pool.append(c)
    pool = geo_filter(pool, lambda c: (re.search(r"[?&]v=([A-Za-z0-9_-]{11})", c["u"]) or [None, None])[1], "story videos")
    clips_ = pool
    for s in cands:
        if s["canada"] == "none":
            continue
        th = s.get("theme") if s.get("theme") and s["theme"] not in SPLIT_THEMES else ""
        # a video belongs to a story only when it is about the story itself: matched against the story's own headline
        # and first report (not every report grouped under it), it must name one of the story's own key names and share
        # three real words with it. Matching on the whole group put "Al Jazeera marks 30 years of transforming news in
        # Middle East" under the Quebec needles-in-Halloween-chocolate story through "marks", "years" and "East"
        # (Hannah, Sun Nov 1, 2026).
        text = s["title"] + " " + (s.get("first") or {}).get("title", "")
        sw = event_words(text) - EVENT_KIND_STOP - CLIP_GENERIC
        own = {x.lower() for x in s.get("words") or []} - CLIP_GENERIC
        vids = []
        for c in clips_:
            t = c.get("t", "")
            cw = event_words(t) - EVENT_KIND_STOP - CLIP_GENERIC
            if (th and _live_theme(t) == th) or (not th and own and cw & own and len(sw & cw) >= 3):
                vids.append({"net": c["o"], "url": c["u"], "title": t, "img": c.get("img", ""), "rec": bool(c.get("rec")), "up": c.get("up", "")})
        if vids:
            s["videos"] = vids[:4]
    for s in cands:
        if s.get("live"):
            s["weight"] = (s.get("weight") or 0) + (LIVE_NOW_BOOST if s["live"]["state"] == "now" else LIVE_SOON_BOOST)
            if s["live"]["state"] == "now":
                s["tag"] = "Breaking"
    if not hits:
        return
    ranked = breaking_holds(sorted(cands, key=rank_key))
    _select(auto, cands, ranked, tier)
    print("live lifts:", [(s["title"][:50], s["live"]["state"], s["live"]["title"][:50]) for s, e, st in hits], "-> top:", [s["title"][:50] for s in auto["stories"][:auto.get("top_n") or 2]])


LEADER_NAMES = set("carney poilievre trump ford smith eby legault moe kinew houston holt furey singh blanchet joly champagne anand leblanc pm prime minister premier leader mark pierre doug".split())
EVENT_KIND_STOP = set("speaks speak speech remarks holds hold news conference press announcement announces live watch statement update".split())


def _select(auto, cands, ranked, tier):
    """The top two (one per running theme), the spares, the lead slot (more) and the record of why (considered)."""
    global LAST_PICK
    LAST_PICK = (auto, cands, tier)
    seen_t, top2, rest = set(), [], []
    # ONE STORY, NOT A PILE OF HEADLINES: a story that is really unrelated headlines grouped together never goes up top
    ranked = [s for s in ranked if not s.get("incoherent")] + [s for s in ranked if s.get("incoherent")]
    for s in ranked:
        t = s.get("theme")
        if len(top2) < 2 and not (t and t in seen_t) and not s.get("incoherent"):
            top2.append(s)
            if t:
                seen_t.add(t)
        else:
            rest.append(s)
    # THE TOP IS NEVER EMPTY (Hannah, Thu Dec 31, 2026: "wow something is wrong…look at the top story"). The only story
    # built that hour was held back as "incoherent", so nothing was shown at the top and the page brought back the Oct. 27
    # dog rescuer story. When nothing passes, the best story still leads, cut down to the reports that are plainly about
    # its headline, and labelled "Top story", never "Breaking".
    if not top2 and rest:
        s = next((x for x in rest if not SPORT.search((x.get("title") or "") + " " + (x.get("url") or "")) and x.get("judgment") != "local"), rest[0])
        rest.remove(s)
        about = lambda r: r.get("url") == s.get("url") or len(_subject(s.get("title") or "") & _subject(r.get("title") or "")) >= 2
        for k_ in ("reports", "sources"):
            if s.get(k_):
                s[k_] = [r for r in s[k_] if about(r)] or s[k_][:1]
        s.update(incoherent=False, tag="Top story", fallback=True, independent=max(1, len(s.get("sources") or s.get("reports") or [1])))
        s["outlets"] = s["independent"]
        if (s.get("first") or {}).get("url") not in {r.get("url") for r in s.get("reports") or []}:
            s["first"] = {"outlet": s.get("outlet"), "url": s.get("url"), "t": s.get("t"), "title": s.get("title"), "iso": s.get("iso")}
        s["photos"] = [p for p in s.get("photos") or [] if p.get("url") in {r.get("url") for r in s.get("reports") or []} | {s.get("url")}]
        top2.append(s)
    # the newer development leads when the two are close (within 8 points): the top of the page is the latest news
    if len(top2) == 2 and top_rule(top2[0]) == top_rule(top2[1]) and top2[0].get("judgment") == top2[1].get("judgment") and (top2[0].get("weight") or 0) - (top2[1].get("weight") or 0) <= 8 and (top2[1].get("newest") or "") > (top2[0].get("newest") or ""):
        top2.reverse()
    # a story Hannah is working on (KEEP_TOP) stays at the top while it has reporting
    from datetime import datetime as _dt, timezone as _tz
    for name in active_keeps(_dt.now(_tz.utc)):
        k = next((s for s in top2 if s.get("theme") == name), None)
        if k:  # already up: it leads
            top2.remove(k); top2.insert(0, k)
            continue
        k = next((s for s in rest if s.get("theme") == name), None)
        if k:
            rest.remove(k)
            if len(top2) >= TOP_MAX:
                rest.insert(0, top2.pop())
            top2.insert(0, k)
    # a Canadian story with a live event on it, on air now or coming up within LIVE_SOON_HOURS (a news conference, an
    # address, a vote), is always at the top until the event is over (Hannah, Fri Oct 30, 2026: "there's a press
    # conference coming up at 12:30, so not sure why it disappeared. Write it into the code.")
    for k in [x for x in rest if x.get("live") and tier(x) == 0 and x.get("judgment") != "local"]:
        if any(t is k for t in top2):
            continue
        rest.remove(k)
        if len(top2) >= TOP_MAX:
            rest.insert(0, top2.pop())
        top2.insert(len(top2) if len(top2) < TOP_MAX else TOP_MAX - 1, k)  # a slot, in rule order (it does not jump the lead)
    # Canada is always at the top (Hannah: Canadian ties first): when the first two are both from abroad, the third
    # slot goes to the biggest Canadian story, whatever its size
    is_ca = lambda x: top_rule(x) in (1, 4, 6, 7) or x.get("canada") == "canadian"
    if len(top2) == 2 and not any(is_ca(x) for x in top2):
        k = next((x for x in rest if is_ca(x) and top_rule(x) <= 9 and not x.get("incoherent") and not SPORT.search(x.get("title") or "")
                  and (not big_news_day(top2) or x.get("judgment") == "national")), None)
        if k:
            rest.remove(k)
            top2.append(k)
    # a third top story when one more is big enough on its own (third_worthy), on any day
    if len(top2) == 2:
        for s in list(rest):
            if third_worthy(s, top2, tier):
                top2.append(s)
                rest.remove(s)
                break
    canada_leads(top2)
    # BIG NEWS DAY: THE BIG STORY STANDS ALONE (Hannah, Tue Nov 3, 2026, U.S. Election Night: "on a big breaking news
    # story like this, while I really like the exclusive Toronto Star story, I would move that down into Canadian News
    # Today. And then also, the PM Carney says Canada trade talks have intensified. I would move that into the Canadian
    # angle. This would be on big news days like today, and a good way to organize it.")
    # On a big news day (big_news_day: an event day, or a story leading FRONT_CONSENSUS front pages), the big story is
    # the only top story, so the top of the page is easy to read. The other top stories are not lost, they move:
    #   - a Canada-U.S. story (canus) goes to the top of the big story's Canadian angle box;
    #   - any other Canadian story (an exclusive included) goes to the top of the Canada desk ("Across Canada");
    #   - a story from abroad goes back among the other stories.
    # auto["moved"] records each move; run() and tools/autoupdate.py place them.
    auto["moved"] = []
    if top2 and big_news_day(top2[:1]):
        # CANADA'S OWN BIG STORY SHARES THE TOP (Hannah, Thu Nov 12, 2026: "I think the NVIDIA story is good for
        # breaking, but also the Stellantis is a huge Canadian story and probably should be in the top as well").
        # Nvidia led 10 front pages, so the Stellantis plant sale (leading National Newswatch and 4 Canadian front
        # pages, live news conference) was moved to the Canada desk. See shares_big_day().
        partner = next((s for s in top2[1:] + rest if shares_big_day(s, top2[0])), None)
        if partner and partner in rest:
            rest.remove(partner)
        for s in top2[1:]:
            if s is partner:
                continue
            # the Canadian angle only when it is about the big story; otherwise the Canada desk (angle_fits(), Jan 2, 2027)
            to = "canangle" if s.get("canus") and angle_fits(s, top2[0]) else "canada" if s.get("canada") == "canadian" or s.get("canus") else ""
            if to:
                auto["moved"].append({"to": to, "key": s.get("key"), "title": s.get("title"), "url": s.get("url"), "outlet": s.get("outlet"),
                                      "t": s.get("t"), "iso": s.get("iso") or s.get("newest"), "summary": s.get("summary") or "",
                                      "img": ((s.get("photo") or {}).get("orig") or ""), "scoop": bool(s.get("scoop")), "into": top2[0].get("key")})
            rest.insert(0, s)
        # Canada's story goes first, the big story beside it (Hannah, Thu Nov 12, 2026: "I think they can both sit
        # in the breaking news, but I would put the Canada one first")
        # ... unless the big story from abroad has a lot of Canadian content in it (Hannah, Thu Nov 12, 2026: "Unless
        # that big story abroad has a lot of Canadian content or Canadian angles to it"): then it keeps the lead and
        # the Canadian story sits beside it (strong_ca_angle())
        big_ = top2[0]
        if partner and strong_ca_angle(top2[0]):
            top2 = top2[:1] + [partner]
        else:
            top2 = [partner] + top2[:1] if partner else top2[:1]
        # a big story from abroad that affects Canada stays at the top too, after Canada's own (world_partner())
        if big_.get("canada") == "canadian" and len(top2) < TOP_MAX:
            wp = next((s for s in rest if s not in top2 and world_partner(s, big_)), None)
            if wp:
                rest.remove(wp)
                auto["moved"] = [m for m in auto["moved"] if m.get("key") != wp.get("key")]
                top2.append(wp)
    moved_keys = {m["key"] for m in auto["moved"]}
    rest = [s for s in rest if s.get("key") not in moved_keys] + [s for s in rest if s.get("key") in moved_keys]
    ranked = top2 + rest
    n_top = len(top2)
    auto["top_n"] = n_top  # how many of auto["stories"] the page shows at the top; the rest are spares
    # keep spares so the page can step past a story whose own Breaking event is showing
    auto["stories"] = ranked[:n_top] + [s for s in ranked[n_top:n_top + 2] if tier(s) < 2 and any(x.get("events") for x in ranked[:n_top])]
    # the next biggest stories (with a Canadian tie), for the lead slot under the top two when its hand-written story
    # goes stale (Hannah, Wed Oct 28, 2026: "go through the whole page to ensure we have the top news at the top ...
    # update regularly")
    top_themes = {s.get("theme") for s in auto["stories"][:n_top] if s.get("theme")}
    auto["more"] = [s for s in ranked[n_top:] if tier(s) < 2 and s not in auto["stories"] and not (s.get("theme") and s["theme"] in top_themes)
                    and s.get("key") not in moved_keys][:3]  # a moved story is told in its new place, not again in the lead slot
    auto["passed_over"] = [{"title": s["title"], "url": s["url"]} for s in cands if tier(s) == 2 and s not in ranked[:n_top]]
    # why each story is or isn't at the top (Hannah: "why is that not at the top of the news?")
    auto["considered"] = [{"title": s["title"], "url": s["url"], "rank": n + 1, "live": (s.get("live") or {}).get("title", ""), "weight": s.get("weight"), "score": s.get("score"), "independent": s.get("independent"), "most_read": s["popular"],
                           "canada": s["canada"], "theme": s.get("theme") or "", "top": s in ranked[:n_top],
                           "fronts": s.get("fronts", 0), "fronts_who": s.get("fronts_who", []),
                           "rule": s.get("held_top") or dict(TOP_RULES).get(top_rule(s), ""), "carriers": s.get("carriers"), "judgment": s.get("judgment"), "why_judged": s.get("judgment_why")} for n, s in enumerate(ranked)] + [c for c in (auto.get("considered") or []) if "rank" not in c]


LAST_PICK = None


RICH = {}


def rich_item(url):
    """The feed's own summary, picture, caption and credit for an article (RICH_FEEDS), when its page can't be read."""
    if not RICH:
        for f in RICH_FEEDS:
            x = curl(f)
            for it in re.findall(r"<item>(.*?)</item>", x or "", re.S):
                g = lambda k: _h.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(r"<" + k + r"[^>]*>(.*?)</" + k + ">", it, re.S) or [None, ""])[1])).strip()
                link = g("link")
                img = (re.search(r'<media:content[^>]*url="([^"]+)"', it) or [None, ""])[1]
                RICH[link.split("?")[0]] = {"desc": clean(g("description")), "img": img, "caption": clean(g("media:title")),
                                           "credit": clean(g("media:credit")), "by": clean(g("dc:creator")).replace("By ", "")}
        RICH.setdefault("_loaded", {})
    return RICH.get(url.split("?")[0]) or {}


def scoops(items, cands, now, imgdir):
    """Big Canadian exclusives (see SCOOP_OUTLETS above): at most one, the newest, as a top-story candidate."""
    import autoupdate as au
    covered = {r.get("url", "").split("?")[0] for c in cands for r in (c.get("reports") or [])} | {c.get("url", "").split("?")[0] for c in cands}
    for dt, outlet, title, link, _ in sorted(items, key=lambda x: x[0], reverse=True):
        if (now - dt).total_seconds() > SCOOP_HOURS * 3600 or dt > now + timedelta(minutes=10):
            continue
        o = au.clean_outlet(outlet)
        if o not in SCOOP_OUTLETS or link.split("?")[0] in covered or SPORT.search(title + " " + link) or au.OPINION.search(title + " " + link):
            continue
        info = dict(rich_item(link)) or {}
        if not info.get("desc"):
            info.update({k: v for k, v in page_info(link).items() if v})
        text = title + " " + link.replace("-", " ") + " " + info.get("desc", "")
        if not is_scoop_text(text) or not (SCOOP_WHO.search(title + " " + info.get("desc", "")) or SCOOP_CANUS.search(title + " " + info.get("desc", ""))):
            continue
        key = "scoop-" + hashlib.md5(link.encode()).hexdigest()[:8]
        photo = None
        if info.get("img"):
            src = save_photo(info["img"], imgdir, key)
            if src:
                cap = info.get("caption") or ""
                credit = info.get("credit") or ""
                photo = {"src": src, "orig": info["img"], "caption": (cap.rstrip(".") + "." if cap else "Photo") + (f" ({credit})" if credit else "") + f" — via {o}",
                         "alt": cap[:160] or title, "outlet": o, "url": link}
        rep_ = {"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": o, "title": clean(title), "url": link, "desc": info.get("desc", "")}
        return [{
            "key": key, "words": [x for x in re.findall(r"\b[A-Z][a-z]{3,}\b", title)][:4] or ["Canada"], "score": 0, "outlets": 1, "carriers": 1, "independent": 1, "scoop": True, "tag": "Exclusive",
            # an exclusive on Canada and the U.S. is the hub for the day's other Canada-U.S. news (Hannah, Fri Oct 30, 2026:
            # "This could tie all other American cdn news"): "Connected to this story" lists them
            "hub": "Canada and the U.S." if SCOOP_CANUS.search(title + " " + info.get("desc", "")) else "",
            "title": clean(title), "url": link, "outlet": o, "t": w.eastern(dt), "iso": dt.isoformat(), "summary": info.get("desc", ""),
            "first": {"outlet": o, "url": link, "t": w.eastern(dt), "title": clean(title)}, "newest": dt.isoformat(), "photo": photo,
            "reports": [rep_], "sources": [dict(rep_, primary=False, wire="", by=[{"outlet": o, "src": o, "byline": info.get("by", "")}], copies=[])],
            "theme": "",
        }]
    return []


# ---------------------------------------------------------------------------------------------------------------------
# A CANADIAN EXCLUSIVE INSIDE A BIGGER STORY (Hannah, Wed Nov 11, 2026, on CTV's Stellantis report: "If there is
# exclusive reporting like the CTV story ... it should get an exclusive. and write the rules that if it is Canadian,
# big exclusive, cite the source, put it close to the top, if not the top story, unless there's other big stories.")
#
# What went wrong: CTV News reported, from its own sources, that the Carney government was actively involved in the
# talks leading to the sale of Stellantis's Brampton plant (CBC confirmed it on Power & Politics). Other newsrooms were
# already covering Stellantis, so CTV's report was folded into that story as its fourth report, and the story led with
# a weaker headline (a former union president's reaction). scoops() only looks at exclusives nobody else has yet.
#
# The rule, every update, for every top-story candidate:
#   1. Canadian: the story is Canadian (or Canada-U.S.) and not a local story.
#   2. Big exclusive: one of its reports, from the last SCOOP_HOURS, is a major newsroom's own scoop or interview
#      (SCOOP_OUTLETS; SCOOP_SIGNAL or SCOOP_SIGNAL_MORE in its headline, address or summary: "exclusive", ": sources",
#      "sources say", "has learned", "documents obtained" ...).
#   3. Cite the source: the exclusive becomes the story's headline and link, its report goes first, and the story is
#      labelled "Exclusive · <the newsroom that has it>". The newsroom is read from the report's own web address, so a
#      CTV scoop run on CP24 is credited to CTV News. The "First reported by" credit stays with whoever was first.
#   4. Close to the top, if not the top: the story ranks under rule 1.8 of TOP_RULES (was 4 until Nov 11, 2026), so it leads unless there are bigger
#      stories (event day, the story every front page leads with, Canadian breaking news, a big international story,
#      breaking news from abroad). A story already ranked higher keeps its rank and still gets the Exclusive credit.
# When several reports qualify, the first one published (in the last SCOOP_FIRST_HOURS) wins: it is the newsroom that
# broke it; the others are listed as having confirmed it.
SCOOP_FIRST_HOURS = 24  # the newsroom that broke it keeps the credit for a day, even when others confirm it later
SCOOP_DOMAINS = [("ctvnews.ca", "CTV News"), ("cp24.com", "CTV News"),  # CP24 runs CTV News's national reporting
                 ("cbc.ca", "CBC News"), ("globalnews.ca", "Global News"), ("thestar.com", "Toronto Star"),
                 ("politico.com", "Politico"), ("nationalpost.com", "National Post"), ("financialpost.com", "National Post"),
                 ("thecanadianpress.com", "The Canadian Press"), ("reuters.com", "Reuters"), ("apnews.com", "Associated Press"),
                 ("bnnbloomberg.ca", "BNN Bloomberg"), ("bloomberg.com", "Bloomberg"), ("nytimes.com", "The New York Times"),
                 ("wsj.com", "The Wall Street Journal"), ("washingtonpost.com", "The Washington Post"), ("axios.com", "Axios"),
                 ("bbc.co", "BBC News"), ("ft.com", "Financial Times"), ("thehill.com", "The Hill"), ("radio-canada.ca", "Radio-Canada"),
                 ("lapresse.ca", "La Presse"), ("macleans.ca", "Maclean's"), ("thelogic.co", "The Logic")]


def scoop_owner(report):
    """The newsroom whose scoop this is: from the report's own address first (a CTV story on CP24 is CTV's), then its outlet."""
    import autoupdate as au
    u = (report.get("url") or "").lower()
    for d, name in SCOOP_DOMAINS:
        if re.search(r"(?:^|[/.])" + re.escape(d), u.split("//")[-1].split("/")[0]):
            return name
    o = au.clean_outlet(report.get("outlet") or "")
    o = re.sub(r"\s*\((?:via )?[^)]*\)$", "", o).strip()
    return o if o in SCOOP_OUTLETS else ""


def exclusive_inside(cands, now):
    for s in cands:
        if s.get("scoop") or s.get("judgment") == "local" or SPORT.search((s.get("title") or "") + " " + (s.get("url") or "")):
            continue
        if not (s.get("canada") == "canadian" or s.get("canus")):
            continue
        found = []
        for r in s.get("reports") or []:
            try:
                dt = datetime.fromisoformat(r.get("iso") or "")
            except Exception:
                continue
            if (now - dt).total_seconds() > SCOOP_FIRST_HOURS * 3600:
                continue
            owner = scoop_owner(r)
            text = (r.get("title") or "") + " " + (r.get("url") or "").replace("-", " ") + " " + (r.get("desc") or "")
            if not owner or not is_scoop_text(text) or not CAN_TIE.search(text + " " + (s.get("title") or "")):
                continue
            found.append((dt, owner, r))
        # still news: one of them, or the story itself, is from the last SCOOP_HOURS
        try:
            newest = datetime.fromisoformat(s.get("newest") or "")
        except Exception:
            newest = None
        if not found or not (any((now - f[0]).total_seconds() <= SCOOP_HOURS * 3600 for f in found)
                             or (newest and (now - newest).total_seconds() <= SCOOP_HOURS * 3600)):
            continue
        found.sort(key=lambda f: f[0])
        dt, owner, r = found[0]  # the newsroom that broke it
        # another newsroom had the story first: nobody's exclusive (CityNews had the Manitoba cyberattack an hour before)
        def _when(x):
            try:
                return datetime.fromisoformat(x.get("iso") or "")
            except Exception:
                return None
        if any(_when(x) and _when(x) < dt and scoop_owner(x) != owner and x.get("outlet") != r.get("outlet")
               and len(_link_words(x.get("title") or "") & _link_words(r.get("title") or "")) >= 3 for x in s.get("reports") or []):
            continue
        s["scoop"] = True
        s["scoop_outlet"] = owner
        s["exclusive"] = {"outlet": owner, "url": r.get("url"), "title": r.get("title"), "t": r.get("t") or w.eastern(dt), "iso": dt.isoformat(),
                          "confirmed_by": sorted({f[1] for f in found if f[1] != owner})}
        s["was_title"] = s.get("title")
        s["title"], s["url"], s["outlet"] = clean(r.get("title") or s.get("title") or ""), r.get("url") or s.get("url"), owner
        s["t"], s["iso"] = r.get("t") or w.eastern(dt), dt.isoformat()
        for lst in ("reports", "sources"):
            rs = s.get(lst) or []
            hit = [x for x in rs if (x.get("url") or "").split("?")[0] == (r.get("url") or "").split("?")[0]]
            if hit:
                hit[0]["exclusive"] = True
                rs.remove(hit[0])
                rs.insert(0, hit[0])
        # its picture leads, when the exclusive's report has one among the story's photos
        ph = [p_ for p_ in (s.get("photos") or []) if (p_.get("url") or "").split("?")[0] == (r.get("url") or "").split("?")[0]]
        if ph:
            s["photo"] = ph[0]
        conf = s["exclusive"]["confirmed_by"]
        s["scoop_why"] = (f"Exclusive: {owner} reported it from its own sources ({s['exclusive']['t']})"
                          + (f", since confirmed by {', '.join(conf)}" if conf else "") + "; credited and led with its report.")
        print("exclusive inside story:", owner, "|", s["title"][:80])
    keep_exclusive_credit(cands, now)


# THE CREDIT STAYS WITH THE STORY (Hannah, Wed Nov 11, 2026: "Give them the credit that is due"). Once the scoop is
# more than SCOOP_HOURS old, or the newsroom's report has dropped out of the feeds, the story no longer leads with the
# exclusive's headline, but for SCOOP_FIRST_HOURS (a day) it keeps the credit: the newsroom that broke it, its report
# first in the list, and the credit bar on the page ("CTV News broke this story"). Carried over from the last edition.
EXCLUSIVES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "live", "exclusives.json")  # a day's exclusives


# reports wrongly credited as exclusives, never to be carried over again
NOT_EXCLUSIVE = {"https://www.winnipegfreepress.com/breakingnews/2026/12/31/workers-compensation-board-says-personal-information-cyberattack"}


def _prev_auto_stories():
    out = []
    try:  # the exclusives of the last day, kept on their own so a story keeps its credit even if one edition lost it
        with open(EXCLUSIVES_FILE, encoding="utf-8") as f:
            out += json.load(f) or []
    except Exception:
        pass
    try:
        with open(os.path.join(os.path.dirname(EXCLUSIVES_FILE), "auto.json"), encoding="utf-8") as f:
            out += ((json.load(f).get("auto") or {}).get("stories") or [])
    except Exception:
        pass
    out = [x for x in out if ((x.get("exclusive") or {}).get("url") or "") not in NOT_EXCLUSIVE]
    return out


def _save_exclusives(cands, prev, now):
    keep, seen = [], set()
    for p_ in [c for c in cands if c.get("exclusive")] + list(prev):
        x = p_.get("exclusive") or {}
        try:
            if (now - datetime.fromisoformat(x.get("iso") or "")).total_seconds() > SCOOP_FIRST_HOURS * 3600:
                continue
        except Exception:
            continue
        if x.get("url") in seen:
            continue
        seen.add(x.get("url"))
        keep.append({"key": p_.get("key"), "exclusive": x, "reports": [{"url": r.get("url")} for r in (p_.get("reports") or []) if r.get("url")][:40]})
    try:
        with open(EXCLUSIVES_FILE, "w", encoding="utf-8") as f:
            json.dump(keep, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print("exclusives file not saved:", e)


def keep_exclusive_credit(cands, now, prev=None):
    save = prev is None
    prev = [p_ for p_ in (_prev_auto_stories() if prev is None else prev) if p_.get("exclusive")]
    try:
        _keep_credit(cands, now, prev)
    finally:
        if save:
            _save_exclusives(cands, prev, now)


def _keep_credit(cands, now, prev):
    base = lambda u: (u or "").split("?")[0].rstrip("/")
    for s in cands:
        if s.get("exclusive"):
            continue
        urls = {base(r.get("url")) for r in (s.get("reports") or [])} | {base(s.get("url"))}
        for p_ in prev:
            x = p_["exclusive"]
            try:
                age = (now - datetime.fromisoformat(x.get("iso") or "")).total_seconds() / 3600
            except Exception:
                continue
            if age > SCOOP_FIRST_HOURS:
                continue
            if p_.get("key") != s.get("key") and not (urls & ({base(r.get("url")) for r in (p_.get("reports") or [])} - {""})):
                continue
            s["exclusive"] = dict(x)
            s["scoop_outlet"] = x.get("outlet")
            if base(x.get("url")) not in urls:  # its report back at the top of the list, marked Exclusive
                s.setdefault("reports", []).insert(0, {"outlet": x.get("outlet"), "url": x.get("url"), "title": x.get("title"),
                                                       "t": x.get("t"), "iso": x.get("iso"), "exclusive": True})
            else:
                for r in s.get("reports") or []:
                    if base(r.get("url")) == base(x.get("url")):
                        r["exclusive"] = True
            s["scoop_why"] = f"Exclusive credit kept: {x.get('outlet')} broke this story ({x.get('t')})."
            print("exclusive credit kept:", x.get("outlet"), "|", (s.get("title") or "")[:80])
            break


# ---------------------------------------------------------------------------------------------------------------------
# NEWS JUDGMENT: how we decide whether a story belongs at the top (Hannah, Sat Oct 31, 2026)
#
# Hannah: "When thinking what the top story is, try to think how many people will this story affect or who will be
# interested in it ... A Toronto man identified in a Bridle Path [home invasion], for example? Or would it be Canada EU
# associate membership? ... it's not just how many people it affects, but think about how many people would be
# interested in this story ... write something that explains, okay, this is how we would make a judgment, an editorial
# judgment in a newsroom."
#
# This is the question an editor asks at the morning meeting before anything else: who is this story for? A story
# goes to the top of a national front page when it matters to a lot of people across the country, either because it
# changes something in their lives or because people everywhere will want to read it. Two questions, answered from what
# the newsrooms themselves have published (the code never guesses beyond that):
#
#   1. HOW MANY PEOPLE DOES IT AFFECT? (impact)
#      - Many (2 points): it changes something for the whole country or a large part of it: what Ottawa or a province
#        decides, the economy, prices, jobs, trade and tariffs, Canada's place in the world (the EU, the U.S., NATO),
#        elections and referendums, strikes that stop a service people use, health care, housing, immigration, the
#        military, war, disasters, outbreaks, evacuations, or a tragedy with many victims.
#      - Some (1 point): neither of those.
#      - Few (0 points): it is one incident touching a few people, usually in one place: a single crime, an arrest or a
#        suspect named, a court date, a crash, a house fire, a missing person. These matter to the people involved and
#        to their community, and they belong in the local news, not at the top of a national front page.
#
#   2. HOW MANY PEOPLE WILL WANT TO READ IT? (interest)
#      The best evidence is what other newsrooms did with it.
#      - Across the country (2 points): national desks carry it (cbc.ca/news/canada, ctvnews.ca/canada, politics,
#        business, world), or newsrooms in three or more cities chose to run it.
#      - Some (1 point): one national desk, or two cities.
#      - One city (0 points): only the local desks of one city have it (cbc.ca/news/canada/toronto, ctvnews.ca/toronto,
#        toronto.citynews.ca, cp24.com/local). Readers elsewhere in Canada are not looking for it.
#      Most-read lists already count separately in the story's weight (popularity), so a story Canadians are actually
#      reading still rises.
#
#   THE VERDICT, from the two scores added up (0 to 4):
#      - National (3-4): a top story. It gets a lift in the ranking (JUDGMENT_WEIGHT["national"]).
#      - Regional (1-2): can be a top story on its size and freshness, as before.
#      - Local (0): not a top story. It cannot be the lead by being newer than a bigger story, cannot take a third top
#        spot, and drops below every national and regional story (rule 8, "Canadian, older", at best). It still runs in
#        the Canada desk and the other sections.
#
#   Example, Sat Oct 31, 2026, 11 a.m.:
#      "Toronto man, 23, identified as suspect in Bridle Path home invasion": a single crime (few people affected, 0),
#        carried only by Toronto desks of CBC, CTV, CityNews and CP24 (one city, 0) -> Local. Not the top story.
#      "Canada-EU associate membership talks": Canada's trade and place in the world (many affected, 2), on CTV's
#        national desk and CityNews in seven cities (across the country, 2) -> National. The top story.
#
# Every candidate's verdict and the reason for it are written into live/auto.json ("considered"), so it is always clear
# why a story is or isn't at the top. To change how the code judges, change the word lists or the numbers below.
# ---------------------------------------------------------------------------------------------------------------------
JUDGMENT_WEIGHT = {"national": 8, "regional": 0, "local": -10}
IMPACT_MANY = re.compile(
    r"\b(federal|Parliament|House of Commons|Senate|senators?|prime minister|Carney|Poilievre|cabinet|premiers?|"
    r"budget|deficit|tariffs?|trade|CUSMA|USMCA|treaty|accord|associate membership|European Union|\bEU\b|NATO|G7|G20|"
    r"United Nations|Bank of Canada|interest rates?|inflation|recession|economy|economic|GDP|jobs report|unemployment|"
    r"layoffs?|cost of living|prices|housing|rent|mortgages?|immigration|refugees?|health[- ]care|hospitals?|pharmacare|"
    r"nationwide|national|across Canada|all Canadians|Canadians|referendum|elections?|by-elections?|strike|lockout|"
    r"Canada Post|Air Canada|WestJet|VIA Rail|CN Rail|CPKC|pipeline|military|Canadian Armed Forces|CFB|soldiers|war|"
    r"invasion|ceasefire|sanctions|outbreak|pandemic|vaccines?|recall|wildfires?|hurricane|earthquake|floods?|"
    r"state of emergency|evacuat\w+|Supreme Court|Charter)\b", re.I)
IMPACT_FEW = re.compile(
    r"\b(identified|charged|arrested|arrest|suspects?|stabb\w*|shooting|shot|homicide|murder\w*|manslaughter|body|remains|"
    r"missing|wanted|home invasion|break-in|robbery|carjack\w*|collision|crash|pedestrian|cyclist|struck|house fire|"
    r"fire at|police (?:say|seek|investigat\w+|identify)|court|sentenced|sentencing|bail|trial|pleads?|obituary|"
    r"neighbourhood|Bridle Path)\b", re.I)
MANY_VICTIMS = re.compile(
    r"\b(?:\d{2,}|[3-9]|three|four|five|six|seven|eight|nine|ten|dozens?|several|multiple|hundreds?)\s+(?:people\s+)?"
    r"(?:dead|killed|deaths|die|died|injured|hurt|victims|missing)\b|\bmass (?:shooting|casualt\w+|stabbing)\b|"
    r"\bexplosion\b|\bterror\w*\b", re.I)
LOCAL_DESK = re.compile(  # the city a report comes from, when it is a city desk (group 1, 2, 3 or 4)
    r"cbc\.ca/news/canada/([a-z-]+)/|ctvnews\.ca/([a-z-]+)/article|//([a-z]+)\.citynews\.ca|cp24\.com/local/([a-z-]+)", re.I)
NATIONAL_DESK = re.compile(
    r"cbc\.ca/news/(?:politics|business|world|health|science|climate)|cbc\.ca/news/canada/[\w-]*\d|"
    r"ctvnews\.ca/(?:canada|politics|business|world|health|climate)/|globalnews\.ca/news/|theglobeandmail\.com/(?:canada|politics|business|world)|"
    r"nationalpost\.com/news/(?:canada|politics|world)|thestar\.com/(?:news/canada|politics|business|news/world)|"
    r"cp24\.com/news/(?:canada|world)|thecanadianpress\.com|apnews\.com|reuters\.com|ici\.radio-canada\.ca|ledevoir\.com|"
    r"politico\.com|bnnbloomberg\.ca", re.I)
CBC_CITY_WORDS = {"politics", "business", "world", "health", "science", "climate", "arts", "entertainment", "technology"}


def news_judgment(s):
    """The editorial judgment (see NEWS JUDGMENT above): how many people a story affects, how many will want to read it,
    and the verdict, with the reason in plain words. Sets s["judgment"] and s["judgment_why"]."""
    reports = s.get("reports") or []
    title = s.get("title") or ""
    text = title + " " + " ".join(r.get("title", "") for r in reports[:8])
    # 1. how many people it affects
    # a word for a single incident wins over a big-story word inside it ("home invasion" is not an "invasion")
    many = lambda t: bool(IMPACT_MANY.search(IMPACT_FEW.sub(" ", t)))
    many_titles = sum(1 for r in reports[:8] if many(r.get("title", "")))
    if MANY_VICTIMS.search(text) or many(title) or many_titles >= 2:
        impact, i_why = 2, "affects many people"
    elif IMPACT_FEW.search(title):
        impact, i_why = 0, "a single incident touching a few people"
    else:
        impact, i_why = 1, "affects some people"
    # 2. how many people will want to read it: national desks, and how many cities' newsrooms chose to run it
    cities, national = set(), 0
    for r in reports:
        u = r.get("url") or ""
        m = LOCAL_DESK.search(u)
        city = next((g for g in (m.groups() if m else ()) if g), "")
        if city and city.lower() not in CBC_CITY_WORDS and city.lower() not in ("canada", "news", "www"):
            cities.add(city.lower())
        elif NATIONAL_DESK.search(u):
            national += 1
        elif "cp24.com" in u:
            cities.add("toronto")
    if national >= 2 or len(cities) >= 3:
        interest, n_why = 2, "carried across the country" + (f" ({len(cities)} cities)" if len(cities) >= 3 else " (national desks)")
    elif national == 1 or len(cities) == 2:
        interest, n_why = 1, "carried beyond one city"
    elif cities:
        interest, n_why = 0, "carried only by " + next(iter(cities)).title() + " desks"
    else:
        interest, n_why = 1, "carried by a few newsrooms"
    total = impact + interest
    s["judgment"] = "national" if total >= 3 else "local" if total == 0 else "regional"
    s["judgment_why"] = f"{s['judgment'].title()}: {i_why}; {n_why}."
    return s["judgment"]


def small_regional(s):
    return (s.get("judgment") == "regional" and not s.get("fronts") and (s.get("popular") or 0) < 3 and not s.get("live") and not s.get("scoop")
            and not s.get("leads_ca") and not s.get("event_day") and (s.get("independent") or 0) < SIX_SOURCES)


def top_rule(s, now=None):
    """Which rule puts this story where it is (TOP_RULES): the lower the number, the higher on the page. Within one
    rule, the bigger story (weight: coverage, Newswatch and CBC front placement, most-read, freshness) goes first,
    and the newer development leads when two are close."""
    now = now or datetime.now(timezone.utc)
    try:
        age = (now - datetime.fromisoformat(s.get("newest") or "")).total_seconds() / 3600
    except Exception:
        age = 99
    # Canadian: the story itself is, or its own headline ties Canada and the U.S. (a report among many that mentions
    # Canada does not make a story from abroad Canadian: the Oleshky evacuation ranked as "Canadian and breaking")
    canadian = s.get("canada") == "canadian" or (bool(s.get("canus")) and bool(CAN_TIE.search(s.get("title") or "")))
    if SPORT.search((s.get("title") or "") + " " + (s.get("url") or "")):
        return 10  # no sports at the top (Hannah's rule)
    if s.get("judgment") == "local":  # NEWS JUDGMENT: a story for one community is not a top story
        return 9 if canadian else 10
    live = (s.get("live") or {}).get("state")
    breaking = s.get("tag") == "Breaking" or live == "now"  # Breaking: 4+ independent newsrooms, a report in the last hour
    if s.get("event_day"):
        return 0  # EVENT DAY (Hannah, Tue Nov 3, 2026): election day / budget day leads, whatever else is breaking
    if ((s.get("fronts") or 0) >= FRONT_CONSENSUS and (s.get("fronts_ca") or 0) >= FRONT_CONSENSUS_CA and not s.get("outled_ca")
            and s.get("judgment") != "local" and not SPORT.search((s.get("title") or "") + " " + (s.get("url") or ""))):
        return 0.5  # the story every other newsroom is leading with (Hannah, Tue Nov 3, 2026)
    # A SMALL REGIONAL STORY DOES NOT LEAD (Thu Dec 31, 2026: a street-racing crash in Edmonton and teens on the Lions
    # Gate Bridge were the top two; Hannah, Oct 31, 2026: the top story is about how many people it affects). A regional
    # story on no front page and no most-read list, under six newsrooms, goes below national news with a Canadian tie.
    small = small_regional(s)
    if canadian and small:
        return 7.5 if breaking and not CRIME_HEAD.search(s.get("title") or "") and not DEATH_HEAD.search(s.get("title") or "") else 8.5
    if canadian and breaking:
        return 1
    if canadian and s.get("leads_ca"):  # Hannah, Tue Nov 10, 2026: the Stellantis plant sale, on 4 Canadian front pages
        return 1.5
    # A BIG CANADIAN EXCLUSIVE COMES BEFORE NEWS FROM ABROAD (Hannah, Wed Nov 11, 2026, on CTV News's Stellantis scoop,
    # third under a Mississippi Senate race: "that exclusive needs to be more prominent. Give them the credit that is
    # due"). A major Canadian newsroom's own scoop ranks right after Canadian breaking news and the story Canada's
    # front pages lead with, ahead of every story from abroad (rules 2 and 3), so it sits in the top two.
    if s.get("scoop") and age < SCOOP_HOURS:
        return 1.8
    if (not canadian and (s.get("independent") or 0) >= BIG_WORLD_INDEPENDENT and (s.get("carriers") or 0) >= BIG_WORLD_CARRIERS
            and age < BIG_WORLD_FRESH_HOURS):
        return 2
    try:  # hours since the story broke: its first report
        broke = (now - datetime.fromisoformat((s.get("first") or {}).get("iso") or min(r["iso"] for r in s.get("reports") or []))).total_seconds() / 3600
    except Exception:
        broke = 99
    carried_here = any(CANADIAN_OUTLET.search(r.get("outlet") or "") for r in (s.get("reports") or []))
    # Rule 3 is for news from abroad that matters to many people: a REGIONAL story (an escaped prisoner caught in
    # Tennessee) never leads the page just because it is fresh (Hannah, Tue Nov 3, 2026: "Why is our lead ... a
    # convicted murderer who escaped a complex in Tennessee?"). It needs the news judgment "national".
    if not canadian and carried_here and s.get("judgment") == "national" and (s.get("independent") or 0) >= BREAKING_INDEPENDENT_ABROAD and (
            age * 60 < BREAKING_ABROAD_MINUTES  # just reported
            or (broke < BIG_ABROAD_HOURS and s.get("judgment") == "national" and (s.get("independent") or 0) >= BIG_ABROAD_INDEPENDENT)):  # big: two hours
        return 3
    if s.get("us_election"):
        return 5
    if canadian and live == "soon":
        return 6
    if canadian and age < CANADIAN_FRESH_HOURS:
        return 7
    if s.get("canada") in ("tie", "general"):
        return 8
    if canadian:
        return 9
    return 10


# BREAKING HOLDS THE TOP (Hannah, Mon Nov 9, 2026: the Nvidia story, leading 9 front pages but with no report in two
# hours, pushed the Breaking Massie-Hegseth story, 8 independent reports and a report 20 minutes old, off the top; she
# agreed to this rule). A story that is still Breaking (several newsrooms reporting on their own, a report in the last
# hour, or live now) keeps its place above a story ranked up only for leading other newsrooms' front pages (rule 0.5),
# unless that story leads at least BREAKING_FRONTS_FACTOR times as many front pages. An event day (rule 0) still leads.
BREAKING_FRONTS_FACTOR = 2


def breaking_holds(ranked, now=None):
    now = now or datetime.now(timezone.utc)
    out = list(ranked)
    for b in list(out):
        live_now = (b.get("live") or {}).get("state") == "now"
        if not (b.get("tag") == "Breaking" or live_now) or b.get("judgment") == "local" or top_rule(b, now) <= 0.5:
            continue
        i = out.index(b)
        # a story from abroad never holds above the Canadian story leading Canada's front pages (Hannah, Tue Nov 10,
        # 2026: the Hegseth story held above the Stellantis plant sale, 6 Canadian front pages to its 1)
        above = [f for f in out[:i] if top_rule(f, now) == 0.5 and not f.get("event_day")
                 and (f.get("fronts") or 0) < BREAKING_FRONTS_FACTOR * max(1, b.get("fronts") or 0)
                 and not (b.get("outled_ca") and f.get("canada") == "canadian")]
        if above:
            j = out.index(above[0])
            out.pop(i)
            out.insert(j, b)
            b["held_top"] = (f"Still Breaking (newest report {w.eastern(datetime.fromisoformat(b['newest']))}), so it stays above "
                             f"\"{above[0]['title'][:60]}\", which leads {above[0].get('fronts') or 0} front pages to its {b.get('fronts') or 0}: "
                             f"not twice as many") if b.get("newest") else "Still Breaking"
    return out


def rank_key(s):
    r = top_rule(s)
    if r == 3:  # breaking news from abroad: the latest development leads (Hannah: "It's the latest breaking news")
        try:
            return (r, -datetime.fromisoformat(s.get("newest") or "").timestamp())
        except Exception:
            pass
    return (r, -(s.get("weight") or 0))


# ===== ONE STORY, NOT A PILE OF HEADLINES (Hannah, Tue Nov 3, 2026, U.S. Election Night: "On a big news day like
# today, we should not have stories like alleged attack on One Nation supporter not believed to be politically
# motivated. Why would we even put that up there?") It was the third top story. Three things went wrong at once:
#   1. It was not one story. An Australian police story (Victoria, Australia; One Nation is an Australian party) was
#      grouped with a B.C. First Nation's forestry deal and a Saskatchewan First Nation's fight over a data centre,
#      because "Nation" and "Coast" were shared words. The B.C. reports made it "Canadian", and the newest report,
#      the Australian one, became the headline.
#      Now: a story counts only the reports that share at least two real subject words with its own headline
#      (coherent()). If fewer than two newsrooms are left, it is not a top story.
#   2. A story from a foreign desk (/australia-news/, /world/ ...) is never "Canadian" because the reports wrongly
#      grouped with it were.
#   3. On a big news day (an event day, or a story leading FRONT_CONSENSUS front pages), a third top story must be
#      national news (the news judgment), with Breaking-level coverage or a live event. A regional incident never
#      sits beside the election.
FOREIGN_DESK = re.compile(r"/(?:australia-news|world|international|us-news|uk-news|europe|asia|africa|americas|middle-east|"
                          r"news/world|world-news|worldnews)/", re.I)
SUBJECT_STOP = {"nation", "nations", "first", "coast", "police", "says", "said", "alleged", "allegedly", "attack", "report", "reports",
                "people", "after", "over", "amid", "major", "deal", "news", "government", "canada", "canadian", "canadians"}


def _subject(t):
    import gap_check as gc
    return {x.replace("’s", "").replace("'s", "") for x in gc.names(t) | gc.keys(t)} - WEAK - SUBJECT_STOP - GENERIC


def coherent(s):
    """The reports that are really about the story's headline: two shared subject words or more. Returns how many
    different newsrooms that is, the headline's own included."""
    head = _link_words(s.get("title") or "")
    outs = {s.get("outlet")}
    for r in s.get("reports") or []:
        if r.get("url") == s.get("url"):
            continue
        if len(head & _link_words(r.get("title") or "")) >= 2:
            outs.add(r.get("outlet"))
    return len(outs)


def place_moved_angle(res):
    """BIG NEWS DAY: each Canada-U.S. story moved off the top goes first in the big story's Canadian angle box."""
    for m in ((res.get("auto") or {}).get("moved") or []):
        if m["to"] != "canangle" or not m.get("into"):
            continue
        box = res.setdefault("canangle", {}).setdefault(m["into"], {"story": "", "us": True, "specific": 0, "stories": [], "official": [], "views": []})
        box["stories"] = [x for x in box.get("stories", []) if x.get("url") != m["url"]]
        box["stories"].insert(0, {"t": m["t"], "iso": m["iso"], "outlet": m["outlet"], "title": m["title"], "url": m["url"],
                                  "ca": True, "tie": "Canada and the U.S.", "moved": True})


def place_moved_canada(out):
    """BIG NEWS DAY: each Canadian story moved off the top goes first on the Canada desk (live/auto.json "canada")."""
    for m in ((out.get("auto") or {}).get("moved") or []):
        if m["to"] != "canada":
            continue
        ca = [x for x in out.get("canada") or [] if x.get("url") != m["url"]]
        ca.insert(0, {"t": m["t"], "iso": m["iso"], "region": "Exclusive · " + m["outlet"] if m.get("scoop") else "National",
                      "title": m["title"], "summary": m.get("summary") or "", "outlet": m["outlet"], "url": m["url"],
                      "img": m.get("img") or "", "moved": True})
        out["canada"] = ca


# ===== THE CANADIAN ANGLE, SEARCHED (Hannah, Tue Nov 3, 2026: "Is there anything more that you can find in the Canadian
# angle? When was the last time that was checked?") The feeds alone missed CTV's "U.S.-Canada tensions may not change,
# despite U.S. midterm results", CP24's live page "Canada watches" and The Logic's analysis. Every update now also
# searches the news for the big story's Canadian angle (ANGLE_QUERIES; for other U.S. events, "<event> Canada") and
# adds what it finds: reports to the list, analysis and opinion as "Analysis". Newest first; checked every update.
ANGLE_QUERIES = {"U.S. midterm elections": ["midterms Canada", "midterm results Canada", "midterms Carney", "what the midterms mean for Canada",
                                            "U.S. election Canada trade"]}
ANGLE_SEARCH_HOURS = 48
# the Canadian newsrooms' own U.S. election and Canada-U.S. pages, read every update for the Canadian angle
ANGLE_PAGES = {"U.S. midterm elections": [("CTV News", "https://www.ctvnews.ca/world/america-votes/"), ("CTV News", "https://www.ctvnews.ca/world/trumps-tariffs/"),
                                          ("BNN Bloomberg", "https://www.bnnbloomberg.ca/tariffs/"), ("CBC News", "https://www.cbc.ca/news/world"),
                                          ("Global News", "https://globalnews.ca/us-news/"), ("CP24", "https://www.cp24.com/news/world/"),
                                          ("Toronto Star", "https://www.thestar.com/news/world/united-states/"), ("National Post", "https://nationalpost.com/news/world")]}


def _angle_pages(name, now):
    """(date, newsroom, headline, link) from the Canadian newsrooms' own pages: links whose words tie Canada to the U.S. vote."""
    from urllib.parse import urljoin
    cands = []
    for o, url in ANGLE_PAGES.get(name, []):
        x = curl(url) or ""
        for m in re.finditer(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', x, re.S):
            link, text = urljoin(url, _h.unescape(m.group(1))), clean(re.sub(r"<[^>]+>", " ", m.group(2)))
            words = text + " " + link.replace("-", " ")
            if len(text) < 25 or not re.search(r"/(?:article|news|tariffs|world|politics|business)/", link) or not CAN_TIE.search(words):
                continue
            if not (US_ELECTION.search(words) or re.search(r"\bmidterms?\b|\bU\.?S\.?\b|\bTrump\b", words)):
                continue
            if not any(c[2] == link for c in cands):
                cands.append((o, text, link))
    out = []
    for o, text, link in cands[:12]:
        x = curl(link) or ""
        t = ps.meta(x, "article:published_time") or (re.search(r'"datePublished"\s*:\s*"([^"]+)"', x) or [None, ""])[1]
        try:
            dt = datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(timezone.utc)
        except Exception:
            continue
        title = clean(ps.meta(x, "og:title") or text)
        title = re.sub(r"\s*[|–-]\s*(CTV News|CBC News|Global News|BNN Bloomberg|CP24|Toronto Star|National Post)\s*$", "", title)
        out.append((dt, o, title, link))
    return out


def war_angle_search(res, now):
    """A WAR ABROAD AT THE TOP: search the news for Canada's side of it, every update, like the election's."""
    import autoupdate as au
    a = res.get("auto") or {}
    for st in a.get("stories", [])[:a.get("top_n") or 1]:
        reg = None if st.get("canada") == "canadian" else war_region(st.get("title") or "", [r.get("title") or "" for r in st.get("reports") or []])
        if not reg:
            continue
        where = list(dict.fromkeys(m.group(1) for m in reg[1].finditer(st["title"] + " " + " ".join(r.get("title") or "" for r in st.get("reports") or []))))
        land = next((c for c in reg[2] if any(c.lower() in x.lower() for x in where)), reg[0])
        found = []
        for q in dict.fromkeys([f"{reg[0]} Canada travel advisory", f"Canadians in {land}", f"Carney {land}", f"Anand {land}", f"{land} strikes Canada"]):
            try:
                found += _news_search(q)
            except Exception as e:
                print("war angle search failed:", q, e)
        box = (res.get("canangle") or {}).get(st["key"]) or {"story": st["title"], "us": False, "specific": 0, "stories": [], "official": [], "views": []}
        for dt, o, title, link in sorted(found, key=lambda x: x[0], reverse=True):
            if not (0 <= (now - dt).total_seconds() + 600 <= WAR_ANGLE_HOURS * 3600) or not war_angle_ok(title, reg):
                continue
            if SPORT.search(title) or NOT_NEWS.search(title) or au.OPINION.search(title + " " + link) or len(box["stories"]) >= ANGLE_MAX:
                continue
            if any(link.split("?")[0] == x["url"].split("?")[0] or same_report(title, x["title"]) or len(_link_words(title) & _link_words(x["title"])) >= 4 for x in box["stories"]):
                continue
            box["stories"].append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": o, "title": clean(title), "url": link,
                                   "ca": bool(CAN_OUTLET.search(o)), "tie": "", "searched": True})
        box["stories"].sort(key=lambda x: x.get("iso") or "", reverse=True)
        if not box["official"]:
            adv = war_advisories(reg, now)
            box["official"] = [adv] if adv else []
        box["checked"] = now.isoformat()
        if box["stories"] or box["official"]:
            res.setdefault("canangle", {})[st["key"]] = box
        print(f"Canadian angle on the war ({reg[0]}): {len(box['stories'])} reports, {len(box['official'])} official")


def angle_search(res, now):
    import autoupdate as au
    a = res.get("auto") or {}
    for st in a.get("stories", [])[:a.get("top_n") or 1]:
        if not (st.get("event_day") and st.get("event_us")):
            continue
        box = res.setdefault("canangle", {}).setdefault(st["key"], {"story": st["event_day"], "us": True, "specific": 0, "stories": [], "official": [], "views": []})
        have = {x.get("url", "").split("?")[0] for x in box.get("stories", []) + box.get("views", [])}
        found = []
        for q in ANGLE_QUERIES.get(st["event_day"], [st["event_day"] + " Canada"]):
            try:
                found += _news_search(q)
            except Exception as e:
                print("angle search failed:", q, e)
        try:
            found += _angle_pages(st["event_day"], now)
        except Exception as e:
            print("angle pages failed:", e)
        added = 0
        for dt, o, title, link in sorted(found, key=lambda x: x[0], reverse=True):
            u = link.split("?")[0]
            if u in have or (now - dt).total_seconds() > ANGLE_SEARCH_HOURS * 3600 or dt > now + timedelta(minutes=10):
                continue
            if not (CAN_TIE.search(title) and (US_TIE.search(title) or US_ELECTION.search(title))) or SPORT.search(title) or NOT_NEWS.search(title):
                continue
            if any(same_report(title, x.get("title", "")) for x in box["stories"] + box["views"]):
                continue
            have.add(u)
            if au.OPINION.search(title + " " + link) or re.search(r"/analysis/|/opinion/|/commentary/|/columns?/", link, re.I):
                box["views"].append({"outlet": o, "kind": "Analysis", "title": clean(title), "url": link})
            else:
                box["stories"].append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": o, "title": clean(title), "url": link, "ca": bool(CAN_OUTLET.search(o)), "tie": "", "searched": True})
            added += 1
        moved = [x for x in box["stories"] if x.get("moved")]
        box["stories"] = moved + sorted([x for x in box["stories"] if not x.get("moved")], key=lambda x: x.get("iso") or "", reverse=True)
        box["checked"] = now.isoformat()
        print(f"Canadian angle search: {added} added to {st['event_day']}")


# CANADA LEADS (Hannah, Fri Nov 6, 2026, the day after the federal budget: Tesla ending the Cybertruck, a U.S. business
# story with no Canadian tie and 5 newsrooms, led the page as "Breaking", with Trump's arch also "Breaking", while the
# budget, 12 newsrooms and live CPAC coverage, came third). Among the stories at the top, a story from abroad with no
# Canadian tie and fewer than SIX_SOURCES independent newsrooms (a wire report run by several sites counts once) never
# sits above a Canadian story, and it is "Developing", not "Breaking", when that Canadian story has more independent
# coverage. Everything else keeps its order. Checked by tools/test_story_match.py.
def canada_leads(top):
    ca = [x for x in top if x.get("canada") == "canadian" and x.get("judgment") != "local" and not x.get("incoherent")]
    if not ca:
        return top
    best = max((x.get("independent") or 0) for x in ca)
    weak = [x for x in top if x.get("canada") == "none" and (x.get("independent") or 0) < SIX_SOURCES
            and not x.get("event_day") and not x.get("us_election")]
    for x in weak:
        if x.get("tag") == "Breaking" and (x.get("independent") or 0) < best:
            x["tag"] = "Developing"
            x["tag_why"] = (f"Developing, not Breaking: from abroad with no Canadian tie and {x.get('independent') or 0} independent "
                            f"newsroom(s), under the six-source standard, while a Canadian story at the top has {best}.")
    # below every Canadian story at the top (Canadian stories rank ahead of foreign ones: Hannah, Oct 30, 2026)
    last_ca = max(top.index(x) for x in ca)
    moved = [x for x in weak if top.index(x) < last_ca]
    if moved:
        keep = [x for x in top if x not in moved]
        at = max(keep.index(x) for x in ca) + 1
        top[:] = keep[:at] + moved + keep[at:]
    return top


def big_news_day(top2):
    """An event day, or a story leading front pages across the country and abroad.
    The morning after an event (THE MORNING AFTER), its results share the top with the day's other big stories, UNLESS
    the front pages are still leading with it: then it is still the biggest story there is, and it stands alone
    (Hannah, Wed Nov 4, 2026, the day after the midterms, with 14 front pages here and abroad leading with the result:
    "it doesnt look like a site with all the latest news on the biggest story in the globe")."""
    def big(t):
        fronts, fronts_ca = t.get("fronts") or 0, t.get("fronts_ca") or 0
        leading = fronts >= FRONT_CONSENSUS and fronts_ca >= FRONT_CONSENSUS_CA and not t.get("outled_ca")
        if t.get("aftermath"):
            return leading
        return bool(t.get("event_day")) or leading
    return any(big(t) for t in top2)


# A LOT OF CANADIAN CONTENT (Hannah, Thu Nov 12, 2026): a big story from abroad leads a Canadian story on a big news
# day only when Canada is really in it: at least CA_ANGLE_STRONG different Canadian newsrooms' own reports tying it to
# Canada (Canadians caught up in it, Ottawa's response, effects on Canadian jobs, trade or communities), or an official
# statement from the Prime Minister or a federal minister plus at least one such report. Counted by canada_tie().
CA_ANGLE_STRONG = 3


def strong_ca_angle(s):
    a = s.get("ca_angle") or {}
    if s.get("canada") == "canadian":
        return True
    return (a.get("specific") or 0) >= CA_ANGLE_STRONG or ((a.get("official") or 0) >= 1 and (a.get("specific") or 0) >= 1)


def shares_big_day(s, big):
    """On a big news day, does this Canadian story stay at the top beside the big story instead of moving to the Canada
    desk? (Hannah, Thu Nov 12, 2026: Nvidia's CEO stepping down led 10 front pages; the Stellantis plant sale, leading
    Canada's own front pages, "should be in the top as well".) Yes when all of these hold:
      - the big story is big because the front pages lead with it, not a scheduled event (an election night or the
        morning after still stands alone, as Hannah set on Nov 3 and Nov 4);
      - this story is Canadian (not a Canada-U.S. story, which goes to the Canadian angle box), national, one story,
        not sport;
      - then it goes FIRST, the big story second (Hannah: "I would put the Canada one first"), unless the big story
        has a lot of Canadian content in it (strong_ca_angle()): then the big story keeps the lead;
      - it is the story Canada's front pages lead with: the most Canadian front pages of any Canadian story, at least
        LEADS_CA_MIN of them (leads_ca), or as many Canadian front pages as the big story itself; or it has a live
        event on it, on air now or coming up within LIVE_SOON_HOURS (a news conference, an update, a vote).
    A Canadian exclusive on one newsroom's front page, or a smaller Canadian story, still moves to the Canada desk."""
    if s is big or big.get("event_day") or s.get("event_day"):
        return False
    if s.get("canada") != "canadian" or s.get("canus") or s.get("judgment") != "national" or s.get("incoherent"):
        return False
    if SPORT.search(s.get("title") or ""):
        return False
    # a live event on it, on air now or coming up within LIVE_SOON_HOURS (Hannah, Thu Nov 12, 2026: "especially when
    # there is an update coming at 4 p.m. Eastern on Stellantis workers"): it shares the top, first, however many
    # front pages lead with it (promote_live() attaches the event and runs _select() again)
    if s.get("live"):
        return True
    ca = s.get("fronts_ca") or 0
    return ca >= LEADS_CA_MIN and (bool(s.get("leads_ca")) or ca >= (big.get("fronts_ca") or 0))


# BIG STORIES THAT AFFECT CANADA ARE BREAKING TOO (Hannah, Fri Dec 11, 2026: "These big stories that affect Canada
# should also have any Canadian angle on it as well. Continue with the breaking on it. And write this all in the code so
# that it doesn't miss it next time.") The Stellantis Brampton deal led Canada's front pages, so it stood alone at the
# top, and Netanyahu's ouster in Israel - nine independent newsrooms, the Globe, CBS and the BBC leading with it, Carney
# already responding - was pushed off the top. A big story from abroad with a Canadian tie now sits beside Canada's own
# big story as Breaking, with its Canadian angle: see world_partner().
WORLD_PARTNER_INDEPENDENT = 7   # at least this many independent newsrooms (BIG_WORLD_INDEPENDENT) ...
WORLD_PARTNER_FRONTS = 2        # ... leading at least this many front pages, here or abroad ...
WORLD_PARTNER_FRESH_HOURS = 6   # ... with a report this recent


def world_partner(s, big):
    """Does this big story from abroad share the top, as Breaking, beside a Canadian big story? It must be from abroad,
    tied to Canada (a Canadian angle: Ottawa's response, Canadians caught up in it), one national story, not sport, with
    WORLD_PARTNER_INDEPENDENT newsrooms, WORLD_PARTNER_FRONTS front pages and a report in the last
    WORLD_PARTNER_FRESH_HOURS. Scheduled event days (an election night) still stand alone."""
    from datetime import datetime, timezone
    if s is big or big.get("event_day") or s.get("event_day") or s.get("incoherent"):
        return False
    if s.get("canada") == "canadian" or s.get("canada") == "none" or s.get("judgment") == "local":
        return False
    if SPORT.search((s.get("title") or "") + " " + (s.get("url") or "")):
        return False
    if (s.get("independent") or 0) < WORLD_PARTNER_INDEPENDENT or (s.get("fronts") or 0) < WORLD_PARTNER_FRONTS:
        return False
    if s.get("theme") and s.get("theme") == big.get("theme"):
        return False
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(s.get("newest") or "")).total_seconds() / 3600
    except Exception:
        return False
    return age <= WORLD_PARTNER_FRESH_HOURS


def third_worthy(s, top2, tier):
    """Is this story big enough to be a third top story? It must be Canadian or tied to Canada, not the same running
    event as a top story, have a report in the last THIRD_FRESH_HOURS, and then any one of: a live event on it (on air
    now, or coming up within LIVE_SOON_HOURS), Breaking-level coverage (BREAKING_INDEPENDENT newsrooms), or a weight of
    at least THIRD_WEIGHT of the second story's. On a quiet day nothing qualifies and the top stays at two."""
    from datetime import datetime, timezone
    if tier(s) >= 2 or s.get("judgment") == "local" or top_rule(s) >= 9 or SPORT.search((s.get("title") or "") + " " + (s.get("url") or "")):
        return False
    if small_regional(s):
        return False
    if s.get("incoherent"):  # not one story (ONE STORY, NOT A PILE OF HEADLINES)
        return False
    if big_news_day(top2) and not (s.get("judgment") == "national" and (s.get("live") or (s.get("independent") or 0) >= BREAKING_INDEPENDENT)):
        return False  # a big news day: only national news with Breaking-level coverage or a live event beside it
    themes = {t.get("theme") for t in top2 if t.get("theme")}
    if s.get("theme") and s["theme"] in themes:
        return False
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(s.get("newest") or "")).total_seconds()
    except Exception:
        return False
    if age > THIRD_FRESH_HOURS * 3600 and not s.get("live"):
        return False
    if s.get("live"):
        return True
    if (s.get("independent") or 0) >= BREAKING_INDEPENDENT:
        return True
    w2 = top2[-1].get("weight") or 0
    return w2 > 0 and (s.get("weight") or 0) >= THIRD_WEIGHT * w2


def pick_by_canada(auto, items, now, eds, papers, otr, canus_, mostread=None):
    """Hannah, Wed Oct 28, 2026: "If there are Canadian ties to a top story, that should be there instead ... the
    Bolsonaro story does not have any Canadian ties, but the JD Vance has multiple. I would switch those out"
    ("especially with so much coming out about the Canada-US relationship"). Of the ranked candidates, the two top
    stories are the highest-ranked ones that are Canadian or tied to Canada (U.S. political stories count when the
    Canada-U.S. relationship is in the news); a story from another country with no Canadian tie only fills a slot
    when nothing else qualifies."""
    cands = (auto or {}).get("stories") or []
    for s in cands:
        try:
            s["canada"] = "canadian" if s.get("on_canada") else canada_tie(s, items, now, eds, papers, otr, canus_)
        except Exception as e:
            print("canada tie failed:", e)
            s["canada"] = "canadian"
    # first: the Canada-U.S. relationship and stories from abroad with a Canadian tie; then other Canadian stories;
    # last: stories from abroad with no Canadian tie. Within each, the ranking order (newsrooms, Newswatch, CBC).
    def canus_story(s):
        text = s["title"] + " " + " ".join(r["title"] for r in s.get("reports", [])[:6])
        return bool(CANUS.search(text) or (CAN_TIE.search(text) and US_TIE.search(text)))
    for s in cands:
        s["canus"] = canus_story(s)
        # ONE STORY, NOT A PILE OF HEADLINES: reports that only share a word like "Nation" are not this story
        try:
            n_ = coherent(s)
            # a running theme (the federal budget) carried by SIX_SOURCES newsrooms is one story even when its newest
            # headline is a narrow angle (the budget fell to the third slot on Fri Nov 6, 2026 for that reason)
            # A one-event theme (Canadian auto jobs, the budget, Canada-EU) is coherent by construction: a headline only
            # joins it by matching both sides of the theme (Hannah, Tue Nov 10, 2026: the Stellantis story was marked
            # "incoherent" because Poilievre's, the Roshel CEO's and Unifor's headlines use different words, and fell
            # under a Lethbridge obituary). The split Canada-U.S. theme is still checked.
            one_event = bool(s.get("theme") and s["theme"] not in SPLIT_THEMES and (s.get("independent") or 0) >= 2)
            s["incoherent"] = bool(not s.get("on_canada") and not s.get("event_day") and not one_event and not (s.get("theme") and (s.get("independent") or 0) >= SIX_SOURCES) and n_ < 2)
            if s["incoherent"] or FOREIGN_DESK.search(s.get("url") or ""):
                if s["canada"] == "canadian" and not s.get("on_canada") and not CAN_TIE.search(s.get("title") or ""):
                    s["canada"] = "none"  # its "Canadian" reports were other stories grouped with it by mistake
        except Exception as e:
            print("coherence check failed:", e)
    # every candidate gets its running theme from its own headline too, so one event never takes two top spots
    # (the Canada-EU summit came through as two stories, Wed Oct 28, 2026)
    try:
        import lead_check as lc
        for s in cands:
            if not s.get("theme"):
                for tname, _, ra, rb in lc.THEMES:
                    if tname in SPLIT_THEMES:
                        continue
                    if ra.search(s["title"]) and rb.search(s["title"]):
                        s["theme"] = tname
                        break
    except Exception as e:
        print("theme match failed:", e)
    # What Canadians are reading (Hannah, Wed Oct 28, 2026: "look at ... top 5 popular stories on other Canadian websites
    # to judge what our top stories should be"): each candidate scores from the most-read lists it is on, higher for a
    # higher rank and for more sites. Within each tier, the most-read stories go first; then the newsroom ranking.
    for s in cands:
        s["popular"] = popularity(s, mostread)
    # Hannah, Wed Oct 28, 2026: "Any American story that is breaking for the election could go to the top two and attach
    # the Canadian angle to it." A Breaking U.S. election story (Breaking already means 4+ independent newsrooms and a
    # report in the last hour) competes for the top two like a Canadian story; its Canadian angle box is built by
    # canadian_angle() (the Canadian reports on it, then the Canada-U.S. relationship today).
    for s in cands:
        s["us_election"] = us_election_breaking(s) or bool(s.get("event_us"))
        if s["us_election"] and s["canada"] == "none":
            s["canada"] = "tie"
        if s.get("event_day"):  # a big scheduled event matters to Canada (the U.S. midterms, the federal budget)
            s["canus"] = s["canus"] or bool(s.get("event_us"))
            if s["canada"] == "none":
                s["canada"] = "tie"
        # how many other newsrooms' front pages lead with it (FRONT_PAGES)
        s["fronts"], s["fronts_ca"], s["fronts_who"] = front_count(s, FRONTS)
    # CANADA'S FRONT PAGES DECIDE CANADA'S BIG NEWS (Hannah, Tue Nov 10, 2026: "The top news story today in Canada would
    # be Stellantis"). A story from abroad led 7 front pages, 5 of them American, so it counted as "the story everyone
    # is leading with" and pushed the Stellantis plant sale, leading 4 Canadian front pages, off the top. A story from
    # abroad is not that story while a Canadian one leads more Canadian front pages; it is simply news from abroad.
    best_ca = max([c.get("fronts_ca") or 0 for c in cands if c.get("canada") == "canadian" and c.get("judgment") != "local"] or [0])
    for s in cands:
        if s.get("canada") != "canadian" and not s.get("event_day") and best_ca > (s.get("fronts_ca") or 0):
            s["outled_ca"] = best_ca
    # ... and the Canadian story leading the most Canadian front pages (at least LEADS_CA_MIN) ranks just under
    # "Canadian and breaking", above news from abroad, even between updates (rule 1.5)
    for s in cands:
        if (s.get("canada") == "canadian" and s.get("judgment") != "local" and best_ca >= LEADS_CA_MIN
                and (s.get("fronts_ca") or 0) == best_ca and not SPORT.search(s.get("title") or "")):
            s["leads_ca"] = True
    # one event, one top slot: other candidates about today's event join its theme, so they don't take a second slot
    # (the first run had the midterms twice at the top); they stay in its reports and in the Canadian angle
    for ev in [c for c in cands if c.get("event_day")]:
        ev["theme"] = ev["event_day"]
        for s in cands:
            if s is not ev and not s.get("event_day") and _front_match(ev, s.get("title") or ""):
                s["theme"] = ev["event_day"]
    # Canadian stories first (Hannah, Fri Oct 30, 2026: the Canada-EU summit "should stay up top because it's
    # Canadian"): tier 0 is Canadian news, the Canada-U.S. relationship and a Breaking U.S. election story (which gets
    # its Canadian angle); tier 1 is news from abroad with a Canadian tie, and general news; tier 2, no Canadian tie.
    tier = lambda s: 2 if s["canada"] == "none" else (0 if s["canada"] == "canadian" or s.get("canus") or s.get("us_election") else 1)
    # Within the tier: how big the story is right now. Newsroom coverage and National Newswatch / CBC placement (the
    # group's score), what Canadians are reading (most-read lists, weighted), and a Canadian story ahead of a story from
    # abroad of the same size (Hannah, Wed Oct 28, 2026: Winnipeg's new mayor and the Canada-EU summit were sitting below
    # a smaller foreign story). A big story from abroad with a real Canadian angle (6 Canadians hurt in Spain) can still lead.
    def weight(s):
        # Hannah, Thu Oct 29, 2026: "If the newest report is on the Canada EU summit why is Carney Cleveland-Cliffs on
        # top?" One most-read list could outweigh everything, and a story's newest development counted for nothing.
        # Now: most-read is capped, the breadth of coverage counts (every newsroom carrying it, copies included, up to 6),
        # and a fresh development counts (newest report under 1 h: +6, under 3 h: +3, nothing new for 6 h: -4).
        try:
            age = (now - datetime.fromisoformat(s["newest"])).total_seconds() / 3600
        except Exception:
            age = 99
        fresh = 6 if age < 1 else 3 if age < 3 else -4 if age >= 6 else 0
        w = (s.get("score") or 0) + min(s["popular"], 8) + min(s.get("independent") or 0, 10) + min((s.get("carriers") or 0) / 2, 6) + fresh
        if s["canada"] == "canadian":
            w += CANADIAN_WEIGHT
        if s.get("us_election"):
            w += 4
        w += JUDGMENT_WEIGHT.get(s.get("judgment"), 0)  # NEWS JUDGMENT: how many people it affects and will want to read it
        return w
    for s in cands:
        try:
            news_judgment(s)
        except Exception as e:
            print("news judgment failed:", e)
            s["judgment"], s["judgment_why"] = "regional", "Regional: not judged (error)."
        if s.get("event_day") or (s.get("fronts") or 0) >= FRONT_CONSENSUS:
            s["judgment"] = "national"
            s["judgment_why"] = ("National: " + s["event_day"] + " is today." if s.get("event_day") else
                                 f"National: leading {s['fronts']} front pages ({', '.join(s['fronts_who'][:6])}).")
        s["weight"] = weight(s)
    try:  # A CANADIAN EXCLUSIVE INSIDE A BIGGER STORY leads it, credited (exclusive_inside)
        exclusive_inside(cands, now)
    except Exception as e:
        print("exclusive inside failed:", e)
    ranked = breaking_holds(sorted(cands, key=rank_key))  # THE RULE (top_rule), then the bigger story; a Breaking story holds the top (breaking_holds)
    # one story per running theme in the top pair, so Canada-U.S. leads without crowding out everything else
    # (the rest of the day's Canada-U.S. stories are in the Canada and the U.S. section and the Canadian angle sidebars)
    _select(auto, cands, ranked, tier)
    print("top stories:", " | ".join(f"{s['title'][:50]} [{s['canada']}{' canus' if s['canus'] else ''}{' us-election' if s.get('us_election') else ''} read:{s['popular']}]" for s in cands), "->", [s["key"] for s in auto["stories"]])
    return auto


US_ELECTION = re.compile(r"\b(midterms?|elections?|Election (?:Day|Night)|ballots?|polls? (?:close|closed|open|opened)|exit polls?|"
                         r"vote counts?|projected (?:winner|to win)|wins? (?:re-?election|the race|the seat|control)|concedes?|"
                         r"(?:Senate|House|governor['’]?s?) (?:race|seat|control|majority)|recount|electoral|early voting|voters?)\b", re.I)


def us_election_breaking(s):
    """A Breaking story about the U.S. election (not a Canadian one)."""
    if s.get("tag") != "Breaking":
        return False
    text = s.get("title", "") + " " + " ".join(r["title"] for r in s.get("reports", [])[:6])
    return bool(US_ELECTION.search(text) and (US_STORY.search(text) or US_TIE.search(text)) and not CAN_TIE.search(s.get("title", "")))


# the kind of event a headline is about: the same Canadian place plus the same kind of event is the same story
# ("Gillingham wins another term as Winnipeg mayor" = "Winnipeg election results: Mayor and councillors")
EVENT_KIND = set("""mayor mayoral election elections vote votes voters ballot council councillors premier budget strike strikes
lockout fire fires wildfire wildfires crash collision shooting stabbing storm flood flooding evacuation evacuated
referendum tariff tariffs trade layoffs layoff water outage closure""".split())


def popularity(s, mostread):
    """How high and how widely a story sits on Canadian newsrooms' most-read lists (0 when it is on none)."""
    import gap_check as gc
    if not mostread or not mostread.get("list"):
        return 0
    def words(t):  # names and key words, possessives folded in ("Winnipeg's" is Winnipeg)
        t = re.sub(r"(\w)['’]s\b", r"\1", t)
        return {x for x in gc.names(t) | gc.keys(t) if x.lower() not in WEAK}
    mine = set()
    for t in [s["title"]] + [r["title"] for r in s.get("reports", [])[:8]]:
        mine |= words(t)
    score = 0
    for m in mostread["list"]:
        n = words(m["h"])
        shared = n & mine
        place_or_name = {x for x in shared if x[:1].isalpha() and (CAN_TIE.search(x.title()) or x in {y.lower() for y in gc.names(s["title"])})}
        raw = lambda t: set(re.findall(r"[a-z]+", t.lower()))
        same_kind = EVENT_KIND & raw(m["h"]) & raw(" ".join([s["title"]] + [r["title"] for r in s.get("reports", [])[:8]]))
        if len(shared) >= 3 or (n and len(shared) >= max(2, len(n) // 2)) or (place_or_name and (len(shared) >= 2 or same_kind)):
            score += sum(6 - min(5, o[1]) for o in m.get("o", []))
    return score


# ===== Most read across Canada: built from the newsrooms' own most-read / trending lists (whichever publish one on
# their front page), ranked by how high and how widely each story sits on them.
MOST_READ_SITES = [
    ("Toronto Star", "https://www.thestar.com/"), ("Winnipeg Free Press", "https://www.winnipegfreepress.com/"),
    ("The Tyee", "https://thetyee.ca/"), ("Global News", "https://globalnews.ca/"), ("Nunatsiaq News", "https://nunatsiaq.com/"),
    ("Daily Hive", "https://dailyhive.com/vancouver"), ("National Post", "https://nationalpost.com/"), ("Ottawa Citizen", "https://ottawacitizen.com/"),
    ("Calgary Herald", "https://calgaryherald.com/"), ("Edmonton Journal", "https://edmontonjournal.com/"), ("Vancouver Sun", "https://vancouversun.com/"),
    ("Times Colonist", "https://www.timescolonist.com/"), ("Castanet", "https://www.castanet.net/"), ("Halifax Examiner", "https://www.halifaxexaminer.ca/"),
    ("CTV News", "https://www.ctvnews.ca/"), ("CBC News", "https://www.cbc.ca/news"), ("Cabin Radio", "https://cabinradio.ca/"),
]
NOT_STORY = re.compile(r"subscribe|sign in|newsletter|horoscope|crossword|obituar|contest|/sponsored|/partners?/|lotto|lottery", re.I)


MOST_READ_DAYS = 7


def url_age_days(u, now):
    """How old a story is by the date in its own web address (/2026/06/17/, 20260617, /2026/jun/17/), None when it has none."""
    m = re.search(r"/(20\d\d)/(\d{1,2})/(\d{1,2})/", u) or re.search(r"(?<!\d)(20\d\d)(\d\d)(\d\d)(?!\d)", u)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"/(20\d\d)/(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*/(\d{1,2})/", u, re.I)
        if not m:
            return None
        y, mo, d = int(m.group(1)), "janfebmaraprmayjunjulaugsepoctnovdec".index(m.group(2).lower()[:3]) // 3 + 1, int(m.group(3))
    try:
        return (now.date() - datetime(y, mo, d).date()).days
    except ValueError:
        return None


def most_read_list(name, url):
    x = curl(url)
    host = url.split("/")[2]
    for m in re.finditer(r">\s*(Most[ -](?:Read|Popular|Viewed)|Trending(?: Now| Stories)?|Popular)\s*<", x, re.I):
        seg = x[m.end(): m.end() + 20000]
        out = []
        for a in re.finditer(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', seg, re.S):
            t = clean(re.sub(r"<[^>]+>", " ", a.group(2)))
            t = re.sub(r"^(Dished|Lifestyle|News|Canada|World|Crime|Entertainment|Politics|Business|Local)\s+(?=[A-Z‘'“])", "", t)
            t = re.sub(r"\s+(Crime|World|Entertainment|Canada|Politics|Business|Health|Sports?|Money)\s+\d+\s*(h|hr|hours?|min|d)\b.*$", "", t)
            u = a.group(1) if a.group(1).startswith("http") else "https://" + host + a.group(1)
            if len(t) < 30 or SPORT.search(t + " " + u) or NOT_STORY.search(t + " " + u) or any(o[1] == t for o in out):
                continue
            out.append((u, t))
            if len(out) >= 5:
                break
        if len(out) >= 3:
            return name, out
    return name, []


def most_read(now):
    import gap_check as gc
    with ThreadPoolExecutor(8) as ex:
        lists = [x for x in ex.map(lambda f: most_read_list(*f), MOST_READ_SITES) if x[1]]
    stories = []
    # an evergreen piece months old can sit on a newsroom's most-read list; Most read shows only stories from the last
    # MOST_READ_DAYS (Hannah, Sun Nov 8, 2026: outdated stories; The Tyee's list had a June article)
    lists = [(o, [(u, t) for u, t in rows if (url_age_days(u, now) or 0) <= MOST_READ_DAYS]) for o, rows in lists]
    lists = [(o, rows) for o, rows in lists if rows]
    for outlet, rows in lists:
        for rank, (u, t) in enumerate(rows, 1):
            n = gc.names(t) | gc.keys(t)
            for st in stories:
                if len(n & st["n"]) >= 3:
                    break
            else:
                st = {"n": set(), "h": t, "u": u, "o": [], "score": 0, "best": 99}
                stories.append(st)
            st["n"] |= n
            if rank < st["best"]:
                st["best"], st["h"], st["u"] = rank, t, u
            if all(o[0] != outlet for o in st["o"]):
                st["o"].append([outlet, rank, u])
                st["score"] += 6 - rank
    stories.sort(key=lambda s_: (-s_["score"], s_["best"]))
    return {"sites": [o for o, _ in lists], "list": [{"h": s_["h"], "u": s_["u"], "o": s_["o"]} for s_ in stories[:10]]}


# ===== Smaller newsrooms: today's top five from independent and northern newsrooms, the Arctic first (Hannah: give
# smaller publications prestige, Arctic and northern ones in particular). Their own headlines, summaries and pictures.
SMALL = [("Nunatsiaq News", "Nunavut", True), ("Cabin Radio", "N.W.T.", True), ("Yukon News", "Yukon", True),
         ("IndigiNews", "Indigenous", False), ("The Narwhal", "Environment", False), ("The Tyee", "British Columbia", False),
         ("Halifax Examiner", "Nova Scotia", False), ("Canada's National Observer", "National", False),
         ("Lethbridge Herald", "Alberta", False), ("Medicine Hat News", "Alberta", False), ("CKOM / PAnow", "Saskatchewan", False)]
SMALL_FEEDS = [("Yellowknifer (NNSL)", "https://www.nnsl.com/feed/", "N.W.T.", True), ("APTN News", "https://www.aptnnews.ca/feed/", "Indigenous", False),
               # more small and independent newsrooms across the country (Hannah, Fri Oct 30, 2026: "in the smaller
               # newsrooms bring in other small newsroom stories"); only their own local reporting counts (see smaller())
               ("Nunatsiaq News", "https://nunatsiaq.com/feed/", "Nunavut", True), ("Cabin Radio", "https://cabinradio.ca/feed/", "N.W.T.", True),
               # more small northern newsrooms (Hannah, Sun Nov 29, 2026: "are there smaller papers that cover the north")
               # (Nunavut News and CKRW also run national wire copy, so they feed only the Canada desk, which checks for a northern place)
               ("CKLB Radio", "https://cklbradio.com/feed/", "N.W.T.", True), ("Klondike Sun", "https://klondikesun.com/feed/", "Yukon", True),
               ("The Local", "https://thelocal.to/feed/", "Toronto", False), ("The Breach", "https://breachmedia.ca/feed/", "National", False),
               ("The Coast", "https://www.thecoast.ca/feed/", "Halifax", False), ("CHEK News", "https://cheknews.ca/feed/", "Vancouver Island", False),
               ("The Discourse", "https://thediscourse.ca/feed", "Vancouver Island", False), ("Taproot Edmonton", "https://edmonton.taproot.news/feed", "Edmonton", False),
               ("Northern Ontario Business", "https://www.northernontariobusiness.com/rss", "Northern Ontario", False),
               ("SooToday", "https://www.sootoday.com/rss", "Sault Ste. Marie", False), ("BayToday", "https://www.baytoday.ca/rss", "North Bay", False),
               ("TimminsToday", "https://www.timminstoday.com/rss", "Timmins", False), ("Thunder Bay Newswatch", "https://www.tbnewswatch.com/rss", "Thunder Bay", False),
               ("GuelphToday", "https://www.guelphtoday.com/rss", "Guelph", False), ("Prince George Citizen", "https://www.princegeorgecitizen.com/rss", "Northern B.C.", False),
               ("Nelson Star", "https://www.nelsonstar.com/feed/", "Kootenays", False), ("Moose Jaw Today", "https://www.moosejawtoday.com/rss", "Saskatchewan", False),
               ("Eagle Feather News", "https://www.eaglefeathernews.com/feed", "Indigenous", False), ("Ku'ku'kwes News", "https://kukukwes.com/feed/", "Indigenous", False),
               ("NB Media Co-op", "https://nbmediacoop.org/feed/", "New Brunswick", False), ("The Independent", "https://theindependent.ca/feed/", "Newfoundland and Labrador", False),
               ("The Rover", "https://therover.ca/feed/", "Montreal", False), ("SaltWire", "https://www.saltwire.com/feed", "Atlantic Canada", False)]
SMALL_ARCTIC_MAX = 3
# game results a local site files as local news (Thunder Bay's "T-Wolves earn series split with shootout win")
SMALL_GAME = re.compile(r"\b(shootout|overtime|series split|road win|home win|win over|wins? (?:at|against)|loss to|falls? to|"
                        r"double-header|tournament|playoffs?|championship|semifinal|final score|goalie|hat trick|touchdown|"
                        r"T-Wolves|Walleye|Lakehead Thunderwolves|Wolverines|Huskies|Rams|Bisons|Pandas|Golden Bears|"
                        r"debuts?|home opener|season opener|rookies?|roster|lineup|head coach|draft pick|signs with|trade deadline|"
                        r"Blades|Rush|Riders|Roughriders|Oilers|Flames|Canucks|Jets|Leafs|Senators|Canadiens|Raptors|Blue Jays|Whitecaps|"
                        r"Stampeders|Elks|Argos|Tiger-Cats|Redblacks|Alouettes|Hitmen|Wheat Kings|Pats|Warriors|Broncos|Raiders|Cougars|"
                        r"Giants|Royals|Rockets|Silvertips|Rebels|Tigers|Hurricanes|Americans|Winterhawks|Thunderbirds|Mooseheads|Islanders|"
                        r"Sea Dogs|Wildcats|Eagles|Screaming Eagles|Voltigeurs|Remparts|Saguenéens|Olympiques|Foreurs|Huskies|Phoenix|Drakkar|Armada|Titan)\b")
# a small newsroom's republished wire, national or world copy, sports, letters and commentary are not its own reporting
SMALL_SKIP = re.compile(r"/(national|world|canada|provincial-national|business|national-business|national-sports|local-sports|sports?|"
                        r"opinion|letters?|commentary|columns?|sponsored|news-releases?|press-releases?|obituaries|entertainment)(-news)?/|"
                        r"^\s*(LETTER|COMMENTARY|OPINION|EDITORIAL|COLUMN|News release|Press release)\b|\bObituar", re.I)


_TAGLINES = {}


def _site_tagline(link, desc):
    """True when `desc` is the site's own description (its homepage's), not the article's."""
    from urllib.parse import urlsplit
    p_ = urlsplit(link); home = f"{p_.scheme}://{p_.netloc}/"
    if home not in _TAGLINES:
        try:
            _TAGLINES[home] = ((page_info(home) or {}).get("desc") or "").strip()
        except Exception:
            _TAGLINES[home] = ""
    t, d = _TAGLINES[home], (desc or "").strip()
    return bool(t) and (d == t or d.startswith(t[:60]) or t.startswith(d[:60]))


def smaller(items, page, now, imgdir):
    import autoupdate as au
    pool = []
    names = {n: (reg, arc) for n, reg, arc in SMALL}
    for dt, outlet, title, link, k in items:
        o = au.clean_outlet(outlet)
        if o in names and (now - dt).total_seconds() < 30 * 3600:
            pool.append((dt, o, title, link) + names[o])
    for o, url, reg, arc in SMALL_FEEDS:
        try:
            for dt, _, title, link in w.rss(o, url)[:8]:
                if dt and (now - dt).total_seconds() < 30 * 3600:
                    pool.append((dt, o, title, link, reg, arc))
        except Exception:
            pass
    pool = [p_ for p_ in pool if not au.OPINION.search(p_[2] + " " + p_[3]) and not SPORT.search(p_[2] + " " + p_[3])
            and not re.search(r"/community/|/events?/|obituar|horoscope|Please Advise", p_[2] + " " + p_[3], re.I) and au.ok_item(p_[1], p_[3])
            and not SMALL_SKIP.search(p_[3]) and not SMALL_SKIP.search(p_[2]) and not NOT_NEWS.search(p_[2] + " " + p_[3]) and not SMALL_GAME.search(p_[2])]
    from collections import Counter
    # their own stories, not wire copy: a headline that any other newsroom (big or small) also ran is someone else's
    nm = lambda t: re.sub(r"\W", "", t.lower())[:70]
    copies = Counter(t for _, t in {(au.clean_outlet(x[1]), nm(x[2])) for x in items} | {(p_[1], nm(p_[2])) for p_ in pool})
    pool = [p_ for p_ in pool if copies[nm(p_[2])] <= 1]
    seen_l = set()
    pool = [p_ for p_ in pool if not (p_[3] in seen_l or seen_l.add(p_[3]))]
    pool.sort(key=lambda p_: (not p_[5], -p_[0].timestamp()))  # Arctic first, then newest
    out, used, regions = [], set(), set()
    # one story per newsroom and, while there is choice, one per region, so the five come from across the country
    first_pass = []
    for p_ in pool:
        if p_[1] not in {q[1] for q in first_pass} and (p_[4] not in {q[4] for q in first_pass} or p_[5]):
            first_pass.append(p_)
    pool = first_pass + [p_ for p_ in pool if p_ not in first_pass]
    n_arc = 0
    for dt, o, title, link, reg, arc in pool:
        if o in used:
            continue
        # the North leads, but keeps room for the rest of the country: at most SMALL_ARCTIC_MAX of the five
        if arc and n_arc >= SMALL_ARCTIC_MAX and len(pool) > 5:
            continue
        n_arc += 1 if arc else 0
        info = page_info(link)
        # a picture for every story (Hannah, Sun Nov 29, 2026): the article's share image; if the page couldn't be read
        # (a slow reply, or a bot wall we never get around), one more try, then the photo the newsroom's own feed carries
        if not (info or {}).get("img"):
            INFO_CACHE.pop(link, None)
            info = page_info(link) or info or {}
        img = (info or {}).get("img") or w.FEED_IMG.get(link, "")
        # the story's own summary, never the newspaper's tagline (Hannah, Sun Nov 29, 2026: Nunatsiaq's tile read
        # "Newspaper of record for Nunavut…"): a summary that is the site's own homepage description is dropped for the
        # feed's summary of the story
        desc = (info or {}).get("desc") or ""
        if not desc or _site_tagline(link, desc):
            desc = w.FEED_DESC.get(link, "") or ("" if desc and _site_tagline(link, desc) else desc)
        used.add(o)
        out.append({"o": o, "region": reg, "arctic": arc, "h": clean(title), "u": link, "t": w.eastern(dt),
                    "desc": desc[:240], "img": img})
        if len(out) >= 5:
            break
    return out


# ===== Live blogs, by themselves: any newsroom's live-updates page in the feeds (last 6 hours), named by story.
LIVE_BLOG_HOURS = 3  # a live blog with no new post for this long is not live (the page uses the same number)
LIVE_BLOG = re.compile(r"live updates|live blog|liveblog|as it happened|\blive:|^live\b|— live|- live$|live coverage|live results", re.I)


def live_blogs(items, named, now):
    import autoupdate as au
    out, seen = [], set()
    for dt, outlet, title, link, k in items:
        if (now - dt).total_seconds() > 6 * 3600 or not au.ok_item(outlet, link) or au.FRENCH.search(outlet):
            continue
        if not (LIVE_BLOG.search(title) or re.search(r"/live(blog|-updates|-blog)?/|liveblog|live-updates|/live$", link)):
            continue
        if VIDEO.search(link) or SPORT.search(title + " " + link):
            continue
        story = name_story(title, named)
        key = (au.clean_outlet(outlet), story)
        if key in seen:
            continue
        seen.add(key)
        out.append({"net": au.clean_outlet(outlet), "story": story, "title": clean(title), "url": link, "updated": dt.isoformat()})
    out = [o for o in out if not au.BLOG_CLOSED.search(o["title"])]  # "– as it happened": the blog is over
    named_first = [o for o in out if any(nm[1].search(o["title"]) for nm in named)]
    out = (named_first + [o for o in out if o not in named_first])[:16]

    def state(o):  # the blog's own newest post and whether it has ended
        x = curl(o["url"])
        return au.blog_state(x, now) if x else {"updated": None, "ended": False}
    with ThreadPoolExecutor(6) as ex:
        for o, st in zip(out, ex.map(state, out)):
            o["ended"] = st["ended"]
            if st["updated"]:
                o["updated"] = st["updated"]
    out = [o for o in out if not o["ended"] and (now - datetime.fromisoformat(o["updated"])).total_seconds() < LIVE_BLOG_HOURS * 3600][:12]
    with ThreadPoolExecutor(6) as ex:  # a picture for every tile: the blog's own share image
        for o, info in zip(out, ex.map(lambda o: page_info(o["url"]), out)):
            o["img"] = (info or {}).get("img", "")
    return out


# ===== Every place an event is live (Hannah, Wed Oct 28: "there has to be more places the bank of canada is coming up
# live"). The same event on several networks becomes ONE tile with every place to watch it: Canadian networks first
# (CTV before CBC), then the institution's own webcast.
NET_ORDER = ["CTV News", "CBC News", "Global News", "CPAC", "CP24", "BNN Bloomberg", "CityNews", "APTN News", "Prime Minister of Canada",
             "Bank of Canada - Banque du Canada"]
OFFICIAL_WEBCASTS = [
    (re.compile(r"Bank of Canada|Macklem|Banque du Canada", re.I), "Bank of Canada webcast", "https://www.bankofcanada.ca/press/speeches/webcasts/"),
    (re.compile(r"Federal Reserve|\bFed\b|FOMC|Warsh|Powell", re.I), "Federal Reserve live broadcast", "https://www.federalreserve.gov/live-broadcast.htm"),
    (re.compile(r"Question Period|House of Commons|Commons committee", re.I), "House of Commons (ParlVU)", "https://parlvu.parl.gc.ca/Harmony/en/"),
    (re.compile(r"White House|press secretary|Leavitt", re.I), "The White House live", "https://www.whitehouse.gov/live/"),
]
EVENT_STOP = set("""live watch news full coverage special stream streaming update updates latest breaking today tonight video
the a an and of on in at to for with as by from is are be will his her their after before about over says ctv cbc global
need know what's here's how what why who everything impact could would should this that these your you top headlines
day week year new more most first last get gets""".split())


def institution(text):
    for i, (rx, name, url) in enumerate(OFFICIAL_WEBCASTS):
        if rx.search(text):
            return i
    return None


def event_words(title):
    import unicodedata
    title = "".join(c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s'’.-]", " ", title.lower())
    return {w_ for w_ in re.findall(r"[a-zà-ÿ][\w'’.-]+", t) if len(w_) > 2 and w_ not in EVENT_STOP}


def group_events(items, live):
    groups = []
    for it in items:
        ws = event_words(it["title"])
        inst = institution(it["title"] + " " + it["net"])
        proper = {w_ for w_ in event_words(" ".join(re.findall(r"\b[A-ZÀ-Ý][\wÀ-ÿ'’-]{4,}", it["title"])))}
        t = datetime.fromisoformat(it["when"]) if it.get("when") else None
        for g in groups:
            close = (t is None and g["t"] is None) if live else (t and g["t"] and abs((t - g["t"]).total_seconds()) <= 2 * 3600)
            shared = ws & g["w"]
            same = len(shared) >= 3 or (len(shared) >= 2 and shared & (proper | g["p"])) or (inst is not None and inst == g["i"])
            if close and same:
                g["p"] |= proper
                g["items"].append(it)
                g["w"] |= ws
                break
        else:
            groups.append({"w": set(ws), "t": t, "items": [it], "i": inst, "p": proper})
    out = []
    for g in groups:
        its = sorted(g["items"], key=lambda i: NET_ORDER.index(i["net"]) if i["net"] in NET_ORDER else 50)
        main = dict(its[0])
        if not main.get("img"):
            main["img"] = next((i["img"] for i in its if i.get("img")), "")
        also, seen = [], {main["net"]}
        for i in its[1:]:
            if i["net"] not in seen:
                seen.add(i["net"])
                also.append({"net": i["net"], "url": i["url"]})
        text = " ".join(i["title"] for i in its)
        for rx, name, url in OFFICIAL_WEBCASTS:
            if rx.search(text) and name not in seen:
                also.append({"net": name, "url": url, "official": True})
                break
        if also:
            main["also"] = also
        if not live:
            main["when"] = min(i["when"] for i in its)
        out.append(main)
    return out


def ctv_events(now):
    """CTV's own live event pages (ctvnews.ca/video/live/), e.g. 'LIVE 10:30 ET: Bank of Canada governor ...'. CTV's
    reusable 'LIVEn digital channel' slots are skipped: they keep saying live and later play something else."""
    x = curl("https://www.ctvnews.ca/video/live/")
    out, seen = [], set()
    for m in re.finditer(r'"canonical_url":"(/video/live/(\d{4})/(\d\d)/(\d\d)/(live-[^"/]+)/)"', x):
        path, y, mo, d, slug = m.groups()
        if path in seen or "digital-channel" in slug or "news-channel" in slug:
            continue
        seen.add(path)
        day = datetime(int(y), int(mo), int(d))
        if (now.replace(tzinfo=None) - day).days > 1:
            continue
        url = "https://www.ctvnews.ca" + path
        info = page_info(url)
        title = clean(re.sub(r"\s*\|\s*CTV News.*$", "", ps.meta(curl(url), "og:title") or "")) or slug.replace("-", " ").capitalize()
        tm = re.match(r"live-(\d{1,2})(\d\d)-(et|pt|mt|ct|at)-", slug)
        loc = now - timedelta(hours=4 if _dst(now) else 5)
        y, mo, d = loc.year, loc.month, loc.day  # CTV posts an event page the day before; the time is today's
        ev = {"net": "CTV News", "r": "ca", "title": title, "url": url, "img": info.get("img", "")}
        if tm:
            h, mi = int(tm.group(1)), int(tm.group(2))
            h = h + 12 if h < 7 else h  # "130" is 1:30 p.m.
            off = {"et": 4, "at": 3, "ct": 5, "mt": 6, "pt": 7}[tm.group(3)] + (0 if _dst(now) else 1)
            when = datetime(int(y), int(mo), int(d), h, mi, tzinfo=timezone.utc) + timedelta(hours=off)
            if when > now:
                ev["when"] = when.isoformat()
            elif (now - when).total_seconds() < 2 * 3600:
                ev["live"] = True
            else:
                continue
        else:
            continue  # no time in the address: can't be sure it is today's event
        out.append(ev)
    return out


def attach_reports(lv, items, now):
    """Every newsroom telling the story of each live event (Hannah, Wed Oct 28: "other outlets have the story ... it
    checks and adds other places telling the story too"): reports from the last 18 hours on the same event, newest
    report from each newsroom, their own headlines, one tap to each."""
    import autoupdate as au
    for ev in [e for e in (lv.get("now") or []) if not e.get("rolling")] + (lv.get("upcoming") or []):
        text = ev["title"] + " " + " ".join(a["net"] for a in ev.get("also", []))
        ws = event_words(ev["title"]) - {"announce", "announces", "holds", "speaks", "discusses", "decision", "conference", "press"}
        inst = institution(text)
        got, seen = [], set()
        for dt, outlet, title, link, k in items:
            if (now - dt).total_seconds() > 18 * 3600:
                break
            o = au.clean_outlet(outlet)
            if o in seen or not au.ok_item(outlet, link) or au.FRENCH.search(o) or VIDEO.search(link) or au.OPINION.search(title + " " + link):
                continue
            tw = event_words(title)
            hit = len(tw & ws) >= 3 or (inst is not None and institution(title) == inst and len(tw & ws) >= 1)
            if not hit:
                continue
            seen.add(o)
            got.append({"outlet": o, "title": clean(title), "url": link, "t": w.eastern(dt), "iso": dt.isoformat()})
            if len(got) >= 8:
                break
        if got:
            ev["reports"] = got


# The wall of clocks at the top of the page (Hannah, Fri Oct 30, 2026: "Vancouver, Edmonton, Ottawa, Washington,
# Kyiv, Tehran. The descriptors are out. BC votes is old. Wainwright is old."). Every run, each city's word is the
# topic of the biggest story there in the last CLOCK_HOURS, linked to its newest report; red when it is breaking. A city
# with no news in that time shows only its time, never an old word.
CLOCK_HOURS = 18
# Hannah, Sat Oct 31, 2026: every Canadian time zone and Washington always; then the world cities where the day's
# biggest international stories are, chosen by the news on every update (WORLD_CLOCKS, at most WORLD_CLOCK_MAX).
# Yellowknife keeps Edmonton's time and Iqaluit keeps Ottawa's, so their news counts for those clocks too.
CLOCK_CITIES = [  # east to west, then Washington (Hannah, Sat Oct 31, 2026); city, time zone, its news
    ("St. John's", "America/St_Johns", r"\b(Newfoundland|Labrador|N\.L\.|St\. John's|St\. John’s|Corner Brook|Gander|Happy Valley-Goose Bay)\b"),
    ("Halifax", "America/Halifax", r"\b(Nova Scotia|Nova Scotians?|Halifax|Dartmouth|Cape Breton|Sydney, N\.S\.|Tim Houston|New Brunswick|Fredericton|Moncton|Saint John|Susan Holt|P\.E\.I\.|Prince Edward Island|Charlottetown)\b"),
    ("Ottawa", "America/Toronto", r"\b(Ottawa|Parliament|House of Commons|Senate of Canada|Carney|Poilievre|federal government|Liberals?|Conservatives|NDP|Bloc|Hill Times|Champagne|Anand|LeBlanc|Joly|Nunavut|Iqaluit)\b"),
    ("Winnipeg", "America/Winnipeg", r"\b(Manitoba|Manitobans?|Winnipeg|Brandon|Thompson|Kinew|Saskatchewan|Saskatoon|Regina|Prince Albert|Scott Moe|Moe government)\b"),
    ("Edmonton", "America/Edmonton", r"\b(Alberta|Albertans?|Edmonton|Calgary|Red Deer|Lethbridge|Medicine Hat|Fort McMurray|Danielle Smith|Nenshi|N\.W\.T\.|Northwest Territories|Yellowknife)\b"),
    ("Vancouver", "America/Vancouver", r"\b(B\.?C\.?|British Columbia|Vancouver|Victoria|Surrey|Burnaby|Richmond|Kelowna|Kamloops|Nanaimo|Abbotsford|Prince George|Eby|Rustad|Yukon|Whitehorse)\b"),
    ("Washington", "America/New_York", r"\b(Washington|White House|Trump|Vance|Congress|Senate|House Republicans|House Democrats|Pentagon|Supreme Court|midterms?|Election Day|U\.S\. election)\b"),
]
# a region's own desk pages count for its clock even when the headline doesn't name the place
CLOCK_PATHS = {"Vancouver": r"/british-columbia/|/bc/|/vancouver/|vancouversun\.com|timescolonist\.com|cheknews\.ca",
               "Edmonton": r"/edmonton/|/calgary/|/alberta/|edmontonjournal\.com|calgaryherald\.com|cabinradio\.ca",
               "Winnipeg": r"/manitoba/|/saskatchewan/|/saskatoon/|/regina/|winnipegfreepress\.com/local|winnipeg\.citynews\.ca/(?:local|\d{4})",
               "Ottawa": r"/ottawa/|ottawacitizen\.com|nunatsiaq\.com",
               "Halifax": r"/nova-scotia/|/novascotia/|/new-brunswick/|/newbrunswick/|/pei/|/prince-edward-island/|halifax\.citynews|halifaxexaminer\.ca",
               "St. John's": r"/newfoundland-labrador/|/newfoundland/|vocm\.com/(?:2\d{3}/)?.*(?:n-?l|newfoundland|labrador|st-johns)"}
CLOCK_FALLBACK_HOURS = 36  # a region with nothing in CLOCK_HOURS: its newest story from up to this long ago
# Every Canadian clock and Washington always carries a clickable story (Hannah, Sun Nov 1, 2026: "In every region in the
# clock, there should be a clickable story. Ottawa doesn't have one. How is that even possible? Write it in the code").
# Ottawa had a story, but every name in its headline (Carney, Champagne, the Liberals) is one of the words that place a
# story in Ottawa, so no topic word was found and the clock was left bare. Now, in order, until a clock has a story:
#   1. the region's biggest stories, then its newest headlines, each tried until one gets a topic word;
#   2. the same stories with a looser word (the leading name even if it is the place's own, e.g. "Carney");
#   3. the wider region (CLOCK_WIDER: Ottawa's clock keeps Eastern time, so Ontario and Quebec news counts) over
#      CLOCK_LAST_HOURS, so a quiet day never leaves a clock with only a time;
#   4. the region's own name as the word, on its newest story.
# A story already on another clock is used again only when a region has nothing else.
CLOCK_LAST_HOURS = (72, 168)
CLOCK_WIDER = {
    "Ottawa": r"\b(Ontario|Ontarians?|Toronto|Queen's Park|Queen’s Park|Doug Ford|Ford government|Hamilton|Mississauga|Brampton|Kingston|Sudbury|Thunder Bay|London, Ont|Windsor|Quebec|Québec|Quebecers?|Montreal|Montréal|Legault|Gatineau|Sherbrooke|Laval|Canada|Canadian|Canadians|RCMP|Statistics Canada|Bank of Canada)\b",
    "Halifax": r"\b(Atlantic Canada|Maritimes?|Maritimers?)\b",
    "St. John's": r"\b(Atlantic Canada|Newfoundlanders?)\b",
    "Winnipeg": r"\b(Prairies?|Nunavut|Churchill)\b",
    "Edmonton": r"\b(Prairies?|Western Canada|the West)\b",
    "Vancouver": r"\b(Pacific|Western Canada|Yukoners?)\b",
    "Washington": r"\b(U\.S\.|United States|Americans?|Republicans?|Democrats?)\b",
}
CLOCK_PATHS_WIDER = {"Ottawa": r"/toronto/|/ontario/|/montreal/|/quebec/|/politics/|thestar\.com/(?:news|politics)|montrealgazette\.com|cp24\.com|/canada/(?!british|calgary|edmonton|manitoba|saskatchewan|nova-scotia|newfoundland|new-brunswick|north|pei)",
                     "Washington": r"/us-news/|/us/|/u-s/|/world/us|/politics/(?=.*(?:trump|congress|senate))"}
CLOCK_PLACE_WORD = {"Ottawa": "Parliament Hill", "Washington": "White House", "St. John's": "N.L.", "Halifax": "Maritimes",
                    "Winnipeg": "Prairies", "Edmonton": "Alberta", "Vancouver": "B.C."}
WORLD_CLOCK_MAX = 3
WORLD_CLOCK_MIN_OUTLETS = 3   # a world city needs a story this many newsrooms are carrying
WORLD_CLOCKS = [  # city, time zone, the news that belongs to it
    ("Kyiv", "Europe/Kyiv", r"\b(Ukraine|Ukrainians?|Kyiv|Kiev|Zelensky|Zelenskyy|Kharkiv|Odesa|Dnipro|Lviv|Zaporizhzhia|Donbas|Donetsk|Kherson|Sumy|Oleshky)\b"),
    ("Moscow", "Europe/Moscow", r"\b(Kremlin|Putin|Moscow|Lavrov|Peskov)\b"),
    ("Tehran", "Asia/Tehran", r"\b(Iran|Iranian|Tehran|Hormuz|Khamenei|Pezeshkian|Araghchi|IRGC)\b"),
    ("Jerusalem", "Asia/Jerusalem", r"\b(Israel|Israeli|Netanyahu|Jerusalem|Tel Aviv|Gaza|West Bank|Hamas|Hezbollah)\b"),
    ("Brussels", "Europe/Brussels", r"\b(EU|European Union|European Commission|von der Leyen|Brussels|NATO|Rutte)\b"),
    ("London", "Europe/London", r"\b(U\.?K\.?|Britain|British|London|Starmer|Downing Street|King Charles|Westminster|Scotland|Wales)\b"),
    ("Paris", "Europe/Paris", r"\b(France|French|Paris|Macron|Élysée|Elysee)\b"),
    ("Berlin", "Europe/Berlin", r"\b(Germany|German|Berlin|Merz|Bundestag)\b"),
    ("Beijing", "Asia/Shanghai", r"\b(China|Chinese|Beijing|Xi Jinping|Xi|Shanghai|Hong Kong|Taiwan|Taipei)\b"),
    ("Tokyo", "Asia/Tokyo", r"\b(Japan|Japanese|Tokyo|Takaichi)\b"),
    ("Seoul", "Asia/Seoul", r"\b(South Korea|North Korea|Korean|Seoul|Pyongyang|Kim Jong)\b"),
    ("New Delhi", "Asia/Kolkata", r"\b(India|Indian|New Delhi|Delhi|Modi|Mumbai)\b"),
    ("Mexico City", "America/Mexico_City", r"\b(Mexico|Mexican|Sheinbaum|Mexico City)\b"),
    ("Caracas", "America/Caracas", r"\b(Venezuela|Venezuelan|Caracas|Maduro|Machado)\b"),
    ("Havana", "America/Havana", r"\b(Cuba|Cuban|Havana)\b"),
    ("Brasília", "America/Sao_Paulo", r"\b(Brazil|Brazilian|Brasília|Lula|Bolsonaro|São Paulo|Rio)\b"),
    ("Cairo", "Africa/Cairo", r"\b(Egypt|Egyptian|Cairo|Sisi|Sudan|Khartoum)\b"),
    ("Nairobi", "Africa/Nairobi", r"\b(Kenya|Kenyan|Nairobi|Ethiopia|Somalia)\b"),
    ("Sydney", "Australia/Sydney", r"\b(Australia|Australian|Sydney|Canberra|Albanese|Melbourne)\b"),
]
# short topic words, checked in order against the story's headlines; the first that fits names the story
CLOCK_TOPICS = [
    (r"\b(time zone|daylight time|daylight saving|clocks? (?:go|fall|spring)|time change|standard time)\b", "Time change"),
    (r"\b(emissions?|climate|carbon|pipeline|oilsands|oil sands|EVs?|electric vehicles?)\b", "Climate"),
    (r"\b(tentative (?:deal|agreement)|bargaining|contract talks|strike vote|strike deadline|union|walkout|lockout|on strike)\b", "Labour"),
    (r"\b(hiring|jobs?|layoffs?|laid off|workers)\b", "Jobs"), (r"\b(mayor|city council|councillors?|municipal)\b", "City hall"),
    (r"\b(Hormuz)\b", "Hormuz"), (r"\b(EU|European Union|von der Leyen)\b", "Canada–EU"), (r"\bsummit\b", "Summit"), (r"\bmidterms?\b", "Midterms"),
    (r"\b(astronauts?|space station|Artemis|NASA|rocket launch)\b", "Space"),
    (r"\b(whales?|fisheries|fishery|fishing|fishermen|lobster|crab|cod)\b", "Fisheries"),
    (r"\b(rain|fog|wind warning|weather|forecast|heat warning|cold snap|freezing)\b", "Weather"), (r"\b(privacy|data breach|hack\w*|cyber\w*)\b", "Privacy"),
    (r"\b(by-?election|election|vote|votes|voting|ballots?|referendum|polls? close)\b", "{vote}"), (r"\bbudget\b", "Budget"), (r"\bfall economic statement\b", "Economic update"),
    (r"\b(tariffs?|trade war|CUSMA|USMCA)\b", "Tariffs"), (r"\btrade\b", "Trade"),
    (r"\b(ceasefire|truce)\b", "Ceasefire"), (r"\b(peace talks|talks)\b", "Talks"), (r"\bsanctions?\b", "Sanctions"),
    (r"\b(power grid|energy|blackouts?|power plant)\b", "Power grid"), (r"\bdrones?\b", "Drone strikes"), (r"\bmissiles?\b", "Missile strikes"),
    (r"\b(strikes?|attacks?|shelling|bombard\w*|rockets?|hits (?:a |an )?(?:plant|refinery|depot|base|port))\b", "Attacks"), (r"\bnuclear\b", "Nuclear"), (r"\b(oil|tankers?|shipping)\b", "Oil and shipping"),
    (r"\b(wildfires?|fires?|blaze)\b", "Fire"), (r"\b(floods?|flooding)\b", "Flooding"), (r"\b(storm|snow|blizzard|hurricane)\b", "Storm"),
    (r"\b(earthquake|quake)\b", "Earthquake"), (r"\b(shooting|shot dead|gunman)\b", "Shooting"), (r"\b(homicide|murder\w*|killed|death of|found dead|police|RCMP)\b", "Police"), (r"\b(stabbing|stabbed)\b", "Stabbing"),
    (r"\b(protests?|rally|rallies|march)\b", "Protests"), (r"\b(strike mandate|walkout|lockout|on strike|union)\b", "Labour"),
    (r"\b(trial|court|judge|verdict|sentenced|charged|charges)\b", "In court"), (r"\b(indicted|investigat\w*|probe)\b", "Investigation"),
    (r"\b(inflation|interest rates?|rate cut|GDP|economy|jobs report|unemployment)\b", "Economy"),
    (r"\b(hospital|health|doctors|nurses|vaccine|outbreak)\b", "Health"), (r"\b(housing|rent|homeless\w*)\b", "Housing"),
    (r"\b(immigration|immigrants?|refugees?|deport\w*|ICE)\b", "Immigration"), (r"\b(bike lanes?|transit|highway|traffic)\b", "Transportation"),
    (r"\b(school|teachers|students|universit\w+)\b", "Education"), (r"\b(budget|deficit|spending)\b", "Spending"),
]


def _clock_story(city, rx, items, groups, now):
    """The biggest story in a city's news in the last CLOCK_HOURS (the most newsrooms carrying it), and how many carry it."""
    import autoupdate as au
    prx = re.compile(CLOCK_PATHS[city], re.I) if city in CLOCK_PATHS else None
    rx0 = rx

    class _RX:  # the headline names the place, or the report is from the region's own desk
        def search(self, t, link=""):
            return rx0.search(t) or (prx is not None and link and prx.search(link))
    best, top_n = None, 0
    for g in (groups or [])[:40]:
        rows = [r for r in g.get("rows") or [] if (rx.search(r[2]) or (prx is not None and prx.search(r[3]))) and (now - r[0]).total_seconds() < CLOCK_HOURS * 3600
                and not SPORT.search(r[2] + " " + r[3]) and not au.OPINION.search(r[2] + " " + r[3]) and not NOT_NEWS.search(r[2] + " " + r[3])
                and not re.match(r"\s*(Investigation|Analysis|Opinion|Explainer|Feature|Podcast|Watch|Video)\b\s*[:|]", r[2], re.I)]
        n = len({au.clean_outlet(r[1]) for r in rows})
        if n > top_n:
            best, top_n = sorted(rows, reverse=True), n
    for hours in (CLOCK_HOURS, CLOCK_FALLBACK_HOURS):  # or else the newest headline about it in the feed
        if best:
            break
        rows = sorted([(d, o, t, l) for d, o, t, l, _ in items if (rx.search(t) or (prx is not None and prx.search(l))) and (now - d).total_seconds() < hours * 3600
                       and not SPORT.search(t + " " + l) and not au.OPINION.search(t + " " + l) and not NOT_NEWS.search(t + " " + l)
                       and not re.search(r"/(sports?|opinion|entertainment|life|arts)/", l)], reverse=True)
        best, top_n = rows[:1], (1 if rows else 0)
    return best or [], top_n


# A clock story must be ABOUT its place (Hannah, Sun Nov 29, 2026: "what is going on…this is my site now…", with
# Halifax and Washington showing a Quebec premier's Bill 21 story, and Ottawa and Vancouver an Alberta story). A
# newsroom in a city also runs wire copy from elsewhere, and party names (NDP, Liberals) and "Supreme Court" are not
# only Ottawa's or Washington's. So a headline that names another region, and names this one only weakly or only
# through the newsroom's address, never goes on this clock.
CLOCK_WEAK = re.compile(r"^(?:Liberals?|Conservatives|NDP|Bloc|Senate|Supreme Court|Parliament|Congress|Victoria|Richmond|Thompson|Brandon|"
                        r"Sydney, N\.S\.|Saint John|Champagne|Anand|Joly|Washington|federal government)$")
CLOCK_ELSEWHERE = r"\b(Quebec|Québec|Quebecers?|Legault|Montreal|Montréal|Ontario|Ontarians?|Doug Ford|Toronto|Queen's Park|Queen’s Park)\b"
CLOCK_CANADA = r"\b(Canada|Canadians?|Carney|Poilievre|RCMP|Ottawa)\b"


WALL_TEXT = re.compile(r"captcha|access denied|are you a robot|verify you are human|enable javascript|request blocked|just a moment", re.I)


def _no_wall(t):
    return "" if t and WALL_TEXT.search(t) else t


def _clock_strong(rx, t):
    return any(not CLOCK_WEAK.match(m.group(0)) for m in rx.finditer(t))


def _clock_elsewhere(city, t, wider=False):
    """True when the headline names somewhere else in Canada (or, for Washington, Canada at all)."""
    for c, _, r in CLOCK_CITIES:
        if c != city and c != "Washington" and _clock_strong(re.compile(r), t):
            return True
    if not (city == "Ottawa" and wider) and re.search(CLOCK_ELSEWHERE, t):
        return True
    return city == "Washington" and bool(re.search(CLOCK_CANADA, t))


def _clock_candidates(city, rx, items, groups, now, wider=False):
    """Every story that can sit on a region's clock, best first: the biggest stories in its news (most newsrooms), then
    its newest headlines over longer and longer windows. With wider=True, the region's wider area (CLOCK_WIDER)."""
    import autoupdate as au
    if wider:
        rx = re.compile(CLOCK_WIDER.get(city, r"(?!)"))
        prx = re.compile(CLOCK_PATHS_WIDER[city], re.I) if city in CLOCK_PATHS_WIDER else None
    else:
        prx = re.compile(CLOCK_PATHS[city], re.I) if city in CLOCK_PATHS else None

    base = re.compile(dict((c, r) for c, _, r in CLOCK_CITIES)[city])

    def fits(t, l):
        if _clock_elsewhere(city, t, wider) and not (_clock_strong(base, t) or (wider and _clock_strong(rx, t))):
            return False  # about another region: wire copy in a local feed, or a party name that isn't Ottawa's
        return (rx.search(t) or (prx is not None and prx.search(l))) and not SPORT.search(t + " " + l) and not au.OPINION.search(t + " " + l) \
            and not NOT_NEWS.search(t + " " + l) and not re.search(r"/(sports?|opinion|entertainment|life|arts)/", l) \
            and not re.match(r"\s*(Investigation|Analysis|Opinion|Explainer|Feature|Podcast|Watch|Video)\b\s*[:|]", t, re.I)
    out = []
    for g in (groups or [])[:60]:
        rows = sorted([r for r in g.get("rows") or [] if fits(r[2], r[3]) and (now - r[0]).total_seconds() < CLOCK_HOURS * 3600], reverse=True)
        if rows:
            out.append((len({au.clean_outlet(r[1]) for r in rows}), rows))
    out = [rows for _, rows in sorted(out, key=lambda x: (-x[0], -x[1][0][0].timestamp()))]
    seen = {rows[0][3] for rows in out}
    for hours in (CLOCK_HOURS, CLOCK_FALLBACK_HOURS) + CLOCK_LAST_HOURS:
        for d, o, t, l, _ in sorted([x for x in items if (now - x[0]).total_seconds() < hours * 3600], reverse=True):
            if l not in seen and fits(t, l):
                seen.add(l)
                out.append([(d, o, t, l)])
    return out


def _clock_word(best, rx, loose=False):
    """The topic word for a clock. loose=True also accepts the place's own names ("Carney", "Ford") and, last of all,
    the headline's first strong word, so a clock that has a story always has a word to click."""
    word = _clock_word_strict(best, rx)
    if word or not loose:
        return word
    from collections import Counter
    c = Counter()
    for r in best[:6]:
        for m in re.finditer(r"\b([A-Z][\w’'.-]+(?: [A-Z][\w’'.-]+){0,2})", r[2]):
            x = re.sub(r"[’']s$", "", m.group(1).strip(".’'"))
            if 3 <= len(x) <= 22 and x.lower() not in CLOCK_NOT_NAMES and not re.fullmatch(r"(?:A|An|The|In|On|At|As|For|To|Of|And|But|How|Why|What|Who|When)", x):
                c[x] += 1
    if c:
        return c.most_common(1)[0][0]
    words = [x for x in re.findall(r"[A-Za-z][\w’'-]{4,}", best[0][2]) if x.lower() not in CLOCK_NOT_NAMES]
    return words[0].capitalize() if words else ""


def _clock_word_strict(best, rx):
    text = " ".join(r[2] for r in best[:6])
    word = ""
    for t_ in (best[0][2], text):  # the newest headline names it; failing that, the story's other headlines
        for trx, name in CLOCK_TOPICS:
            if re.search(trx, t_, re.I if not trx.startswith("\\b(EU") else 0):
                word = name
                break
        if word:
            break
    if word == "{vote}":
        word = "Election" if re.search(r"\belection\b", text, re.I) else "Referendum" if re.search(r"referendum", text, re.I) else "The vote"
    if not word:  # the story's own leading name, as the headlines write it (a person, a company, a place)
        from collections import Counter
        c = Counter()
        for r in best[:6]:
            for m in re.finditer(r"(?<!^)(?<![.:?!] )\b([A-Z][\w’'.-]+(?: [A-Z][\w’'.-]+){0,2})", r[2]):
                x = m.group(1).strip(".’'")
                x = re.sub(r"[’']s$", "", x)
                if (not rx.search(x) and 4 <= len(x) <= 22 and "." not in x and x.lower() not in CLOCK_NOT_NAMES):
                    c[x] += 1
        word = c.most_common(1)[0][0] if c else ""
    return word


# never a city's word on its own: places, outlets and everyday capitalized words
CLOCK_NOT_NAMES = {"much", "many", "more", "most", "some", "after", "before", "over", "under", "canada", "canadian", "canadians", "the", "city", "province", "provincial", "federal", "government", "police",
                   "news", "cbc", "ctv", "global", "here", "what", "why", "how", "this", "these", "new", "first", "north", "south",
                   "east", "west", "update", "live", "watch", "breaking", "report", "says", "monday", "tuesday", "wednesday",
                   "thursday", "friday", "saturday", "sunday", "november", "october", "december"}


# CLEAR CLOCK LABELS (Hannah, Wed Nov 11, 2026: "the bottom descriptors, I like having them there, but they're not
# clear enough"). One word picked from the headlines was often unclear ("Kilam") or wrong ("Police" on a Remembrance
# Day story, "Fire" on the Nvidia story, "Labour" on the Iran war). Each clock now shows the story's own headline,
# shortened to CLOCK_LABEL_MAX characters at a word break, and the newsroom's name under it; the one word stays only
# as a fallback.
CLOCK_LABEL_MAX = 58


def clock_label(title):
    t = clean(title or "")
    t = re.sub(r"\s*[|–—-]\s*(?:CBC|CTV|Global|CP24|CityNews|The Canadian Press|Reuters|AP|Power & Politics)[^|]*$", "", t)  # a site name tacked on
    t = re.sub(r"^(?:WATCH|LIVE|BREAKING|UPDATE|EXCLUSIVE|ANALYSIS|OPINION|VIDEO)\s*[:|-]\s*", "", t, flags=re.I)
    t = re.sub(r"^[A-Z][\w ]{0,30} live:\s*", "", t) if len(t) > CLOCK_LABEL_MAX else t  # "Iran war live: Tehran warns ..." -> the news
    if len(t) <= CLOCK_LABEL_MAX:
        return t
    cut = t[:CLOCK_LABEL_MAX + 1]
    for sep in ("; ", ": ", ", ", " amid "):
        i = cut.rfind(sep)
        if i >= 25:
            return t[:i].rstrip(" ,;:")
    return cut[:cut.rfind(" ")].rstrip(" ,;:") + "…"


def clock_topics(items, groups, now):
    import autoupdate as au

    def entry(city, tz, best, word, world):
        lead = best[0]
        outlets = {au.clean_outlet(r[1]) for r in best}
        return {"city": city, "tz": tz, "world": world, "w": word, "label": clock_label(lead[2]), "u": lead[3], "title": clean(lead[2]), "outlet": au.clean_outlet(lead[1]),
                "t": w.eastern(lead[0]), "hot": (now - lead[0]).total_seconds() < 3600 and len(outlets) >= 3}
    out, used = [], set()
    for city, tz, rx_ in CLOCK_CITIES:  # Canada's six time zones and Washington: always shown, always with a story
        rx = re.compile(rx_)
        own = _clock_candidates(city, rx, items, groups, now)
        wide = _clock_candidates(city, rx, items, groups, now, wider=True)
        pick = None
        for loose, cands, rx_w in ((False, own, rx), (True, own, rx), (False, wide, re.compile(CLOCK_WIDER.get(city, r"(?!)"))), (True, wide, rx)):
            for best in cands:
                if best[0][3] in used:
                    continue
                word = _clock_word(best, rx_w, loose=loose)
                if word:
                    pick = (best, word)
                    break
            if pick:
                break
        if not pick:  # nothing new anywhere: the region's newest story, even if another clock has it, under the region's name
            for best in own + wide:
                pick = (best, _clock_word(best, rx, loose=True) or CLOCK_PLACE_WORD.get(city, city))
                break
        if pick:
            out.append(entry(city, tz, pick[0], pick[1], False))
            used.add(pick[0][0][3])
        else:  # only when the feeds themselves failed: never an empty link
            out.append({"city": city, "tz": tz, "world": False, "w": "", "u": "", "hot": False})
            print(f"autopilot clocks: no story at all for {city} (the feeds may have failed)")
    # the world: the cities with the most-covered stories right now, at most WORLD_CLOCK_MAX, never the same story twice
    cands = []
    for city, tz, rx_ in WORLD_CLOCKS:
        rx = re.compile(rx_)
        best, n = _clock_story(city, rx, items, groups, now)
        if not best or n < WORLD_CLOCK_MIN_OUTLETS or best[0][3] in used:
            continue
        word = _clock_word(best, rx)
        if word:
            cands.append((n, (now - best[0][0]).total_seconds(), city, tz, best, word))
    world = []
    for n, _, city, tz, best, word in sorted(cands, key=lambda c: (-c[0], c[1])):
        if len(world) >= WORLD_CLOCK_MAX:
            break
        if best[0][3] in used:
            continue
        used.add(best[0][3])
        world.append(entry(city, tz, best, word, True))
    # the world cities in the same east-to-west order as Canada's: the one furthest ahead in time first
    from zoneinfo import ZoneInfo
    world.sort(key=lambda c: -now.astimezone(ZoneInfo(c["tz"])).utcoffset().total_seconds())
    return out + world


# ===== The big week ahead (Hannah, Sat Oct 31, 2026: "With big news stories like the midterms next week, like the
# budget next week, they should move up under the Canada desk"). A scheduled event that newsrooms are already covering
# gets its own package right under the Canada desk from BIG_DAYS_BEFORE days before until BIG_DAYS_AFTER day after:
# its date and a countdown, and the newest reports on it, one per newsroom. Two kinds:
#   - BIG_EVENTS, named here once their date is set (budget days, elections, summits);
#   - found in the news by itself: headlines that give a date for a budget, election, vote, throne speech, economic
#     statement, summit, interest rate decision or ruling, carried by BIG_MIN_OUTLETS newsrooms or more.
BIG_DAYS_BEFORE, BIG_DAYS_AFTER, BIG_MIN_OUTLETS, BIG_MAX = 8, 1, 3, 3
BIG_EVENTS = [  # name, date (Eastern), what it is, the headlines about it (both must match: the event and its place)
    ("U.S. midterm elections", "2026-11-03", "The United States votes for Congress, governors and more",
     r"\b(midterms?|Election (?:Day|Night)|early voting|House races?|Senate races?|battleground|ballots?|"
     # election-night results never say "midterms" (Nov 3, 2026: "Democrats will win control of the House, CNN projects")
     r"control (?:of|for) (?:the )?(?:House|Senate|Congress)|(?:House|Senate) (?:majority|seats?|elections?)|special elections?|projected|projection|"
     r"(?:CNN|NBC|CBS|ABC|Fox|AP|NBC News|CBS News|ABC News|Fox News|Decision Desk(?: HQ)?|Associated Press|DDHQ)(?:['’]s Decision Desk)? projects|"
     r"wins? (?:re-?election|the race|the seat|control)|flips?|concedes?|race call|election results)\b", r"\b(U\.?S\.?|American|Americans|Trump|Republicans?|Democrats?|GOP|Congress|Senate|House)\b"),
    ("Federal budget", "2026-11-05", "Finance Minister François-Philippe Champagne tables Ottawa's budget",
     r"\bbudget\b", r"\b(federal|Champagne|Carney|Ottawa|Liberals?|PBO|parliamentary budget officer|deficit|fall budget|budget day|finance minister|tax breaks?)\b"),
    # Hannah, Mon Dec 7, 2026: missed on the night because it was never listed here (now found by itself too: election_days)
    ("Federal byelections", "2026-12-07", "Six federal byelections in Ontario, Quebec and Saskatchewan: Scarborough North, Brantford—Brant South, "
     "Laurier—Sainte-Marie, Rosemont—La Petite-Patrie, Saint-Hyacinthe—Bagot—Acton and Yorkton—Melville",
     r"\b(by-?elections?|ridings?|Scarborough North|Brantford|Brant South|Laurier|Sainte-Marie|Rosemont|Petite-Patrie|Saint-Hyacinthe|Bagot|Acton|Yorkton|Melville)\b",
     r"\b(by-?elections?|federal|Elections Canada|Carney|Poilievre|Liberals?|Conservatives?|Tor(?:y|ies)|NDP|New Democrats?|Bloc|Greens?|MPs?|"
     r"Ontario|Quebec|Québec|Saskatchewan|Scarborough|Brantford|Montreal|Yorkton|Saint-Hyacinthe)\b"),
]
# Each card also carries (Hannah, Sat Oct 31, 2026: "there's stuff from the government website, there are news stories
# from the past. Make sure these go in"): the official sources first (government news releases, statements and the
# event's own official site, BIG_OFFICIAL), then the newest reports, then earlier coverage from up to BIG_BACK_DAYS ago.
BIG_BACK_DAYS = 30
BIG_OFFICIAL = {  # an event's own official site, always listed first: event name -> [(who, url, what)]
    "Federal budget": [("Department of Finance Canada", "https://budget.canada.ca/", "The official budget site, where the budget is published on budget day")],
    "Federal byelections": [("Elections Canada", "https://enr.elections.ca/", "Elections Canada's official results, riding by riding, as the polls close")],
    "U.S. midterm elections": [("U.S. Election Assistance Commission", "https://www.eac.gov/", "The U.S. federal agency for elections: voting dates, results and how Americans vote")],
}
# Past coverage is searched for, not waited for (Hannah, Sat Oct 31, 2026: "Where are the previous stories on the federal
# budget? Why do I have to keep asking you to put stories into a feed? This needs to be written into the code"). Each
# update searches Bing News for every event (BIG_QUERIES, or the event's name), keeps only links to the newsroom's own
# site (never a copy on MSN or Yahoo), and adds what matches the event to its newest reports and earlier coverage.
BIG_QUERIES = {"Federal budget": ["federal budget Champagne", "Budget 2026 Canada", "federal budget November 5", "Champagne budget deficit"],
               "Federal byelections": ["federal byelections results", "byelection Scarborough North", "byelection Brantford Brant South",
                                       "byelection Montreal Laurier Rosemont", "byelection Yorkton Melville", "byelection Saint-Hyacinthe Bagot"],
               "U.S. midterm elections": ["U.S. midterms Canada", "midterm elections 2026", "midterms Senate House races"]}
BIG_SEARCH_SKIP = re.compile(r"msn\.com|yahoo\.com|news\.google|bing\.com|aol\.com|newsbreak|/opinion|/life/|/style/|/sports?/|/video/|/podcasts?/", re.I)
# searched coverage only from established newsrooms (their own sites)
BIG_SUMMARY_LOOKS = 30
# stories that belong on an event's card even when they don't name it (Hannah, Sat Oct 31, 2026: "for midterms also
# include the Canada-US stuff in there. It's vital."): the Canada-U.S. relationship, the trade war and the border
BIG_ALSO = {"U.S. midterm elections": CANUS}
BIG_REPORTS = 10  # reports kept per card (the card shows two, Show all opens the rest)  # stories per event whose summaries are read when the headline alone doesn't say
BIG_SEARCH_TRUSTED = re.compile(r"(?:^|\.|//)(cbc\.ca|ctvnews\.ca|globalnews\.ca|thestar\.com|theglobeandmail\.com|nationalpost\.com|financialpost\.com|"
    r"cp24\.com|citynews\.ca|bnnbloomberg\.ca|thecanadianpress\.com|ipolitics\.ca|hilltimes\.com|thehub\.ca|macleans\.ca|nationalobserver\.com|"
    r"thelogic\.co|ottawacitizen\.com|montrealgazette\.com|vancouversun\.com|calgaryherald\.com|edmontonjournal\.com|torontosun\.com|"
    r"winnipegfreepress\.com|timescolonist\.com|durhamradionews\.com|castanet\.net|cheknews\.ca|saltwire\.com|thetyee\.ca|halifaxexaminer\.ca|"
    r"lethbridgeherald\.com|reuters\.com|apnews\.com|bloomberg\.com|politico\.com|nytimes\.com|washingtonpost\.com|wsj\.com|theguardian\.com|"
    r"bbc\.co\.uk|bbc\.com|aljazeera\.com|npr\.org|cnn\.com|nbcnews\.com|cbsnews\.com|abcnews\.go\.com|abcnews\.com|axios\.com|thehill\.com|"
    r"foxnews\.com|pbs\.org|ft\.com|economist\.com|usatoday\.com|latimes\.com|time\.com|newsweek\.com|france24\.com|dw\.com|euronews\.com|"
    r"kyivindependent\.com|timesofisrael\.com)(?:/|$)", re.I)
BIG_OFFICIAL_FEEDS = [("Government of Canada", "https://api.io.canada.ca/io-server/gc/news/en/v2?sort=publishedDate&orderBy=desc&pick=100&format=atom"),
                      ("Prime Minister of Canada", "https://www.pm.gc.ca/en/news.rss"), ("The White House", "https://www.whitehouse.gov/feed/")]
BIG_KINDS = r"(?:federal budget|provincial budget|budget|election|by-?election|vote|referendum|throne speech|fall economic statement|economic update|summit|rate decision|interest rate announcement|ruling|verdict|sentencing)"
# scheduled events found in the news by themselves (Hannah, Sat Oct 31, 2026: "add in other stories as well if you see
# them scheduled for the week"): what the headlines say is happening, and the name the card gets. A date can be written
# as a date ("Nov. 5") or a day ("on Monday", "this weekend", "tomorrow"), counted from the day the report was published.
BIG_DETECT = [
    ("Clocks fall back", r"clocks? (?:fall|falling|go|going|turn|turning) back|daylight (?:saving )?time ends|end of daylight|gain an hour|time change|new time zone"),
    ("{place} budget", r"(?:federal |provincial )?budget(?! cuts)"), ("{place} election", r"(?:by-?)?election(?! results)"),
    ("{place} vote", r"referendum|strike vote|ratification vote"), ("Throne speech", r"throne speech|speech from the throne"),
    ("Fall economic statement", r"fall economic statement|economic update"), ("Bank of Canada rate decision", r"Bank of Canada[^.]{0,40}(?:rate|decision)|rate decision"),
    ("U.S. Federal Reserve decision", r"(?:Fed|Federal Reserve)[^.]{0,30}(?:decision|meeting|rate)"), ("Jobs report", r"jobs report|labour force survey|unemployment (?:rate|numbers) (?:out|due)"),
    ("{place} summit", r"summit"), ("{place} strike deadline", r"strike deadline|could strike|strike (?:as early as|could begin)|walk off the job"),
    ("{place} trial", r"trial (?:begins|starts|opens|set)|sentencing|verdict"), ("{place} ruling", r"(?:Supreme Court|court) (?:ruling|decision) (?:due|expected)"),
    ("{place} launch", r"launch (?:window|set|scheduled)|lift-?off"),
]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _news_search(q):
    """Bing News results for a search: (date, newsroom, headline, the newsroom's own link)."""
    import time, urllib.parse
    from email.utils import parsedate_to_datetime
    for attempt in range(3):
        x = curl("https://www.bing.com/news/search?q=" + urllib.parse.quote(q) + "&format=rss&setlang=en-ca&cc=CA") or ""
        its = re.findall(r"<item>(.*?)</item>", x, re.S)
        if its:
            break
        time.sleep(1.5)
    out = []
    for it in its:
        g = lambda k: _h.unescape((re.search(r"<" + k + r">(.*?)</" + k + ">", it, re.S) or [None, ""])[1]).strip()
        u = urllib.parse.parse_qs(urllib.parse.urlparse(g("link")).query).get("url", [""])[0] or g("link")
        src = re.sub(r"\s+on MSN$", "", g("News:Source")).replace("CBC.ca", "CBC News")
        try:
            dt = parsedate_to_datetime(g("pubDate")).astimezone(timezone.utc)
        except Exception:
            continue
        if u and src and not BIG_SEARCH_SKIP.search(u) and BIG_SEARCH_TRUSTED.search(u):
            out.append((dt, src, clean(g("title")), u))
    return out


def _day_label(dt):
    """"Oct. 20" (Eastern): earlier reports need the date, not just the weekday."""
    from zoneinfo import ZoneInfo
    e = dt.astimezone(ZoneInfo("America/Toronto"))
    m = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."][e.month - 1]
    return f"{m} {e.day}"


def _feed_entries(who, url):
    """(date, who, title, link) from an RSS or Atom feed (the Government of Canada's news feed is Atom); for a
    Government of Canada item, "who" is the department that issued it."""
    from email.utils import parsedate_to_datetime
    x = curl(url) or ""
    out = []
    for it in re.findall(r"<(?:item|entry)\b[^>]*>(.*?)</(?:item|entry)>", x, re.S):
        g = lambda k: _h.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(r"<" + k + r"\b[^>]*>(.*?)</" + k + ">", it, re.S) or [None, ""])[1])).strip()
        title = clean(re.sub(r"<[^>]+>", " ", g("title")))
        link = g("link") or (re.search(r'<link[^>]*href="([^"]+)"', it) or [None, ""])[1]
        ds = g("pubDate") or g("updated") or g("published")
        try:
            dt = parsedate_to_datetime(ds) if re.match(r"[A-Z][a-z]{2},", ds) else datetime.fromisoformat(ds.replace("Z", "+00:00"))
            dt = dt.astimezone(timezone.utc)
        except Exception:
            continue
        dept = g("name") if "<author>" in it else ""
        if title and link:
            out.append((dt, dept or who, title, link))
    return out


def big_week(items, now, prev=()):
    import autoupdate as au
    from collections import Counter
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/Toronto")
    today = now.astimezone(et).date()
    events = [(n, datetime.strptime(d, "%Y-%m-%d").date(), what, re.compile(a, re.I), re.compile(b, re.I), True) for n, d, what, a, b in BIG_EVENTS]
    # found in the news: "<kind> ... on|set for|scheduled for <Month> <day>" in several newsrooms' headlines
    found = Counter()
    from zoneinfo import ZoneInfo as _Z
    rx_when = re.compile(r"\b(?:on|this|next|by|set for|scheduled for|due|slated for|starting|until|before)?\s*"
                         r"(?:(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})\b|(Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)\b|"
                         r"(this weekend|tomorrow|tonight|next week))", re.I)
    who = {}
    for dt, outlet, title, link, _ in items:
        if (now - dt).total_seconds() > 10 * 86400:
            continue
        for tmpl, krx in BIG_DETECT:
            km = re.search(r"\b(?:" + krx + r")", title, re.I)
            if not km:
                continue
            m = rx_when.search(title)
            if not m or not m.group(0).strip():
                continue
            pub = dt.astimezone(_Z("America/Toronto")).date()
            if m.group(1):
                try:
                    d = pub.replace(month=MONTHS[m.group(1)[:3].lower()], day=int(m.group(2)))
                except ValueError:
                    continue
                if d < pub - timedelta(days=3):
                    d = d.replace(year=d.year + 1)
            elif m.group(3):
                d = pub + timedelta(days=(WEEKDAYS.index(m.group(3).lower()) - pub.weekday()) % 7 or 7)
            else:
                w_ = m.group(4).lower()
                d = pub + timedelta(days=1) if w_ in ("tomorrow",) else pub if w_ == "tonight" else (
                    pub + timedelta(days=(6 - pub.weekday()) % 7) if w_ == "this weekend" else pub + timedelta(days=7 - pub.weekday()))
            if "{place}" in tmpl:
                place = next((p_ for p_ in re.findall(r"\b([A-Z][a-zé]+(?:\s[A-Z][a-zé]+)?|B\.C\.|N\.S\.|N\.B\.|P\.E\.I\.|N\.L\.|U\.S\.)", title)
                              if p_.lower() not in WEEKDAYS and not re.match(r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", p_) and p_ not in ("The", "What", "How", "Why", "Here")), "")
                if not place:
                    continue
                name = tmpl.replace("{place}", place)
            else:
                name = tmpl
            key = (name, d)
            found[key] += 1
            who.setdefault(key, set()).add(au.clean_outlet(outlet))
            who.setdefault(("rx",) + key, krx)
            break
    # one event can be dated a day apart by different newsrooms ("Saturday night into Sunday", "this weekend"):
    # reports of the same event within a day of each other count together, on the date most of them give
    merged = {}
    for (name, d), n in sorted(found.items(), key=lambda x: -x[1]):
        k = next((k_ for k_ in merged if k_[0] == name and abs((k_[1] - d).days) <= 1), None)
        if k is None:
            merged[(name, d)] = set(who[(name, d)]); who.setdefault(("rx", name, d), who[("rx", name, d)])
        else:
            merged[k] |= who[(name, d)]
    for (name, d), outs in merged.items():
        who[(name, d)] = outs
    for (name, d) in list(merged):
        if len(who[(name, d)]) < BIG_MIN_OUTLETS:
            continue
        if any(re.search(re.escape(name.split()[-1]), e[0], re.I) and abs((e[1] - d).days) <= 1 for e in events):
            continue  # already a card (the budget, the midterms)
        krx = who[("rx", name, d)]
        events.append((name, d, "", re.compile(r"\b(?:" + krx + r")", re.I), re.compile(r".", re.S), False))
    official_pool = []
    for who, url in BIG_OFFICIAL_FEEDS:
        try:
            official_pool += _feed_entries(who, url)
        except Exception as e:
            print("big week official feed failed:", who, e)
    out = []
    for name, d, what, ra, rb, named in events:
        days = (d - today).days
        if days > BIG_DAYS_BEFORE or days < -BIG_DAYS_AFTER:
            continue
        reps, seen, seen_t = [], set(), set()
        # a story is about the event when its headline says so, or, for a major newsroom's story whose headline names
        # one side of it, when its own summary does (Hannah, Sat Oct 31, 2026, on Politico's Carney interview: "where's
        # that big story by Politico? ... Why is it not written into the code?" Its headline doesn't say "midterms";
        # its summary does: "just days before the U.S. midterm elections")
        looks = [0]

        also = BIG_ALSO.get(name)

        def about(title, link, outlet):
            if ra.search(title) and rb.search(title):
                return True
            if also is not None and also.search(title) and CAN_TIE.search(title):
                return True
            if not (ra.search(title) or rb.search(title)) or au.clean_outlet(outlet) not in SCOOP_OUTLETS:
                return False
            # a summary already in hand (the feed's own, or read earlier this run) costs nothing; reading a page does
            desc = (rich_item(link) or {}).get("desc") or (INFO_CACHE.get(link) or {}).get("desc", "")
            if not desc:
                if looks[0] >= BIG_SUMMARY_LOOKS:
                    return False
                looks[0] += 1
                desc = (page_info(link) or {}).get("desc", "")
            text = title + " " + desc
            return bool(ra.search(text) and rb.search(text))
        for dt, outlet, title, link, _ in sorted(items, key=lambda x: x[0], reverse=True):
            if (now - dt).total_seconds() > 5 * 86400 or not about(title, link, outlet):
                continue
            o = au.clean_outlet(outlet)
            k = re.sub(r"\W", "", title.lower())[:60]
            globe = paywalled(link)  # a subscription page: for subscribers, never first (Hannah's rule)
            if (o in seen or k in seen_t or (not globe and not au.ok_item(outlet, link)) or au.OPINION.search(title + " " + link)
                    or SPORT.search(title + " " + link) or NOT_NEWS.search(title + " " + link) or VIDEO.search(link)):
                continue
            seen.add(o); seen_t.add(k)
            desc = (INFO_CACHE.get(link) or {}).get("desc") or (RICH.get(link.split("?")[0]) or {}).get("desc", "")
            reps.append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": o.replace(" (subscribers)", "") + (" (subscribers)" if globe else ""),
                         "title": clean(title), "url": link, "canada": bool(CAN_TIE.search(title + " " + desc)), "paywall": globe,
                         # a newsroom's own interview or scoop: labelled Exclusive and listed first
                         "exclusive": o in SCOOP_OUTLETS and is_scoop_text(title + " " + link.replace("-", " ") + " " + desc)})
            if len(reps) >= 40:
                break
        # searched coverage: newest reports join the list, older ones become earlier coverage (below)
        searched = []
        for q in BIG_QUERIES.get(name, [name]):
            try:
                searched += _news_search(q)
            except Exception as e:
                print("big week search failed:", q, e)
        have_u = {r["url"].split("?")[0] for r in reps}
        for dt, o, title, link in sorted(searched, key=lambda x: x[0], reverse=True):
            k = re.sub(r"\W", "", title.lower())[:60]
            if ((now - dt).total_seconds() > 5 * 86400 or link.split("?")[0] in have_u or k in seen_t or o in seen
                    or not (ra.search(title) and rb.search(title) or (also is not None and also.search(title) and CAN_TIE.search(title)))
                    or NOT_NEWS.search(title)):
                continue
            globe = paywalled(link)
            seen.add(o); seen_t.add(k); have_u.add(link.split("?")[0])
            reps.append({"t": w.eastern(dt), "iso": dt.isoformat(), "outlet": o + (" (subscribers)" if globe else ""), "title": title, "url": link,
                         "canada": bool(CAN_TIE.search(title)), "paywall": globe})
        # the order: a newsroom's own exclusive first, then the Canadian angle, newest first within each; the Globe last
        reps.sort(key=lambda r: r["iso"], reverse=True)
        if not CAN_TIE.search(name):
            reps.sort(key=lambda r: not r["canada"])
        reps.sort(key=lambda r: not r.get("exclusive"))
        reps.sort(key=lambda r: r.get("paywall", False))
        reps = reps[:BIG_REPORTS]
        # an event found in the news needs two reports; one named in BIG_EVENTS shows from its date alone
        if len(reps) < (0 if named else 2):
            continue
        # a story from abroad: the Canadian angle first among its reports
        if not CAN_TIE.search(name):
            reps.sort(key=lambda r: not r["canada"])
        reps.sort(key=lambda r: r.get("paywall", False))  # the Globe last
        # the official sources: the event's own site, then government releases and statements about it (last BIG_BACK_DAYS)
        official = [{"who": who, "url": url, "title": what_, "t": "", "site": True} for who, url, what_ in BIG_OFFICIAL.get(name, [])]
        seen_o = set()
        for dt, who, title, link in sorted(official_pool, reverse=True):
            if (now - dt).total_seconds() > BIG_BACK_DAYS * 86400 or not (ra.search(title) and rb.search(title)) or link in seen_o:
                continue
            seen_o.add(link)
            official.append({"who": who, "url": link, "title": clean(title), "t": _day_label(dt), "iso": dt.isoformat()})
            if len(official) >= 4:
                break
        # earlier coverage: reports older than the newest ones, up to BIG_BACK_DAYS ago, one per newsroom
        shown = {r["url"] for r in reps}
        back, seen_b = [], set()
        for dt, o, title, link in sorted(searched, key=lambda x: x[0], reverse=True):
            age = (now - dt).total_seconds()
            k = re.sub(r"\W", "", title.lower())[:60]
            if (age <= 5 * 86400 or age > BIG_BACK_DAYS * 86400 or link in shown or k in seen_t or o in seen_b
                    or not (ra.search(title) and rb.search(title)) or NOT_NEWS.search(title)):
                continue
            globe = paywalled(link)
            seen_b.add(o); seen_t.add(k)
            back.append({"t": _day_label(dt), "iso": dt.isoformat(), "outlet": o + (" (subscribers)" if globe else ""), "title": title, "url": link, "paywall": globe})
        for dt, outlet, title, link, _ in sorted(items, key=lambda x: x[0], reverse=True):
            age = (now - dt).total_seconds()
            if age <= 5 * 86400 or age > BIG_BACK_DAYS * 86400 or link in shown or not (ra.search(title) and rb.search(title)):
                continue
            o = au.clean_outlet(outlet)
            globe = paywalled(link)
            k = re.sub(r"\W", "", title.lower())[:60]
            if (o in seen_b or k in seen_t or (not globe and not au.ok_item(outlet, link)) or au.OPINION.search(title + " " + link)
                    or SPORT.search(title + " " + link) or NOT_NEWS.search(title + " " + link) or VIDEO.search(link)):
                continue
            seen_b.add(o); seen_t.add(k)
            back.append({"t": _day_label(dt), "iso": dt.isoformat(), "outlet": o.replace(" (subscribers)", "") + (" (subscribers)" if globe else ""),
                         "title": clean(title), "url": link, "paywall": globe})
            if len(back) >= 5:
                break
        # keep what earlier updates found: reports and releases the feeds no longer carry stay with the event
        old = next((p_ for p_ in prev or [] if p_.get("name") == name and p_.get("date") == d.isoformat()), None)
        if old:
            have = {r["url"] for r in reps[:5]} | {r["url"] for r in back}
            for r in (old.get("reports") or []) + (old.get("earlier") or []):
                try:
                    age = (now - datetime.fromisoformat(r["iso"])).total_seconds()
                except Exception:
                    continue
                if r["url"] in have or age > BIG_BACK_DAYS * 86400 or (age <= 5 * 86400 and r in (old.get("reports") or [])):
                    continue
                r = dict(r, t=_day_label(datetime.fromisoformat(r["iso"])))
                if len([b for b in back if b["outlet"] == r["outlet"]]) < 2:
                    back.append(r); have.add(r["url"])
            have_o = {o["url"] for o in official}
            official += [o for o in (old.get("official") or []) if o["url"] not in have_o and not o.get("site")]
            official = official[:5]
        back.sort(key=lambda r: r.get("iso", ""), reverse=True)
        back = back[:6]
        back.sort(key=lambda r: r.get("paywall", False))
        # one line per wire story: the same headline from two newsrooms is one report (Hannah, Thu Oct 29, 2026)
        def _one(lst):
            seen_h, keep = set(), []
            for r in lst:
                h = re.sub(r"\W", "", r["title"].lower())[:50]
                if h not in seen_h:
                    seen_h.add(h); keep.append(r)
            return keep
        reps, back = _one(reps), _one([b for b in back if re.sub(r"\W", "", b["title"].lower())[:50] not in {re.sub(r"\W", "", r["title"].lower())[:50] for r in reps}])
        out.append({"name": name, "date": d.isoformat(), "what": what, "days": days, "reports": reps[:BIG_REPORTS], "official": official, "earlier": back})
    out.sort(key=lambda e: e["date"])
    return out[:BIG_MAX]


# ===== The day so far: the Politics, Business & Economy and World desks, filled from today's news on every update
# (Hannah, Sat Oct 31, 2026: "Why is the day so far section so old? Last Thursday, last Tuesday"; they were a list
# written by hand on Tuesday). Each desk: the stories of the last DESK_HOURS, most newsrooms first, each with its
# newsroom's own headline, summary and photo; the outlet bar counts the newsrooms carrying it.
# ===== EVENT DAY (Hannah, Tue Nov 3, 2026, U.S. midterms day, when an escaped Tennessee prisoner was leading the page:
# "Today's is an obvious lead. We have to have a code that always recognizes something like this.") A big scheduled
# event that everyone knows is coming (an election, a federal budget: BIG_EVENTS above) is the top story ON ITS DAY,
# whatever else is breaking, from EVENT_DAY_FROM (Eastern) on the day until the hour given in EVENT_DAY_UNTIL the day
# after (an election's results run into the next morning). The ranking alone missed it: election coverage is hundreds
# of different race-by-race headlines, never one cluster of matching headlines, so it never became a "story".
# The top story is built straight from the event's own coverage: the newest report on it is the headline, every
# newsroom covering it is listed, and the Canadian angle (Canadian reports on it, Canada-U.S. stories) comes with it.
EVENT_DAY_FROM = 5          # 5 a.m. Eastern on the day
EVENT_DAY_UNTIL = {"U.S. midterm elections": 24}   # hours into the next day it stays a top story (results); default 0 (midnight)

# ===== THE MORNING AFTER (Hannah, Wed Nov 4, 2026, the morning after the U.S. midterms: "The day after a big breaking
# news story like the US election, it should go from the projected stuff, because the breaking that is over, to all of
# the big news stories that are out there ... People will wake up in the morning and want to see, okay, what is the
# headline from the event?")
# From MORNING_AFTER_HOUR (Eastern) the day after any big event (BIG_EVENTS) until its window ends:
#   - The night is over. The event's story is no longer Breaking and no longer a race-by-race projection. Its headline
#     is THE headline from the event, the big picture the newsrooms are leading with this morning ("Democrats take
#     Congress in blue wave"), picked by morning_headline(): a report from the feeds about the whole result, backed by
#     what the front pages lead with (FRONTS), newest morning reports first, never a single race, never last night's
#     "polls close" or "what to watch". No such report yet: the biggest call (control of a chamber or a government).
#   - Its tag is EVENT_AFTER_TAG ("Results · U.S. midterm elections"), not "Breaking", so Live coverage goes back to its
#     own band and the page is no longer laid out as a big news day.
#   - It no longer stands alone: big_news_day() ignores it, so the day's other big stories (Canadian first) come back
#     to the top beside it, ranked as usual.
#   - A single race call ("El-Sayed wins Michigan Senate seat") never leads again. Only a NEW call on control of a
#     chamber or a government, in the last PROJ_BREAKING_HOURS, can make it Breaking again.
#   - The projections box stays, retitled "Results: who called what", biggest races first.
MORNING_AFTER_HOUR = 5      # 5 a.m. Eastern the day after
EVENT_AFTER_TAG = {"U.S. midterm elections": "Results"}  # default: "The day after"
EVENT_RESULT = re.compile(r"\b(control of (?:Congress|the House|the Senate|both chambers)|(?:take|takes|took|taking|win|wins|won|winning|keep|keeps|kept|"
                          r"lose|loses|lost|losing|flip|flips|flipped|retake|retakes|retook|hold|holds|held|sweep|sweeps|swept)\s+(?:back\s+)?(?:control of\s+)?"
                          r"(?:the\s+)?(?:U\.S\.\s+)?(?:House|Senate|Congress|both chambers|both houses)|blue wave|red wave|landslide|sweep|"
                          r"(?:midterm|election) (?:results|defeat|victory|win|loss|rout|takeaways)|what (?:the|this|it) .{0,50}means|takeaways|next steps|"
                          r"the morning after|aftermath|concedes?|majority|budget (?:at a glance|highlights|what you need to know)|deficit)\b", re.I)
EVENT_SIDE = re.compile(r"\b(stocks?|Dow|TSX|S&P|Nasdaq|markets?|shares|loonie|investors|step aside|steps down|in the news today|correspondent says)\b", re.I)
# a headline that states the result: who won or lost which chamber or government
EVENT_RESULT_STATED = re.compile(r"\b(?:Democrats?|Republicans?|GOP|Dems|Trump(?:['’]s)? (?:party|Republicans))\b.{0,60}\b(?:take|takes|took|win|wins|won|"
                                 r"retake|retakes|retook|seize|seizes|seized|sweep|sweeps|swept|flip|flips|flipped|control|controls|lose|loses|lost|keep|keeps|kept|hold|holds|held)\b"
                                 r".{0,40}\b(?:Congress|House|Senate|both chambers|both houses)\b|\bcontrol of (?:the U\.?S\.? )?(?:Congress|the House and (?:the )?Senate|both chambers)\b", re.I)
# a reaction or an angle on the event, not the event: someone's comment, the markets, what it means for someone
EVENT_REACTION = re.compile(r"\b(says?|said|despite|reacts?|reaction|react|vindicat\w*|cartwheels|buoyed|cautious\w*|relief|hopes?|blames?|"
                            r"what (?:it|this|the \w+(?: \w+)?) (?:could )?means? for|could mean|means for|for Canad\w*|Canadians?|Quebecers|"
                            r"Albertans|stocks?|Dow|markets?|aluminum|tariffs?|ballroom|wealth)\b", re.I)
EVENT_NIGHT_OF = re.compile(r"\b(polls? (?:open|opens|close|closes|closing)|what to watch|how to (?:watch|follow)|Election Day|America votes|"
                            r"voters? (?:head|go|went|cast)|live (?:updates|results|blog)|tonight|as it happened|early results|"
                            r"too early to call|exit polls?)\b", re.I)
EVENT_DAY_TAG = {"U.S. midterm elections": "Election Day"}  # the tag over the headline (default: "Today")
EVENT_WHOLE = re.compile(r"\b(Election Day|America votes|Americans (?:vote|head to|go to|cast)|voters (?:head|go) to|polls? (?:open|close|closing)|"
                         r"control (?:of|for) (?:Congress|the House|the Senate)|midterm (?:results|elections?)|election results|budget day|tables? (?:the )?budget|"
                         r"what to watch|live updates|results)\b", re.I)
EVENT_DAY_US = re.compile(r"\bU\.?S\.?\b|American|midterm|Congress|White House", re.I)  # a U.S. event: it gets the U.S. election treatment


# ===== ELECTION NIGHT, FOUND BY ITSELF (Hannah, Mon Dec 7, 2026, the night of six federal byelections, when "Canada
# Car Dealers Urge Tougher Rules on Sales of Chinese EV Brands" led the page while CTV, CP24, the Star, the National Post
# and BNN all led with the byelections: "The top story should be the federal by elections tonight, especially since it's
# such a big Canadian story ... can we fix the code so this doesn't happen again").
# Why it missed: an event day only came from BIG_EVENTS, a list written by hand, and nobody had added Dec. 7. The
# coverage itself never clustered into one story (six ridings, six sets of headlines), the same way the midterms didn't.
# Now a Canadian vote TODAY is an event day without anyone naming it: when, on the day (Eastern), at least
# ELECTION_MIN_FRONTS Canadian front pages lead with it, or ELECTION_MIN_OUTLETS Canadian newsrooms report that voters
# are at the polls / the results are in, the vote becomes an event day (event_day_stories): the top story, Breaking,
# with every newsroom's report, live coverage and projections, through the night into the morning after.
#   - Federal or provincial, general election or byelection. Never a municipal race, a strike vote or a party vote.
#   - Its name says what it is: "Federal byelections", "Federal election", "Ontario election", "Quebec byelection".
#   - An event already in BIG_EVENTS for the day wins; this never makes a second one.
#   - Results: "Liberals hold Scarborough North", "Conservatives win byelection" are results (EVENT_RESULT_CA), so the
#     morning after leads with the outcome, and a network's call (CBC News projects ...) leads as Breaking on the night.
ELECTION_MIN_FRONTS, ELECTION_MIN_OUTLETS = 2, 3
ELECTION_UNTIL = 12          # an election night stays a top story until noon the day after (the morning after from 5 a.m.)
CA_PROVINCES = (r"Ontario|Quebec|Québec|Alberta|British Columbia|B\.C\.|Manitoba|Saskatchewan|Nova Scotia|New Brunswick|"
                r"Prince Edward Island|P\.E\.I\.|Newfoundland and Labrador|Newfoundland|Yukon|Northwest Territories|Nunavut")
ELECTION_KIND = re.compile(r"\b(by-?elections?|(?:federal|provincial|general|snap) elections?|elections?|Election (?:Day|Night)|"
                           r"(?:voters?|Canadians|Ontarians|Quebecers|Albertans)\s+(?:head|go|went|are going|vote|voting|cast)|polls? (?:open|opened|close|closed|closing))\b", re.I)
ELECTION_TODAY = re.compile(r"\b(today|tonight|head(?:s|ing)? to (?:the )?polls|go(?:es|ing)? to the polls|send(?:s)? voters|polls? (?:open|opened|close|closed|closing)|"
                            r"voters? (?:head|go|went|cast|are voting)|vote (?:in|today)|cast(?:ing)? ballots|live(?: updates| results| coverage| blog)?|"
                            r"results?|Election (?:Day|Night)|elected|wins?|won(?!['’]t)|holds?|held|keeps?|kept|flips?|flipped|takes?|took|steals?|captures?|"
                            r"concedes?|projects?|projected|victory|defeat|too close to call)\b", re.I)
# Hannah, Fri Dec 11, 2026: "Conservative MP Michael Kram won't seek re-election" became a federal ELECTION DAY and
# took over the whole top of the page (Stellantis and Netanyahu's ouster pushed off): "won't" read as "won", and
# "re-election" as a vote today. An MP not running, a re-election bid or "the next election" is never a vote today.
ELECTION_NOT = re.compile(r"\b(re-?elections?|seek(?:s|ing)? (?:a |another )?(?:re-?election|term)|(?:not|won['’]t|will not|isn['’]t|doesn['’]t) (?:run|seek|be running|stand|re-?offer)|"
                          r"next (?:federal |provincial |general )?election|retir(?:e|es|ed|ing|ement)|stepping down|step down|"
                          r"mayor\w*|municipal|council(?:lor)?s?|school (?:board|trustee)|ward|strike vote|ratification|leadership (?:race|vote|review)|"
                          r"nomination|union|student|referendum on|primary|primaries|U\.?S\.?|American|Congress|Senate|midterms?|"
                          r"call(?:s|ed)? (?:a |six |five |four |three |two |\d+ )?(?:federal |provincial |snap )?(?:by-?)?elections?|will be held|set for|scheduled for)\b", re.I)
ELECTION_FEDERAL = re.compile(r"\b(federal|Elections Canada|House of Commons|Commons|MPs?|Carney|Poilievre|Ottawa|Parliament)\b", re.I)
ELECTION_PROVINCE = re.compile(r"\b(" + CA_PROVINCES + r")\b|\bprovincial\b|Queen['’]s Park|National Assembly|MPPs?|MNAs?|MLAs?", re.I)
EVENT_RESULT_CA = re.compile(r"\b(?:Liberals?|Conservatives?|Tories|Tory|NDP|New Democrats?|Bloc(?: Québécois)?|Greens?|PQ|Parti Québécois|CAQ|UCP|"
                             r"Progressive Conservatives?|PCs?)\b.{0,70}\b(?:win|wins|won|hold|holds|held|keep|keeps|kept|retain|retains|retained|take|takes|took|"
                             r"flip|flips|flipped|steal|steals|stole|sweep|sweeps|swept|capture|captures|captured|lose|loses|lost|gain|gains|gained)\b"
                             r".{0,60}\b(?:by-?elections?|seats?|ridings?|majority|minority|government|stronghold)\b|"
                             r"\b(?:wins?|won|holds?|held|takes?|took|flips?|flipped|captures?|captured)\b.{0,50}\bby-?elections?\b|"
                             r"\bby-?election (?:results|win|wins|victory|loss|upset)\b|\belected (?:MP|MPP|MNA|MLA)\b", re.I)
EVENT_RESULT = re.compile(EVENT_RESULT.pattern + "|" + EVENT_RESULT_CA.pattern, re.I)
EVENT_RESULT_STATED = re.compile(EVENT_RESULT_STATED.pattern + "|" + EVENT_RESULT_CA.pattern, re.I)
EVENT_WHOLE = re.compile(EVENT_WHOLE.pattern + r"|\b(?:federal |provincial )?by-?elections\b|\b(?:six|five|four|three|two|\d) (?:federal |provincial )?by-?elections?\b|"
                         r"\b(?:voters|Canadians) (?:head|go) to (?:the )?polls\b|\belection night\b", re.I)
DETECTED_EVENTS = []  # this run's election days found in the news (set by run(), used with BIG_EVENTS)


def all_events():
    """BIG_EVENTS, then the election days found in the news this run."""
    return list(BIG_EVENTS) + [e for e in DETECTED_EVENTS if e[0] not in {b[0] for b in BIG_EVENTS}]


def is_election(name):
    return bool(re.search(r"election|vote|referendum", name or "", re.I))


def event_until(name):
    """Hours into the next day an event stays a top story: as set in EVENT_DAY_UNTIL, else ELECTION_UNTIL for any
    election (results come in after midnight), else 0 (midnight)."""
    return EVENT_DAY_UNTIL.get(name, ELECTION_UNTIL if is_election(name) else 0)


def event_day_tag(name, loc):
    """The tag over the headline on the day: EVENT_DAY_TAG, else "Election night" from 6 p.m. Eastern on an election
    day ("Voting today" before), else "Today"."""
    if name in EVENT_DAY_TAG:
        return EVENT_DAY_TAG[name]
    if is_election(name):
        return "Election night" if loc.hour >= 18 or loc.hour < 5 else "Voting today"
    return "Today"


def election_days(items, fronts, now):
    """Canadian votes happening today, found in the news (ELECTION NIGHT, FOUND BY ITSELF above): BIG_EVENTS-style
    tuples (name, date, what, event test, place test). Empty when nothing qualifies."""
    import autoupdate as au
    from collections import Counter
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/Toronto")
    loc = now.astimezone(et)
    today = loc.date()
    weekday = loc.strftime("%A")
    month_day = re.compile(r"\b" + loc.strftime("%b") + r"[a-z]*\.?\s+" + str(loc.day) + r"\b", re.I)

    def today_vote(t):
        if not ELECTION_KIND.search(t) or ELECTION_NOT.search(t) and not month_day.search(t):
            return False
        if re.search(r"\bmayor|municipal|council|school board|U\.?S\.?\b|American|midterm", t, re.I):
            return False
        return bool(ELECTION_TODAY.search(t) or re.search(r"\b" + weekday + r"(?:['’]s)?\b", t) or month_day.search(t))

    hits = []  # (who, headline, on a front page?)
    fronts_ca = set()
    for f in fronts or []:
        if not f.get("ca"):
            continue
        for h in f["h"][:FRONT_TOP]:
            if today_vote(h):
                fronts_ca.add(f["o"])
                hits.append((f["o"], h, True))
                break
    outlets = set()
    for dt, outlet, title, link, _ in items:
        if dt.astimezone(et).date() != today or (now - dt).total_seconds() > 20 * 3600:
            continue
        o = au.clean_outlet(outlet)
        canadian = CAN_TIE.search(title) or ELECTION_FEDERAL.search(title) or ELECTION_PROVINCE.search(title) \
            or re.search(r"\.ca/|cbc\.ca|ctvnews|globalnews|thestar\.com|nationalpost|cp24|citynews", link)
        if canadian and today_vote(title) and not au.OPINION.search(title + " " + link):
            outlets.add(o)
            hits.append((o, title, False))
    if len(fronts_ca) < ELECTION_MIN_FRONTS and len(outlets | fronts_ca) < ELECTION_MIN_OUTLETS:
        return []
    # federal or provincial; general or by
    fed = sum(1 for _, h, _f in hits if ELECTION_FEDERAL.search(h))
    prov = Counter()
    for _, h, _f in hits:
        for m in re.finditer(r"\b(" + CA_PROVINCES + r")\b", h):
            prov[m.group(1).replace("Québec", "Quebec").replace("B.C.", "British Columbia").replace("P.E.I.", "Prince Edward Island")] += 1
    provincial = sum(1 for _, h, _f in hits if re.search(r"\bprovincial\b|Queen['’]s Park|National Assembly|MPPs?\b|MNAs?\b|MLAs?\b", h))
    by = sum(1 for _, h, _f in hits if re.search(r"\bby-?elections?\b", h, re.I))
    plural = sum(1 for _, h, _f in hits if re.search(r"\bby-?elections\b", h, re.I))
    kind = ("byelections" if plural else "byelection") if by * 2 >= len(hits) else "election"
    if fed >= max(1, provincial) or (not provincial and not prov):
        place, name = "federal", "Federal " + kind
        where = r"\b(federal|Canad\w*|Elections Canada|House of Commons|Commons|Carney|Poilievre|Ottawa|Liberals?|Conservatives?|Tor(?:y|ies)|NDP|"
        where += r"New Democrats?|Bloc|Greens?|MPs?|ridings?|" + CA_PROVINCES + r")\b"
        what = "Canadians vote in federal " + kind + "; results from Elections Canada as the polls close"
    else:
        pr = prov.most_common(1)[0][0] if prov else "Provincial"
        place, name = pr, pr + " " + kind
        where = r"\b(" + re.escape(pr) + r"|provincial|Queen['’]s Park|National Assembly|MPPs?|MNAs?|MLAs?|ridings?|premier|Liberals?|"
        where += r"Conservatives?|PCs?|NDP|Greens?|PQ|Parti Québécois|CAQ|UCP)\b"
        what = pr + " votes in " + ("a provincial " + kind if kind != "election" else "a provincial election")
    event = r"\b(" + ("by-?elections?" if kind != "election" else r"elections?|Election (?:Day|Night)|votes?|voters?|polls?|ballots?|majority|minority|government") + \
        r"|ridings?|elected|projects?|projected|concedes?|results?)\b"
    if any(e[1] == today.isoformat() and is_election(e[0]) and (place == "federal") == bool(re.search(r"federal", e[0], re.I)) for e in BIG_EVENTS):
        return []  # already named by hand
    print(f"election day found: {name} ({len(fronts_ca)} Canadian front pages: {', '.join(sorted(fronts_ca))}; {len(outlets)} newsrooms)")
    return [(name, today.isoformat(), what, event, where)]


# ===== WHAT EVERY OTHER NEWSROOM IS LEADING WITH (Hannah, Tue Nov 3, 2026: "it should also be looking at what the big
# story is across other websites. If I go across every other website, it's the top story. How can it not be for us?")
# Each run reads the top of the front pages below (the first FRONT_TOP headlines, in page order). A story at the top
# of FRONT_CONSENSUS front pages or more, FRONT_CONSENSUS_CA of them Canadian, is the top news: rule 0.5, right after
# an event day, ahead of anything else breaking. live/auto.json "fronts" records what each front page led with.
FRONT_PAGES = [  # (newsroom, front page, Canadian?)
    ("CBC News", "https://www.cbc.ca/news", True), ("CTV News", "https://www.ctvnews.ca/", True), ("Global News", "https://globalnews.ca/", True),
    ("Toronto Star", "https://www.thestar.com/", True), ("National Post", "https://nationalpost.com/", True), ("CityNews", "https://toronto.citynews.ca/", True),
    ("The Globe and Mail", "https://www.theglobeandmail.com/", True), ("CP24", "https://www.cp24.com/", True), ("BNN Bloomberg", "https://www.bnnbloomberg.ca/", True),
    ("CNN", "https://www.cnn.com/", False), ("NBC News", "https://www.nbcnews.com/", False), ("CBS News", "https://www.cbsnews.com/", False),
    ("ABC News", "https://abcnews.go.com/", False), ("The New York Times", "https://www.nytimes.com/", False), ("The Washington Post", "https://www.washingtonpost.com/", False),
    ("Politico", "https://www.politico.com/", False), ("BBC News", "https://www.bbc.com/news", False), ("The Guardian", "https://www.theguardian.com/international", False),
    ("NPR", "https://www.npr.org/", False), ("Fox News", "https://www.foxnews.com/", False),
]
FRONT_TOP = 6            # headlines read from the top of each front page
FRONT_CONSENSUS = 6      # front pages a story must lead (be in their top FRONT_TOP) ...
LEADS_CA_MIN = 3         # Canadian front pages the leading Canadian story needs for rule 1.5
FRONT_CONSENSUS_CA = 2   # ... with at least this many Canadian ones
FRONT_SKIP = re.compile(r"^(subscribe|sign in|log in|newsletters?|watch live|live tv|listen|podcasts?|games?|crossword|more|menu|search|"
                        r"skip to|advertisement|sponsored|opinion|sections?|top stories|latest|most (?:read|popular)|trending)\b", re.I)


def front_pages():
    """[{"o": newsroom, "ca": bool, "h": [the first FRONT_TOP headlines, in page order]}] for the front pages that loaded."""
    def one(f):
        o, url, ca = f
        x = curl(url) or ""
        if len(x) < 5000:
            return None
        x = re.sub(r"(?is)<(script|style|noscript|svg|nav|header|footer)\b.*?</\1>", " ", x)
        heads, links, seen = [], [], set()
        for m in re.finditer(r"(?is)<(h1|h2|h3)\b[^>]*>(.*?)</\1>", x):
            t = clean(re.sub(r"<[^>]+>", " ", m.group(2)))
            k = t.lower()
            if len(t) < 25 or len(t) > 220 or FRONT_SKIP.search(t) or k in seen:
                continue
            seen.add(k)
            heads.append(t)
            links.append(_front_link(x, m, url))
            if len(heads) >= FRONT_TOP:
                break
        return {"o": o, "ca": ca, "h": heads, "u": links} if heads else None
    with ThreadPoolExecutor(10) as ex:
        return [r for r in ex.map(one, FRONT_PAGES) if r]


def _front_link(x, m, base):
    """The article a front-page headline links to: a link inside the heading, or the link the heading sits in.
    "" when there is none (the headline is then used for counting only, never as a headline on Palindrome)."""
    from urllib.parse import urljoin
    inner = re.search(r"(?is)<a\b[^>]*\bhref=[\"']([^\"'#]+)", m.group(2))
    if not inner:
        before = x[max(0, m.start() - 1500):m.start()]
        a = before.rfind("<a ")
        if a >= 0 and "</a>" not in before[a:]:
            inner = re.search(r"(?is)\bhref=[\"']([^\"'#]+)", before[a:])
    if not inner:
        after = x[m.end():m.end() + 400]  # a card whose headline comes first and its link right after
        inner = re.match(r"(?is)\s*(?:</[^>]+>\s*)*<a\b[^>]*\bhref=[\"']([^\"'#]+)", after)
    if not inner:
        return ""
    u = urljoin(base, inner.group(1).strip())
    return u if u.startswith("http") and len(urlparse_path(u)) > 12 else ""  # an article, not a section front


def urlparse_path(u):
    from urllib.parse import urlparse
    return urlparse(u).path or ""


def _front_match(s, head):
    """Is this front-page headline about story s? An event day matches its event; otherwise two shared names or key
    words with the story's own headline and first reports."""
    import gap_check as gc
    if s.get("event_day"):
        ev = next((e for e in all_events() if e[0] == s["event_day"]), None)
        if ev and re.search(ev[3], head, re.I) and re.search(ev[4], head, re.I):
            return True
        return bool(s.get("event_us") and (US_ELECTION.search(head) or re.search(r"\bAmerica votes\b|\bvotes?\b|\bpolls\b|\bmidterm", head, re.I))
                    and US_TIE.search(head))
    mine = set()
    for t in [s.get("title") or ""] + [r["title"] for r in (s.get("reports") or [])[:4]]:
        mine |= {x for x in gc.names(t) | gc.keys(t) if x not in WEAK}
    theirs = {x for x in gc.names(head) | gc.keys(head) if x not in WEAK}
    shared = mine & theirs
    return len(shared) >= 2 and any(x in gc.names("The " + head) for x in shared)  # "The ": a name leading the headline counts


def front_count(s, fronts):
    """(front pages leading with story s, Canadian ones among them, their names)"""
    hit = [f for f in fronts or [] if any(_front_match(s, h) for h in f["h"])]
    return len(hit), sum(1 for f in hit if f["ca"]), [f["o"] for f in hit]


FRONTS = []  # this run's front pages (set by run())


# ===== PROJECTIONS (Hannah, Tue Nov 3, 2026, U.S. Election Night, as CNN projected the Democrats win the House:
# "When there are projections from different networks or websites, put them up on the page and site where they're
# from." Then: "those projections should always be breaking, quoting where they come from.")
# On an election day (any EVENT DAY election, American or Canadian), every run reads the networks' own pages and the
# feeds for race calls. Each call is kept exactly as the network worded it, with WHO is projecting it (CNN, NBC News,
# The Associated Press, Fox News, Decision Desk HQ ...), a link straight to the call, and when we first saw it.
#   - A projection is always Breaking: the newest big call (control of the House, Senate or a government first, then a
#     Senate seat or governor, then the rest) becomes the election story's headline, quoted and credited:
#     "Democrats will win control of the House, CNN projects", tagged "Breaking · CNN projection".
#   - Every call goes in "Projections: who is calling what" on the story, one line per network per race, so readers
#     see when CNN has called something that NBC or the AP has not yet.
#   - A call with no network named in it ("Andrews projected to win") is credited to the newsroom that published it
#     ("projected, reports The Hill"), never to a network that did not make it.
#   - live/auto.json "projections" keeps every call for PROJ_KEEP_HOURS.
PROJ_KEEP_HOURS = 24
PROJ_BREAKING_HOURS = 3   # a call leads the election story as Breaking this long after we first see it
PROJ_PAGES = [  # (network, page): their home and election pages, where the calls go up first
    ("CNN", "https://www.cnn.com/"), ("CNN", "https://www.cnn.com/politics"), ("NBC News", "https://www.nbcnews.com/"),
    ("NBC News", "https://www.nbcnews.com/politics"), ("CBS News", "https://www.cbsnews.com/"), ("ABC News", "https://abcnews.go.com/"),
    ("Fox News", "https://www.foxnews.com/"), ("Fox News", "https://www.foxnews.com/politics"), ("The Associated Press", "https://apnews.com/"),
    ("The New York Times", "https://www.nytimes.com/"), ("The Washington Post", "https://www.washingtonpost.com/"),
    ("MS NOW", "https://www.ms.now/"), ("CNBC", "https://www.cnbc.com/politics/"), ("NPR", "https://www.npr.org/"),
    ("Decision Desk HQ", "https://decisiondeskhq.com/"), ("Politico", "https://www.politico.com/"), ("The Hill", "https://thehill.com/"),
    ("CBC News", "https://www.cbc.ca/news"), ("CTV News", "https://www.ctvnews.ca/"), ("Global News", "https://globalnews.ca/"),
]
PROJ_NETS = (r"CNN(?:['’]s Decision Desk)?|NBC News|NBC|CBS News|CBS|ABC News|ABC|Fox News(?: Decision Desk)?|Fox|"
             r"The Associated Press|Associated Press|AP|Decision Desk HQ|DDHQ|MS NOW|MSNBC|CNBC|The New York Times|"
             r"The Washington Post|NPR|Edison Research|CBC News|CBC|CTV News|CTV|Global News|Radio-Canada|CityNews|CP24|"
             r"The Canadian Press|Canadian Press|Toronto Star|La Presse|TVA Nouvelles|TVA")
PROJ_VERB = r"(?:projects|projected|has projected|calls|has called|declares|race call)"
PROJ_AFTER = re.compile(r"^(?P<call>.{12,220}?)[,;:—–-]?\s+(?:according to\s+)?(?P<net>" + PROJ_NETS + r")\s+" + PROJ_VERB + r"\.?$", re.I)
PROJ_BEFORE = re.compile(r"^(?P<net>" + PROJ_NETS + r")\s+(?:projects|projection|calls|declares)\s*[:,—–-]?\s*(?:that\s+)?(?P<call>.{12,220})$", re.I)
PROJ_PLAIN = re.compile(r"\b(projected (?:to win|winner|to flip|to hold|to keep|to retain)|is projected|are projected|wins? control|"
                        # a result in plain words (Hannah, Nov 3, 2026: "Susan Collins has survived")
                        r"survives?|holds? (?:on|off)|re-?elected|wins? (?:a )?(?:second|third|fourth|fifth|sixth|seventh|new) term|"
                        r"wins? .{0,40}?(?:Senate|House|governor['’]?s?|gubernatorial) (?:race|seat|election|contest)|defeats .{3,40}? (?:in|for) .{0,30}?(?:Senate|House|governor)|"
                        r"will (?:win|keep|retain|hold|flip) (?:control|the (?:House|Senate|seat))|flips?\b.*\b(?:seat|House|Senate)|"
                        r"(?:Liberal|Conservative|NDP|Bloc) (?:majority|minority) government)\b|" + EVENT_RESULT_CA.pattern, re.I)
PROJ_SKIP = re.compile(r"\b(forecast|odds|poll(?:s|ing)?|could|might|may|would|if |what if|how |why |prediction|predicts|on (?:the )?brink|"
                       r"hopes?|on track|push(?:es)? for|pushing|leads?|leading|ahead in|react|reacts|ask |here['’]s|what keeps|bid to|aims?|seeks?|"
                       r"battle|fight|eyes|expects?|expected|likely|one day out|day before|watch:|explainer|analysis|opinion|"
                       r"projects? \$|projects? (?:billion|million)|infrastructure|housing projects?)", re.I)
PROJ_WINNER = re.compile(r"\b(elected|re-?elected|wins?|won|projected to|will (?:win|keep|hold|retain|take|form)|holds?|held|keeps?|kept|"
                         r"retains?|retained|takes?|took|flips?|flipped|captures?|captured|sweeps?|swept|defeats?|defeated|survives?|"
                         r"steals?|stole|gains?|gained|loses|lost|majority|minority)\b", re.I)
# A Canadian riding's name in a call: the Capitalized words (joined by hyphens or dashes) after "elected in", "wins",
# "hold on to", "keep" ... so every network's call on Scarborough North sits on one line, under "Scarborough North".
RIDING_IN = re.compile(r"\b(?:elected|re-?elected|wins?|won|win the (?:by-?election|seat|riding) in|by-?election in|riding of|seat (?:of|in)|"
                       r"hold(?:s|ing)?(?: on)?(?: to)?|keeps?|keep|retains?|takes?|flips?|captures?|steals?)\s+(?:in\s+|the\s+)?"
                       r"((?:[A-Z][\w'’.]+)(?:(?:\s*[-–—]\s*|\s+)(?:[A-Z][\w'’.]+|la|le|les|de|du|des))*)")
RIDING_STOP = {"The", "Liberal", "Liberals", "Conservative", "Conservatives", "NDP", "Bloc", "Green", "Greens", "CBC", "CTV", "News", "Monday",
               "Tuesday", "Ontario", "Quebec", "Québec", "Saskatchewan", "Canada", "Ottawa", "Parliament"}


def proj_ridings(call):
    """The ridings a Canadian byelection call names, in order: ["Yorkton-Melville", "Scarborough North"]."""
    out = []
    for m in RIDING_IN.finditer(call):
        r = re.sub(r"\s*[-–—]\s*", "-", m.group(1)).strip(" .,'’")  # one spelling, so CBC's and CTV's calls share a line
        r = re.sub(r"(?:'s|’s)$", "", r)
        if r and r.split("–")[0].split()[0] not in RIDING_STOP and r not in out:
            out.append(r)
    return out


NET_NAME = {"cnn": "CNN", "cnn's decision desk": "CNN", "cnn’s decision desk": "CNN", "nbc": "NBC News", "cbs": "CBS News", "abc": "ABC News",
            "fox": "Fox News", "fox news decision desk": "Fox News", "ap": "The Associated Press", "associated press": "The Associated Press",
            "ddhq": "Decision Desk HQ", "msnbc": "MS NOW", "cbc": "CBC News", "ctv": "CTV News"}


def _net(n):
    k = n.strip().lower()
    return NET_NAME.get(k) or next((x for x in [n.strip()] if x), "")


def parse_projection(text, outlet):
    """{"call", "net", "named"} when a headline is a race call, else None. The call is the network's own words."""
    t = clean(text).strip(" .")
    if len(t) < 20 or len(t) > 240 or PROJ_SKIP.search(t):
        return None
    m = PROJ_AFTER.match(t)
    if m:
        return {"call": t, "net": _net(m.group("net")), "named": True}
    m = PROJ_BEFORE.match(t)
    if m:
        return {"call": t, "net": _net(m.group("net")), "named": True}
    if PROJ_PLAIN.search(t) and (US_ELECTION.search(t) or re.search(r"\b(House|Senate|governor|seats?|ridings?|by-?elections?|majority|minority|government)\b", t, re.I)):
        # A CALL SAYS WHO WON (Hannah, Mon Dec 7, 2026, byelection night: "It says in the projections who's calling
        # what, but I don't see any calls"): CBC's "Federal byelection results" page was listed as a call. A headline
        # with no winner in it (results, live results, results map) is never a projection.
        if not PROJ_WINNER.search(t):
            return None
        return {"call": t, "net": outlet, "named": False}
    return None


def proj_race(call):
    """Which race a call is about, so each network's call on it sits on one line: chamber control first."""
    c = call.lower()
    # one state's seat is one race, never control of a chamber ("Bonck wins House election for Hunt's Texas seat",
    # Wed Nov 4, 2026, sat under "Control of the House"), unless the call itself says control or majority
    one_seat = bool(US_STATE.search(call)) and re.search(r"\bseat\b|district", c) and not re.search(r"control|majority|both chambers", c)
    win = r"(?:win|wins|won|keep|keeps|kept|hold|holds|held|retain|retains|take|takes|took|flip|flips|flipped)\s+(?:back\s+)?"
    for k, rx in (("Control of the House", win + r"(?:control of (?:the )?(?:u\.s\. )?house|(?:the )?house(?: majority)?\b(?! seats?| districts?| races?| elections?| primar| special| ?\d))"),  # "flips House seat" is one race, not control
                  ("Control of the Senate", win + r"(?:control of (?:the )?(?:u\.s\. )?senate|(?:the )?senate(?: majority)?\b(?! seats?| races?| elections?| primar| special))"),
                  ("Control of Congress", win + r"control of congress"),
                  ("The next government", r"(?:majority|minority) government|will form (?:the )?government")):
        if not one_seat and re.search(rx, c):
            return k
    if not US_STATE.search(call) and re.search(r"by-?elections?|ridings?|elected in|CBC|CTV|Global News|Liberal|Conservative|NDP|Bloc", call, re.I):
        rd = proj_ridings(call)
        if rd:
            return " and ".join(rd)  # a summary naming two ridings ("hold on to Yorkton-Melville ... keep Scarborough North") is its own line
    st = US_STATE.search(call)
    office = re.search(r"\b(Senate|House|governor|gubernatorial|mayor|attorney general|Sen(?=\.)|Gov(?=\.))\b", call, re.I)
    dist = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[- ]district\b|\bdistrict (\d{1,2})\b", call, re.I)
    if st and office:
        o = office.group(1).title().replace("Gubernatorial", "Governor").replace("Senate", "Sen").replace("Sen", "Senate").replace("Gov", "Governor").replace("Governorernor", "Governor")
        return st.group(1) + " · " + o + (" district " + (dist.group(1) or dist.group(2)) if dist and o == "House" else "")
    import gap_check as gc
    nets = {x.lower() for x in re.findall(r"[A-Za-z]+", PROJ_NETS)} | {"decision", "desk", "projects", "projected"}
    nm = sorted(n for n in gc.names(call) if n not in WEAK and n not in PARTY and n not in ANGLE_LABELS and len(n) > 2 and n.strip("’'s") not in nets)
    return " ".join(nm[:3]).title() or call[:60]  # no state named: the people and places in the call


US_STATE = re.compile(r"\b(Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|"
                      r"Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|"
                      r"Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|"
                      r"Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington state|"
                      r"West Virginia|Wisconsin|Wyoming)\b")


def proj_weight(race, call):
    """Biggest call first: chamber control or a government, then a Senate seat or governor, then the rest."""
    if race.startswith("Control of") or race == "The next government":
        return 3
    if re.search(r"\b(Senate|governor|gubernatorial|by-?elections?|ridings?)\b", call, re.I) or (proj_ridings(call) and race in (" and ".join(proj_ridings(call)),)):
        return 2  # a Canadian byelection: every seat is the story
    return 1


def projections(items, now, prev, live_pages=None):
    """Every race call on the networks' pages and in the feeds: [{race, call, net, named, via, url, seen, iso, w}],
    newest first, one per network per race. `prev` = last run's list, so a call keeps the time we first saw it.
    `live_pages` = [(network, url)]: the election's own live results pages and live blogs. That is where a Canadian
    network posts each riding call first ("Liberal candidate James Li elected in Scarborough North, CBC News
    projects", on CBC's byelection live story, Mon Dec 7, 2026), long before it reaches a home page or a feed;
    each call found there links to that live page."""
    import autoupdate as au
    old = {(p_["net"], p_["race"]): p_ for p_ in prev or []}
    found = {}

    def add(call, net, named, via, url, when):
        race = proj_race(call)
        k = (net, race)
        o = old.get(k)
        seen = o["seen"] if o and o.get("call") == call else (when or now).isoformat()
        cur = found.get(k)
        if cur and cur["seen"] >= seen:
            return
        found[k] = {"race": race, "call": call, "net": net, "named": named, "via": via if via != net else "", "url": url,
                    "seen": seen, "t": w.eastern(datetime.fromisoformat(seen)), "w": proj_weight(race, call)}

    def page(p_):
        net, url = p_[0], p_[1]
        on_live = len(p_) > 2 and p_[2]  # a live page: every call on it links to the live page itself
        x = curl(url) or ""
        if len(x) < 3000:
            return []
        out = []
        body = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", x)
        for m in re.finditer(r">([^<>]{20,240})<", body):
            txt = clean(m.group(1))
            pr = parse_projection(txt, net)
            if not pr:
                continue
            hrefs = [] if on_live else re.findall(r'href="([^"#]+(?:#[^"]*)?)"', body[max(0, m.start() - 4000):m.start()])
            link = _h.unescape(hrefs[-1]) if hrefs else url
            if link.startswith("//"):
                link = "https:" + link
            elif link.startswith("/"):
                link = re.match(r"https?://[^/]+", url).group(0) + link
            if not link.startswith("http"):
                continue
            out.append((pr, net, link))
        return out

    with ThreadPoolExecutor(10) as ex:
        for res_ in ex.map(page, list(PROJ_PAGES) + [(n_, u_, True) for n_, u_ in live_pages or []]):
            for pr, via, link in res_:
                add(pr["call"], pr["net"], pr["named"], via, link, None)
    for dt, outlet, title, link, _ in items:  # the feeds: a call reported by another newsroom keeps who made it
        if (now - dt).total_seconds() > PROJ_KEEP_HOURS * 3600:
            continue
        o_ = au.clean_outlet(outlet)
        pr = parse_projection(title, o_)
        if pr:
            add(pr["call"], pr["net"], pr["named"], o_, link, dt)
    for k, o in old.items():  # calls from earlier runs stay up for PROJ_KEEP_HOURS
        if k not in found and (now - datetime.fromisoformat(o["seen"])).total_seconds() < PROJ_KEEP_HOURS * 3600 \
                and parse_projection(o.get("call", ""), o.get("net", "")):  # an old entry that is not a call (a "results" page) goes
            o = dict(o, race=proj_race(o["call"]))  # grouped by today's rules (each riding on its own line)
            o["w"] = proj_weight(o["race"], o["call"])
            found[(o["net"], o["race"])] = o
    return sorted(found.values(), key=lambda p_: p_["seen"], reverse=True)


CA_VOTE = re.compile(r"\b(Liberals?|Conservatives?|Tory|Tories|NDP|New Democrats?|Bloc|Greens?|PPC|ridings?|by-?elections?|"
                     r"House of Commons|MPs?|Carney|Poilievre|Singh|Blanchet)\b", re.I)
US_VOTE = re.compile(r"\b(Democrats?|Republicans?|GOP|Senate|House|Congress|governor['’]?s?|gubernatorial|midterms?|Trump)\b", re.I)


def proj_on_story(p_, story):
    """Is this call about THIS story's election? (Hannah, Tue Dec 8, 2026, the morning after the federal byelections:
    "In the results, who called what, there's a story about the German Chancellor by Fox News. That doesn't fit in the
    Canadian story.") Fox's home page carried "Anti-immigration conservative party wins German state governor race in
    rebuke to chancellor", which reads like a race call, and every call found on any page went on every election story.
    A call now joins a story only when it is about that story's own vote:
      - a Canadian election: the event's own words (its match pattern: byelection, the ridings), a Canadian place or
        name (CAN_TIE, CANADA_PLACE), or a Canadian party, riding or the Commons; never a call that names another
        country (FOREIGN_SUBJECT) or an American state with no Canadian tie. A shared word like "conservative" is not
        enough on its own: the German call is out because it is German and has no Canadian tie.
      - an American election: a U.S. state, a chamber or party, or control of Congress; never another country's vote."""
    c = p_.get("call", "") + " " + (p_.get("race") or "")
    rx = None
    try:
        rx = re.compile(story["match"][0], re.I) if story.get("match") else None
    except re.error:
        rx = None
    ca = bool((rx and rx.search(c)) or CAN_TIE.search(c) or CANADA_PLACE.search(c))
    if story.get("event_us"):
        if ca and not US_STATE.search(c):
            return False
        if FOREIGN_SUBJECT.search(c) and not US_STATE.search(c):
            return False
        return bool(US_STATE.search(c) or US_VOTE.search(c) or (p_.get("race") or "").startswith("Control of"))
    if ca:
        return True  # a Canadian place, name or the event's own words
    if FOREIGN_SUBJECT.search(c) or US_STATE.search(c) or US_VOTE.search(c) and not CA_VOTE.search(c):
        return False
    return bool(CA_VOTE.search(c)) and not re.search(r"\bparty wins .{0,40}\b(state|governor|chancellor|president)\b", c, re.I)


def lead_with_projection(story, calls, now):
    """A projection is always Breaking: the newest of the biggest calls in the last PROJ_BREAKING_HOURS becomes the
    election story's headline, in the network's own words and credited to it. Only calls on the story's own election
    go on it (proj_on_story)."""
    calls = [p_ for p_ in calls if proj_on_story(p_, story)]
    story["projections"] = calls[:40]
    fresh = [p_ for p_ in calls if p_.get("named") and (now - datetime.fromisoformat(p_["seen"])).total_seconds() < PROJ_BREAKING_HOURS * 3600]
    if story.get("aftermath"):  # THE MORNING AFTER: only a new call on control of a chamber or a government leads again
        # ... and only a race first called this morning: last night's House call, reworded in a new report, is not news
        first_seen = {}
        for p_ in calls:
            t_ = datetime.fromisoformat(p_["seen"])
            first_seen[p_["race"]] = min(first_seen.get(p_["race"], t_), t_)
        since = datetime.fromisoformat(story["after_since"]) if story.get("after_since") else now
        fresh = [p_ for p_ in fresh if p_["w"] >= 3 and first_seen[p_["race"]] >= since]
        if fresh:
            story.pop("aftermath", None)  # Breaking again: it may stand alone, as on the night
    if not fresh:
        return story
    top = max(fresh, key=lambda p_: (p_["w"], p_["seen"]))
    # the line under it: who else has made the same call, by name (never the old "polls are closing" summary)
    same = [p_["net"] for p_ in calls if p_["race"] == top["race"] and p_["net"] != top["net"]]
    others = ", ".join(same[:-1]) + (" and " if len(same) > 1 else "") + same[-1] if same else ""
    story["summary"] = (others + (" also report" if len(same) > 1 else " also reports") + " it. " if others else "No other network had made this call when we checked. ") \
        + f"{len(calls)} race calls from {len({p_['net'] for p_ in calls})} newsrooms are listed below, each in the network's own words."
    story.update({"title": top["call"], "url": top["url"], "outlet": top["net"], "t": top["t"], "iso": top["seen"],
                  "tag": "Breaking", "event_tag": "Breaking · " + top["net"] + " projection", "proj_lead": top})
    return story


def morning_headline(rows, ra, rb, since):
    """THE MORNING AFTER: the report that tells the whole result, the headline the newsrooms are leading with this
    morning. rows: (dt, outlet, title, url), the Globe already last. None when no report tells the result yet."""
    import autoupdate as au
    stop = WEAK | {"about", "after", "what", "with", "from", "that", "this", "their", "will", "says", "over", "into"}
    words = lambda t: {x for x in re.findall(r"[a-z][a-z'’]+", t.lower()) if len(x) > 3 and x not in stop}
    # what the front pages lead with about the event (their top headlines that match it)
    leads = [h for f in FRONTS or [] for h in f["h"][:3] if ra.search(h) or EVENT_RESULT.search(h)]
    # THE RESULT ITSELF LEADS (Hannah, Wed Nov 4, 2026, the afternoon after the midterms: "it doesnt look like a site
    # with all the latest news on the biggest story in the globe"). The page led with "Canada's focus 'hasn't changed'
    # despite U.S. midterm blue wave, minister says" while CBS, the Guardian and the Star led with "Democrats take
    # control of Congress". A reaction (someone says, despite, vindicates, reacts) belongs in the Canadian angle box,
    # never as the headline of the event. The front pages' own lead headlines that state the result are candidates
    # too, linked to their article, so the headline is what the big newsrooms are leading with.
    fr = []
    for f in FRONTS or []:
        for i, h in enumerate(f["h"][:3]):
            u = (f.get("u") or [""] * 9)[i] if i < len(f.get("u") or []) else ""
            if u and EVENT_RESULT_STATED.search(h) and not EVENT_REACTION.search(h) and "theglobeandmail.com" not in u:
                h = re.sub(r"^(?:Full report|Live|Analysis|Exclusive|Breaking|Updated?)\s+(?=[A-Z])", "", h)  # a kicker read into the headline
                try:  # the time the newsroom gives the article; none given, not used (the code never guesses a time)
                    dt_ = datetime.fromisoformat((page_info(u) or {}).get("time", "").replace("Z", "+00:00"))
                    dt_ = dt_ if dt_.tzinfo else None
                except Exception:
                    dt_ = None
                if dt_ and dt_ <= datetime.now(timezone.utc) + timedelta(minutes=10):
                    fr.append((dt_, f["o"], h, u, "front"))
    best, best_score = None, 0
    for r in list(rows[:60]) + fr:
        dt, title = r[0], r[2]
        sc = 0
        if EVENT_RESULT_STATED.search(title):
            sc += 5  # it says who won what: "Democrats take control of Congress"
        if EVENT_REACTION.search(title):
            sc -= 6  # a reaction or an angle, not the result
        if len(r) > 4 and r[4] == "front":
            sc += 3  # a big newsroom's front-page lead right now
        if EVENT_RESULT.search(title):
            sc += 4
        if EVENT_NIGHT_OF.search(title):
            sc -= 5  # last night's coverage
        if US_STATE.search(title) and not re.search(r"control|Congress|both chambers|majority|wave|sweep", title, re.I):
            sc -= 3  # one race
        if EVENT_SIDE.search(title):
            sc -= 3  # a side angle (the markets, one person's role), not the result itself
        mine = words(title)
        sc += min(6, 2 * sum(1 for h in leads if len(mine & words(h)) >= 2))  # what the front pages are leading with
        sc += min(2, sum(1 for x in rows if x is not r and x[2].strip().lower() == title.strip().lower()))  # run by several newsrooms
        if dt >= since - timedelta(hours=3):
            sc += 2  # written for the morning
        if CAN_TIE.search(au.clean_outlet(r[1])) or re.search(r"\.ca/|cbc\.ca|ctvnews|globalnews|thestar\.com|nationalpost", r[3]):
            sc += 1  # Canada first
        if paywalled(r[3]):
            sc -= 2  # a subscription page never first
        if sc > best_score:
            best, best_score = r, sc
    return best[:4] if best and best_score >= 5 else None


def event_day_stories(bigweek, items, now, imgdir, prev):
    import autoupdate as au
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/Toronto")
    loc = now.astimezone(et)
    out = []
    for name, d, what, a, b in all_events():  # named by hand, or an election day found in the news (election_days)
        day = datetime.strptime(d, "%Y-%m-%d").date()
        start = datetime(day.year, day.month, day.day, EVENT_DAY_FROM, tzinfo=et)
        end = datetime(day.year, day.month, day.day, tzinfo=et) + timedelta(days=1, hours=event_until(name))
        if not (start <= loc < end):
            continue
        ra, rb = re.compile(a, re.I), re.compile(b, re.I)
        card = next((c for c in bigweek or [] if c.get("name") == name), {}) or {}
        # every report on the event in the last 24 hours, from the feeds (newest first), one per newsroom
        rows, seen = [], set()
        for dt, outlet, title, link, _ in sorted(items, key=lambda x: x[0], reverse=True):
            if (now - dt).total_seconds() > 24 * 3600 or not (ra.search(title) and rb.search(title)):
                continue
            o = au.clean_outlet(outlet)
            if (o in seen or au.OPINION.search(title + " " + link) or SPORT.search(title + " " + link) or VIDEO.search(link)
                    or ("theglobeandmail.com" not in link and not au.ok_item(outlet, link))):
                continue
            seen.add(o)
            rows.append((dt, outlet, title, link))
        # the card's reports (searched coverage, the Canadian angle) join them
        for r in card.get("reports") or []:
            try:
                dt = datetime.fromisoformat(r["iso"])
            except Exception:
                continue
            o = au.clean_outlet(r["outlet"].replace(" (subscribers)", ""))
            if o in seen or (now - dt).total_seconds() > 36 * 3600:
                continue
            seen.add(o)
            rows.append((dt, r["outlet"], r["title"], r["url"]))
        if not rows:
            continue
        rows.sort(key=lambda r: r[0], reverse=True)
        free = [r for r in rows if not paywalled(r[3])] or rows  # a subscription page never first (Hannah's rule)
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(lambda r: page_info(r[3]), free[:8]))
        # the headline: the newest report about the event AS A WHOLE (Americans vote, control of Congress), not one race
        # in it ("DOJ ramps up probe of Alaska Senate race" led on the first run); a narrower report only if none
        whole = [r for r in free if EVENT_WHOLE.search(r[2])]
        free = whole + [r for r in free if r not in whole]
        lead, info = free[0], {}
        for r in free[:6]:  # the newest such report with its own summary is the headline
            pi = page_info(r[3]) or {}
            if len(pi.get("desc", "")) >= 40:
                lead, info = r, pi
                break
        # THE MORNING AFTER: the headline from the event, not the last race called overnight
        after_since = datetime(day.year, day.month, day.day, MORNING_AFTER_HOUR, tzinfo=et) + timedelta(days=1)
        aftermath = loc >= after_since
        after_found = False
        if aftermath:
            best = morning_headline(free, ra, rb, after_since)
            if best:
                lead, after_found = best, True
                info = page_info(lead[3]) or {}
        key = "event-" + re.sub(r"\W+", "-", name.lower()).strip("-") + "-" + d
        STORY_MATCH[key] = (ra, rb)  # the event matches only by its own two-part test (ONE STORY, ITS OWN SUBJECT)
        old = next((s for s in prev if s.get("key") == key), None)
        # A FRESH PICTURE ON A BREAKING STORY: a new photo from the newest reports every PHOTO_ROTATE_MINUTES
        photo, photo_seen = pick_photo(key, [lead] + [x for x in free if x is not lead], old, imgdir, now, info)
        photos = pick_reel(key, [lead] + [x for x in free if x is not lead], photo, imgdir, info)
        # the main photo is the reel's first: the headline's own picture (EVERY PHOTO MATCHES THE HEADLINE, Nov 4, 2026)
        if photos:
            photo = dict(photos[0], since=(photo or {}).get("since") if (photo or {}).get("src") == photos[0]["src"] else datetime.now(timezone.utc).isoformat())
        # the reports: the newest first, then the Canadian angle (Canadian reports on the event), then the rest
        can = [r for r in rows if CAN_TIE.search(r[2]) and r is not lead]
        rest = [r for r in rows if r is not lead and r not in can]
        ordered = [lead] + rest[:5] + can[:5] + rest[5:9]
        ordered = ordered[:1] + free_first(ordered[1:])
        first = min(rows)
        if aftermath:  # the first to report the result, not an overnight markets story that named the event
            told = [r for r in rows if (EVENT_RESULT_STATED.search(r[2]) or EVENT_RESULT.search(r[2])) and not EVENT_SIDE.search(r[2])
                    and not EVENT_REACTION.search(r[2])
                    and not (US_STATE.search(r[2]) and not re.search(r"control|Congress|both chambers|majority|wave|sweep", r[2], re.I))]  # not one race
            first = min(told) if told else first
        desc = lambda u: ((INFO_CACHE.get(u) or {}).get("desc") or "")[:300]
        official = [{"t": x.get("t") or "", "primary": True, "outlet": x.get("who", ""), "title": x.get("title", ""), "url": x.get("url", ""),
                     "desc": "", "wire": "", "by": [], "copies": []} for x in card.get("official") or []]
        tag = EVENT_AFTER_TAG.get(name, "Results" if is_election(name) else "The day after") if aftermath else event_day_tag(name, loc)
        out.append({
            "aftermath": aftermath, "after_since": after_since.isoformat(), "after_found": after_found,
            "key": key, "event_day": name, "event_tag": tag + " · " + name if tag != name else tag,
            "event_us": bool(EVENT_DAY_US.search(name)), "event_date": d,
            # never "U.S." or "elections": a country or an everyday word pulled unrelated stories in (Nov 3, 2026)
            "words": subject_words([w_ for w_ in re.findall(r"[A-Za-z][\w.]+", name) if len(w_) > 3][:4] + ["midterms" if "midterm" in name.lower() else name.split()[-1]]),
            "match": [a, b],
            "score": 100, "outlets": independent(rows), "carriers": len(rows), "independent": independent(rows),
            "tag": "Top story" if aftermath else "Breaking", "title": clean(lead[2]), "url": lead[3], "outlet": au.clean_outlet(lead[1]), "t": w.eastern(lead[0]), "iso": lead[0].isoformat(),
            "summary": info.get("desc", "") or what,
            "first": {"outlet": au.clean_outlet(first[1]), "url": first[3], "t": w.eastern(first[0]), "title": clean(first[2]), "iso": first[0].isoformat()},
            "newest": rows[0][0].isoformat(), "photo": photo, "photo_seen": photo_seen, "photos": photos,
            "reports": [{"t": w.eastern(r[0]), "iso": r[0].isoformat(), "outlet": au.clean_outlet(r[1]), "title": clean(r[2]), "url": r[3], "desc": desc(r[3])} for r in ordered[:14]],
            "sources": official + [{"t": w.eastern(r[0]), "primary": is_primary(r), "outlet": au.clean_outlet(r[1]), "title": clean(r[2]), "url": r[3],
                                    "desc": desc(r[3]), "wire": "", "by": [], "copies": []} for r in ordered[:14]],
            "events": [], "replaces_top": False, "theme": "",
        })
        print(f"event day: {name} {'morning after' if aftermath else 'leads'} ({len(rows)} newsrooms; headline: {lead[2][:70]})")
    return out


DESK_HOURS, DESK_MAX, DESK_INFO_LOOKS = 24, 8, 40
DESK_MAX_US = 6
DESK_BYLINES = 220
DESK_BUSINESS = re.compile(r"\b(econom\w*|inflation|GDP|jobs report|unemployment|interest rates?|rate (?:cut|hike|decision)|Bank of Canada|"
                           r"Federal Reserve|stocks?|TSX|stock market|S&P|Nasdaq|markets?|earnings|profits?|revenue|shares|investors?|layoffs?|"
                           r"lays? off|job cuts|tariffs?|trade (?:deal|war|talks)|exports?|imports?|housing market|home sales|mortgage|"
                           r"oil prices?|gas prices|loonie|dollar|deficit|debt|budget|bankrupt\w*|merger|acquisition|takeover|"
                           r"employment|strike mandate|contract talks|food prices|cost of living)\b", re.I)
DESK_POLITICS = re.compile(r"\b(Parliament|House of Commons|Senate|MPs?|MPPs?|MLAs?|minister|ministers|cabinet|Carney|Poilievre|Liberals?|"
                           r"Conservatives?|NDP|Bloc|Green Party|premier|legislature|Queen's Park|National Assembly|by-?election|throne speech|"
                           r"question period|federal government|Ottawa says|Elections Canada|PMO|caucus|leadership race|opposition)\b", re.I)
DESK_PICS = {"politics": "parliament", "business": "chart", "world": "globe", "us": "podium"}
# The United States desk is filled from today's news too (Hannah, Sun Nov 8, 2026: "there seems to be a lot of outdated
# stories on the website ... fix it in the code"; the U.S. section was a hand-written list from Oct 18-19 still saying
# "15 days before the midterms" five days after them). A story that is not Canadian and is about American politics,
# courts, government or a U.S. place goes on the U.S. desk, unless its headline is about another country (Iran, Ukraine
# ...), which keeps it on the World desk.
US_DESK = re.compile(r"\b(Trump|Vance|Rubio|Hegseth|Bessent|Lutnick|White House|Congress|Senate|House (?:Democrats?|Republicans?|Speaker)|"
                     r"GOP|Republicans?|Democrats?|midterms?|Supreme Court|Pentagon|FBI|DOJ|Justice Department|ICE|National Guard|"
                     r"U\.S\.|United States|Americans?|Washington|New York|California|Texas|Florida|Ohio|Georgia|Michigan|Pennsylvania|"
                     r"Arizona|Nevada|Wisconsin|Minnesota|Illinois|Chicago|Los Angeles|Virginia|Carolina|Alaska|Maine|Kentucky|"
                     r"Tennessee|Louisiana|Alabama|Colorado|Oregon|Kansas|Missouri|Massachusetts|Boston|New Jersey|Philadelphia|"
                     r"Seattle|Atlanta|Dallas|Houston|Miami|Detroit)\b")
FOREIGN_SUBJECT = re.compile(r"\b(Iran\w*|Israel\w*|Gaza|Palestin\w+|Ukrain\w+|Russia\w*|Putin|Zelensk\w+|China|Chinese|Beijing|Taiwan|"
                             r"Venezuela\w*|Cuba\w*|Mexic\w+|India\w*|Pakistan\w*|Japan\w*|Korea\w*|Syria\w*|Lebanon|Saudi\w*|"
                             r"Europe\w*|EU|NATO|U\.?K\.?|Brit\w+|France|French|German\w*|Poland|Polish|Argentin\w+|Brazil\w*|Pope|"
                             r"Vatican|Africa\w*|Sudan\w*|Nigeria\w*|Australia\w*|Hamas|Hezbollah|Houthi\w*|Greenland|Panama)\b")
# a Canadian place in a headline, including the short forms ("Puslinch, Ont.") the main Canada test does not know
CANADA_PLACE = re.compile(r"\b(Ont\.|Que\.|B\.C\.|Alta\.|Sask\.|Man\.|N\.S\.|N\.B\.|P\.E\.I\.|N\.L\.|N\.W\.T\.|Ontario|Quebec|Québec|"
                          r"British Columbia|Alberta|Saskatchewan|Manitoba|Nova Scotia|New Brunswick|Prince Edward Island|Newfoundland|Labrador|"
                          r"Yukon|Nunavut|Northwest Territories|Toronto|Montreal|Montréal|Vancouver|Calgary|Edmonton|Ottawa|Winnipeg|Halifax|"
                          r"Regina|Saskatoon|Victoria, B\.C\.|Hamilton|Mississauga|Brampton|Quebec City|Gatineau|Iqaluit|Yellowknife|Whitehorse|"
                          r"Queen's Park|OPP|RCMP|SQ)(?![\w])")


DESK_STOP = set("""the a an and or of to in on for with as at by from after over says say said will would could may might has have had
is are was were be been its it his her their this that new more than into about amid not no but who what why how up out too""".split())


def desk_words(t):
    ws = re.findall(r"[a-z0-9]+(?:'[a-z]+)?", t.lower().replace("’", "'").replace("‘", "'"))
    return {re.sub(r"(?<=[a-z]{4})s$", "", x) for x in ws if x not in DESK_STOP and len(x) > 2}


WIRE_SHORT = {"The Associated Press": "AP", "The Canadian Press": "CP", "Reuters": "Reuters", "AFP": "AFP", "Bloomberg News": "Bloomberg"}


def grouped_outlets(rows, lead):
    """The newsrooms on a story, grouped by who really wrote each report (Hannah, Mon Nov 9, 2026: "Some you count as a
    independent report are not, because a lot of them use Associated Press story"). One wire story run by CTV News, CP24
    and the Toronto Star is one report: "CTV News + CP24 + Toronto Star (AP)". Returns (the outlets line, with a comma
    between independent reports and "+" between newsrooms running the same one, lead's report first; the number of
    independent reports). Needs page_info for the rows (their bylines) in INFO_CACHE first."""
    import autoupdate as au
    rows = sorted(rows, key=lambda r: (r[3] != lead[3], r[0]))
    groups = report_groups([tuple(r[:4]) for r in rows])
    groups.sort(key=lambda g: not any(r[3] == lead[3] for r in g))
    labels = []
    for g in groups:
        outs = []
        for r in sorted(g, key=lambda r: (r[3] != lead[3], paywalled(r[3]))):
            o = au.clean_outlet(r[1]).replace(" (subscribers)", "")
            o = re.sub(r"\s*\((?:via )?[^)]*\)$", "", o) if re.search(r"\((?:via )?(?:The )?(?:Canadian|Associated) Press\)", o) else o
            if o not in outs:
                outs.append(o)
        src = source_of(g[0])
        wire = WIRE_SHORT.get(src, "")
        lab = " + ".join(outs[:4]) + (" + %d more" % (len(outs) - 4) if len(outs) > 4 else "")
        if wire and not re.search(r"Press|Reuters|AFP|Bloomberg", lab):
            lab += " (" + wire + ")"
        if all(paywalled(r[3]) for r in g):
            lab += " (subscribers)"  # after the free reports (report_groups puts it there)
        labels.append(lab)
    return ", ".join(labels), len(groups)


def desks(items, groups, now):
    import autoupdate as au
    out, looks, used = [], [0], set()
    # the story groups, then single reports from the main newsrooms that no group holds (on a quiet day a desk would
    # otherwise be nearly empty)
    grouped = {r[3] for g in groups or [] for r in g.get("rows") or []}
    singles = [{"rows": [(d, o, t, l)]} for d, o, t, l, _ in items if l not in grouped and (now - d).total_seconds() < DESK_HOURS * 3600
               and (CANADIAN_OUTLET.search(au.clean_outlet(o)) or re.match(r"(Reuters|Associated Press|AP|BBC|The Guardian|Al Jazeera|NPR|CBS|NBC|ABC News|Politico|Bloomberg)", au.clean_outlet(o)))]
    for g in list(groups or []) + singles:
        rows = [r for r in g.get("rows") or [] if (now - r[0]).total_seconds() < DESK_HOURS * 3600]
        rows = [r for r in rows if not SPORT.search(r[2] + " " + r[3]) and not au.OPINION.search(r[2] + " " + r[3])
                and not NOT_NEWS.search(r[2] + " " + r[3]) and not VIDEO.search(r[3]) and not au.FRENCH.search(r[1])]
        if not rows:
            continue
        rows.sort(key=lambda r: r[0], reverse=True)
        outlets = []
        for r in rows:
            o = au.clean_outlet(r[1]).replace(" (subscribers)", "")
            if o not in outlets:
                outlets.append(o)
        text = " ".join(r[2] for r in rows[:6])
        lead = next((r for r in free_first(rows) if "theglobeandmail.com" not in r[3] and au.ok_item(r[1], r[3])), None)
        if not lead:
            continue
        canadian = bool(CAN_TIE.search(text) or CANADA_PLACE.search(text))
        # the desk comes from the story's own headline: politics (Canadian), business and the economy, the world
        if canadian and DESK_POLITICS.search(lead[2]):
            desk = "politics"
        elif DESK_BUSINESS.search(lead[2]) and not re.search(r"\b(dies|died|killed|dead|shooting|crash|wounded|fight|police|RCMP|"
                                                             r"charged|arrest\w*|home invasion|lawsuit against|court)\b", lead[2], re.I):
            desk = "business"
        elif canadian and DESK_POLITICS.search(text):
            desk = "politics"
        elif not canadian and US_DESK.search(lead[2]) and not FOREIGN_SUBJECT.search(lead[2]):
            desk = "us"
        elif not canadian:
            desk = "world"
        else:
            continue  # a Canadian story that is not politics or business: the Canada desk has it
        key = re.sub(r"\W", "", lead[2].lower())[:50]
        if key in used:
            continue
        # the same story told twice ("Trump says deportations were 'too tough'" / "Trump admits immigration enforcement
        # may have been too 'tough'") is one story: the one with more newsrooms stays (Sun Nov 8, 2026)
        words = desk_words(lead[2])
        twin = next((x for x in out if x["desk"] == desk and len(words & x["words"]) >= max(3, 0.5 * min(len(words), len(x["words"])))), None)
        if twin:
            if len(outlets) > twin["n"]:
                out.remove(twin)
            else:
                continue
        used.add(key)
        out.append({"desk": desk, "n": len(outlets), "rows": rows, "lead": lead, "outlets": outlets, "words": words})
    # most newsrooms first, then newest; DESK_MAX per desk
    out.sort(key=lambda x: (-x["n"], -x["lead"][0].timestamp()))
    # INDEPENDENT REPORTS, NOT NEWSROOMS (Mon Nov 9, 2026): read the bylines of the reports on the stories in the running
    # (up to DESK_BYLINES pages), so a wire story run by several newsrooms counts once, then rank by independent reports
    pick, per0 = [], {}
    for x in out:
        cap = (DESK_MAX_US if x["desk"] == "us" else DESK_MAX) + 3
        if per0.get(x["desk"], 0) < cap:
            per0[x["desk"]] = per0.get(x["desk"], 0) + 1
            pick.append(x)
    urls = [r[3] for x in pick for r in x["rows"][:8] if r[3] not in INFO_CACHE][:DESK_BYLINES]
    with ThreadPoolExecutor(12) as ex:
        list(ex.map(page_info, urls))
    for x in pick:
        x["label"], x["n"] = grouped_outlets(x["rows"][:12], x["lead"])
    out = sorted(pick, key=lambda x: (-x["n"], -x["lead"][0].timestamp()))
    per, final = {}, []
    for x in out:
        if per.get(x["desk"], 0) >= (DESK_MAX_US if x["desk"] == "us" else DESK_MAX):
            continue
        info = {}
        if looks[0] < DESK_INFO_LOOKS:
            looks[0] += 1
            info = page_info(x["lead"][3]) or {}
        desc = info.get("desc") or ""
        per[x["desk"]] = per.get(x["desk"], 0) + 1
        lead = x["lead"]
        # comma between independent reports, "+" between newsrooms that ran the same one ("CTV News + CP24 (AP)")
        src = x["label"]
        final.append({"desk": x["desk"], "pic": DESK_PICS[x["desk"]], "t": w.eastern(lead[0]), "iso": lead[0].isoformat(), "title": clean(lead[2]),
                      "summary": desc if len(desc) >= 40 else "", "outlet": src, "n": x["n"], "url": lead[3], "img": info.get("img", "")})
    return final



# ===== CANADIAN POLITICS, NEAR THE TOP, EVERY DAY (Hannah, Wed Dec 9, 2026: "Should we consider a Canadian Politics
# section close to the top on a regular basis" ... "build it into the code please"). The Politics desk moves up from
# "The day so far" to sit right under the Canada desk (PAL_orderTop in index.html), and this adds what makes it a
# politics desk rather than a list:
#   house    Is the House of Commons sitting today? Read from the House's own sitting calendar (ourcommons.ca), once a
#            day. Sitting: Question Period's time today (2:15 p.m. ET Monday to Thursday, 11:15 a.m. Friday), with
#            CPAC's live link only while it is on. Not sitting: "Off the Hill", and the day the House comes back.
#   stories  Today's Canadian politics stories (the Politics desk from desks()), NEVER one already at the top of the
#            page (house rule: no repeats of the Breaking/top stories), the same story told twice kept once.
#   leaders  Every federal party leader gets the same slot, in the order of seats in the House: the newest report from
#            the last POL_LEADER_HOURS whose headline names them, credited, never one already shown above. A leader
#            with nothing new gets "Nothing new today", never another leader's story. Change POL_LEADERS when a party
#            changes leader.
#   hill     The newest from the newsrooms that cover Parliament Hill full time (Politico's Ottawa bureau, iPolitics),
#            subscription pages after free ones.
# Everything is the outlets' own headline and link. Nothing is written or guessed.
POL_LEADER_HOURS = 36
POL_STORIES = 7
POL_HILL = 4
POL_CAL_URL = "https://www.ourcommons.ca/en/sitting-calendar"
# (party, leader, role, regex for the leader in a headline); order: seats in the House of Commons
POL_LEADERS = [
    ("Liberal", "Mark Carney", "Prime Minister", r"\bCarney\b|\bPrime Minister\b|\bPM\b"),
    ("Conservative", "Pierre Poilievre", "Leader of the Opposition", r"\bPoilievre\b|\bConservative leader\b|\bTory leader\b"),
    ("Bloc Québécois", "Yves-François Blanchet", "Bloc leader", r"\bBlanchet\b|\bBloc(?: Québécois| Quebecois)? leader\b"),
    ("NDP", "Avi Lewis", "NDP leader", r"\bAvi Lewis\b|\b(?:NDP|New Democrat) leader\b|\bLewis\b(?=.{0,60}\bNDP\b)|\bNDP\b.{0,60}\bLewis\b"),
    ("Green", "Mike Morrice", "Green leader", r"\bMorrice\b|\bGreen (?:Party )?leader\b"),
]
POL_HILL_OUTLETS = re.compile(r"^(Politico|iPolitics|The Hill Times)", re.I)
# a federal story (not a provincial legislature's): Parliament, the federal parties and leaders, Ottawa
POL_FEDERAL = re.compile(r"\b(Parliament|House of Commons|Senate of Canada|senators?|MPs?|federal|Ottawa|Carney|Poilievre|Blanchet|"
                         r"Avi Lewis|Morrice|Liberals?|Conservatives?|NDP|Bloc|Green Party|cabinet|Elections Canada|PMO|"
                         r"question period|byelections?|by-elections?|Governor General|Prime Minister|minister)\b", re.I)
POL_PROVINCIAL = re.compile(r"\b(premier|MPPs?|MLAs?|MNAs?|legislature|Queen's Park|National Assembly|UCP|provincial)\b", re.I)


def house_days(year):
    """The House of Commons sitting days in a year, from its own calendar page ("For December 2026: ... Sitting days:
    Tuesday, December 1 ..."). Empty when the page can't be read."""
    url = POL_CAL_URL if year == datetime.now(timezone.utc).year else POL_CAL_URL + "/%d" % year
    s = w.curl(url)
    days = []
    parts = re.split(r"For (\w+) (\d{4}):", s)
    for i in range(1, len(parts) - 2, 3):
        month, yr, body = parts[i], int(parts[i + 1]), parts[i + 2][:4000]
        if yr != year:
            continue
        ul = re.search(r'aria-label="Sitting days:"[^>]*>(.*?)</ul>', body, re.S)
        for d in re.findall(r"<li>\s*\w+day, (\w+ \d{1,2})\s*</li>", ul.group(1) if ul else ""):
            try:
                days.append(datetime.strptime("%s %d" % (d, yr), "%B %d %Y").date().isoformat())
            except ValueError:
                pass
    return sorted(set(days))


def house_status(now, prev):
    """Sitting today or not, Question Period's time, the House's last day before a break and the day it returns.
    The calendar is read once a day and kept in live/auto.json (hill.house.days)."""
    from zoneinfo import ZoneInfo
    et = now.astimezone(ZoneInfo("America/Toronto"))
    today = et.date()
    old = ((prev or {}).get("hill") or {}).get("house") or {}
    days = old.get("days") or []
    if old.get("read") != today.isoformat() or not days:
        got = house_days(today.year)
        if got and today.month >= 11:
            got += house_days(today.year + 1)  # December: the new year's calendar, for the day the House returns
        if got:  # this year's calendar read: otherwise keep yesterday's copy, never guess
            days, read = sorted(set(got)), today.isoformat()
        else:
            read = old.get("read")  # keep yesterday's copy when the page can't be read
    else:
        read = old.get("read")
    if not days:
        return {}
    iso = today.isoformat()
    sitting = iso in days
    after = [d for d in days if d > iso]
    out = {"days": [d for d in days if d >= (today - timedelta(days=7)).isoformat()], "read": read, "source": POL_CAL_URL,
           "today": iso, "sitting": sitting, "next": after[0] if after else ""}
    # the last sitting day before the next break: walk forward while the next sitting day is within four days
    run = [iso] if sitting else []
    for d in after:
        last = datetime.fromisoformat(run[-1] if run else iso).date()
        if (datetime.fromisoformat(d).date() - last).days <= 4 and (run or sitting):
            run.append(d)
        else:
            break
    out["rises"] = run[-1] if run else ""
    # the day it returns after that break
    back = [d for d in days if out["rises"] and d > out["rises"]]
    out["returns"] = back[0] if back else (out["next"] if not sitting else "")
    if sitting:
        fri = et.weekday() == 4
        start = et.replace(hour=11 if fri else 14, minute=15, second=0, microsecond=0)
        out["qp"] = {"label": "11:15 a.m." if fri else "2:15 p.m.", "start": start.isoformat(),
                     "end": (start + timedelta(minutes=45)).isoformat(),
                     "live": "https://www.cpac.ca/", "net": "CPAC", "official": "https://www.ourcommons.ca/en/parliamentary-business/" }
    return out


def _pol_words(t):
    # the first five letters of each word, so "focused"/"focuses" and "government"/"government's" match
    return {x.replace("'s", "")[:5] for x in desk_words(t)}


def _same_story(a, b):
    """Two headlines on the same story: they share at least half of the shorter one's words (three at least)."""
    wa, wb = _pol_words(a), _pol_words(b)
    return len(wa & wb) >= max(3, 0.4 * min(len(wa), len(wb)))


def politics_desk(res, items, now, prev):
    import autoupdate as au
    a = res.get("auto") or {}
    top = a.get("stories") or []
    top_urls = {s_.get("url") for s_ in top} | {r.get("url") for s_ in top for r in (s_.get("reports") or []) + (s_.get("sources") or [])}
    top_titles = [s_.get("title") or "" for s_ in top]
    def on_top(title, url):
        return url in top_urls or any(_same_story(title, t) for t in top_titles if t)
    # today's politics stories: the Politics desk, federal first, never a top story, one telling of each story
    stories = []
    for d in res.get("desks") or []:
        if d.get("desk") != "politics" or on_top(d["title"], d["url"]):
            continue
        if any(_same_story(d["title"], x["title"]) for x in stories):
            continue
        x = dict(d)
        x["level"] = "federal" if POL_FEDERAL.search(d["title"]) else "provincial"
        stories.append(x)
    stories.sort(key=lambda x: x["level"] != "federal")  # federal first, each group keeps the desk's order
    stories = stories[:POL_STORIES]
    shown = top_urls | {x["url"] for x in stories}
    shown_titles = top_titles + [x["title"] for x in stories]
    fresh = [(d, o, t, l) for d, o, t, l, _ in items if (now - d).total_seconds() < POL_LEADER_HOURS * 3600
             and au.ok_item(o, l) and not au.OPINION.search(t + " " + l) and not VIDEO.search(l) and not SPORT.search(t + " " + l)
             and not au.FRENCH.search(o) and not NOT_NEWS.search(t) and l not in w.FEED_OPINION]
    fresh.sort(key=lambda r: r[0], reverse=True)
    # every leader, the same slot: newest reports naming them (up to three, so the page can skip one shown above)
    leaders = []
    for party, name, role, rx in POL_LEADERS:
        r_ = re.compile(rx)
        picks = []
        for d, o, t, l in fresh:
            if not r_.search(t) or l in shown or any(_same_story(t, x) for x in shown_titles):
                continue
            if not (CANADIAN_OUTLET.search(au.clean_outlet(o)) or POL_HILL_OUTLETS.search(au.clean_outlet(o)) or CAN_TIE.search(t)):
                continue
            if any(_same_story(t, p["title"]) for p in picks):
                continue
            picks.append({"title": clean(t), "url": l, "outlet": au.clean_outlet(o).replace(" (subscribers)", ""), "t": w.eastern(d),
                          "iso": d.isoformat(), "sub": paywalled(l)})
            if len(picks) >= 3:
                break
        picks = [p for p in picks if not p["sub"]] + [p for p in picks if p["sub"]]
        leaders.append({"party": party, "leader": name, "role": role, "reports": picks})
    # the Hill's own newsrooms
    hill = []
    for d, o, t, l in fresh:
        oc = au.clean_outlet(o)
        if not POL_HILL_OUTLETS.search(oc) or l in shown or not POL_FEDERAL.search(t):
            continue
        if "politico.com" in l and not CAN_TIE.search(t):
            continue  # Politico's U.S. feeds: only its Canada stories
        if any(_same_story(t, h["title"]) for h in hill) or any(_same_story(t, x) for x in shown_titles):
            continue
        hill.append({"title": clean(t), "url": l, "outlet": oc.replace(" (subscribers)", ""), "t": w.eastern(d), "iso": d.isoformat(), "sub": paywalled(l)})
    hill = ([h for h in hill if not h["sub"]] + [h for h in hill if h["sub"]])[:POL_HILL]
    try:
        house = house_status(now, prev)
    except Exception as e:
        print("house calendar failed:", e)
        house = ((prev or {}).get("hill") or {}).get("house") or {}
    # Question Period's live link: a network's own live stream of it when the code found one (its own picture), else
    # CPAC's live channel with CPAC's own logo; the page shows it only while Question Period is on, never after
    qp = house.get("qp") if isinstance(house, dict) else None
    if qp:
        lv = res.get("live") or {}
        hit = next((x for x in (lv.get("now") or []) + (lv.get("upcoming") or [])
                    if re.search(r"question period|house of commons", (x.get("title") or "") + " " + (x.get("story") or ""), re.I)), None)
        if hit:
            qp.update({"live": hit.get("url"), "net": hit.get("net") or "CPAC", "img": hit.get("img") or ""})
        qp.setdefault("img", "https://www.cpac.ca/static-assets/images/common/CPAC_logo_positive_RGB.svg")
    print(f"politics desk: House {'sitting' if house.get('sitting') else 'not sitting'} (next {house.get('next')}), {len(stories)} stories "
          f"({sum(x['level'] == 'federal' for x in stories)} federal), leaders {[len(x['reports']) for x in leaders]}, hill {len(hill)}")
    return {"house": house, "stories": [{k: v for k, v in x.items() if k != "words"} for x in stories], "leaders": leaders, "hill": hill}


# ===== Today's reading, filled from today's news (Hannah, Sun Nov 8, 2026: "a lot of outdated stories on the website";
# the reading list was the editor's picks from Oct 18-19). Long reads from Canadian newsrooms in the last READS_HOURS:
# analysis, explainers, investigations and features, never opinion (Editorials has that), each with the outlet's own
# headline, summary, byline (when the page states one) and picture. The page shows the editor's own picks while they are
# from the last few days, and these the rest of the time.
READS_HOURS, READS_MAX = 36, 4
# (a headline that only reports an investigation, "Police investigate ...", is news, not a long read)
LONG_READ = re.compile(r"(/analysis/|/explainer|/investigates/|/features?/|/longform|/in-depth|/the-big-story|/magazine/|/first-person|"
                       r"^analysis\b|\banalysis:|\bexplainer\b|\bin[- ]depth\b|\bwhat (?:you|we) need to know\b|\bhow .{3,40} became\b|"
                       r"\bthe story behind\b|\binside the\b)", re.I)
LONG_READ_OUTLETS = re.compile(r"^(The Walrus|Maclean|The Narwhal|The Tyee|Canada's National Observer|National Observer|The Logic|The Hub|"
                               r"Policy Options|IndigiNews|The Local|Hakai)", re.I)


def short(t, n):
    t = t.strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;:—–- ") + "…"


def reads(items, page, now):
    import autoupdate as au
    out, seen = [], set()
    cands = sorted(items, key=lambda r: r[0], reverse=True)
    for dt, outlet, title, link, _ in cands:
        if len(out) >= READS_MAX:
            break
        if (now - dt).total_seconds() > READS_HOURS * 3600 or link in page or not au.ok_item(outlet, link):
            continue
        o = au.clean_outlet(outlet)
        if not (CANADIAN_OUTLET.search(o) or LONG_READ_OUTLETS.search(o)) or au.FRENCH.search(outlet):
            continue
        if au.OPINION.search(title + " " + link) or SPORT.search(title + " " + link) or VIDEO.search(link):
            continue
        if not (LONG_READ.search(link) or LONG_READ.search(title) or LONG_READ_OUTLETS.search(o)):
            continue
        key = re.sub(r"\W", "", title.lower())[:50]
        if key in seen:
            continue
        seen.add(key)
        info = page_info(link) or {}
        out.append({"pic": "city", "author": "", "outlet": o.replace(" (subscribers)", ""),
                    "date": w.eastern(dt), "iso": dt.isoformat(), "hed": clean(re.sub(r"^(?:ANALYSIS|Analysis)\s*[:|]\s*", "", title)),
                    "href": link, "img": info.get("img", ""), "dek": short(info.get("desc") or "", 200), "auto": True})
    return out


# ===== Go deeper: the newest episodes of Canada's news podcasts (Hannah, Mon Nov 9, 2026: "I want all news updated";
# the list was three Oct. 16-19 episodes). One episode per show, from the last PODS_DAYS, newest first, each with the
# show's own title, picture and summary, linked to the show's own page where the episode is posted.
PODS_DAYS, PODS_MAX = 4, 5
PODCASTS = [("Front Burner", "CBC Podcasts", "https://www.cbc.ca/podcasting/includes/frontburner.xml"),
            ("The House", "CBC Radio", "https://www.cbc.ca/podcasting/includes/thehouse.xml"),
            ("Power & Politics", "CBC News", "https://www.cbc.ca/podcasting/includes/cbcpowerandpolitics.xml"),
            ("As It Happens", "CBC Radio", "https://www.cbc.ca/podcasting/includes/asithappens.xml"),
            ("What on Earth?", "CBC Radio", "https://www.cbc.ca/podcasting/includes/whatonearth.xml")]


def podcast_feed(show, net, url, now):
    from email.utils import parsedate_to_datetime
    x = curl(url)
    if "<item" not in x:
        return None
    ch = x[:x.find("<item")]
    home = (re.search(r"<link>\s*(https?://[^<\s]+)", ch) or [None, url])[1]
    for it in re.findall(r"<item\b.*?</item>", x, re.S)[:3]:
        get = lambda tag: (re.search(r"<" + tag + r"\b[^>]*>(.*?)</" + tag + ">", it, re.S) or [None, ""])[1]
        try:
            dt = parsedate_to_datetime(get("pubDate").strip().replace(" EST", " -0500").replace(" EDT", " -0400"))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if (now - dt).total_seconds() > PODS_DAYS * 86400:
            return None
        title = clean(_h.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", get("title"))))
        if not title or re.search(r"\b(trailer|rebroadcast|best of|encore)\b", title, re.I):
            continue
        dek = clean(_h.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<!\[CDATA\[|\]\]>", "", get("description")))))
        dek = re.split(r"\s(?:For transcripts|Subscribe|Listen to)\b", dek)[0]
        link = (re.search(r"<link>\s*(https?://[^<\s]+)", it) or [None, home])[1]
        img = (re.search(r'<itunes:image\s+href="([^"]+)"', it) or re.search(r'<itunes:image\s+href="([^"]+)"', ch) or [None, ""])[1]
        return {"show": show, "net": net, "title": title, "dek": short(dek, 180), "iso": dt.isoformat(), "t": w.eastern(dt),
                "u": link, "img": img}
    return None


def podcasts(now):
    with ThreadPoolExecutor(5) as ex:
        got = [x for x in ex.map(lambda f: podcast_feed(*f, now), PODCASTS) if x]
    return sorted(got, key=lambda x: x["iso"], reverse=True)[:PODS_MAX]


def gather_themes(items, groups, now):
    """A running event (lead_check.THEMES, kept whole) is one story however it is reported. Every report in the feed
    whose headline names both sides of the event goes into its group, and the event gets a group of its own when the
    ranking split it into scraps too small to build (the Canada-EU summit dropped off the top that way, Fri Oct 30)."""
    try:
        import lead_check as lc
    except Exception:
        return groups
    groups = list(groups)
    for name, _, ra, rb in lc.THEMES:
        if name in SPLIT_THEMES:
            continue
        rows = [(d, o, t, l) for d, o, t, l, _ in items if ra.search(t) and rb.search(t) and (now - d).total_seconds() < 24 * 3600]
        if not rows:
            continue
        g = next((x for x in groups if x.get("theme") == name), None)
        if g is None:
            keep = name in active_keeps(now)
            if len({o for _, o, _, _ in rows}) < MIN_THEME_OUTLETS:
                continue
            at = 0 if keep else min(len(groups), 8)
            sc = (groups[0]["score"] + 1) if (keep and groups) else (groups[at - 1]["score"] if at and groups else 1)
            g = {"rows": [], "theme": name, "score": sc, "n": set(), "lead": (rows[0][2], rows[0][3], rows[0][1])}
            groups.insert(at, g)
        have = {r[3] for r in g["rows"]}
        g["rows"] = list(g["rows"]) + [r for r in rows if r[3] not in have]
    return groups


def active_keeps(now):
    out = set()
    for name, until in KEEP_TOP.items():
        try:
            if datetime.fromisoformat(until) > now:
                out.add(name)
        except Exception:
            pass
    return out


def run(page, items, groups, breaking, now, imgdir, prev):
    res = {}
    try:
        groups = gather_themes(items, groups, now)
    except Exception as e:
        print("gather themes failed:", e)
    for name, f in [("auto", lambda: auto_stories(groups, page, breaking, now, imgdir, (prev.get("auto") or {}).get("stories", []))),
                    ("clips", lambda: clips(page, prev.get("clips", []), now)),
                    ("ledes", lambda: ledes(now, prev.get("ledes", []))),
                    ("papers", lambda: papers(page, now)), ("eds", lambda: editorials(page, now)),
                    ("canus", lambda: canus_all(items, now, prev.get("canus"))), ("brief", lambda: brief(groups, now)),
                    ("otr", lambda: on_the_record(page, now)), ("mostread", lambda: most_read(now)),
                    ("smaller", lambda: smaller(items, page, now, imgdir)),
                    ("clocks", lambda: clock_topics(items, groups, now)),
                    ("bigweek", lambda: big_week(items, now, prev.get("bigweek") or [])),
                    ("desks", lambda: desks(items, groups, now)), ("reads", lambda: reads(items, page, now)), ("pods", lambda: podcasts(now))]:
        try:
            res[name] = f()
        except Exception as e:  # never block the run
            print(f"autopilot {name} failed:", e)
            res[name] = prev.get(name) or ({} if name in ("auto", "canus", "mostread") else None if name == "brief" else [])
    try:  # a clock left without a story (the feeds failed for that region) keeps its last story rather than go bare
        last = {c.get("city"): c for c in (prev.get("clocks") or []) if c.get("u")}
        res["clocks"] = [last.get(c["city"], c) if not c.get("u") and not c.get("world") else c for c in (res.get("clocks") or [])]
    except Exception as e:
        print("autopilot clocks keep-last failed:", e)
    try:  # a big Canadian exclusive joins the candidates (SCOOP_OUTLETS above)
        a_ = res.get("auto") or {}
        sc = scoops(items, a_.get("stories") or [], now, imgdir)
        if sc:
            a_.setdefault("stories", []).extend(sc)
            a_["takeover"] = True if a_.get("takeover") is None else a_["takeover"]
            res["auto"] = a_
            print("exclusive:", sc[0]["outlet"], sc[0]["title"][:80])
    except Exception as e:
        print("exclusive check failed:", e)
    global FRONTS
    try:  # what every other newsroom is leading with (FRONT_PAGES)
        FRONTS = front_pages()
        res["fronts"] = FRONTS
        print(f"front pages read: {len(FRONTS)} of {len(FRONT_PAGES)}")
    except Exception as e:
        print("front pages failed:", e)
        FRONTS = []
    global DETECTED_EVENTS
    try:  # ELECTION NIGHT, FOUND BY ITSELF: a Canadian vote today is an event day even when nobody named it in BIG_EVENTS
        DETECTED_EVENTS = election_days(items, FRONTS, now)
    except Exception as e:
        print("election day check failed:", e)
        DETECTED_EVENTS = []
    try:  # EVENT DAY: election day, budget day lead the page all day (BIG_EVENTS, EVENT_DAY_UNTIL)
        a_ = res.get("auto") or {}
        ev = event_day_stories(res.get("bigweek") or [], items, now, imgdir, (prev.get("auto") or {}).get("stories", []))
        # PROJECTIONS: on an election's day, every network's race calls, credited, and the newest big one leads as Breaking
        elex = [s_ for s_ in ev if s_.get("event_us") or re.search(r"election|vote|referendum", s_.get("event_day", ""), re.I)]
        if elex:
            try:
                import autoupdate as au
                lp, seen_lp = [], set()
                for s_ in elex:
                    try:
                        rx_ = re.compile(s_["match"][0], re.I) if s_.get("match") else None
                    except re.error:
                        rx_ = None
                    cands_ = [(s_.get("outlet", ""), s_.get("url", ""), s_.get("title", ""))]
                    cands_ += [(r_.get("outlet", ""), r_.get("url", ""), r_.get("title", "")) for r_ in (s_.get("sources") or []) + (s_.get("reports") or [])]
                    cands_ += [(b_.get("net", ""), b_.get("url", ""), b_.get("title", "")) for b_ in prev.get("blogs_auto") or [] if not b_.get("ended")]
                    for o_, u_, t_ in cands_:
                        live_ = re.search(r"livestory|/live|-live|live-|liveblog|live[- ]updates|results", u_ + " " + t_, re.I)
                        if u_ and u_ not in seen_lp and live_ and (rx_ is None or rx_.search(t_ + " " + u_)):
                            seen_lp.add(u_); lp.append((au.clean_outlet(o_) or o_, u_))
                print(f"projections: reading {len(lp)} live pages on the election: {', '.join(n_ for n_, _ in lp[:8])}")
                res["projections"] = projections(items, now, prev.get("projections") or [], lp[:12])
                print(f"projections: {len(res['projections'])} calls ({', '.join(sorted({p_['net'] for p_ in res['projections']}))})")
                for s_ in elex:
                    lead_with_projection(s_, res["projections"], now)
                    if s_.get("aftermath") and not s_.get("after_found"):
                        # THE MORNING AFTER, no report on the whole result yet: the biggest call leads, not the newest
                        big = sorted([p_ for p_ in s_.get("projections") or [] if p_["w"] >= 3], key=lambda p_: p_["seen"])
                        if big:
                            b_ = big[0]  # the first network to call it
                            s_.update({"title": b_["call"], "url": b_["url"], "outlet": b_["net"], "t": b_["t"], "iso": b_["seen"]})
            except Exception as e:
                print("projections failed:", e)
                res["projections"] = prev.get("projections") or []
        if ev:
            a_.setdefault("stories", [])
            a_["stories"] = ev + a_["stories"]
            a_["takeover"] = True  # the event leads, over a hand-written top story too
            res["auto"] = a_
    except Exception as e:
        print("event day failed:", e)
    try:  # the two top stories: Canadian ties first
        res["auto"] = pick_by_canada(res.get("auto") or {}, items, now, res.get("eds"), res.get("papers"), res.get("otr"), res.get("canus"), res.get("mostread"))
        brief_top(res)
        ledes_from_fronts(res, now)
    except Exception as e:
        print("autopilot pick failed:", e)
        if res.get("auto"):
            res["auto"]["stories"] = (res["auto"].get("stories") or [])[:2]
    try:  # THE TOP IS NEVER EMPTY: nothing at all this run (the feeds failed): the last run's top stories stay, up to 12 hours
        a_, pa = res.get("auto") or {}, prev.get("auto") or {}
        keep = [s_ for s_ in (pa.get("stories") or [])[:pa.get("top_n") or 2]
                if s_.get("newest") and (now - datetime.fromisoformat(s_["newest"])).total_seconds() < 12 * 3600]
        if not (a_.get("stories") and a_.get("top_n", 1)) and keep:
            a_.update(stories=keep, top_n=len(keep), takeover=True, kept_last=True)
            res["auto"] = a_
            print("top stories: none this run, kept the last run's", len(keep))
    except Exception as e:
        print("keep-last top failed:", e)
    a = res.get("auto") or {}
    named = [(st["name"], re.compile("|".join(re.escape(x) for x in words), re.I)) for st, words in breaking if words]
    named += [(s_["title"][:60], re.compile(r"\b(" + "|".join(re.escape(x) for x in s_["words"]) + r")\b", re.I), 2) for s_ in a.get("stories", []) if s_.get("words")]
    for name, f in [("live", lambda: live_video(page, named, now)), ("pm", lambda: pm_itinerary(now)), ("blogs_auto", lambda: live_blogs(items, named, now))]:
        try:
            res[name] = f()
        except Exception as e:
            print(f"autopilot {name} failed:", e)
            res[name] = prev.get(name) or ({} if name == "live" else [])
    try:
        attach_reports(res.get("live") or {}, items, now)
    except Exception as e:
        print("autopilot live reports failed:", e)
    try:  # a Canadian event live now (or due soon) lifts its story to the top as Breaking, with the live link
        promote_live(res, now)
        a = res.get("auto") or {}
    except Exception as e:
        print("autopilot live promotion failed:", e)
    print(f"autopilot live blogs: {len(res.get('blogs_auto') or [])}")
    try:
        keyed = [("top" if st["where"].startswith("Top") else st["where"].split("UPNEXT ")[-1].rstrip(")"), words, set(), st["name"]) for st, words in breaking]
        keyed += [(s_["key"], s_.get("words") or [], {r["url"] for r in s_["reports"]}) + ((s_["theme"],) if s_.get("theme") and s_["theme"] not in SPLIT_THEMES else (s_["hub"],) if s_.get("hub") else ())
                  for s_ in a.get("stories", []) + a.get("more", [])]
        res["related"] = related(items, keyed, now, res.get("eds"), res.get("papers"), groups)
    except Exception as e:
        print("autopilot related failed:", e)
        res["related"] = prev.get("related") or {}
    try:  # the Canadian angle on top stories from another country (sidebar on the page)
        res["canangle"] = canadian_angle(items, keyed, now, res.get("eds"), res.get("papers"), res.get("otr"), res.get("canus"))
        place_moved_angle(res)  # BIG NEWS DAY: a Canada-U.S. top story moves into the big story's Canadian angle
        angle_search(res, now)  # THE CANADIAN ANGLE, SEARCHED: what the feeds missed
        war_angle_search(res, now)  # a war abroad at the top: Canada's side of it
        # last word: a story the page shows as Canadian never carries a Canadian angle box, whatever step added it
        canadian_keys = {s_["key"] for s_ in a.get("stories", []) + a.get("more", []) if s_.get("canada") == "canadian"}
        for k_ in list(res.get("canangle") or {}):
            if k_ in canadian_keys:
                del res["canangle"][k_]
        res["canangle_live"] = canadian_angle_live(items, now, res)
    except Exception as e:
        print("autopilot canangle failed:", e)
        res["canangle"] = prev.get("canangle") or {}
        res["canangle_live"] = prev.get("canangle_live") or {}
    print(f"autopilot Canadian angle: {len(res['canangle'])} top stories ({', '.join(res['canangle'])}), {len(res.get('canangle_live') or {})} live/U.S. headlines")
    try:  # CANADIAN POLITICS near the top (Hannah, Wed Dec 9, 2026)
        res["hill"] = politics_desk(res, items, now, prev)
    except Exception as e:
        print("politics desk failed:", e)
        res["hill"] = prev.get("hill") or {}
    try:
        skip = {r["url"] for st in a.get("stories", []) for r in st.get("reports", [])}
        res["bds"] = auto_breakdowns(groups, page, now, imgdir, skip, (prev.get("auto") or {}).get("stories", []))
    except Exception as e:
        print("autopilot bds failed:", e)
        res["bds"] = prev.get("bds") or []
    # Every YouTube video named anywhere on the page (hand-written live boxes, Watch entries, timelines): the ones whose
    # uploader does not allow them in Canada go in geo_blocked, and the page removes them (geoHide in index.html).
    try:
        prevgeo = prev.get("geo") or {}
        ids = sorted(set(re.findall(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?v=|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})", page)))
        for v in ids:
            if prevgeo.get(v, {}).get("v") in ("ok", "blocked") and (now - datetime.fromisoformat(prevgeo[v]["at"])).total_seconds() < 6 * 3600:
                GEO_CACHE.setdefault(v, prevgeo[v]["v"])
        with ThreadPoolExecutor(8) as ex:
            verdicts = dict(zip(ids, ex.map(yt_in_canada, ids)))
        res["geo"] = {v: {"v": r, "at": prevgeo.get(v, {}).get("at") if v in prevgeo and prevgeo[v].get("v") == r else now.isoformat()} for v, r in verdicts.items()}
        res["geo_blocked"] = sorted(v for v, r in GEO_CACHE.items() if r in ("blocked", "unplayable"))
        res["noembed"] = sorted(v for v, inf in YT_INFO.items() if inf and not inf.get("embed", True))
        print(f"autopilot video check: {len(ids)} videos on the page; won't play in Canada: {res['geo_blocked']}; no embedding: {res['noembed']}")
    except Exception as e:
        print("autopilot geo failed:", e)
        res["geo"], res["geo_blocked"] = prev.get("geo") or {}, prev.get("geo_blocked") or []
    print(f"autopilot: {len(a.get('stories', []))} auto stories (takeover {a.get('takeover')}), {len(res['clips'])} clips, {len(res['ledes'])} U.S. ledes, "
          f"{len(res['papers'])} papers, {len(res['eds'])} editorials, canus {len((res['canus'] or {}).get('talks', []))}/{len((res['canus'] or {}).get('usmedia', []))}, brief {bool(res['brief'])}, {len(res['bds'])} breakdowns, {len(res['otr'])} on the record, live {len((res['live'] or {}).get('now', []))} now / {len((res['live'] or {}).get('upcoming', []))} upcoming, PM events {len(res['pm'])}, related for {len(res['related'])} stories, most read {len((res['mostread'] or {}).get('list', []))} from {len((res['mostread'] or {}).get('sites', []))} sites, smaller {len(res['smaller'])}")
    return res
