#!/usr/bin/env python3
"""On the record: what they actually said, word for word, on the day's biggest stories.

Hannah, Thu Dec 31, 2026: "Lets work on 'on the record'". The section promised leaders' own words and was filling up
with trade-tribunal notices and baby names. Now each card is a real quote, grouped by story, with the speaker's photo,
role, where they said it, and one tap to the source.

THE RULES (a wrong name on a quote is the worst mistake this section could make, so any doubt means no card):
  - Exact words only. A quote is copied character for character from a newsroom's report or an official statement. It may
    end early, but only at the end of a full sentence.
  - It stands on its own: the quote is a sentence of its own in the report, never the tail of the reporter's sentence.
  - The speaker is named in the same paragraph with a speaking verb ("said", "wrote", "told"), and is the only person who
    speaks there. "He said" / "the premier said" counts only right after a paragraph whose speaker was certain.
  - Never an old quote: a paragraph with "in August", "last year", "at the time", "previously" is skipped, and so are
    live blogs, opinion, and reports over MAX_HOURS old.
  - Leaders only: people in office, party leaders, heads of companies, unions and associations, or their spokespeople.
  - The same card for everyone, whatever the party. Nobody is filled in for: if a leader has not spoken, there is no card.
  - A photo only when its newsroom's caption says it is that person, alone, and there is a face in it. When no newsroom
    has one, the official portrait from the person's own organization (see MORE PHOTOS). Else initials.
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import autopilot as ap

MAX_HOURS = 30
PER_STORY, STORIES, ALSO = 8, 3, 6
MIN_WORDS, MAX_WORDS = 8, 48

# (name, role, category, party or "", words the name may appear as). Change this when someone leaves the job.
KNOWN = [
    ("Mark Carney", "Prime Minister of Canada", "pm"),
    ("Pierre Poilievre", "Conservative leader", "mp"), ("Yves-François Blanchet", "Bloc Québécois leader", "mp"),
    ("Avi Lewis", "NDP leader", "mp"), ("Mike Morrice", "Green Party leader", "mp"),
    ("Dominic LeBlanc", "", "mp"), ("Anita Anand", "", "mp"), ("Mélanie Joly", "", "mp"),
    ("Doug Ford", "Premier of Ontario", "premier"), ("Danielle Smith", "Premier of Alberta", "premier"),
    ("Lorne Doerkson", "Premier of B.C.", "premier"), ("Paul St-Pierre Plamondon", "Premier of Quebec", "premier"),
    ("Scott Moe", "Premier of Saskatchewan", "premier"), ("Wab Kinew", "Premier of Manitoba", "premier"),
    ("Tim Houston", "Premier of Nova Scotia", "premier"), ("Susan Holt", "Premier of New Brunswick", "premier"),
    ("Donald Trump", "President of the United States", "us"), ("JD Vance", "Vice-President of the United States", "us"),
    ("Marco Rubio", "", "us"), ("Howard Lutnick", "", "us"), ("Pete Hoekstra", "U.S. ambassador to Canada", "us"),
    ("Volodymyr Zelenskyy", "President of Ukraine", "intl"), ("Vladimir Putin", "President of Russia", "intl"),
    ("Emmanuel Macron", "President of France", "intl"), ("António Guterres", "", "intl"),
]
BY_NAME = {n: (n, r, c) for n, r, c in KNOWN}
LAST = {n.split()[-1].lower(): n for n, _, _ in KNOWN if n.split()[-1].lower() not in {"smith", "lewis", "ford", "moe", "holt", "houston"}}
ORDER = {"pm": 0, "mp": 1, "us": 2, "premier": 3, "biz": 4, "intl": 5}

VERB = r"(?:said|says|told|wrote|writes|added|warned|posted|tweeted|argued|stated|replied|announced)"
QUOTE = re.compile(r"[“\"]([^“”\"]{20,900})[”\"]")
W = r"[A-ZÀ-Þ][\w'’.\-]*[\w.]"
NAME = rf"{W}(?: (?:{W}|de|van|von|der|al|bin)){{0,5}}"
# words that come before a name, or belong to an organization: never part of a person's name
TITLE = set("""Premier Prime Minister President Vice-President Vice Mayor Senator Sen Sen. Rep Rep. Gov Gov. Governor Secretary MP MPP MLA MNA Chief
Ambassador Conservative Liberal NDP Bloc Green Leader Leader's Opposition Ontario Alberta Quebec Manitoba Saskatchewan B.C. Nova Scotia New Brunswick Newfoundland Labrador
Canada Canada's Canadian U.S. US American White House Foreign Affairs Finance Trade Industry Defence Defense Justice Health Treasury Commerce State Interior
Dr Dr. Mr Mr. Ms Ms. Mrs Mrs. Toronto Montreal Vancouver Ottawa Calgary Edmonton Windsor Federal Former Democrat Republican Democratic The In On At As But And
Thursday Wednesday Tuesday Monday Friday Saturday Sunday Unifor CEO Ukrainian Russian French British Israeli Grand National Union Workers Party UN United Nations States Secretary-General Spokesperson Spokesman Spokeswoman""".split())
OLD = re.compile(r"\b(?:at the time|last (?:week|month|year|spring|summer|fall|autumn|winter|January|February|March|April|May|June|July|August|September|October|November|December)|"
                 r"earlier (?:this|in the) (?:week|month|year|fall|summer)|previously|had (?:said|told|written|warned|posted)|once (?:said|told|wrote)|years? ago|months? ago|weeks? ago|"
                 r"(?:in|In|since|Since) (?:early |late |mid-)?(?:January|February|March|April|May|June|July|August|September|October|November|December|20\d\d|the past)|"
                 r"(?:Jan|Feb|Aug|Sept|Oct|Nov|Dec)\. \d{1,2}|when (?:he|she|they) first|campaign trail|in a 20\d\d)\b", re.I)
LEAD_ROLE = re.compile(r"\b(president|CEO|chief executive|chair(?:man|woman|person)?|minister|premier|mayor|chief|MP|MPP|MLA|MNA|senator|governor|ambassador|secretary|"
                       r"spokes(?:person|man|woman)|leader|executive director|commissioner|director[- ]general|director|critic|head of|general manager|founder|representative|"
                       r"congress(?:man|woman)|attorney general|union)\b", re.I)
NOT_LEADER = re.compile(r"\b(cent(?:re|er) for|institute|studies|think tank|policy at|strategist|professor|analyst|economist|resident|student|witness|neighbou?r|mother|father|wife|husband|son|daughter|researcher|fellow|lawyer|historian|former|retired|author|driver|owner)\b", re.I)
BIZ_ROLE = re.compile(r"\b(CEO|chief executive|association|manufactur|council|chamber|union|Unifor|company|industry|dealers|steel|automakers?|workers|corp|inc|group|federation|producers)\b", re.I)
US_ROLE = re.compile(r"\b(U\.S\.|White House|Republican|Democrat|senator|congress|governor|Trump|American|Pentagon)\b", re.I)
CA_ROLE = re.compile(r"\b(Canad|Ontario|Alberta|Quebec|B\.C\.|British Columbia|Manitoba|Saskatchewan|Nova Scotia|New Brunswick|federal|NDP|Liberal|Conservative|Bloc|MPP|MLA|MNA|Toronto|Windsor|Ottawa)\b", re.I)
WHERE = re.compile(r"\b(in an? (?:emailed |written |joint |news |prepared |video )?(?:statement|interview|news release|release|proclamation|letter|memo|speech|email|video)(?: (?:to|with) (?:CBC News|CTV News|Global News|The Canadian Press|the Star|Reuters|CNN|NBC News|Fox News|CBS News))?|"
                   r"told (?:CBC News|CBC|CTV News|CTV|Global News|The Canadian Press|the Star|the Toronto Star|Reuters|CNN|NBC News|Fox News|CBS News|The Associated Press|BNN Bloomberg|CP24|CityNews|reporters)|"
                   r"at a (?:news|press) conference|in an? (?:social media )?post(?: on (?:X|Truth Social|social media|Facebook|LinkedIn|Instagram|Bluesky))?|on (?:X|Truth Social|social media|Facebook|LinkedIn|Instagram|Bluesky))\b")
SKIP_URL = re.compile(r"/(opinion|opinions|commentary|editorial|columnists?|live|liveblog|live-updates|livestory|letters|sports?|entertainment|video|videos|podcasts?)/|-live[-/]|live-updates|liveblog", re.I)
COMMON = set("sign signs signed bill law year years least presence day days order orders ordered strike strikes war talk talks deal plan plans new hike raise raises impose imposes import imports".split())
ROUTINE = re.compile(r"\b(tribunal|regulations? and statutes|baby names?|injury|inquiry|consultations? (?:open|on)|statistics|recall|fine for|road closures?|long weekend|office hours|appoint(?:s|ments?) to)\b", re.I)


def paragraphs(x):
    """The article's own paragraphs, in order."""
    x = re.sub(r"(?is)<(script|style|noscript|aside|figure|figcaption|footer|nav|blockquote)\b.*?</\1>", " ", x or "")
    out = []
    for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", x):
        t = ap.clean(re.sub(r"<[^>]+>", "", p))
        if t:
            out.append(re.sub(r"\s+", " ", t))
    return out


