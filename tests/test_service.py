"""Steam 公开愿望单插件的纯数据归一化和 schema 测试。"""

from __future__ import annotations

from pathlib import Path
import sys


PLUGIN_PARENT = Path(__file__).resolve().parents[2]
if str(PLUGIN_PARENT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_PARENT))

from steam_public_wishlist.plugin import QuerySteamPublicWishlistTool  # noqa: E402
from steam_public_wishlist.service import (  # noqa: E402
    filter_games,
    merge_itad_prices,
    normalize_profile,
    parse_public_wishlist_payload,
)


def test_normalize_profile_only_accepts_configured_alias() -> None:
    """模型不能把任意 Steam ID 变成公开爬取目标。"""

    profile, error = normalize_profile(
        {"alice": {"identifier": "76561198000000000", "profile_type": "steam_id"}},
        "other",
    )

    assert profile is None
    assert error is not None
    assert "未找到" in error


def test_public_wishlist_payload_is_normalized_and_filtered() -> None:
    """Steam 公共响应应产出稳定的折扣和价格字段。"""

    games = parse_public_wishlist_payload(
        {
            "123": {
                "name": "Example Game",
                "purchase_options": [
                    {
                        "discount_pct": 60,
                        "formatted_original_price": "CN¥ 100",
                        "formatted_final_price": "CN¥ 40",
                        "currency_code": "CNY",
                        "final_price": 4000,
                    }
                ],
            }
        }
    )
    filtered = filter_games(games, minimum_discount=50, include_non_sale=False, maximum_games=10)

    assert filtered[0]["app_id"] == "123"
    assert filtered[0]["discount_percent"] == 60
    assert filtered[0]["current_price"] == "CN¥ 40"


def test_itad_price_is_merged_without_losing_steam_identity() -> None:
    """ITAD API 数据应增强公开游戏条目而不改变 AppID。"""

    merged = merge_itad_prices(
        [{"app_id": "123", "title": "Example", "currency": "CNY", "discount_percent": 0}],
        {"123": "itad-game"},
        {
            "itad-game": {
                "id": "itad-game",
                "historyLow": {"amount": 20.0, "currency": "CNY"},
                "deals": [{"price": {"amount": 30.0, "currency": "CNY", "cut": 70}}],
            }
        },
    )

    assert merged[0]["app_id"] == "123"
    assert merged[0]["discount_percent"] == 70
    assert merged[0]["current_price"] == "CNY 30.00"


def test_query_schema_does_not_expose_steam_identifier_or_url() -> None:
    """公开查询 Tool 只能让模型传配置别名及展示过滤参数。"""

    properties = QuerySteamPublicWishlistTool.to_schema()["function"]["parameters"]["properties"]

    assert set(properties) == {
        "profile_alias",
        "minimum_discount",
        "include_non_sale",
        "maximum_games",
    }