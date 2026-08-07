"""Steam 公开愿望单查询与价格数据归一化服务。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import os
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from src.app.plugin_system.base import BasePlugin

from .config import SteamPublicWishlistConfig


@dataclass(frozen=True, slots=True)
class CachedWishlist:
    """保存一份有过期时间的公开愿望单查询结果。"""

    expires_at: datetime
    games: list[dict[str, Any]]


_PUBLIC_WISHLIST_CACHE: dict[str, CachedWishlist] = {}


def get_plugin_config(plugin: BasePlugin) -> SteamPublicWishlistConfig:
    """返回插件配置，缺失时构造安全默认值。"""

    config = getattr(plugin, "config", None)
    if isinstance(config, SteamPublicWishlistConfig):
        return config
    return SteamPublicWishlistConfig()


def normalize_profile(
    profiles: dict[str, dict[str, Any]],
    profile_alias: str,
) -> tuple[dict[str, str] | None, str | None]:
    """从管理员配置的白名单解析公开 Steam Profile。"""

    normalized_alias = profile_alias.strip()
    if not normalized_alias:
        return None, "Steam Profile 别名不能为空"

    raw_profile = profiles.get(normalized_alias)
    if not isinstance(raw_profile, dict):
        available_aliases = ", ".join(sorted(profiles)) or "尚未配置公开 Profile"
        return None, f"未找到 Steam Profile 别名「{normalized_alias}」，可用别名：{available_aliases}"

    identifier = str(raw_profile.get("identifier", "")).strip()
    if not identifier:
        return None, f"Steam Profile「{normalized_alias}」未配置 identifier"

    profile_type = str(raw_profile.get("profile_type", "")).strip().lower()
    if not profile_type:
        profile_type = "steam_id" if identifier.isdecimal() else "vanity"
    if profile_type not in {"steam_id", "vanity"}:
        return None, f"Steam Profile「{normalized_alias}」的 profile_type 必须是 steam_id 或 vanity"
    if profile_type == "steam_id" and not identifier.isdecimal():
        return None, f"Steam Profile「{normalized_alias}」的 steam_id 必须是纯数字 SteamID64"
    if profile_type == "vanity" and any(character in identifier for character in "/?#"):
        return None, f"Steam Profile「{normalized_alias}」的 vanity 不能包含 URL 路径或查询参数"

    return {
        "alias": normalized_alias,
        "identifier": identifier,
        "profile_type": profile_type,
    }, None


def _coerce_int(value: Any) -> int | None:
    """将 API 的常见数值表示转换为整数。"""

    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _coerce_float(value: Any) -> float | None:
    """将 API 的常见数值表示转换为浮点数。"""

    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_minor_units(value: Any, currency: str) -> str:
    """把 Steam 常见的最小货币单位格式化为可读价格。"""

    amount = _coerce_int(value)
    if amount is None:
        return ""
    if currency:
        return f"{currency} {amount / 100:.2f}"
    return f"{amount / 100:.2f}"


def _select_purchase_option(item: dict[str, Any]) -> dict[str, Any]:
    """选出公开愿望单条目中最适合展示的购买选项。"""

    purchase_options = item.get("subs") or item.get("purchase_options") or []
    if not isinstance(purchase_options, list):
        return {}
    candidates = [option for option in purchase_options if isinstance(option, dict)]
    if not candidates:
        return {}
    return max(candidates, key=lambda option: _coerce_int(option.get("discount_pct")) or 0)


def parse_public_wishlist_payload(payload: Any) -> list[dict[str, Any]]:
    """把 Steam 非官方 wishlistdata 响应归一化成游戏列表。"""

    if not isinstance(payload, dict):
        return []

    games: list[dict[str, Any]] = []
    for app_id_raw, item_value in payload.items():
        if not isinstance(item_value, dict):
            continue
        app_id = str(app_id_raw).strip()
        if not app_id.isdecimal():
            continue
        purchase_option = _select_purchase_option(item_value)
        currency = str(
            purchase_option.get("currency_code")
            or purchase_option.get("currency")
            or item_value.get("currency")
            or ""
        )
        discount_percent = _coerce_int(
            purchase_option.get("discount_pct") or item_value.get("discount_pct")
        ) or 0
        formatted_original = str(
            purchase_option.get("formatted_original_price")
            or purchase_option.get("original_price_formatted")
            or ""
        )
        formatted_current = str(
            purchase_option.get("formatted_final_price")
            or purchase_option.get("price_formatted")
            or ""
        )
        original_minor = purchase_option.get("original_price") or item_value.get("original_price")
        current_minor = purchase_option.get("price") or purchase_option.get("final_price")
        if not formatted_original:
            formatted_original = _format_minor_units(original_minor, currency)
        if not formatted_current:
            formatted_current = _format_minor_units(current_minor, currency)
        is_free = bool(item_value.get("is_free_game", False))
        games.append(
            {
                "app_id": app_id,
                "title": str(item_value.get("name") or f"Steam App {app_id}"),
                "on_sale": discount_percent > 0,
                "discount_percent": discount_percent,
                "current_price": formatted_current or ("免费" if is_free else "价格不可用"),
                "original_price": formatted_original,
                "price_key": str(
                    current_minor
                    or formatted_current
                    or ("free" if is_free else "unknown")
                ),
                "currency": currency,
                "is_free": is_free,
                "store_url": f"https://store.steampowered.com/app/{app_id}/",
                "review_description": str(item_value.get("review_desc") or ""),
            }
        )
    return games


def filter_games(
    games: list[dict[str, Any]],
    minimum_discount: int,
    include_non_sale: bool,
    maximum_games: int,
) -> list[dict[str, Any]]:
    """按折扣与数量约束筛选并排序游戏。"""

    filtered = [
        game
        for game in games
        if include_non_sale or int(game.get("discount_percent", 0)) > 0
    ]
    filtered = [
        game for game in filtered if int(game.get("discount_percent", 0)) >= minimum_discount
    ]
    filtered.sort(key=lambda game: (-int(game.get("discount_percent", 0)), game["title"].lower()))
    return filtered[:maximum_games]


def resolve_itad_api_key(config: SteamPublicWishlistConfig) -> str:
    """优先从管理员指定的环境变量读取 ITAD API Key。"""

    variable_name = config.provider.itad_api_key_env_var.strip()
    if variable_name:
        return os.environ.get(variable_name, "").strip()
    return config.provider.itad_api_key.strip()


def _extract_mcp_content(result: Any) -> str:
    """将 MCP CallToolResult 的文本内容合并为字符串。"""

    content_items = getattr(result, "content", [])
    if not isinstance(content_items, list):
        return str(result)
    return "\n".join(
        text
        for item in content_items
        if isinstance((text := getattr(item, "text", None)), str) and text
    )


class SteamWishlistService:
    """按配置后端读取公开 Steam 愿望单并归一化价格数据。"""

    def __init__(self, plugin: BasePlugin) -> None:
        """创建绑定指定插件实例的查询服务。"""

        self.plugin = plugin

    @property
    def config(self) -> SteamPublicWishlistConfig:
        """返回当前生效的插件配置。"""

        return get_plugin_config(self.plugin)

    async def query_profile(
        self,
        profile_alias: str,
        minimum_discount: int,
        include_non_sale: bool,
        maximum_games: int,
    ) -> tuple[bool, str | dict[str, Any]]:
        """根据当前 provider 查询一个白名单公开 Profile。"""

        profile, error_message = normalize_profile(self.config.profiles.profiles, profile_alias)
        if profile is None:
            return False, error_message or "Steam Profile 配置无效"

        if not 0 <= minimum_discount <= 100:
            return False, "最低折扣必须是 0 到 100 的整数"
        maximum_games = max(1, min(maximum_games, self.config.query.max_games))

        provider = self.config.provider.mode
        if provider == "steam_public":
            games_result = await self._fetch_public_wishlist(profile)
        elif provider == "itad_api":
            games_result = await self._fetch_itad_enriched_wishlist(profile)
        elif provider == "mcp":
            return await self._query_via_mcp(
                profile,
                minimum_discount,
                include_non_sale,
                maximum_games,
            )
        else:
            return False, f"不支持的 Steam 愿望单查询后端：{provider}"

        success, games_or_error = games_result
        if not success:
            return False, str(games_or_error)
        games = games_or_error if isinstance(games_or_error, list) else []
        filtered_games = filter_games(games, minimum_discount, include_non_sale, maximum_games)
        return True, {
            "profile_alias": profile["alias"],
            "provider": provider,
            "total_games_fetched": len(games),
            "games_returned": len(filtered_games),
            "minimum_discount": minimum_discount,
            "games": filtered_games,
        }

    async def _fetch_public_wishlist(
        self,
        profile: dict[str, str],
    ) -> tuple[bool, list[dict[str, Any]] | str]:
        """低频请求 Steam 公开 wishlistdata 页面，不使用登录态或 Cookie。"""

        cache_key = f"{profile['profile_type']}:{profile['identifier']}"
        cached = _PUBLIC_WISHLIST_CACHE.get(cache_key)
        now = datetime.now(UTC)
        if cached and cached.expires_at > now:
            return True, cached.games

        base_url = self.config.provider.steam_store_base_url.rstrip("/")
        parsed_url = urlparse(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            return False, "Steam 商店地址必须是完整 HTTP(S) 地址"

        profile_path = "profiles" if profile["profile_type"] == "steam_id" else "id"
        encoded_identifier = quote(profile["identifier"], safe="")
        seen_app_ids: set[str] = set()
        games: list[dict[str, Any]] = []
        headers = {
            "Accept": "application/json",
            "User-Agent": self.config.provider.public_user_agent,
        }
        try:
            async with httpx.AsyncClient(
                headers=headers,
                timeout=self.config.provider.timeout_seconds,
                follow_redirects=False,
            ) as client:
                for page_number in range(self.config.query.max_pages):
                    url = (
                        f"{base_url}/wishlist/{profile_path}/{encoded_identifier}/"
                        f"wishlistdata/?p={page_number}"
                    )
                    response = await client.get(url)
                    response.raise_for_status()
                    page_games = parse_public_wishlist_payload(response.json())
                    fresh_games = [game for game in page_games if game["app_id"] not in seen_app_ids]
                    if not fresh_games:
                        break
                    seen_app_ids.update(game["app_id"] for game in fresh_games)
                    games.extend(fresh_games)
        except httpx.TimeoutException:
            return False, f"公开 Steam 愿望单「{profile['alias']}」查询超时"
        except httpx.HTTPStatusError as error:
            if error.response.status_code in {401, 403, 404}:
                return False, (
                    f"公开 Steam 愿望单「{profile['alias']}」不可读取："
                    "资料可能设为私密、名称无效或 Steam 拒绝当前请求"
                )
            return False, f"公开 Steam 愿望单「{profile['alias']}」返回 HTTP {error.response.status_code}"
        except (httpx.HTTPError, ValueError, json.JSONDecodeError):
            return False, f"公开 Steam 愿望单「{profile['alias']}」返回无效数据"

        if not games:
            return False, (
                f"公开 Steam 愿望单「{profile['alias']}」没有可读取的游戏；"
                "请确认 Profile 和愿望单均为公开状态"
            )
        _PUBLIC_WISHLIST_CACHE[cache_key] = CachedWishlist(
            expires_at=now + timedelta(seconds=self.config.query.cache_ttl_seconds),
            games=games,
        )
        return True, games

    async def _fetch_itad_enriched_wishlist(
        self,
        profile: dict[str, str],
    ) -> tuple[bool, list[dict[str, Any]] | str]:
        """以 ITAD API 补充公开愿望单中的跨商店价格和历史低价。"""

        success, games_or_error = await self._fetch_public_wishlist(profile)
        if not success:
            return False, games_or_error
        games = games_or_error if isinstance(games_or_error, list) else []
        api_key = resolve_itad_api_key(self.config)
        if not api_key:
            return False, "itad_api 后端需要配置 ITAD API Key 或 itad_api_key_env_var"

        base_url = self.config.provider.itad_base_url.rstrip("/")
        parsed_url = urlparse(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            return False, "ITAD API 地址必须是完整 HTTP(S) 地址"

        app_refs = [f"app/{game['app_id']}" for game in games]
        headers = {"Accept": "application/json", "ITAD-API-Key": api_key}
        try:
            async with httpx.AsyncClient(
                headers=headers,
                timeout=self.config.provider.timeout_seconds,
                follow_redirects=False,
            ) as client:
                lookup_response = await client.post(
                    f"{base_url}/lookup/id/shop/61/v1",
                    json=app_refs,
                )
                lookup_response.raise_for_status()
                lookup = lookup_response.json()
                if not isinstance(lookup, dict):
                    return False, "ITAD 游戏 ID 映射返回格式无效"
                app_to_game_id = {
                    app_ref.removeprefix("app/"): game_id
                    for app_ref, game_id in lookup.items()
                    if isinstance(app_ref, str) and isinstance(game_id, str) and game_id
                }
                game_ids = list(dict.fromkeys(app_to_game_id.values()))
                if not game_ids:
                    return True, games
                params: dict[str, str] = {
                    "country": self.config.provider.itad_country.strip().upper() or "CN",
                    "deals": "true",
                }
                if self.config.provider.itad_shops:
                    params["shops"] = ",".join(str(shop) for shop in self.config.provider.itad_shops)
                price_response = await client.post(
                    f"{base_url}/games/prices/v3",
                    params=params,
                    json=game_ids,
                )
                price_response.raise_for_status()
                prices = price_response.json()
        except httpx.TimeoutException:
            return False, "ITAD 价格 API 查询超时"
        except httpx.HTTPStatusError as error:
            return False, f"ITAD 价格 API 返回 HTTP {error.response.status_code}"
        except (httpx.HTTPError, ValueError, json.JSONDecodeError):
            return False, "ITAD 价格 API 返回无效数据"

        price_by_game_id = {
            str(item.get("id")): item
            for item in prices
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        } if isinstance(prices, list) else {}
        return True, merge_itad_prices(games, app_to_game_id, price_by_game_id)

    async def _query_via_mcp(
        self,
        profile: dict[str, str],
        minimum_discount: int,
        include_non_sale: bool,
        maximum_games: int,
    ) -> tuple[bool, str | dict[str, Any]]:
        """将白名单 Profile 信息转交给受信任 MCP 查询服务。"""

        server_name = self.config.provider.mcp_server_name.strip()
        tool_name = self.config.provider.mcp_tool_name.strip()
        if not server_name or not tool_name:
            return False, "MCP 后端需要配置 mcp_server_name 和 mcp_tool_name"
        arguments = dict(self.config.provider.mcp_static_arguments)
        arguments.update(
            {
                "profile_alias": profile["alias"],
                "profile_type": profile["profile_type"],
                "profile_identifier": profile["identifier"],
                "minimum_discount": minimum_discount,
                "include_non_sale": include_non_sale,
                "maximum_games": maximum_games,
            }
        )
        try:
            from src.core.managers.tool_manager import get_mcp_manager

            result = await asyncio.wait_for(
                get_mcp_manager().call_tool(server_name, tool_name, arguments),
                timeout=self.config.provider.timeout_seconds,
            )
        except asyncio.TimeoutError:
            return False, f"MCP 查询 Steam Profile「{profile['alias']}」超时"
        except Exception as error:  # noqa: BLE001
            return False, f"MCP 查询 Steam Profile「{profile['alias']}」失败：{error}"

        content = _extract_mcp_content(result)
        if not content:
            return False, f"MCP 未返回 Steam Profile「{profile['alias']}」的愿望单"
        try:
            return True, json.loads(content)
        except json.JSONDecodeError:
            return True, {"profile_alias": profile["alias"], "provider": "mcp", "content": content}


def merge_itad_prices(
    games: list[dict[str, Any]],
    app_to_game_id: dict[str, str],
    price_by_game_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """将 ITAD deals/historyLow 数据附加到 Steam 公开愿望单结果。"""

    enriched: list[dict[str, Any]] = []
    for game in games:
        updated_game = dict(game)
        game_id = app_to_game_id.get(str(game.get("app_id", "")))
        price_data = price_by_game_id.get(game_id or "")
        if not isinstance(price_data, dict):
            enriched.append(updated_game)
            continue
        deals = price_data.get("deals")
        best_deal = next((deal for deal in deals if isinstance(deal, dict)), None) if isinstance(deals, list) else None
        history_low = price_data.get("historyLow")
        if isinstance(history_low, dict):
            updated_game["itad_history_low"] = history_low
        if isinstance(best_deal, dict):
            price = best_deal.get("price")
            price_value = price if isinstance(price, dict) else {}
            discount = _coerce_int(price_value.get("cut") or best_deal.get("cut"))
            if discount is not None:
                updated_game["discount_percent"] = discount
                updated_game["on_sale"] = discount > 0
            amount = _coerce_float(price_value.get("amount") or best_deal.get("price"))
            currency = str(price_value.get("currency") or updated_game.get("currency") or "")
            if amount is not None:
                updated_game["current_price"] = f"{currency} {amount:.2f}".strip()
                updated_game["price_key"] = f"itad:{currency}:{amount:.4f}"
            updated_game["itad_deal"] = best_deal
        enriched.append(updated_game)
    return enriched