def _person(raw, full):
    """'Ontario Premier Doug Ford' -> 'Doug Ford'; 'Malinowski' -> the full name the article gave. None when unsure."""
    for n in BY_NAME:
        if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", raw) or (n == "Donald Trump" and re.search(r"\bDonald J\. Trump\b", raw)):
            return n
    ws = [x for x in raw.replace("’s", "").replace("'s", "").split() if x.strip(".,") not in TITLE and x not in TITLE]
    ws = [x.strip(",") for x in ws]
    if not ws:
        return None
    if len(ws) == 1:
        k = ws[0].lower()
        return full.get(k) or LAST.get(k)
    if 2 <= len(ws) <= 4 and all(len(x) > 1 for x in ws) and not any(x.isupper() and len(x) > 2 for x in ws):
        return " ".join(ws)
    return None


def _full_names(ps_):
    """surname -> the one full name with that surname in this article (dropped when two people share it)."""
    got, clash = {}, set()
    for t in ps_:
        for m in re.finditer(NAME, QUOTE.sub(" ", t)):
            ws = [x for x in m.group(0).replace("’s", "").replace("'s", "").split() if x not in TITLE and x.strip(".,") not in TITLE]
            if 2 <= len(ws) <= 4:
                k, n = ws[-1].lower(), " ".join(ws)
                if k in got and got[k] != n and not (got[k] in n or n in got[k]):
                    clash.add(k)
                elif k not in got:
                    got[k] = n
    for n in BY_NAME:
        if any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", t) for t in ps_):
            k = n.split()[-1].lower()
            if k in got and got[k] != n and n not in got[k]:
                clash.add(k)
            got[k] = n
    return {k: v for k, v in got.items() if k not in clash}


