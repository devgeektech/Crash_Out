"""List presence topics available for Create Pitch."""
from __future__ import annotations

from app.trends.research_ui import (
    build_signal_card,
    group_items_by_presence,
    load_raw_items,
    _research_feed_items,
)


def main() -> None:
    bundle = load_raw_items()
    items = _research_feed_items(bundle.get("items") or [])
    topics = group_items_by_presence(items)
    print(f"run_date={bundle.get('run_date')} items={len(items)} topics={len(topics)}")
    for i, topic in enumerate(topics[:20], 1):
        rep = topic.get("representative") or {}
        title = str(rep.get("title") or "")[:100]
        print(f"{i:02d}. id={topic.get('id')} layers={topic.get('layers')} | {title}")


if __name__ == "__main__":
    main()
