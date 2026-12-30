"""Trend Research ranking prefers Crash Out viral topics over hard news and clipbait."""
from __future__ import annotations

from app.trends.filter import (
    is_clipbait_title,
    is_commerce_listicle,
    is_hard_news_trend,
    is_thin_social_title,
    is_us_relevant_trend,
    satire_fit_score,
)
from app.trends.research_ui import (
    _blend_viral_score,
    _clean_trending_title,
    _same_board_story,
    finalize_clean_trending_board,
    trending_board_quality,
)
from app.trends.sources_b import (
    _clean_reddit_headline,
    _keep_public_headline,
    _youtube_duration_seconds,
    _youtube_keep_video,
)


def test_hard_news_and_clipbait_are_rejected():
    assert is_hard_news_trend('Trump claims "new and deadly threat" led to U.S. strikes on Cuba')
    assert is_hard_news_trend("What does the US stand to gain from attacking Cuba?")
    assert is_clipbait_title("He wasn't even acting 😭✌️")
    assert is_clipbait_title('"Julia, Get Up and Hit Her!" Intense Women\'s MMA Moment')
    assert satire_fit_score("What does the US stand to gain from attacking Cuba?") == 0
    assert satire_fit_score("I warned my NHS bosses about substitute doctors. Then I got the sack") == 0
    assert not is_us_relevant_trend("I warned my NHS bosses about substitute doctors. Then I got the sack")
    assert not is_us_relevant_trend(
        {
            "title": "Kusha Kapila faces backlash after viral video shows remarks about male staff",
            "outlet": "Storyboard18",
        }
    )
    assert not is_us_relevant_trend("Mozambique government responds after beheadings of 34 Christians")
    assert not is_us_relevant_trend("Why Canadian world juniors star Beckett Hamilton’s Grade 3 teacher has everyone talking")
    assert not is_us_relevant_trend("Ukraine, Russia swap hundreds more prisoners after deadly strikes")
    assert not is_us_relevant_trend("My opinion about greece banning social media for kids under 15")
    assert not is_us_relevant_trend(
        "‘Mog battle’ arranged outside Shrewsbury supermarket as viral trend reaches Shropshire"
    )
    assert not is_us_relevant_trend(
        "Kusha Kapila, Swati Sachdeva face backlash over jokes about male staff at an event"
    )
    assert is_us_relevant_trend("Florida homeowners sued their HOA after a neighbour built a shed")
    assert is_us_relevant_trend("Trump's Cuba strikes become an early test for 2028 candidates")
    assert is_us_relevant_trend("[AZ] [Condo] HOA dispute over holiday lights")
    assert is_us_relevant_trend(
        {
            "title": "Study documents all the bugs living in our homes",
            "snippet": "A recent study identified more than 2,000 species living indoors in the U.S. and Canada.",
        }
    )


def test_crash_out_topics_score_as_fit():
    hoa = satire_fit_score(
        "[AZ] [Condo] HOA dispute – Settlement requiring me to release known and unknown claims."
    )
    tiktok = satire_fit_score("Why was an Amazon worker fired after her TikTok rant went viral?")
    genz = satire_fit_score("I think loads of Gen Zers are hopping on the no marriage train.")
    assert hoa >= 28
    assert tiktok >= 28
    assert genz >= 28
    assert tiktok > satire_fit_score("Stocks Advance on Tech; Treasuries and Dollar Slip")


def test_cuba_headlines_collapse_as_one_story():
    assert _same_board_story(
        'Trump claims "new and deadly threat" led to U.S. strikes on Cuba',
        "Trump faces mounting questions over Cuba strikes as US weighs next steps",
    )
    assert _same_board_story(
        "Democrats call Cuba strikes reckless as most Republicans approve",
        "What does the US stand to gain from attacking Cuba?",
    )


def test_board_quality_drops_hard_news_and_keeps_hoa():
    cuba = {
        "title": 'Trump claims "new and deadly threat" led to U.S. strikes on Cuba',
        "summary": "Predawn military airstrikes were launched in Cuba.",
        "score": 78,
        "satire_fit": 0,
        "theme_key": "politics",
    }
    hoa = {
        "title": "[AZ] [Condo] HOA dispute – Settlement requiring me to release claims.",
        "summary": "A homeowner is fighting an HOA settlement.",
        "score": 52,
        "satire_fit": 64,
        "theme_key": "suburban",
        "social_proof_score": 44,
        "social_family_count": 1,
    }
    clip = {
        "title": "We Wrapped Grandma's Own Stuff as Christmas Gifts 😭🎁",
        "summary": "A short holiday clip.",
        "score": 45,
        "satire_fit": 0,
        "theme_key": "general",
    }
    assert trending_board_quality(cuba) < -100
    assert trending_board_quality(clip) < -100
    assert trending_board_quality(hoa) > 0
    board = finalize_clean_trending_board([cuba, clip, hoa], limit=10)
    titles = [row["title"] for row in board]
    assert hoa["title"] in titles
    assert cuba["title"] not in titles
    assert clip["title"] not in titles


def test_blended_score_rewards_satire_fit():
    hard_news = _blend_viral_score(78, 0)
    hoa = _blend_viral_score(52, 64)
    assert hoa > hard_news


def test_youtube_shorts_are_dropped():
    assert _youtube_duration_seconds("PT45S") == 45
    assert _youtube_duration_seconds("PT8M2S") == 482
    assert not _youtube_keep_video("Steve felt familiar with Tony #shorts", 48)
    assert not _youtube_keep_video("Cuba RESPONDS after US precision strikes: COMBAT READY", 531)
    assert _youtube_keep_video("HOA board meeting fight over backyard chickens goes viral", 420)


def test_public_reddit_headlines_replace_blocked_api():
    assert _clean_reddit_headline("HOA sued me over six shrubs - Reddit") == "HOA sued me over six shrubs"
    assert is_thin_social_title("How accurate is this? - Reddit")
    assert is_thin_social_title("Is this actually real😭😭😭? - Reddit")
    assert is_commerce_listicle(
        "Calling Everyone *Not* On TikTok: I Don't Want You To Miss Out On These 35 Viral-For-A-Reason Beauty Buys"
    )
    assert satire_fit_score(
        "Calling Everyone *Not* On TikTok: I Don't Want You To Miss Out On These 35 Viral-For-A-Reason Beauty Buys"
    ) == 0
    assert satire_fit_score("How a Viral Scientology TikTok Challenge Led to Felony Hate Crime Charges") < 28
    assert not _keep_public_headline("How accurate is this?")
    assert _keep_public_headline("[NC] [SFH] My HOA sued me over six shrubs.")
    assert not _clean_trending_title("How accurate is this?")
    assert satire_fit_score("Inside Georgia coach Kirby Smart's viral pregame speeches") == 0