def _role(name, ps_):
    """The person's job, in the article's own words ('Lucas Malinowski, president and CEO of Global Automakers of Canada')."""
    if name in BY_NAME and BY_NAME[name][1]:
        return BY_NAME[name][1]
    e = re.escape(name)
    for t in ps_:
        t = QUOTE.sub(" ", t)
        m = re.search(e + r",? (?:who is |the |is )?((?:[^,.;“”\"]|(?<=U)\.|(?<=S)\.|(?<=B)\.|(?<=C)\.){4,110}?)(?:,| said\b| told\b| who\b| which\b|(?<![A-Z])\.(?: |$))", t)
        if m and LEAD_ROLE.search(m.group(1)) and not re.match(r"(?:said|says|told|wrote|added|and|has|was|had|will|in|on|at)\b", m.group(1)):
            return m.group(1).strip()
        m = re.search(r"((?:[A-Za-zÀ-ÿ.\-’']+ ){1,6})" + e, t)
        if m and LEAD_ROLE.search(m.group(1)):
            r = re.sub(r"^.*?\b(?=(?:Canada|Canadian|U\.S\.|Ontario|Alberta|Quebec|B\.C\.|Manitoba|Saskatchewan|Nova|New|Federal|federal|White|Finance|Foreign|Trade|Industry|Defence|Treasury|Commerce|Health|Justice|"
                       r"Conservative|Liberal|NDP|Bloc|Green|Unifor|Toronto|Windsor|Mayor|MP|Senator|Sen\.|Premier|Minister|Secretary|Ambassador|President|Governor|Gov\.|national|president|spokes))", "", m.group(1), count=1).strip()
            if LEAD_ROLE.search(r):
                return r[:1].upper() + r[1:]
    return ""


def _trim(q):
    """Whole sentences only, up to MAX_WORDS. Never changes a word."""
    q = q.strip()
    if not re.match(r"[A-ZÀ-Þ0-9]", q):
        return None  # a fragment of a sentence
    had_comma = q.endswith(",")
    q = q.rstrip(",").strip()
    if len(q.split()) < MIN_WORDS:
        return None
    if len(q.split()) <= MAX_WORDS:
        return q if had_comma or re.search(r"[.!?…]$", q) else None
    keep = ""
    for s in re.split(r"(?<=[a-z0-9)%][.!?]) (?=[A-ZÀ-Þ])", q):
        if len((keep + " " + s).split()) > MAX_WORDS:
            break
        keep = (keep + " " + s).strip()
    return keep if len(keep.split()) >= MIN_WORDS and re.search(r"[.!?]$", keep) else None


