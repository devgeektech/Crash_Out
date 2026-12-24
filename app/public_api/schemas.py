"""
Response models for the public website APIs.

Routes use ``response_model_exclude_unset=True``: an optional field with no data
is left out of the JSON instead of being sent as null.
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel


class CharacterRef(BaseModel):
    id: str
    name: str


class Hero(BaseModel):
    background_image_url: str
    badge: str
    season_line: str
    title_line1: str
    title_accent: str
    description: str
    watch_episode_slug: Optional[str] = None
    watch_href: Optional[str] = None
    watch_label: Optional[str] = None
    archive_href: str
    archive_label: str


class HomeEpisode(BaseModel):
    id: str
    slug: str
    title: str
    synopsis: str
    poster_url: str
    thumbnail_url: str
    published_at: str
    view_count: int
    duration_label: str
    youtube_video_id: str
    list_badge: Optional[str] = None
    home_filter_id: str


class Homepage(BaseModel):
    hero: Hero
    latest_episodes: List[HomeEpisode]


class EpisodeItem(BaseModel):
    id: str
    slug: str
    title: str
    synopsis: str
    description: str
    category: str
    thumbnail_url: str
    published_at: str
    view_count: int
    duration_label: str
    youtube_video_id: str
    featured_characters: List[CharacterRef]
    shop_label: Optional[str] = None
    shop_href: Optional[str] = None
    list_badge: Optional[str] = None


class EpisodeList(BaseModel):
    count: int
    next: Optional[str]
    previous: Optional[str]
    results: List[EpisodeItem]


class RelatedMerch(BaseModel):
    label: str
    url: str


class EpisodeLink(BaseModel):
    id: str
    slug: str
    title: str
    thumbnail_url: str
    view_count: int
    duration_label: str
    youtube_video_id: str


class EpisodeDetail(EpisodeItem):
    video_url: str
    trending_tag: str
    related_merch: Optional[RelatedMerch] = None
    next_episode: Optional[EpisodeLink] = None
    more_like_this: List[EpisodeLink]


class CharacterItem(BaseModel):
    id: str
    slug: str
    name: str
    signature_quote: str
    bio: str
    stress_level: int
    image_url: str
    voice_clip_url: Optional[str] = None
    shop_url: Optional[str] = None


class CharacterList(BaseModel):
    results: List[CharacterItem]


class FamilyDynamic(BaseModel):
    title: str
    accent: str
    body: str


class MerchItem(BaseModel):
    id: str
    type_label: str
    title: str
    price: float
    image_url: str
    href: str
    badge: Optional[str] = None


class CharacterDetail(CharacterItem):
    tagline: str
    role_line: str
    stress_label: str
    stress_caption: str
    stress_accent: str
    voice_line_quote: str
    family_dynamics: List[FamilyDynamic]
    highlight_episodes: List[EpisodeItem]
    merch: List[MerchItem]
