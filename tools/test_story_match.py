"""Checks for two rules Hannah set on U.S. Election Night, Tue Nov 3, 2026. Run: python3 tools/test_story_match.py
Every headline here is a real one published that night.

1. ONE STORY, ITS OWN SUBJECT: a country's name never pulls a story into another (The Hub's opinion piece on Jewish
   Canadians leaving for the U.S. was shown under the midterms story).
2. PROJECTIONS: every network's race call is found, credited to the network that made it, and never confused with a
   forecast, a poll or a hope.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import autopilot as ap  # noqa: E402

fails = 0


def check(ok, what):
    global fails
    print(("ok    " if ok else "FAIL  ") + what)
    fails += 0 if ok else 1


# 1. one story, its own subject
ev = next(e for e in ap.BIG_EVENTS if e[0] == "U.S. midterm elections")
key = "event-u-s-midterm-elections-2026-11-03"
ap.STORY_MATCH[key] = (re.compile(ev[3], re.I), re.compile(ev[4], re.I))
words = ap.subject_words(["U.S.", "midterm", "elections", "midterms"])
check("U.S." not in words and "elections" not in words, f"the election's match words carry no country or everyday word: {words}")
about = ap.on_subject(key, words)
check(not about("‘There are no consequences’: Why Jewish Canadians are leaving for the U.S."), "an opinion piece that only names the U.S. is not about the election")
check(not about("Canadian Senate defeats bill on infrastructure projects"), "the Canadian Senate and 'projects' are not the U.S. election")
check(about("Democrats will win control of the House, CNN projects"), "a race call is about the election")
check(about("GOP Sen. Ashley Moody wins special Senate election for Marco Rubio’s old seat in Florida"), "a Senate result is about the election")
check(ap.subject_words(["Canada", "EU", "summit"]) == ["summit"], "Canada and EU are never match words on their own")

# 2. projections
cases = [
    ("Democrats will win control of the House, CNN projects", "CNN", True, "Control of the House"),
    ("Florida voters will send Republican Sen. Ashley Moody back to Washington, CNN’s Decision Desk projects", "CNN", True, "Florida · Senate"),
    ("Fox News projects Georgia Dem Keisha Lance Bottoms will be first Black woman governor in US history", "Fox News", True, "Georgia · Governor"),
    ("Democratic Gov. Josh Shapiro will win reelection in Pennsylvania, ABC News projects", "ABC News", True, "Pennsylvania · Governor"),
    ("Democrat Andrews projected to win South Carolina Senate seat", "The Hill", False, "South Carolina · Senate"),
]
for head, net, named, race in cases:
    p = ap.parse_projection(head, "The Hill")
    check(bool(p) and p["net"] == net and p["named"] == named and ap.proj_race(head) == race, f"{head[:60]}… -> {net}, {race}")
for head in ["Hakeem Jeffries says Democrats are on ‘brink’ of winning House majority", "Fox News predicts a Democratic House majority",
             "Rep. Katherine Clark says Democrats are on track to win control of the House tonight", "City projects $2 billion transit plan",
             "Democrats flip GOP seats as party pushes for House control"]:
    check(ap.parse_projection(head, "NBC News") is None, f"not a call: {head[:60]}")

# 3. THE MORNING AFTER (Hannah, Wed Nov 4, 2026): the results headline leads, not overnight race calls or market side stories
from datetime import datetime as _dt
from zoneinfo import ZoneInfo as _Z
_et = _Z("America/Toronto"); _since = _dt(2026, 11, 4, 5, tzinfo=_et)
ap.FRONTS = [{"o": "CBC News", "ca": True, "h": ["U.S. midterms: Democrat leaders to detail next steps after taking Congress in blue wave"]},
             {"o": "CTV News", "ca": True, "h": ["Blue wave crashes over American politics in midterm that rebukes Trump policies"]}]
_rows = [(_dt(2026, 11, 4, 10, 18, tzinfo=_et), "CBS News", "Stocks soar after Democrats take control of Congress", "https://www.cbsnews.com/a"),
         (_dt(2026, 11, 4, 10, 10, tzinfo=_et), "NBC News", "El-Sayed wins Michigan Senate seat, NBC News projects", "https://www.nbcnews.com/b"),
         (_dt(2026, 11, 4, 9, 47, tzinfo=_et), "CTV News", "Blue wave crashes over American politics in midterm that rebukes Trump policies", "https://www.ctvnews.ca/c"),
         (_dt(2026, 11, 3, 19, 0, tzinfo=_et), "CBC News", "Polls close in key states: what to watch tonight", "https://www.cbc.ca/d")]
_ev = ap.BIG_EVENTS[0]
_pick = ap.morning_headline(_rows, re.compile(_ev[3], re.I), re.compile(_ev[4], re.I), _since)
check(bool(_pick) and _pick[1] == "CTV News", "the morning after, the results headline leads (not stocks, one race or last night)")
check(not ap.big_news_day([{"event_day": _ev[0], "aftermath": True, "fronts": 3, "fronts_ca": 1}]), "the morning after, the event no longer stands alone")
check(ap.big_news_day([{"event_day": _ev[0], "aftermath": True, "fronts": 12, "fronts_ca": 6}]),
      "the day after, while the front pages here and abroad still lead with it, it stands alone (Nov 4, 2026)")
_rows2 = [(_dt(2026, 11, 4, 15, 21, tzinfo=_et), "Global News", "Canada’s focus ‘hasn’t changed’ despite U.S. midterm blue wave, minister says", "https://globalnews.ca/e"),
          (_dt(2026, 11, 4, 15, 40, tzinfo=_et), "Narcity", "Alberta Premier Smith says U.S. midterm results 'vindicate' her approach to tariffs", "https://www.narcity.com/f"),
          (_dt(2026, 11, 4, 13, 0, tzinfo=_et), "CBS News", "Midterm fallout begins after Democrats win control of Congress", "https://www.cbsnews.com/g")]
_pick2 = ap.morning_headline(_rows2, re.compile(_ev[3], re.I), re.compile(_ev[4], re.I), _since)
check(bool(_pick2) and _pick2[1] == "CBS News", "the day after, the result leads, never a reaction ('minister says', 'vindicate')")
check(ap.file_photo("Carney and Trump at the G7 summit in Evian-les-Bains, France, on Tuesday, June 16, 2026.", _dt(2026, 11, 4, tzinfo=_et)),
      "a photo dated months ago is a file photo")
check(ap.proj_race("Bonck wins House election for Hunt’s Texas seat") == "Texas · House", "one state's House seat is not control of the House")
check(ap.big_news_day([{"event_day": _ev[0]}]), "on the night, the event stands alone")
_st = {"aftermath": True, "after_since": _since.isoformat(), "title": "kept"}
_calls = [{"race": "Michigan · Senate", "call": "El-Sayed wins Michigan Senate seat, NBC News projects", "net": "NBC News", "named": True, "via": "",
           "url": "https://www.nbcnews.com/b", "seen": _dt(2026, 11, 4, 10, 10, tzinfo=_et).isoformat(), "t": "Wed 10:10 a.m.", "w": 2},
          {"race": "Control of the House", "call": "Democrats will win control of the House, CNN projects", "net": "CNN", "named": True, "via": "",
           "url": "https://www.cnn.com/x", "seen": _dt(2026, 11, 3, 23, 0, tzinfo=_et).isoformat(), "t": "Tue 11:00 p.m.", "w": 3}]
ap.lead_with_projection(_st, _calls, _dt(2026, 11, 4, 10, 30, tzinfo=_et))
check(_st["title"] == "kept" and _st.get("tag") != "Breaking", "the morning after, a single race call or last night's call never leads as Breaking")


# 3. CANADA LEADS (Hannah, Fri Nov 6, 2026): today's real top three, as the code had them
tesla = {"title": "Musk says Tesla will end Cybertruck production next year", "canada": "none", "independent": 5, "tag": "Breaking", "judgment": "national"}
arch = {"title": "Trump moves to make Oval Office a national monument to prevent future major changes", "canada": "none", "independent": 5, "tag": "Breaking", "judgment": "national"}
budget = {"title": "Federal budget funds team to manage N.W.T. major projects", "canada": "canadian", "independent": 12, "tag": "Breaking", "judgment": "national", "theme": "Federal budget"}
top = ap.canada_leads([tesla, arch, budget])
check(top[0] is budget, "a Canadian story with 12 newsrooms leads over U.S. stories with 5")
check(tesla["tag"] == "Developing" and arch["tag"] == "Developing", "a story from abroad with no Canadian tie and under six sources is not Breaking beside it")
check(budget["tag"] == "Breaking", "the Canadian story keeps its Breaking tag")
big = {"title": "Big world story", "canada": "none", "independent": 9, "tag": "Breaking", "judgment": "national"}
small_ca = {"title": "Canadian story", "canada": "canadian", "independent": 4, "tag": "Breaking", "judgment": "national"}
top = ap.canada_leads([big, small_ca])
check(top[0] is big and big["tag"] == "Breaking", "a story from abroad with six sources or more keeps its place and tag")
ams = {"title": "Protesters break into Microsoft data centre site in Amsterdam", "canada": "none", "independent": 3, "tag": "Developing", "judgment": "national"}
jobs = {"title": "Unemployment rate rose to 6.7% in October, StatCan says", "canada": "canadian", "independent": 3, "tag": "Developing", "judgment": "national"}
b2 = dict(budget, tag="Breaking")
top = ap.canada_leads([b2, ams, jobs])
check([x["title"] for x in top] == [b2["title"], jobs["title"], ams["title"]], "a small story from abroad goes below every Canadian story at the top")
alone = [dict(tesla, tag="Breaking"), dict(arch, tag="Breaking")]
check(ap.canada_leads(alone)[0]["tag"] == "Breaking", "with no Canadian story at the top, nothing changes")

# 4. A CANADIAN EXCLUSIVE INSIDE A BIGGER STORY (Hannah, Wed Nov 11, 2026): CTV's Stellantis scoop, folded into the
# Stellantis story under a weaker headline, now leads it, credited to CTV, close to the top
from datetime import datetime as _d
_now = _d.fromisoformat("2026-11-12T00:45:00+00:00")
stel = {"title": "Former Local 444 president says Stellantis abandoning commitments made to auto workers", "canada": "canadian",
        "judgment": "national", "tag": "Developing", "newest": "2026-11-12T00:34:04+00:00", "independent": 3, "weight": 39, "reports": [
    {"outlet": "CTV News", "iso": "2026-11-12T00:34:04+00:00", "title": "Former Local 444 president says Stellantis abandoning commitments made to auto workers", "url": "https://www.ctvnews.ca/windsor/article/x/"},
    {"outlet": "CBC News", "iso": "2026-11-11T23:37:27+00:00", "title": "Ottawa had been aware of a possible Stellantis plant sale for months, source says", "url": "https://www.cbc.ca/news/politics/y"},
    {"outlet": "CP24", "iso": "2026-11-11T03:40:53+00:00", "title": "Carney government actively involved in talks leading to Stellantis plant sale: sources", "url": "https://www.cp24.com/news/canada/2026/11/11/z/"}]}
world = {"title": "Mississippi's Scott Colom secures Senate seat", "canada": "tie", "independent": 11, "carriers": 22, "judgment": "national",
         "newest": "2026-11-12T00:30:00+00:00", "weight": 54}
nv = {"title": "Nvidia's board preparing to oust CEO Jensen Huang, sources say", "canada": "tie", "judgment": "regional", "newest": "2026-11-12T00:20:00+00:00", "weight": 40}
ap.exclusive_inside([stel, world, nv], _now)
check(stel.get("scoop") and stel["scoop_outlet"] == "CTV News", "the newsroom that broke it (CTV, run on CP24) gets the Exclusive credit")
check(stel["title"].startswith("Carney government actively involved"), "the exclusive becomes the story's headline")
check(stel["reports"][0]["exclusive"] and "CBC News" in stel["exclusive"]["confirmed_by"], "its report goes first; CBC is listed as confirming it")
check(ap.top_rule(stel, _now) == 1.8, "a Canadian exclusive ranks under rule 1.8: ahead of news from abroad, in the top two")
check(not nv.get("scoop"), "a story from abroad is not made a Canadian exclusive")
order = [x["title"][:10] for x in sorted([stel, world, nv], key=lambda x: ap.top_rule(x, _now))]
check(order == [stel["title"][:10], world["title"][:10], nv["title"][:10]], "a big Canadian exclusive goes above news from abroad (Hannah, Nov 11, 2026)")
ca_bk = dict(world, title="Canadian breaking story", canada="canadian", tag="Breaking")
check(ap.top_rule(ca_bk, _now) < ap.top_rule(stel, _now) or ap.top_rule(ca_bk, _now) == 10, "Canadian breaking news still ranks above an exclusive")

# 5. CANADA'S OWN BIG STORY SHARES THE TOP (Hannah, Thu Nov 12, 2026): Nvidia led 10 front pages, and the Stellantis
# plant sale, leading 4 Canadian front pages, "should be in the top as well"
nvda = {"key": "nv", "title": "Nvidia sell-off continues after CEO Jensen Huang steps down", "canada": "tie", "judgment": "national",
        "independent": 13, "carriers": 20, "fronts": 10, "fronts_ca": 4, "weight": 50, "popular": 0, "url": "u1"}
stla = {"key": "st", "title": "Lobby records show high-level meetings with government officials and Stellantis, Roshel ahead of sale announcement",
        "canada": "canadian", "judgment": "national", "independent": 4, "carriers": 10, "fronts": 4, "fronts_ca": 4, "leads_ca": True,
        "weight": 63, "popular": 0, "url": "u2"}
check(ap.big_news_day([nvda]), "Nvidia, leading 10 front pages, is a big news day")
check(ap.shares_big_day(stla, nvda), "Stellantis, leading Canada's front pages, stays at the top beside it")
scoop = dict(stla, key="sc", fronts=1, fronts_ca=1, leads_ca=False, scoop=True)
check(not ap.shares_big_day(scoop, nvda), "a Canadian exclusive on one front page still moves to the Canada desk (Nov 3)")
check(not ap.shares_big_day(dict(stla, canus=True), nvda), "a Canada-U.S. story still moves to the Canadian angle box (Nov 3)")
check(not ap.shares_big_day(stla, dict(nvda, event_day="U.S. midterm elections")), "an election night still stands alone (Nov 3)")
check(not ap.shares_big_day(dict(stla, judgment="local"), nvda), "a local story never shares the top")
_auto = {}
ap._select(_auto, [nvda, stla], [nvda, stla], lambda x: 0)
check(_auto["top_n"] == 2 and [x["key"] for x in _auto["stories"][:2]] == ["st", "nv"], "both at the top: Stellantis first, then Nvidia")
check(not _auto["moved"], "Stellantis is not moved down")
soon = dict(stla, key="lv", fronts=0, fronts_ca=0, leads_ca=False,
            live={"state": "soon", "title": "Stellantis workers' union president speaks after meeting with industry minister"})
check(ap.shares_big_day(soon, nvda), "a Canadian story with a live update coming up shares the top, whatever its front pages")
_auto = {}
ap._select(_auto, [nvda, soon], [nvda, soon], lambda x: 0)
check([x["key"] for x in _auto["stories"][:2]] == ["lv", "nv"], "with the 4 p.m. update coming, Stellantis goes first")
check(not ap.shares_big_day(dict(soon, canus=True), nvda), "a live Canada-U.S. story still goes to the Canadian angle box")
# ... unless the big story abroad has a lot of Canadian content ("Unless that big story abroad has a lot of Canadian
# content or Canadian angles to it")
check(not ap.strong_ca_angle(dict(nvda, ca_angle={"specific": 2, "official": 0})), "two Canadian angle reports is not a lot")
nv_ca = dict(nvda, ca_angle={"specific": 3, "official": 0})
check(ap.strong_ca_angle(nv_ca), "three Canadian newsrooms tying it to Canada is a lot")
check(ap.strong_ca_angle(dict(nvda, ca_angle={"specific": 1, "official": 1})), "a statement from Ottawa plus a Canadian report is a lot")
_auto = {}
ap._select(_auto, [nv_ca, soon], [nv_ca, soon], lambda x: 0)
check([x["key"] for x in _auto["stories"][:2]] == ["nv", "lv"], "a big story abroad with a lot of Canadian angle keeps the lead; Stellantis sits beside it")
_auto = {}
ap._select(_auto, [nvda, scoop], [nvda, scoop], lambda x: 0)
check(_auto["top_n"] == 1 and _auto["moved"] and _auto["moved"][0]["to"] == "canada", "a smaller Canadian story still moves to the Canada desk")

# A WAR ABROAD HAS ITS OWN CANADIAN ANGLE (Hannah, Sat Jan 2, 2027: LeBlanc on tariffs was the Canadian angle on the Iran war)
_iran = {"key": "ir", "title": "A stark new year for Palestinians in Gaza as Israeli strikes kill at least 18", "canada": "none", "judgment": "national",
         "independent": 7, "carriers": 10, "fronts": 9, "fronts_ca": 5, "weight": 43, "popular": 0, "url": "i1", "reports": [
             {"title": "Iran launches retaliatory strikes across Gulf after U.S.-Israeli attacks"},
             {"title": "New U.S. and Israeli strikes on Iran put regional allies on edge"},
             {"title": "US-Israeli strikes hit Karbala religious site, killing 11 worshippers"}]}
_lebl = {"key": "lb", "title": "LeBlanc says Canada won\u2019t accept bad trade deal despite new U.S. tariff threat", "canada": "canadian", "canus": True,
         "judgment": "national", "independent": 6, "carriers": 8, "fronts": 1, "fronts_ca": 1, "weight": 56, "popular": 0, "url": "l1"}
_reg = ap.war_region(_iran["title"], [r["title"] for r in _iran["reports"]])
check(_reg and _reg[0] == "Middle East", "the Iran war is a war in the Middle East")
check(not ap.angle_fits(_lebl, _iran), "LeBlanc on tariffs is not the Canadian angle on the Iran war")
check(ap.angle_fits(_lebl, {"title": "Trump threatens higher auto tariffs on allies", "reports": []}), "LeBlanc on tariffs is the Canadian angle on a U.S. tariff story")
check(ap.angle_fits(_lebl, {"title": "Democrats win the House", "event_us": True, "event_day": "U.S. midterm elections"}), "on U.S. election night a Canada-U.S. story still goes in the angle (Nov 3)")
_auto = {}
ap._select(_auto, [_iran, _lebl], [_iran, _lebl], lambda x: 0)
check(_auto["moved"] and _auto["moved"][0]["to"] == "canada", "it moves to the Canada desk instead, not lost")
check(ap.war_angle_ok("Canada raises travel risk for Middle Eastern countries as conflict escalates", _reg), "Ottawa's Middle East travel warning is the Canadian angle")
check(not ap.war_angle_ok("Some Canadian Jews don\u2019t use Zionist label because Israel\u2019s foes have stigmatized it. But it must be reclaimed, say advocates", _reg), "a feature on a label is not")
check(not ap.war_angle_ok("Ottawa invites NATO chief to Arctic as it seeks to head off threats to sovereignty", _reg), "nor is the Arctic")
check(ap.war_region("Trump auto tariffs hit Canada", ["Trump auto tariffs hit Canada"]) is None, "a tariff story is not a war")
_row = '<tr><td><a href="https://travel.gc.ca/destinations/iran">Iran</a></td><td>Avoid all travel</td><td>2027-01-02 02:52</td></tr>'
_d = ap.parse_advisories(_row, _reg, ap.datetime(2027, 1, 2, 15, 0, tzinfo=ap.timezone.utc))
check(_d and _d["what"].startswith("Avoid all travel: Iran"), "Ottawa's own advisory is read from its table")
check(ap.parse_advisories(_row, _reg, ap.datetime(2027, 1, 9, 15, 0, tzinfo=ap.timezone.utc)) is None, "an old standing advisory is not news")

# A WAR IS ONE STORY, AND EACH FRONT IS ITS OWN (Hannah, Sat Jan 2, 2027: Gaza's headline led the Iran war)
import lead_check as _lw  # noqa: E402
_wr = [(None, f"Newsroom {i}", t, "") for i, t in enumerate(["Iran launches retaliatory strikes across Gulf after U.S.-Israeli attacks", "New U.S. and Israeli strikes on Iran put regional allies on edge",
       "Trump vows to strike Iran until military objectives \"completed\"", "Gen. Caine details U.S.-Israeli strikes on Iran", "U.S., Israel resume major attacks on Iran after 10 months of war",
       "Tehran retaliates after new US-Israeli strikes on Iran", "Explosions reported across Iran", "Carney calls for immediate ceasefire after renewed U.S.-Israeli strikes on Iran"])]
_gz = [(None, f"Newsroom {i}", "A stark new year for Palestinians in Gaza as Israeli strikes kill at least 18", "") for i in range(3)]
check([t[0] for t in _lw.war_themes(_wr + _gz)] == ["Iran war", "Gaza war"], "the Iran war is one story, Gaza its own beside it")
check(not _lw.war_themes(_gz), "routine war coverage is grouped as before")
check(not any(dict(_lw.WAR_PLACES)["Iran war"].search(r[2]) for r in _gz), "Gaza's report never joins the Iran story")
check(_lw.war_headline("Iran war", "U.S., Israel resume major attacks on Iran after 10 months of war"), "the war itself can be the headline")
check(not _lw.war_headline("Iran war", "Attacks across Iraq kill at least 42 as US-Israeli war on Iran resumes"), "another front is not the headline")
check(not _lw.war_headline("Iran war", "Takaichi urges diplomacy as U.S.-Israeli strikes on Iran threaten energy supplies"), "nor another country's reaction")

# A PHOTO OF SOME OTHER EVENT (Hannah, Sat Jan 2, 2027: "World leaders at G20" over the Iran war)
_ih = "Trump says Iran Supreme Leader Ayatollah Mojtaba Khamenei was killed in new round of strikes"
check(ap.other_event(_ih, "World leaders at G20."), "a G20 photo never illustrates the Iran war")
check(ap.other_event(_ih, "Prime Minister Mark Carney shakes hands with Mark Rutte"), "nor does a handshake")
check(not ap.other_event("Carney meets Trump at G7 summit in Evian", "Carney and Trump at the G7 summit"), "a summit story may use its own summit photo")
check(not ap.other_event(_ih, "Rescue workers search through the rubble of a building following U.S. and Israeli strikes in Mashhad, northeastern Iran."), "a photo of the strikes is fine")
check({"leader", "following"} <= ap.PHOTO_STOP, "'leader' and 'following' never tie a photo to a headline")
check(not _lw.war_headline("Iran war", "Iran war escalation threatens oil price surge and inflation shock"), "what the war does to oil prices is not the war's headline")
_n = ap.datetime(2027, 1, 2, 18, 0, tzinfo=ap.timezone.utc)
_wl = [(_n - ap.timedelta(minutes=m), o, t, o) for m, o, t in [(5, "A", "Iran launches drones at Haifa port"), (60, "B", "Trump says Iran Supreme Leader Khamenei killed in strikes"),
       (50, "C", "Iran's supreme leader Khamenei killed, Trump says"), (70, "D", "Supreme leader Khamenei is dead, Israel and U.S. say")]]
check(_lw.war_lead_order(_wl, _wl)[0][1] in "BCD", "the headline is the development most newsrooms report, not just the newest line")
for _s in ["Texas and South Carolina clash in an early season matchup of SEC heavyweights", "Brighton beats Man United 4-2 and rises to second in the Premier League",
           "IIHF World Junior Championship", "Canada moves Schultz to top power-play unit ahead of quarterfinal clash with Slovakia"]:
    check(ap.SPORT.search(_s), "no sports: " + _s[:50])
check(not ap.SPORT.search("SEC charges crypto exchange with fraud") and not ap.SPORT.search("Premier Doug Ford meets league of mayors"), "the securities regulator and a premier are not sports")
_br = {"brief": {"lines": ["Good afternoon.", "LeBlanc says Canada will not sign a bad trade deal, CTV News reports.", "Photos: Aftermath of strikes on Iran, Al Jazeera reports.", "That’s your brief."]},
       "auto": {"top_n": 1, "stories": [{"title": "Trump says Iran supreme leader killed", "outlet": "CP24", "summary": "U.S. President Donald Trump said Iran’s supreme leader was killed Saturday in a new round of strikes. More to come."}]}}
ap.brief_top(_br)
check(_br["brief"]["lines"][1].startswith("U.S. President Donald Trump said Iran") and not any("Photos:" in x for x in _br["brief"]["lines"]), "the brief opens with the top story and reads no photo galleries")
check(ap.file_photo("Carney, shown at a news conference in Ottawa on Dec. 16, has called for a ceasefire", _n) and not ap.file_photo("Trump speaks in Florida on Jan. 2", _n), "a picture dated two weeks ago is a file photo, year or no year")
# THE CANADA-U.S. SECTION KEEPS ITSELF CURRENT (Jan 2, 2027)
_pub = ap.datetime(2026, 12, 20, tzinfo=ap.timezone.utc)
check(str(ap.title_date("USTR hearing on CUSMA set for Jan. 12", _pub))[:10] == "2027-01-12", "'Jan. 12' in a December headline is next January")
check(ap.title_date("Canada marks tariffs that began on Nov. 5", _pub) is None, "a date that has passed is not coming up")
_tk = lambda t: [{"title": t, "iso": ap.datetime.now(ap.timezone.utc).isoformat(), "url": "x" + t, "outlet": "CBC News", "t": ""}]
check(ap.canus_changes(_tk("Trump raises tariffs on Canadian cars to 35 per cent"), {})[0]["topic"] == "autos", "a new rate goes under its own figure")
check(not ap.canus_changes(_tk("Ford calls for 35 per cent tariff on U.S. vehicles"), {}), "a demand is not a new rate")

# BIG DISRUPTIONS ARE ONE STORY (Hannah, Thu Nov 12, 2026: the Microsoft outage, 74 countries including Canada, was cut
# into scraps and never reached the top)
import lead_check as lc  # noqa: E402
_rows = [(None, "ABC News", "Microsoft Outlook outage stretches on for hours", ""),
         (None, "CTV News", "Microsoft outage impacting hospitals, universities and Via Rail services", ""),
         (None, "NPR", "Is Outlook down? Widespread outage hits Microsoft email and other apps", ""),
         (None, "Toronto Star", "Toronto hospital network declares Code Grey amid Microsoft outage", ""),
         (None, "CBC News", "Microsoft says services being slowly restored after widespread outages across its platforms", ""),
         (None, "CTV News", "Microsoft is offering voluntary buyouts to about 60,000 employees", ""),
         (None, "Global News", "Nvidia shares down after CEO steps down", "")]
_th = lc.disruption_themes(_rows)
check([t[0] for t in _th] == ["Microsoft outage"], f"the outage headlines make one theme, named for the company: {[t[0] for t in _th]}")
_ra, _rb = _th[0][2], _th[0][3]
check(all(_ra.search(t) and _rb.search(t) for _, _, t, _ in _rows[:5]), "every outage headline (Outlook, Code Grey, services restored) joins it")
check(not (_ra.search(_rows[5][2]) and _rb.search(_rows[5][2])), "Microsoft's buyouts are not part of the outage")
check(not lc.disruption_themes(_rows[:2]), "two newsrooms are not enough to make a disruption a theme")
check(not lc.disruption_themes([(None, o, "Nvidia shares down after CEO steps down", "") for o in ("A", "B", "C", "D")]),
      "shares down and a CEO stepping down are not an outage")

# ELECTION NIGHT, FOUND BY ITSELF (Hannah, Mon Dec 7, 2026: the federal byelections should have led the page)
from datetime import timezone as _tz
_night = _dt(2026, 12, 8, 1, 57, tzinfo=_tz.utc)  # 8:57 p.m. Eastern, Dec. 7
_fronts = [{"o": o, "ca": True, "h": [h]} for o, h in [
    ("CTV News", "Federal byelections in Ontario, Quebec and Saskatchewan send voters to the polls. Live updates here."),
    ("CP24", "Voters head to the polls in Scarborough North as Canadians vote in 6 federal byelections. Live updates here"),
    ("National Post", "Monday byelections to test Carney's popularity in Quebec after PQ win")]]
_saved = ap.BIG_EVENTS
ap.BIG_EVENTS = [e for e in _saved if e[0] != "Federal byelections"]  # as if nobody had listed it
_found = ap.election_days([], _fronts, _night)
check(bool(_found) and _found[0][0] == "Federal byelections" and _found[0][1] == "2026-12-07",
      "federal byelections tonight become an event day without being listed by hand")
check(not ap.election_days([], [{"o": "CBC News", "ca": True, "h": ["Ontario calls byelection for March 3"]},
                                {"o": "CTV News", "ca": True, "h": ["Toronto mayoral byelection: voters head to the polls tonight"]}], _night),
      "a byelection being called, or a mayor's race, is not an election night")
ap.BIG_EVENTS = _saved
check(not ap.election_days([], _fronts, _night), "an election already listed in BIG_EVENTS is never made twice")
check(ap.event_until("Federal byelections") >= 5 and ap.event_day_tag("Federal byelections", _night.astimezone(_Z("America/Toronto"))) == "Election night",
      "an election night runs past midnight, tagged Election night")
check(bool(ap.EVENT_RESULT_STATED.search("Liberals hold Scarborough North in federal byelection")), "a Canadian byelection result is a result")
check(bool(ap.parse_projection("Conservatives flip Brantford—Brant South seat", "CBC News")), "a Canadian seat call is a projection")

# CANADIAN POLITICS NEAR THE TOP (Hannah, Wed Dec 9, 2026)
check(ap._same_story("Carney government releases new foreign policy document focused on economy",
                     "Carney government's foreign policy reboot focuses on 'autonomy' and 'resilience'"),
      "the same politics story told twice is one story")
check(not ap._same_story("Carney government releases new foreign policy document focused on economy",
                         "Carney government says Governor General is 'entitled to her views' on Gaza war crimes allegations"),
      "two different Carney government stories stay two")
_desk = ap.politics_desk({"auto": {"stories": [{"title": "Alberta premier acknowledges 'hurt feelings' after UCP president quits over board vote", "url": "https://x/top", "reports": []}]},
                          "desks": [{"desk": "politics", "title": "Alberta premier acknowledges ‘hurt feelings’ after UCP president quits over board vote", "url": "https://x/a", "t": "Wed 1:00 p.m.", "iso": "2026-12-09T18:00:00+00:00", "outlet": "CTV News", "n": 3},
                                    {"desk": "politics", "title": "Poilievre says he won't resign after byelection loss", "url": "https://x/b", "t": "Wed 1:00 p.m.", "iso": "2026-12-09T18:00:00+00:00", "outlet": "CBC News", "n": 2}]},
                         [], _dt(2026, 12, 9, 18, 30, tzinfo=_tz.utc), {"hill": {"house": {"read": "2026-12-09", "days": ["2026-12-09", "2026-12-10", "2026-12-11", "2027-01-25"]}}})
check([x["url"] for x in _desk["stories"]] == ["https://x/b"], "the politics desk never repeats a story already at the top")
check(_desk["house"].get("sitting") and _desk["house"].get("rises") == "2026-12-11" and _desk["house"].get("returns") == "2027-01-25"
      and _desk["house"]["qp"]["label"] == "2:15 p.m.", "the House calendar: sitting today, rises Dec. 11, back Jan. 25, QP at 2:15")
check([x["party"] for x in _desk["leaders"]] == ["Liberal", "Conservative", "Bloc Québécois", "NDP", "Green"], "every party leader gets a slot, by seats")


# A HOLIDAY IS NOT A STORY, AND A CRIME HEADLINE CARRIES ONLY ITS OWN PHOTO (Hannah, Wed Dec 30, 2026: a photo of a
# 12-year-old who died of cancer ran over a murder charge because every headline said "Boxing Day"). Real headlines.
import gap_check as gc  # noqa: E402
_t = _dt(2026, 12, 31, 2, 0, tzinfo=_tz.utc)
_box = [(_t, o, h, "https://x/%d" % i) for i, (o, h) in enumerate([
    ("Toronto Sun", "Toronto man accused of second-degree murder after body found on Boxing Day"),
    ("CTV News", "Toronto man charged with murder after man, 64, found dead in Scarborough on Boxing Day"),
    ("Global News", "Young cancer warrior Ben Thomas,12, dies surrounded by love on Boxing Day"),
    ("CityNews Edmonton", "Alberta firefighters remember 12-year-old Ben Thomas, who lost battle to cancer on Boxing Day"),
    ("CBC News", "'Where are the parents?': Doug Ford points fingers after Boxing Day fights at Toronto-area mall")])]
check(all("boxing" not in gc.names(r[2]) | gc.keys(r[2]) for r in _box), "Boxing Day is a date, never a story's name")
check("boxing" in gc.names("Canada wins Olympic Boxing medal"), "the sport of boxing is still a word")
_k = [r[2] for r in ap.one_story(_box)]
check(not (any("Ben Thomas" in x for x in _k) and any("murder" in x for x in _k)) and not (any("Ford" in x for x in _k) and len(_k) > 1),
      "the murder, Ben Thomas and the mall fights are three stories")
_nye = [(_t, o, h, "https://y/%d" % i) for i, (o, h) in enumerate([
    ("CTV News", "Everything you need to know about New Year’s Eve in Toronto this year"),
    ("APTN News", "Chief of remote N.W.T. First Nation calls for full-time nurse, police after Christmas Eve killing"),
    ("Global News", "Canada set for Czechia clash on New Year’s Eve at world juniors")])]
check(len(ap.one_story(_nye)) == 1, "New Year's Eve plans, a Christmas Eve killing and world juniors hockey never join")
check(len(ap.one_story([(_t, "A", "Toronto man charged with murder", "https://z/1"), (_t, "B", "Toronto police identify man charged with murder in second case", "https://z/2")])) == 1,
      "two killings in one city never join on 'charged with murder'")
import autoupdate as _au  # noqa: E402
_saved = ap.page_info, ap._page_info, _au.save_thumb, ap._graphic, ap.people_in
_pics, _caps, _faces = {r[3]: "https://img/%d.jpg" % i for i, r in enumerate(_box)}, {}, set()
ap.page_info = ap._page_info = lambda u: {"img": _pics[u], "caption": _caps.get(u, "")} if u in _pics else {}
_au.save_thumb = lambda u, d, tag="ca": "live/img/" + u.rsplit("/", 1)[-1]
ap._graphic = lambda p: False
ap.people_in = lambda p: os.path.basename(p) in _faces
_reel = lambda rows: [p["url"] for p in ap.pick_reel("t", rows, None, "/tmp")]
check(_reel(_box) == ["https://x/0"], "a murder headline uses its own photo when nobody is in it, caption or not")
_faces |= {"0.jpg", "2.jpg", "3.jpg", "4.jpg"}
check(_reel([_box[0]] + _box[2:]) == [], "a face with no caption is not shown, and never another story's photo")
_caps["https://x/0"] = "Gary Wells, 64, of Toronto."
check(_reel(_box[:1]) == [], "a caption naming the victim does not put his face under a headline about the accused")
_cu = [(_t, o, h, "https://c/%d" % i) for i, (o, h) in enumerate([("CBC News", "Trump imposes 15% tariff on refined copper, starting Jan. 1"),
    ("The Hill", "Trump levels 15 percent tariffs on refined copper imports"), ("ABC News", "Trump hits copper with 15% tariff, potentially adding to inflationary pressure"),
    ("CityNews", "Trump imposes new 15 per cent tariff on refined copper imports starting Jan. 1"), ("Global News", "Trump to slap 15% tariff on all refined copper imports starting Jan. 1")])]
check(not {"jan", "january", "monday", "dec"} & (gc.names(_cu[0][2]) | gc.names("Storm hits Halifax on Monday, December 7")), "a date is never a story's name")
_got = ap.core_rows({"rows": _cu})
check(_got and len(_got[0]) == 5 and "copper" in _got[1], "the copper tariff is one story, all five reports")
_tg = ap._tariff_group([{"rows": [(_t, o, h, "https://t/%d" % i)], "n": set(), "score": 5} for i, (o, h) in enumerate([
    ("CTV News", "Auto sector braces for impact as U.S. tariff deadline approaches"), ("CBS News", "Trump's 50% tariffs on Canadian cars, steel to take effect Jan. 1"),
    ("Global News", "U.S. tariff uncertainty looms over Canadian auto, steel sectors"), ("CBC News", "Trump imposes 15% tariff on refined copper, starting Jan. 1")])])
check(len(_tg) == 2 and len(_tg[0]["rows"]) == 3, "the U.S. tariffs on Canada are one story; the copper tariff stays its own")
_rg = {"title": "Man dead after car rammed by street racers in north Edmonton: Police", "canada": "canadian", "judgment": "regional", "independent": 3, "newest": _now.isoformat()}
_nt = {"title": "Auto sector braces for impact as U.S. tariff deadline approaches", "canada": "tie", "judgment": "national", "independent": 5, "newest": _now.isoformat()}
check(ap.top_rule(_nt, _now) < ap.top_rule(_rg, _now) and ap.top_rule(dict(_rg, fronts=3), _now) == 7, "a small regional story does not outrank national news, unless front pages carry it")
check(not ap.is_scoop_text("The Workers Compensation Board of Manitoba has confirmed personal information was shared") and ap.is_scoop_text("CBC News has confirmed the plant will close"),
      "an organization confirming its own news is not a newsroom's exclusive")
_wcb = {"title": "Personal information shared in cyberattack, Manitoba board says", "canada": "canadian", "judgment": "regional", "newest": "2026-11-12T00:30:00+00:00", "reports": [
    {"outlet": "CBC News", "iso": "2026-11-12T00:30:00+00:00", "title": "Personal information shared in Manitoba board cyberattack: sources", "url": "https://www.cbc.ca/news/a"},
    {"outlet": "CityNews Winnipeg", "iso": "2026-11-11T23:30:00+00:00", "title": "Personal information leaked in Manitoba board cyberattack", "url": "https://winnipeg.citynews.ca/b"}]}
ap.exclusive_inside([_wcb], _now)
check(not _wcb.get("scoop"), "no Exclusive when another newsroom had the story first")
_only = {"title": "As criticism swirls over Cuba strike, Trump surrounds himself with praise", "url": "https://q/1", "outlet": "CBC News", "incoherent": True, "canada": "tie", "popular": 0,
         "judgment": "national", "independent": 3, "newest": "2026-12-31T17:00:00+00:00", "iso": "2026-12-31T17:00:00+00:00", "reports": [
         {"outlet": "CBC News", "url": "https://q/1", "title": "As criticism swirls over Cuba strike, Trump surrounds himself with praise", "iso": "2026-12-31T17:00:00+00:00"},
         {"outlet": "The Hill", "url": "https://q/2", "title": "Former staffer: Vance needs to weigh in or resign", "iso": "2026-12-31T16:00:00+00:00"}]}
_a = {"stories": [_only]}
ap._select(_a, [_only], [_only], lambda x: 1)
check(_a["top_n"] == 1 and len(_a["stories"][0]["reports"]) == 1 and _a["stories"][0]["tag"] == "Top story", "the top is never empty: the best story leads, with only its own reports")
_case = [(_t, "CityNews", "Toronto man, 36, charged with murder in Scarborough homicide investigation", "https://x/0"), _box[1]]
check(_reel(_case) == ["https://x/1"], "then a photo with nobody in it from another report on the same case")
_faces.add("1.jpg")
check(_reel(_case) == [], "a face in the other report's photo: the card")
check(all(ap.CRIME_HEAD.search(t) for t in ("Nurse’s killing at Ottawa hospital renews demands", "Quebec man suspected of killing ex-partner was wearing ankle monitor")) and not ap.CRIME_HEAD.search("Frost killing Ontario grape crop"), "a killing or a suspect is a crime headline")
check(ap.tied("Winnipeg couple Al and Sharon Procter stand in their kitchen after they learned they would be reimbursed.", "Retired Winnipeg couple to be reimbursed after fraudsters took $26K"), "a caption about the headline's own people counts")
check(not ap.tied("Gary Wells, 64, of Toronto. Toronto police.", "Toronto man, 36, charged with murder in Scarborough homicide investigation"), "a name the headline never mentions does not count")
check(not ap.tied("Tyrone Lennie. (Photo: Lennie/Facebook)", "Homicide exposes lack of emergency services in Wrigley"), "a bare name does not count")
ap.page_info, ap._page_info, _au.save_thumb, ap._graphic, ap.people_in = _saved
for _c, _ok in [("A Toronto Police cruiser is parked on Kingston Road.", True), ("Police tape surrounds a home in Surrey, B.C.", True),
                ("The aftermath of an incident in Christopher Lake, Sask., where a woman was shot by police.", False),
                ("Gary Wells outside the building.", False), ("A police officer stands at the scene.", False),
                ("The house where the child was found.", False), ("Toronto Police headquarters in 2019.", False), ("Homicide", False)]:
    check(ap.scene_caption(_c) == _ok, f"scene photo {'yes' if _ok else 'no'}: {_c}")
check(ap.same_case("Toronto man, 36, charged with murder in Scarborough homicide investigation", "Toronto man charged with murder after man, 64, found dead in Scarborough"), "two reports on one killing are one case")
check(not ap.same_case("Toronto man, 36, charged with murder", "Edmonton man charged with murder in downtown killing"), "two killings are two cases")
check(ap.crime_place("Man, 36, charged in Scarborough homicide", "Ontario") == "Scarborough, Ont." and ap.crime_place("Man charged", "National") == "", "the card names the place")
check(ap.unfit_photo("12-year-old Ben Thomas") and not ap.unfit_photo("a 36-year-old man"), "a caption giving an age under 18 is a photo of a child")


# ON THE RECORD (Hannah, Thu Dec 31, 2026): the right name on every quote, or no card
import on_record as _or  # noqa: E402
_q = lambda *ps_: [(n, q) for n, q, w_ in _or.quotes_in(list(ps_))]
_ford = ["Ontario Premier Doug Ford, whose province dominates Canada's auto sector, said Ottawa should retaliate with its own tariff hike.",
         "“Canada needs to fight back with a 35 per cent tariff on U.S. vehicles,” the premier said in a post on social media."]
check(_q(*_ford) == [("Doug Ford", "Canada needs to fight back with a 35 per cent tariff on U.S. vehicles")], "'the premier said' right after Doug Ford is Doug Ford, word for word")
check(_q("The move came after U.S. President Donald Trump raised tariffs on Thursday.", "“This will hurt workers on both sides of the border very badly,” she said.") == [], "'she said' after a paragraph about someone else: no card")
check(_q("In August, Ontario Premier Doug Ford said of Trump: “We are going to go at him full steam and never back down.”") == [], "an old quote is never shown as today's")
check(_q("“This tariff will shut the whole industry down within a week,” Ford said after Trump said he would act.") == [], "two people speaking in one paragraph: no card")
check(_q("In a proclamation Thursday, Trump said that if the U.S. did not respond with its own duties, “Trillions of Dollars of Construction work on Factories and Plants would immediately stop.”") == [], "half of an 'if' sentence never runs as a statement")
check(len(_q("Carney said, “Canada will respond with purpose and with force when the time is right.”")) == 1, "a full sentence after 'Carney said,' runs")
check(_q("Flavio Volpe, president of the Automotive Parts Manufacturers’ Association, said the tariffs are “simply catastrophic for us.”") == [], "a fragment is not a quote")
_vp = ["“A 50 per cent tariff on auto parts will shut the industry down within a week,” said Flavio Volpe, president of the Automotive Parts Manufacturers’ Association."]
check(_q(*_vp)[0][0] == "Flavio Volpe" and _or._role("Flavio Volpe", _vp).startswith("president of the Automotive Parts"), "the job title comes from the article itself")
check(_or._role("Eve Loignon", ["“Canada is working for workers,” said Eve Loignon, a spokesperson for Canada-U.S. Trade Minister Dominic LeBlanc."]) == "a spokesperson for Canada-U.S. Trade Minister Dominic LeBlanc", "a title is not cut off at 'U.S.'")
check(_or._alone("Prime Minister Mark Carney speaks to reporters in Ottawa on Tuesday.", "Mark Carney") and not _or._alone("Prime Minister Mark Carney and Donald Trump in Washington.", "Mark Carney"), "a face goes beside a name only when the caption shows that person alone")

# MORE PHOTOS (Hannah, Fri Jan 1, 2027): a portrait only for the right person in the right job
check(_or.official_photo("Lana Payne", "union's national president", "biz", "/tmp")[1] == "Unifor", "an official portrait when no newsroom has a photo")
check(_or.official_photo("Beth Burke", "mayor of Smithville", "intl", "/tmp") is None, "a namesake in another job never gets the portrait")
check(not _or._alone("Mark Carney Susan.JPG", "Mark Carney"), "a file name is not a caption")
check(_or._org("president of the Canadian Federation of Independent Business") == "Canadian Federation of Independent Business", "the wider photo search is tied to the person's organization")
check(_or._named_img('<img src="/a.jpg" alt="Adam Smith"><img src="/b.jpg" alt="Ada Smith&#039;s Headshot">', "https://x.ca/p", "Ada Smith") == "https://x.ca/b.jpg", "an official page's picture is matched on the full name only")
_wh = next(o for o in _or.OFFICIAL if "whitehouse" in o[0])
check(re.search(_wh[2], "Secretary of State") and not re.search(_wh[2], "a spokesperson for the Secretary of State"), "a U.S. cabinet secretary gets the White House portrait, a spokesperson never does (Jan 2, 2027)")
_nd = next(o for o in _or.OFFICIAL if "ndp.ca" in o[0])
check(re.search(_nd[2], "NDP leader") and not re.search(_nd[2], "Ontario NDP leader"), "Avi Lewis gets the NDP's own portrait; a provincial leader never does (Jan 2, 2027)")
check(re.search(r'class="cu-list cu-next" data-asof="\d{4}-\d\d-\d\d"', open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "index.html"), encoding="utf-8").read()), "What comes next says what day it was written, so a passed date never comes back in a new year (Jan 2, 2027)")
check(not _lw.war_headline("Iran war", "Trump\u2019s strategy for the third phase of the Iran war"), "an analysis is not the headline")
check(_lw.war_headline("Iran war", "Trump says Iran Supreme leader dead after US-Israeli strikes"), "the biggest development is")
check('history.scrollRestoration = \'manual\'' in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "index.html"), encoding="utf-8").read(), "a tap on New update opens the newest edition at the top (Jan 2, 2027)")
check(all(os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", f)) for f, *_ in _or.PORTRAITS.values()), "every saved portrait is there")


print("\nall passed" if not fails else f"\n{fails} failed")
sys.exit(1 if fails else 0)