def _stands_alone(before):
    """The quote is its own sentence in the article, not the tail of the reporter's. AP's 'if the U.S. did not respond with
    its own duties, "Trillions of Dollars of Construction work ... would immediately stop"' loses its "if" on a card."""
    b = QUOTE.sub("⟨Q⟩", before).rstrip()
    if not b or re.search(r"[.!?:⟩]$", b) or re.search(r"⟨Q⟩[,.]?$", b):
        return True
    return bool(re.search(rf"\b{VERB}(?: [^\s,.;]+){{0,5}},$", b)) and not re.search(r"\b(?:if|unless|when|because|although|while|that)\b[^.]*$", b, re.I)


def quotes_in(ps_):
    """[(speaker, quote, where)] from an article's paragraphs, only where the speaker is certain (see THE RULES)."""
    full, out, last = _full_names(ps_), [], None
    for i, t in enumerate(ps_):
        qs = [m.group(1) for m in QUOTE.finditer(t) if _stands_alone(t[:m.start()])]
        rest = QUOTE.sub(" ⟨Q⟩ ", t)
        if t.count("“") != t.count("”") or OLD.search(rest):
            last = None
            continue
        who = set()
        for m in re.finditer(rf"({NAME})(?:, [^⟨⟩]{{3,140}}?,)? (?:also |then |later |has )?{VERB}\b", rest):
            who.add(_person(m.group(1), full) or "?" + m.group(1))
        for m in re.finditer(rf"⟨Q⟩ ?,? ?{VERB} (?:[a-z\-]+ ){{0,4}}({NAME})", rest):
            who.add(_person(m.group(1), full) or "?" + m.group(1))
        if "White House" in rest and re.search(rf"White House(?: spokes\w+)? {VERB}\b", rest) and not any(not x.startswith("?") for x in who):
            who = {x for x in who if "White House" not in x} | ({"The White House"} if "spokes" not in rest else set())
        sure = {x for x in who if not x.startswith("?")}
        pron = re.search(rf"⟨Q⟩ ?,? ?(?:(?:he|she|the (?:premier|prime minister|president|minister|mayor|senator|leader|spokesperson)) {VERB}|{VERB} (?:he|she))\b", rest, re.I)
        speaker = None
        if len(who) == 1 and len(sure) == 1:
            speaker = next(iter(sure))
        elif not who and pron and last and last[0] == i - 1:
            others = {_person(m.group(0), full) for m in re.finditer(NAME, rest)} - {None, last[1]}
            if not {o for o in others if o in full.values() or o in BY_NAME}:
                speaker = last[1]
        last = (i, speaker) if speaker else None
        if not speaker or not qs:
            continue
        m = WHERE.search(rest)
        for q in qs:
            g = _trim(q)
            if g:
                out.append((speaker, g, m.group(0) if m else ""))
    return out


# the line that takes a position says more than the scene-setting around it
STAND = re.compile(r"\b(must|needs? to|have to|should|will not|won.t|never|refuse|fight|demand|stand up|whatever it takes|wrong|unfair|unacceptable|call(?:ing)? on|urge|reject|protect|retaliat\w+|catastroph\w+|proud|sorry)\b", re.I)


def strength(q):
    return min(3, len(STAND.findall(q))) + (1 if 12 <= len(q.split()) <= 36 else 0)


def _cat(name, role):
    if name in BY_NAME:
        return BY_NAME[name][2]
    if name == "The White House":
        return "us"
    if BIZ_ROLE.search(role) and not re.search(r"\b(minister|premier|MP|MPP|MLA|senator|critic)\b", role):
        return "biz"
    if US_ROLE.search(role):
        return "us"
    if re.search(r"\bpremier\b", role, re.I):
        return "premier"
    if CA_ROLE.search(role) or re.search(r"\b(MP|MPP|MLA|MNA|critic)\b", role):
        return "mp"
    return "intl"


def from_article(url, outlet, dt):
    if SKIP_URL.search(url):
        return []
    x = ap.curl(url)
    ps_ = paragraphs(x)
    got = []
    for name, q, where in quotes_in(ps_):
        role = "" if name == "The White House" else _role(name, ps_)
        if name != "The White House" and (not role or not LEAD_ROLE.search(role) or (name not in BY_NAME and NOT_LEADER.search(role)) or len(role) > 100):
            continue
        # a job title that says nothing on its own ("President", "Ambassador to the") is not enough to know who this is
        if name != "The White House" and (len(role.split()) < 2 or re.search(r"\b(?:to|of|for|the|and|at|in|with)$", role)):
            continue
        got.append({"name": name, "role": re.sub(r"^an? ", "", role) or "Official statement", "cat": _cat(name, role), "quote": q, "where": where, "outlet": outlet, "url": url, "iso": dt.isoformat()})
    return got


# ----- photos
PHOTOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "live", "people.json")


