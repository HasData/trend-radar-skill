# How trend-radar scores topics and stories

All numbers live at the top of `scripts/radar.py`, so they are easy to read and to change.

## Breakouts and the story behind them

Google Trends lists the searches related to a topic that grew most over the last 30 days against the
30 days before. "Breakout" means more than +5000%.

1. **Which ones count.** A rising search must contain the topic, have grown +100% or more, and add at
   least one word that names something: "rocket vibe coding" counts, "vibe coding meaning" and
   "what is vibe coding" do not.
2. **Which ones are shown.** Up to 3 (`--why`), taking the strongest of each topic in turn, Breakouts first.
3. **The story behind one,** in this order, stopping at the first that works:
   - articles from the last 30 days, already fetched for the topic, whose title has every extra word of the
     search ("rocket"; for "vibe coding 101 with replit" both "101" and "replit"). Free. The first widely
     known outlet to report it leads, and the count of outlets is shown;
   - a Google News search for the rising search itself, same rule on the titles (10 credits);
   - the top Google result for it, through SERP Light (5 credits). This catches courses, GitHub lists and
     products that spread outside the news.
4. A story told in the breakout block is not repeated under top stories.

The match is by name and timing. It shows what was published about the thing people started searching
for; it does not prove that the article caused the searches.

## Is the topic rising?

The verdict uses Google Trends only.

- **Weekly window:** the average of the last 7 full days against the average of the 3 weeks before
  (`date=today 1-m`, daily points). **Daily window:** the last 24 hours against the 6 days before
  (`date=now 7-d`, hourly points).
- Today's unfinished point is dropped, and points Google marks as having no data are skipped, not counted
  as zero.
- **rising** at +15% or more, **cooling** at -15% or less, **steady** in between, **too little search data**
  when Google Trends has too few points to tell.

News counts are shown but do not decide the verdict. Google News search ranks recent articles first,
so "more articles this week than before" would almost always look true.

## Which stories make the brief?

Each article or video found inside the window gets a score out of 100:

| Part | Weight | How |
|---|---|---|
| Relevance | 40 | 1.0 when the title has the exact topic phrase (or its hashtag), 0.8 when it has every word, less for partial matches; titles with none of the words are dropped |
| Freshness | 20 | 1.0 when just published, falling to 0 at the end of the window |
| Source | 15 | news 1.0, YouTube 0.85, TikTok and other short-video platforms 0.6 |
| Traction | 25 | views per day on a log scale: YouTube from 100 (none) to 50,000 (full), TikTok from 500 to 200,000. A video younger than a day is judged on its views so far. Articles have no view counts and get a flat 0.4 |

Then:

1. **Duplicates merge.** The same video found by YouTube search and by Google short videos counts once.
2. **Stories merge.** Two titles are one story when they share two distinctive words, meaning words that
   appear in few of the topic's results (names like "Alibaba", "Rocket", "AWS"), after dropping the topic
   itself, stopwords and common headline words ("launch", "tool", "agent"). Most of the words matching
   also counts.
3. **Corroboration lifts a story:** +15% for each extra platform and +5% for each extra article or video,
   up to six.
4. **Search demand lifts it again:** +10% when its words match a rising Google search for the topic. The
   brief then shows that search next to the story.
5. **The floor.** A story is shown when it is on topic and either scores 80 or more alone or was picked up
   by more than one outlet, platform or video. The top 3 per topic make the brief. When none pass, the
   brief says "nothing solid this window".

## Which headline leads a story

When a widely known outlet (Reuters, Bloomberg, TechCrunch, The Verge, The Economic Times and about forty
more, listed in `KNOWN_OUTLETS`) carried a story, its headline is shown. This changes only which link
represents the story, never whether it is shown or where it ranks.

## Language

For an English scan, titles whose letters are mostly outside plain ASCII (another script, or heavy
diacritics) are skipped, since YouTube and Google return some of them even for an English query.

## Memory

A scan remembers the links it showed under top stories (`~/.trend-radar/seen.json`, kept 30 days) and
skips those stories in later days' scans. Running it again on the same day shows the same stories.
`--no-memory` turns this off.

## What it does not do

It does not read full articles, does not guess why something is rising beyond what the headlines show,
and does not rank people. Short videos found through Google carry no view counts or dates, so they count
as neutral on traction and freshness.
