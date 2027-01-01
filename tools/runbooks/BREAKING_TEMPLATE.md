# The Breaking story template (Hannah: "I want all breaking news to be done like this in the future")

Every Breaking story uses this layout, now and in the future. That covers the top slot (section#breaking) and every Breaking event panel (#bkEvent, built from UPNEXT). It was settled with Hannah on Mon Oct 19, 2026, on the CFB Wainwright fire and the Alberta referendum. When a new story takes the top slot or a new Breaking event starts, build it this way in the same run. Never fall back to the old long layout.

The other runbooks give the detail behind each part: house rules 12–22 in full-update.md, BREAKING_SOURCES.md and BREAKING_EVENTS.md. This file is the checklist.

## The layout, top to bottom
0. **Order, top to bottom (Hannah, Tue Oct 20, 2026):** the photo, its caption, then the latest summary of the story (.bk-dek / UPNEXT dek, newest first, at most 3 short sentences), then the Breaking tag and the LIVE box, then the headline and tabs. The page places the summary under the photo by itself; the Latest tab holds the newest timeline lines.
1. **Photo first, then its caption.** It is replaced automatically every run by `python3 tools/auto_photo.py --page index.html --apply`, which uses the newest captioned, credited photo and keeps the old one as a fallback. tools/freshness_check.py flags a photo unchanged for 3 hours.
   - Find it with `python3 tools/photo_scan.py --page index.html`, which checks every Breaking story on the page, whatever it is, and gives the newest photos with their own captions and credits (method in full-update.md, under house rule 18b).
   - Use the best, newest real news photo of the story, never a drawing. Check for a better one every 15 minutes, from all sources.
   - Save it to img/live/, upload it as an asset and map it in LOCAL.
   - Under the photo goes the caption exactly as the photo's publisher wrote it, ending "— via <outlet>": data-caption on .bart, or caption in the UPNEXT entry.
   - Keep earlier photos as fallbacks in imageChain.
   - On wide screens, the event photo sits on the left beside the headline.
2. **The "Breaking" tag**, and under it, whenever there is live coverage on the story, the **LIVE NOW bar** (Hannah: "live coverage under way needs to stand out more, and where it will take the viewer").
   - The page builds it by itself, for any Breaking story: a bright red bar with a pulsing dot, what is on air, and one button per live video or live blog.
   - Each button says exactly where it goes, for example "▶ Watch live on CBC News · Live video · on now · opens cbc.ca" or "Live updates on CTV News · Live blog · updated 1:14 p.m. ET · opens ctvnews.ca".
   - It reads LIVENOW (`story` must match the Breaking story's name), COMING items on air now, and live blogs updated in the last 6 hours (LIVE_BLOG_HOURS).
   - Your part: keep LIVENOW current, with `updated` (the blog's real last-update time) and `until` for video, so the bar shows only coverage that is really live.
   - **Every source, with a picture** (Hannah: "add in the photo or screen grab, and are there other sources … if there are primary sources offer them too"):
     - List every newsroom running live coverage on the story in LIVENOW: CBC, CTV, Global, CityNews/CP24, the Toronto Star, Radio-Canada, the local papers, and AP or Reuters when they run one.
     - Each entry gets a picture: `file` + `blob`, from the coverage's own share photo or a screen grab (img/grabs/). The bar shows it on the button, with a play icon for video.
     - Add the primary source as `kind: 'official'`: an official live results page, a government or police live stream, a court or legislature feed, or CPAC for the full proceedings. Give it `what` (what it shows, with its own last-updated time), `updated` (when you checked it), `until`, a screen grab, and an optional `note`.
     - **Coming up live, inside the box** (Hannah: "if there is a press conference coming up live on a topic it should be available in the live updates box … not down below in Coming up live"):
       - Any COMING item on the story in the next 24 hours shows in the story's live box under "Coming up live", with its Eastern time, local time, a countdown and where to watch. It moves to Live broadcasts at its start time.
       - The Live coverage band no longer repeats upcoming items for stories that are in the Breaking segment.
       - Your part: add every announced news conference, address or briefing on a Breaking story to COMING the moment it is announced, one entry per network, each with its watch page.
     - The bar groups the buttons under their own headings, broadcasts kept apart from blogs (Hannah: "separate blogs from broadcast"): **Live broadcasts** (live video), **Live blogs** (newest first), **Official sources** (pale yellow, "Official: … · Primary source"). A group shows only when it has something live.
3. **The tag itself.**
   - The page switches it to "Developing" one hour after the latest development (data-lastdev).
   - An event shows a countdown or "Live coverage under way".
3. **Headline.**
   - One line, about 15 words, leading with the NEWEST development.
   - Rewrite it every time the story develops.
4. **Credit lines.**
   - "LATEST <outlet> · <time>" points to the newest, fullest free report.
   - "First reported by <outlet> · <time>".
   - "For subscribers: The Globe and Mail", when it applies.
5. **Tabs**, only one open at a time:
   - **Top story:** Latest · Key facts · <the victims' box, under its own heading, e.g. "The four who died">, only if there are victims · Not yet known · Timeline.
   - **Breaking event:** Latest · Coming up · Key facts · Not yet known · Timeline.
   - **Latest** holds the two newest timeline lines ("Latest updates"). The summary itself sits under the photo (step 0).
   - **Key facts** holds 3–6 one-line facts, each led by its number in bold and ending with its source link.
     - Top story: section#breaking .bk-keyfacts ul.kf. Event: UPNEXT keyfacts.
     - Below the facts: the source-count tracker, and the full "What we know" paragraphs folded as "Everything we know, in full".
   - **Not yet known** holds 2–4 one-line open questions, each with a source.
     - Top story: .bk-keyfacts ul.ky. Event: UPNEXT unknowns.
     - The full paragraphs are folded below.
   - **Coming up** (events only) holds every scheduled update still ahead, with its Eastern time, local time and "in N min / Now" (or "Expected" for a rough time), each cited, then the watch buttons. Finished items fold into "Earlier". Keep it current every run with `python3 tools/schedule_check.py --page index.html` and set scheduleChecked.
   - **Timeline** holds "How this story developed", newest first, one or two short sentences per line, each with its real time and source.
     - Top story: .tl. Event: UPNEXT developed.
     - Long-running stories also get a folded "Further back: how we got here" (TOP_BACKGROUND, or UPNEXT background). Truly breaking stories (a sudden fire, crash, attack or disaster) get NO "further back".
6. **"Latest reports".**
   - Screen grabs of the three newest reports on the story, each linked to the outlet with its real time.
   - Replace the oldest when a newer report comes in.
   - If CBC News has a report on the story, one of the three is always CBC's newest (Hannah's rule). CBC pages block the usual screen-grab tool here, so load the page in Playwright with each cbc.ca request fetched by curl (images skipped) and screenshot it at 1200x675. Save it as img/grabs/cbc-<slug>.jpg, check it with Read, upload it and map it in LOCAL.
7. **Never on a Breaking story:**
   - a "Read the latest" button or a "Today's Daily Brief" link (Hannah removed them; the "LATEST" credit line and "Latest reports" do that job)
   - a "How this developed" button (the Timeline tab replaced it)
   - "Tap to open" wording on fold-out buttons
   - long walls of text
   - material older than 12 hours in the Breaking segment (the page drops it by itself; the full record lives in the "How this developed" section further down and in the log)
   - old broadcasts at the top: a summary more than two hours old folds into one "Earlier today" line

## Around it
- **One story, one place.** While a story is Breaking or Developing, the page hides its repeats from the other news sections and brings them back when it leaves. Opinion, analysis and video stay.
- **Nothing is lost.** Whatever a hidden repeat says that the story lacks is carried into the story's Timeline tab under "Also on this story"; runs then move it into the real timeline. A Breaking event stays as "Developing" for 12 hours after its live window or its last scheduled item (keepUntil to change that).
- **The Canada desk comes right after the Breaking and Developing stories, all the time** (Hannah, Tue Oct 20, 2026). The page moves it there by itself (canadaAfterBreaking).
- **"Live coverage now" is its own band.** While the lead story is Breaking, it sits right under that story (Hannah, Tue Nov 3, 2026, see "The big-news-day lineup" below); otherwise it comes after the Breaking stories and the Canada desk. It holds live video, live blogs and "Coming up live" tiles, named by story, each with a picture.
- **Always watching for new breaking news, and primary sources first** (BREAKING_SOURCES.md): every run scans all outlets and official alert channels for anything new, and cites official releases, results pages, court filings, Hansard and full video directly, with the newsrooms that reported them.
- **Every source, every run.**
  - Search the whole range of newsrooms: national, local, hometown, official, wire, U.S. and international.
  - Link every outlet reporting the story in its STORY match, the tribute lists and the key facts.
  - Names, photos and family tributes of victims go up as soon as any outlet publishes them.
- **Scheduled live coverage** on a story makes it a Breaking event two hours before it starts (UPNEXT, BREAKING_EVENTS.md).
- **Check every link** before publishing. Replace any dead one with a working source.

## When a NEW story becomes Breaking (top slot)
In the same run:
0. Set data-match on section#breaking (or match on the UPNEXT entry) to the story's distinctive words, so its repeats leave the rest of the page (one story, one place).
1. Set section#breaking's data-since, data-lastdev, data-latest, data-first, data-story and data-photo-checked.
2. Write the photo with its caption, the headline, the credit lines and the summary.
3. Write .bk-keyfacts (ul.kf, ul.ky).
4. Add the victims' box (.who), if there are victims.
5. Start a fresh .tl timeline.
6. Add the full .know paragraphs.
7. Add the "Latest reports" screen grabs.
8. Set TOP_BACKGROUND to [] for a sudden event, or fill it with dated milestones for a long-running story.
9. Add the STORY entry.
10. Move the old top story to the lead or the wire.

The page builds the tabs, "Latest updates", the timeline toggle and the "How this developed" section by itself from these parts.

Before publishing, check it like a reader on a phone (390 wide) and a wide screen (1280):
- every tab opens
- the photo and its caption show
- no headline is older than the newest timeline line
- every link opens the right outlet in a new tab
- there are no page errors

## Order under the photo (Hannah, Wed Oct 21, 2026)
For both Breaking stories: the photo comes first, then its caption, then the headline, then the latest summary. The page code does this for the top slot and the event box; do not move the headline back beside the photo.

## Big news days: one story, its own subject (Hannah, Tue Nov 3, 2026)
- A country, place or nationality (U.S., Americans, Canada, Washington, Ottawa ...) is never a match word, and nor is an everyday word (election, budget, live). Two stories that only share a country are not the same story. Code: `subject_words()` and `on_subject()` in tools/autopilot.py.
- A big scheduled event (BIG_EVENTS) matches only by its own two-part test (the event AND its country), held in STORY_MATCH. Opinion, analysis and think-tank papers join it only by that test.
- Why: The Hub's "There are no consequences: Why Jewish Canadians are leaving for the U.S." showed under the midterms story because "U.S." was a match word.

## Projections are always Breaking (Hannah, Tue Nov 3, 2026)
- On an election's day, every run reads the networks' own pages (PROJ_PAGES: CNN, NBC, CBS, ABC, Fox, AP, NYT, Washington Post, MS NOW, CNBC, NPR, Decision Desk HQ, Politico, The Hill, CBC, CTV, Global) and the feeds for race calls: `projections()`.
- Each call is quoted in the network's own words, credited to the network that made it, and linked to where it was made. A call that names no network is "Reported by <newsroom>", never credited to anyone else.
- The newest big call (control of a chamber or a government, then Senate seats and governors) leads the election story for 3 hours as "Breaking · <network> projection", with "Projection by <network> · <time>" under the headline and who else has made the same call.
- "Projections: who is calling what" lists every call by race, one line per network, newest marked New. A projection is not a final result.
- Checks: `python3 tools/test_story_match.py`.

## The big-news-day lineup (Hannah, Tue Nov 3, 2026: "make a code for this for the next breaking news day")
The page lines itself up this way whenever the lead story is Breaking. Nothing has to be done by hand.
1. **The Breaking story**: photo, tag, headline, credit, the short line under it. On an election night, the newest network projection leads, plus "Projections: who is calling what".
2. **Live coverage now**, right under it, full width, so readers can choose where to watch or read (PAL_orderTop in index.html). When the lead is no longer Breaking, it goes back to its own band after the Canada desk.
3. **The other top stories** (the second, and a third only if it qualifies).
4. **The Canada desk**, then the rest of the page.

On a big news day (an event day, or a story leading 6+ front pages), a third top story must be national news with Breaking-level coverage (4+ newsrooms) or a live event: `big_news_day()` and `third_worthy()` in tools/autopilot.py. A story whose reports don't share its headline's subject (unrelated headlines grouped by a word like "Nation") is never a top story: `coherent()`. Why: "Alleged attack on One Nation supporter not believed to be politically motivated" (an Australian story, grouped with two First Nations stories from B.C. and Saskatchewan) sat beside the U.S. election results.

## Big news day: the big story stands alone (Hannah, Tue Nov 3, 2026)
On a big news day (an event day, or a story leading 6+ front pages), the big story is the only top story, so the top is easy to read. The other top stories move, they are not lost (`_select` in tools/autopilot.py, auto["moved"]):
- a Canada-U.S. story goes first in the big story's Canadian angle box (e.g. "PM Carney says Canada-U.S. trade talks have intensified");
- any other Canadian story, an exclusive included, leads the Canada desk (e.g. the Toronto Star's exclusive on threats against Carney);
- a story from abroad goes back among the other stories.
On a wide screen the lone big story uses the full width: photo, headline, summary and live links on the left; the Canadian angle, the projections and Connected to this story beside them (soloLayout in index.html). Phones keep one column. Live coverage follows right under it.
A photo with a branded overlay (the Guardian's "Live" banner) is never used as the story's photo.

## A fresh picture on a Breaking story (Hannah, Tue Nov 3, 2026)
Every top story's photo changes every 30 minutes (PHOTO_ROTATE_MINUTES) to another real news photo from the story's own reports: a newer report's photo first, then one not shown recently. Each keeps its own caption and credit. Branded graphics and logos are never used. With only one usable photo, it stays. Code: `pick_photo()` in tools/autopilot.py.

## The photo reel: one photo dissolves into the next (Hannah, Wed Nov 4, 2026)
When a Breaking or top story has more than one real news photo, the top photo dissolves from one to the next instead of standing still: each photo holds about 8 seconds, then fades into the next over about 2 seconds, and each gets its own slow push in (the "slow move"). The caption under the photo and the credit on it change with every photo, so each picture always shows its own source ("— via <outlet>"). Small dots on the photo show how many there are; a tap on a dot goes to that photo. It pauses while the reader hovers on it, while it is off screen and while the tab is hidden, and keeps its place when the page redraws. A photo that fails to load is dropped; with only one good photo, it stays still.
- Automatic top stories: `pick_reel()` in tools/autopilot.py writes `photos` (up to REEL_SIZE = 4, each with its caption and credit) into live/auto.json.
- **The headline's picture always leads the reel** (Hannah, Wed Nov 4, 2026: the headline named LeBlanc but the reel never showed him: "That has to be in the carousel ... it has to be written in the code"). Order: the photo from the report the headline comes from; then any photo whose caption names someone in the headline; then the story's rotating photo and the other reports' photos, newest first. Only reports on the headline's own subject give photos, and the same picture run by two newsrooms shows once. When the headline changes, the reel starts again on the new headline's photo.
- Hand-written top slot (section#breaking): every captioned photo in `more` in topSlotImage() joins the reel.
- Breaking event (#bkEvent): `photo` plus every captioned photo in the UPNEXT entry's `photos`.
- Code: `PAL_reel` in index.html, styles under "THE PHOTO REEL".

## Every photo matches the headline, and nothing unsuitable (Hannah, Wed Nov 4, 2026)
- **It matches the headline.** Under "Tariff relief for Canada not guaranteed after Democrats sweep U.S. midterm elections" the reel showed a rally in Iran: "it just simply doesn't match the headline". Belonging to the same big story is not enough. Beyond the headline's own photo, a photo joins only when its caption (what the picture shows) has the headline's distinctive words, not the words most of the story's reports share like "midterm", counting close kin (TOPIC_KIN: a tariff headline matches "trade"), or names someone the headline names. The story's main photo is the reel's first, the headline's own picture. With no other photo that matches, the headline's photo stands alone.
- **Nothing unsuitable.** "That photo of the boys wearing camouflage and Trump in the background is inappropriate." A photo is never used, in the reel or as the main photo, when its caption or alt text shows children, weapons, militia or soldiers on parade, bodies, blood or the wounded, coffins, or propaganda staging (caricatures, effigies, flag burning, slogans at a rally against a country). A photo with no description cannot be checked, so only the headline's own photo may lack one.
- Code: `UNFIT_PHOTO`, `unfit_photo()`, `TOPIC_KIN` and `pick_reel()` in tools/autopilot.py; the page repeats the check (`PAL_photoUnfit` in index.html) as a second safety net.
- **Keeping the scroll full** (Hannah, Wed Nov 4, 2026: "what happened to the scroll you created?"). The rules above left one photo per story, so: a person the headline names always counts, even when every report names them (Mike Johnson); a photo with no caption may join when its own report's headline is plainly about the same thing as the headline (two of its distinctive words, or a person it names) and nothing in it looks unsuitable; any article read in the run whose captioned photo matches the headline can join, credited to its newsroom; and the same wire photo run at different sizes by several newsrooms shows once (compared by how it looks, `_look()`).

## The carousel on the top story, all the time (Hannah, Wed Nov 4, 2026: "I like this carousel for the top news story all the time. put it into the code")
Whatever story is at the top of the page gets the photo carousel: the automatic Breaking and top stories (#autoBreaking), the hand-written top slot (section#breaking), a Breaking event (#bkEvent), and the lead story when it is filled automatically (leadAuto, its `photos` from tools/autopilot.py). Every update keeps each reel's photos on disk: the cleanup in tools/autoupdate.py keeps every photo in any story's `photos`, not only its main photo (before this, the reel's other photos were deleted after each update and the carousel stopped).
- Also never a slide: a logo or flat graphic (`_graphic()`: mostly white or only a few colours), even as the headline's own picture; and a word inside the name of an organization or nation ("First Nations Bank", "Mississaugas of the Credit") never counts as a person, so a pipeline story sharing only "First Nations" stays out. A name of several words counts once. On an ordinary story the words its reports share are its subject and count; only on a big event ("midterm", "Democrats") are they set aside.

## A holiday is not a story, and a crime headline carries only its own photo (Hannah, Wed Dec 30, 2026)
A photo of a 12-year-old boy who died of cancer ran over "Toronto man accused of second-degree murder after body found on Boxing Day": "This does not jive and could cause massive problems".
- **Holiday names never join stories.** They are taken out of every headline before matching (`HOLIDAY` in tools/gap_check.py).
- **Every report in a top story is about that story.** Two real shared words, at least one specific to the story, or it is dropped with its photo (`one_story()` in tools/autopilot.py).
- **Crime pictures go in three steps, in every section** (Hannah, later that night: "built in the 3 steps"): 1. the report's own photo when its caption says who or what it shows; 2. a scene photo from another newsroom's report on the same case, whose caption mentions no person; 3. a designed card with the place and newsroom. Never a screen grab or stock picture. Code: `crime_pictures()`, `scene_caption()` in tools/autopilot.py; `PAL_crimeRec`, `PAL_crimeCard` in index.html; results in live/auto.json `crime_pics`. Video thumbnails are the network's own and are left alone (why: the Toronto Sun's photo that day was an uncaptioned man: accused or victim?). A headline about deaths also takes other photos only with a real caption (`CRIME_HEAD`, `DEATH_HEAD`). The page checks again (`PAL_photoFits` in index.html).
- **Fewer cards** (Hannah, that night: "I dont want a lot of palindrome cards"): the code looks at the picture itself (`people_in()`, tools/people/check.cjs). Nobody in it: used, caption or not. A face in it: used only when the caption is about the headline (`tied()`), because a bare name ("Gary Wells, 64, of Toronto") does not say accused or victim. If the check can't run, every photo counts as having a face.

## The top is never empty (Hannah, Thu Dec 31, 2026: "wow something is wrong…look at the top story")
The Oct. 27 dog rescuer story came back to the top. "Jan. 1" had been read as the copper tariff story's name, the one story left was held back as "incoherent", and the page's 15-second timer then showed the old hand-written story.
- Dates and weekdays never name a story (`DATE` in tools/gap_check.py). A story with no person or organization in its headlines is matched on its own words (`core_rows()`).
- If no story passes, the best one leads as "Top story", with only its own reports (`_select()`); if a run finds nothing, the last run's top stay up to 12 hours.
- The page never shows a hand-written top story over 24 hours old, whatever fails.
- The Oct. 27 story was deleted from index.html (Dec 31, 2026, with Hannah's yes); section#breaking is an empty hidden shell (`data-empty`) that never shows.
- U.S. tariffs on Canada are one story (`CA_TARIFFS`, `_tariff_group()`), always Canadian. A small regional story (`small_regional()`) ranks below national Canadian news.

## On the record (Hannah, Thu Dec 31, 2026)
What leaders actually said on the day's top stories, word for word, grouped by story: `tools/on_record.py` (its opening note holds the rules), `record` in live/auto.json, `showRecord()` in index.html. If it is not certain who spoke, or the quote may be old, there is no card. When a leader changes, update `KNOWN` there and `POL_LEADERS` in tools/autopilot.py.

Photos (Hannah, Fri Jan 1, 2027: "Can you find more?"): the day's news photos first (often-quoted leaders keep up to four, which take turns every 6 hours), then the official portrait from the person's own organization (`PORTRAITS`, saved in img/portraits and checked by eye; the federal cabinet and Unifor pages; the House of Commons for MPs), then a wider news search tied to the organization, so a namesake never appears. The credit is printed on the card.