def _alone(cap, name):
    """The caption opens with this person and names nobody else."""
    c = re.sub(r"\([^)]*\)\.?\s*$", "", cap or "").strip()
    if re.search(r"\.(?:jpe?g|png|webp|gif)\b", c, re.I):  # a file name ("Mark Carney Susan.JPG") is not a caption
        return False
    if not re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", c[:90]) or re.search(r"\b(with|and|left|right|alongside|beside|next to|protest\w*|cut-?out|effigy|poster|screen|supporters?|mural|depict\w*|meets?|greets?|shakes?|embraces?)\b", c, re.I):
        return False
    for m in re.finditer(NAME, c):
        n = _person(m.group(0), {})
        if n and n != name and (n in BY_NAME or (len(n.split()) >= 2 and not ap.SCENE_PROPER.search(n) and n not in name and name not in n and m.start() < 90)):
            return False
    return True


# MORE PHOTOS (Hannah, Fri Jan 1, 2027: "For On the Record, I love the photos you're putting in. Can you find more?").
# The same few voices (industry and union leaders) showed initials in every edition, because photos came only from the
# day's own reports. Now, in order: the day's news photos; an official portrait; a wider news search on the name. And
# leaders who are quoted often keep up to POOL different news photos, which take turns (ROTATE_H hours each).
POOL, ROTATE_H, LOOK_H = 4, 6, 6
# Portraits saved with the site, each checked by eye against the organization's own page. The job must match too, so a
# namesake never gets the wrong face. name: (file, credit, what the person's role must mention, the page it came from)
PORTRAITS = {
    "Beth Burke": ("img/portraits/beth-burke.jpg", "Canadian American Business Council", r"Canadian American Business Council|CABC", "https://cabc.co/our-leadership-team/"),
    "Brian Kingston": ("img/portraits/brian-kingston.jpg", "Canadian Vehicle Manufacturers’ Association", r"Vehicle Manufacturers|CVMA", "https://www.cvma.ca/about/"),
    "Flavio Volpe": ("img/portraits/flavio-volpe.jpg", "Automotive Parts Manufacturers’ Association", r"Parts Manufacturers|APMA", "https://www.apma.ca/about"),
    "Lana Payne": ("img/portraits/lana-payne.jpg", "Unifor", r"Unifor|union", "https://www.unifor.org/about-us/meet-leadership"),
    "Mike Morrice": ("img/portraits/mike-morrice.jpg", "Green Party of Canada", r"Green", "https://www.greenparty.ca/en/mike-morrice"),
    "Lucas Malinowski": ("img/portraits/lucas-malinowski.jpg", "Canadian Auto Dealer", r"Global Automakers", "https://canadianautodealer.ca/2026/06/gac-names-lucas-malinowski-as-new-president-and-ceo/"),
}
# A statement from the White House, or from a spokesperson nobody has a photo of, shows the building, never another person.
HOUSE = ("img/portraits/white-house.jpg", "Wikimedia Commons")
# Official pages that print each person's name with their picture: (page, credit, what the role must mention)
OFFICIAL = [
    ("https://www.pm.gc.ca/en/cabinet", "Prime Minister of Canada", r"(?i)\bminister\b|secretary of state"),
    ("https://www.unifor.org/about-us/meet-leadership", "Unifor", r"Unifor"),
    # the NDP leader has no House of Commons portrait when he isn't a sitting MP (Hannah, Sat Jan 2, 2027: "there's no
    # picture for Avi Lewis"): the party's own team page
    ("https://www.ndp.ca/team/", "NDP", r"(?i)^(?!.*\b(?:spokes\w+|provincial|ontario|b\.c\.|alberta|manitoba)\b).*\b(?:NDP|New Democrat\w*)\b"),
    # the U.S. cabinet (Hannah, Sat Jan 2, 2027: "there's no picture of Marco Rubio. That should be easy to get")
    ("https://www.whitehouse.gov/administration/the-cabinet/", "The White House",
     r"(?i)^(?!.*\b(?:spokes\w+|deputy|former|adviser)\b).*(?:\bsecretary\b|attorney general|trade representative|\bdirector of|administrator|\bambassador\b)"),
]
MPS = "https://www.ourcommons.ca/members/en/search/xml"
_PAGES = {}


def _page(u):
    if u not in _PAGES:
        _PAGES[u] = ap.curl(u) or ""
    return _PAGES[u]


def _plain(t):
    import unicodedata
    return re.sub(r"[^a-z]+", " ", unicodedata.normalize("NFD", t or "").encode("ascii", "ignore").decode().lower()).strip()


