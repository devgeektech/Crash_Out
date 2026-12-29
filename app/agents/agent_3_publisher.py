"""
Agent 3: Multi-Channel Publishing & Merch Deployment Agent.
Generates algorithm-optimized metadata for YouTube Shorts, TikTok, and IG Reels,
plus the merch listing payload. The merch image itself comes from app.merch.pipeline.
"""
from typing import Dict, Any

from app.studio.naming import pitch_name_only

class Agent3Publisher:
    def __init__(self):
        self.name = "Agent 3 (Publishing & Merch Deployment)"

    def prepare_deployment(self, episode_id: str, episode_title: str, merch_punchline: str) -> Dict[str, Any]:
        """Generate platform social metadata and Print-on-Demand payload."""
        from app.merch.store import live_products_by_episode

        live = live_products_by_episode().get(episode_id) or []
        shop_url = str(live[0].get("shopify_url") or "") if live else ""
        mockup_url = str(live[0].get("mockup_url") or "") if live else ""
        shop_line = f"🛒 Official Limited Merch Drop ('{merch_punchline}'): {shop_url}\n\n" if shop_url else ""

        # Social metadata — YouTube title uses pitch name only (no EP_YYYY-Mon-DD prefix).
        yt_title = pitch_name_only(episode_title) or (episode_title or "").strip() or "Crash Out"
        social = {
            "youtube_shorts": {
                "title": yt_title,
                "description": (
                    f"Dad is having a full public meltdown. Watch the full animated episode!\n\n"
                    f"{shop_line}"
                    f"#CrashOut #Animation #SuburbanHumor #GenZSlang #TikTokHumor"
                ),
                "tags": ["crash out", "satirical animation", "family comedy", "suburban dad", "gen z humor"],
                "category_id": "23", # Comedy
                "scheduled_slot": "18:00 EST (Peak Gen-Z scroll window)"
            },
            "tiktok": {
                "caption": f"Dad is literally cooked on main 💀😭 '{merch_punchline}' hoodie drops tonight! link in bio #crashout #relatable #viral #dadsoftiktok #fyp",
                "sound_recommendation": "Original Sound - Crash Out Series (Trending Dialogue)",
                "content_disclosure": False
            },
            "instagram_reels": {
                "caption": f"When the receipt hits different 💳💥 Tap the link in bio to cop the official '{merch_punchline}' tee.\n.\n.\n#CrashOut #AnimatedSeries #AdultAnimation #RelatableComedy",
                "share_to_feed": True
            }
        }

        # Printify / Shopify E-Commerce Listing Payload
        merch_listing = {
            "product_title": f"The '{merch_punchline}' Heavyweight Boxy Tee",
            "retail_price_usd": 34.00,
            "cost_of_goods_usd": 12.50,
            "profit_margin_usd": 21.50,
            "product_type": "Apparel / Graphic T-Shirt",
            "mockup_preview_url": mockup_url,
            "variants": ["S", "M", "L", "XL", "2XL"],
            "print_provider": "Printify / Monster Digital (Direct-to-Garment)",
            "store_permalink": shop_url
        }

        return {
            "social": social,
            "merch": merch_listing,
            "mockup_url": mockup_url
        }

publisher_agent = Agent3Publisher()