def _named_img(x, page, name):
    """The picture on an official page whose own alt text is this person's full name."""
    from html import unescape
    from urllib.parse import urljoin
    for t in re.findall(r"(?is)<img\b[^>]*>", x):
        alt, src = re.search(r'\balt="([^"]*)"', t), re.search(r'\bsrc="([^"]+)"', t)
        if alt and src and re.fullmatch(re.escape(_plain(name)) + r"(?: s)?(?: (?:headshot|portrait|photo))?", _plain(unescape(alt.group(1)))):
            return urljoin(page, unescape(src.group(1)))
    return None


def _mp_img(name):
    """The House of Commons' own portrait of a sitting MP: one MP with exactly this name, or nothing."""
    ids = [m.group(1) for m in re.finditer(r"<PersonId>(\d+)</PersonId>.*?<PersonOfficialFirstName>(.*?)</PersonOfficialFirstName><PersonOfficialLastName>(.*?)</PersonOfficialLastName>", _page(MPS), re.S)
           if _plain(m.group(2) + " " + m.group(3)) == _plain(name)]
    if len(ids) != 1:
        return None
    m = re.search(r'/Content/Parliamentarians/Images/OfficialMPPhotos/[^"\s]+\.jpg', ap.curl(f"https://www.ourcommons.ca/members/en/{ids[0]}") or "")
    from html import unescape
    from urllib.parse import quote
    return "https://www.ourcommons.ca" + quote(unescape(m.group(0))) if m else None  # accents in the file name (Yves-François Blanchet)


def official_photo(name, role, cat, imgdir):
    """(picture, credit, page) from the person's own organization, or None."""
    import autoupdate as au
    role = role or ""
    if name in PORTRAITS:
        f, credit, rx, page = PORTRAITS[name]
        if re.search(rx, role) and os.path.exists(os.path.join(os.path.dirname(PHOTOS), "..", f)):
            return f, credit, page
    for page, credit, rx in OFFICIAL:
        u = _named_img(_page(page), page, name) if re.search(rx, role) or (cat == "mp" and "pm.gc.ca" in page) else None
        src = au.save_thumb(u, imgdir, least=130) if u else None
        if src:
            return src, credit, page
    if cat in ("mp", "pm") and not re.search(r"\b(MPP|MLA|MNA|spokes\w+|mayor|premier)\b", role):
        u = _mp_img(name)
        src = au.save_thumb(u, imgdir, least=130) if u else None
        if src:
            return src, "House of Commons", "https://www.ourcommons.ca/members/en"
    return None


def _news_photo(u, name, imgdir, now):
    """This report's main picture, when its caption shows this person alone and there is a face in it."""
    import autoupdate as au
    pi = ap.page_info(u) or {}
    cap = pi.get("caption") or ""
    if not pi.get("img") or not _alone(cap, name) or ap.GENERIC_IMG.search(pi["img"]) or ap.unfit_photo(cap):
        return None
    src = au.save_thumb(pi["img"], imgdir)
    f = os.path.join(imgdir, os.path.basename(src)) if src else ""
    if not src or ap._graphic(f) or ap.people_in(f) is not True:
        return None
    return {"src": src, "credit": pi.get("site") or "", "caption": cap[:240], "url": u, "at": now.isoformat()}


def _org(role):
    """The organization in a job title: 'president of the Canadian Federation of Independent Business' -> its name."""
    runs = re.findall(r"[A-ZÀ-Þ][\w’'.\-]*(?: (?:(?:of|and|for|the|des?|du) )*[A-ZÀ-Þ][\w’'.\-]*)+|\b[A-Z]{3,}\b|Unifor", role or "")
    runs = [x for x in runs if x not in {"CEO", "COO", "CFO", "MPP", "MLA", "MNA"}]
    return max(runs, key=len) if runs else ""


def _search_photo(name, role, imgdir, now):
    """A wider news search. The report must name the person's organization too: a search for Dan Kelly of the small-business
    federation first brought back a comedian with the same name (Jan 1, 2027)."""
    org = _org(role)
    if not org:
        return None
    for r in [r for r in ap._news_search(f"{name} {org}") if (now - r[0]).days < 730][:10]:
        if _plain(org) not in _plain(re.sub(r"<[^>]+>", " ", ap.curl(r[3]) or "")):
            continue
        p = _news_photo(r[3], name, imgdir, now)
        if p:
            return p
    return None


def _same_look(a, b):
    x, y = ap._look(a), ap._look(b)
    return x is not None and y is not None and bin(x ^ y).count("1") <= 6


def _turn(pool, now):
    """Whose turn it is: a different photo every ROTATE_H hours, the same one for every card in between."""
    return pool[int(now.timestamp() // (ROTATE_H * 3600)) % len(pool)]


def photo_of(name, book, items, imgdir, now, seen_urls, role="", cat=""):
    """A photo of this person (see THE RULES and MORE PHOTOS), or None. book[name] = {"photos": [...], "looked": time}"""
    b = book.get(name) or {}
    if "src" in b:  # the book as it was kept before Jan 1, 2027: one photo each
        b = {"photos": [b], "looked": ""}
    here = lambda p: os.path.join(imgdir, os.path.basename(p["src"]))
    pool = [p for p in b.get("photos") or [] if os.path.exists(here(p)) and (now - datetime.fromisoformat(p["at"])).days < 14]
    looked = b.get("looked") or ""
    due = not looked or (now - datetime.fromisoformat(looked)).total_seconds() > LOOK_H * 3600
    if due:
        last = name.split()[-1]
        urls = list(seen_urls) + [r[3] for r in sorted(items, key=lambda r: r[0], reverse=True) if re.search(r"\b" + re.escape(last) + r"\b", r[2] or "")][:40 if name in BY_NAME else 8]
        have, new = {p["url"] for p in pool}, []
        for u in dict.fromkeys(urls):
            p = _news_photo(u, name, imgdir, now) if u not in have else None
            if p and not any(_same_look(here(p), here(o)) for o in pool + new):
                new.append(p)
                if len(new) >= (2 if name in BY_NAME else 1):
                    break
        pool = (new + pool)[:POOL]
        if not pool and name not in BY_NAME and not official_photo(name, role, cat, imgdir):
            p = _search_photo(name, role, imgdir, now)
            pool = [p] if p else []
        looked = now.isoformat()
    book[name] = {"photos": pool, "looked": looked}
    if pool:
        return _turn(pool, now)
    got = official_photo(name, role, cat, imgdir)
    return {"src": got[0], "credit": got[1], "url": got[2]} if got else None


# ----- the section
def record(out, items, now, imgdir, prev):
    """out["record"] = {"groups": [{"title", "url", "quotes": [...]}], "at"}; returns the photo files to keep."""
    auto = out.get("auto") or {}
    fresh = [(r[0], r[1], ap.clean(r[2] or ""), r[3]) for r in items if r[0] and timedelta(0) <= now - r[0] < timedelta(hours=MAX_HOURS)]
    import autoupdate as au
    tops = [s for s in (auto.get("stories") or []) + (auto.get("more") or []) if not ap.CRIME_HEAD.search(s.get("title") or "") and not ap.SPORT.search(s.get("title") or "")][:4]
    groups, used_q, seen_urls = [], set(), []
    jobs = []
    for s in tops:
        urls = {r["url"].split("?")[0]: (r["url"], r["outlet"], datetime.fromisoformat(r["iso"])) for r in s.get("reports") or [] if r.get("iso")}
        words, heads_seen = ap._link_words(s.get("title") or ""), {re.sub(r"\W", "", (r.get("title") or "").lower()) for r in s.get("reports") or []}
        for d, o, t, u in sorted(fresh, reverse=True):
            same = (ap.CA_TARIFFS.search(t) if s.get("on_canada") else len({x for x in ap._link_words(t) & words if x not in ap.STOCK_WORDS and not ap.is_place(x) and x not in COMMON}) >= 2)
            k = re.sub(r"\W", "", t.lower())
            if same and k not in heads_seen and len(urls) < 34:
                heads_seen.add(k)
                urls.setdefault(u.split("?")[0], (u, au.clean_outlet(o), d))
        jobs.append((s, list(urls.values())))
    # leaders' own words elsewhere: reports that name one of them in the headline
    lead_rx = re.compile(r"\b(" + "|".join(re.escape(n.split()[-1]) for n, _, _ in KNOWN) + r"|premier|minister|Unifor)\b")
    also = [(u, au.clean_outlet(o), d) for d, o, t, u in sorted(fresh, reverse=True) if lead_rx.search(t) and ap.CANADIAN_OUTLET.search(au.clean_outlet(o)) and not ap.CRIME_HEAD.search(t) and not ap.SPORT.search(t + u)][:40]

    def read(j):
        try:
            return from_article(*j)
        except Exception as e:
            print("on the record:", e)
            return []

    def pick(found, cap, have=()):
        """One quote a person: the newest report's, an official statement or a told-to-a-newsroom quote first."""
        best = {}
        for q in sorted(found, key=lambda q: (q["iso"], strength(q["quote"])), reverse=True):
            k = re.sub(r"\W", "", q["quote"].lower())[:60]
            if q["name"] in best or q["name"] in have or k in used_q:
                continue
            best[q["name"]] = q
        if "The White House" in best and any("White House" in q["role"] for q in best.values()):
            del best["The White House"]  # its spokesperson already speaks for it
        got = sorted(best.values(), key=lambda q: (ORDER.get(q["cat"], 9), q["name"] not in BY_NAME))[:cap]
        for q in got:
            used_q.add(re.sub(r"\W", "", q["quote"].lower())[:60])
        return got
    with ThreadPoolExecutor(8) as ex:
        for s, js in jobs:
            found = [q for got in ex.map(read, js) for q in got]
            words = ap._link_words(s.get("title") or "")
            for g in ((prev.get("record") or {}).get("groups") or []):  # voices already found on this story today stay
                if g["title"] and ((s.get("on_canada") and g.get("on_canada")) or len({x for x in words & set(g.get("words") or []) if x not in COMMON and x not in ap.STOCK_WORDS}) >= 2):
                    found += [q for q in g["quotes"] if now - datetime.fromisoformat(q["iso"]) < timedelta(hours=MAX_HOURS)]
            qs = pick(found, PER_STORY)
            seen_urls += [q["url"] for q in qs]
            if len(qs) >= 2 and len(groups) < STORIES:
                groups.append({"title": s["title"], "url": s["url"], "on_canada": bool(s.get("on_canada")), "words": sorted(words), "quotes": qs})
            else:
                for q in qs:
                    used_q.discard(re.sub(r"\W", "", q["quote"].lower())[:60])
        shown = {(g["title"], q["name"]) for g in groups for q in g["quotes"]}
        found = [q for got in ex.map(read, also) for q in got if q["name"] in BY_NAME or q["cat"] in ("mp", "premier", "pm")]
    # the Prime Minister's own statements (pm.gc.ca)
    for p in out.get("otr") or []:
        m = re.match(r"[“\"](.+)", p.get("summary") or "")
        if p.get("cat") == "pm" and m and not ROUTINE.search(p.get("hed") or ""):
            g = _trim(re.sub(r"[^.!?]*…$", "", m.group(1)).strip().rstrip("”\"")) if "…" in m.group(1) else _trim(m.group(1).rstrip("”\""))
            if g:
                found.append({"name": "Mark Carney", "role": "Prime Minister of Canada", "cat": "pm", "quote": g, "where": "in an official statement", "outlet": "Prime Minister of Canada", "url": p["href"], "iso": p["iso"], "about": p.get("hed")})
    top_names = {q["name"] for g in groups[:1] for q in g["quotes"]}
    rest = pick(found, ALSO, top_names)
    if rest:
        groups.append({"title": "", "url": "", "quotes": rest})
    try:
        book = json.load(open(PHOTOS, encoding="utf-8"))
    except Exception:
        book = {}
    files = set()
    heads = {r[3]: r[2] for r in fresh}
    for g in groups:
        for q in g["quotes"]:
            q["t"] = ap.w.eastern(datetime.fromisoformat(q["iso"]))
            if not g["title"]:
                q["about"] = q.get("about") or heads.get(q["url"], "")
            q["initials"] = "".join(x[0] for x in q["name"].replace("The ", "").split()[:2]).upper()
            ph = photo_of(q["name"], book, [r for r in items if r[0]], imgdir, now, seen_urls, q["role"], q["cat"]) if q["name"] != "The White House" else None
            if not ph and "White House" in q["name"] + " " + q["role"]:
                ph = {"src": HOUSE[0], "credit": HOUSE[1]}
            if ph:
                q["photo"], q["credit"] = ph["src"], au.clean_outlet(ph["credit"].replace("CTVNews", "CTV News"))
                files.add(os.path.basename(ph["src"]))
    for n in list(book):  # the photos on file stay for next time, for 14 days
        ps_ = [p for p in (book[n].get("photos") or ([book[n]] if "src" in book[n] else [])) if (now - datetime.fromisoformat(p["at"])).days < 14]
        if ps_ or (book[n].get("looked") and (now - datetime.fromisoformat(book[n]["looked"])).days < 2):
            book[n] = {"photos": ps_, "looked": book[n].get("looked") or ""}
        else:
            del book[n]
    files |= {os.path.basename(p["src"]) for b in book.values() for p in b["photos"]}
    json.dump(book, open(PHOTOS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if not any(g["title"] for g in groups):  # a quiet run: the last good one stays, for up to 18 hours
        old = prev.get("record") or {}
        if old.get("groups") and (now - datetime.fromisoformat(old["at"])).total_seconds() < 18 * 3600:
            out["record"] = old
            return files | {os.path.basename(q["photo"]) for g in old["groups"] for q in g["quotes"] if q.get("photo")}
    out["record"] = {"at": now.isoformat(), "groups": groups}
    print("on the record:", [(g["title"][:40], [q["name"] for q in g["quotes"]]) for g in groups])
    return files
