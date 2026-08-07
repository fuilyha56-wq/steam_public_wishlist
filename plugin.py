"""Steam 公开愿望单查询与自然语言降价提醒 Tool。"""

from __future__ import annotations

import asyncio
import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

# 框架用 spec_from_file_location 加载本模块时，不会注册父包到 sys.modules。
# 相对导入 from .config / from .service 需要父包存在，因此在此显式注册。
_PKG_NAME = __package__ or Path(__file__).resolve().parent.name
if _PKG_NAME not in sys.modules:
    _pkg = types.ModuleType(_PKG_NAME)
    _pkg.__path__ = [str(Path(__file__).resolve().parent)]
    sys.modules[_PKG_NAME] = _pkg

from src.app.plugin_system.base import BasePlugin, BaseTool, register_plugin
from src.kernel.concurrency import get_task_manager
from src.kernel.logger import get_logger

from .config import SteamPublicWishlistConfig
from .service import SteamWishlistService, get_plugin_config, normalize_profile


logger = get_logger("steam_public_wishlist")
_STORE_NAME = "steam_public_wishlist"
_WATCHES_KEY = "watches"


async def _load_watches() -> dict[str, dict[str, Any]]:
    """读取所有自然语言创建的 Steam 降价提醒订阅。"""

    from src.app.plugin_system.api.storage_api import load_json

    payload = await load_json(_STORE_NAME, _WATCHES_KEY)
    subscriptions = payload.get("subscriptions", {}) if isinstance(payload, dict) else {}
    return {
        key: value
        for key, value in subscriptions.items()
        if isinstance(key, str) and isinstance(value, dict)
    } if isinstance(subscriptions, dict) else {}


async def _save_watches(subscriptions: dict[str, dict[str, Any]]) -> None:
    """持久化全部 Steam 降价提醒订阅。"""

    from src.app.plugin_system.api.storage_api import save_json

    await save_json(_STORE_NAME, _WATCHES_KEY, {"subscriptions": subscriptions})


def _watch_key(stream_id: str, profile_alias: str) -> str:
    """生成同一会话和 Profile 的稳定订阅键。"""

    return f"{stream_id}|{profile_alias}"


def _format_price_alert(profile_alias: str, games: list[dict[str, Any]]) -> str:
    """将刚达到订阅阈值的游戏格式化为推送文本。"""

    lines = [f"Steam 愿望单「{profile_alias}」有新的降价："]
    for game in games:
        original_price = str(game.get("original_price") or "")
        price_suffix = f"，原价 {original_price}" if original_price else ""
        lines.append(
            f"- 《{game.get('title', '未知游戏')}》：{game.get('current_price', '价格不可用')}"
            f"（{game.get('discount_percent', 0)}% off{price_suffix}）\n{game.get('store_url', '')}"
        )
    return "\n".join(lines)


class QuerySteamPublicWishlistTool(BaseTool):
    """查询管理员配置的公开 Steam 愿望单。"""

    name = "query_steam_public_wishlist"
    description = (
        "查询管理员已配置且公开可见的 Steam 愿望单，返回游戏当前价格、折扣和可选的 ITAD 历史低价数据。"
        "适用于用户询问某个已配置 Steam 愿望单是否有游戏打折。"
        "只能使用配置中的 Profile 别名，不能查询任意 Steam ID、主页或 URL。"
    )

    async def execute(
        self,
        profile_alias: Annotated[str, "管理员在插件配置中设置的公开 Steam Profile 别名"],
        minimum_discount: Annotated[int, "最低折扣百分比，0 到 100；例如 50 表示只返回五折及以上游戏"] = 0,
        include_non_sale: Annotated[bool, "是否同时返回未打折游戏"] = False,
        maximum_games: Annotated[int, "最多返回多少款游戏，取值 1 到插件配置的最大值"] = 20,
    ) -> tuple[Annotated[bool, "是否成功"], Annotated[str | dict[str, Any], "愿望单游戏及价格结果或错误信息"]]:
        """查询公开 Steam 愿望单。"""

        service = SteamWishlistService(self.plugin)
        return await service.query_profile(
            profile_alias=profile_alias,
            minimum_discount=minimum_discount,
            include_non_sale=include_non_sale,
            maximum_games=maximum_games,
        )


class ManageSteamWishlistWatchTool(BaseTool):
    """创建、查看或取消当前会话的 Steam 降价提醒订阅。"""

    name = "manage_steam_wishlist_watch"
    description = (
        "管理当前聊天会话的 Steam 公开愿望单降价提醒。"
        "用户明确要求关注、订阅或取消某个已配置公开愿望单时使用。"
        "subscribe 创建提醒，unsubscribe 取消提醒，list 查看当前会话已有提醒，check_now 立即检查一次。"
    )

    async def execute(
        self,
        action: Annotated[str, "操作：subscribe、unsubscribe、list 或 check_now"],
        profile_alias: Annotated[str, "subscribe、unsubscribe 或 check_now 时使用的配置 Profile 别名"] = "",
        minimum_discount: Annotated[int, "subscribe 时触发提醒的最低折扣百分比，0 到 100"] = 50,
    ) -> tuple[Annotated[bool, "是否成功"], Annotated[str | dict[str, Any], "订阅管理结果或错误信息"]]:
        """管理当前聊天流的 Steam 降价提醒。"""

        config = get_plugin_config(self.plugin)
        if not config.alerts.enabled:
            return False, "Steam 降价提醒已由管理员在插件配置中关闭"

        normalized_action = action.strip().lower()
        if normalized_action not in {"subscribe", "unsubscribe", "list", "check_now"}:
            return False, "action 必须是 subscribe、unsubscribe、list 或 check_now"
        stream_id = self.get_current_stream_id()
        if not stream_id:
            return False, "当前聊天流不可识别，无法管理降价提醒"

        subscriptions = await _load_watches()
        if normalized_action == "list":
            current = [
                {"profile_alias": value.get("profile_alias"), "minimum_discount": value.get("minimum_discount")}
                for value in subscriptions.values()
                if value.get("stream_id") == stream_id
            ]
            return True, {"subscriptions": current, "count": len(current)}

        profile, error_message = normalize_profile(config.profiles.profiles, profile_alias)
        if profile is None:
            return False, error_message or "Steam Profile 配置无效"
        subscription_key = _watch_key(stream_id, profile["alias"])

        if normalized_action == "unsubscribe":
            if subscription_key not in subscriptions:
                return False, f"当前会话未订阅 Steam 愿望单「{profile['alias']}」"
            subscriptions.pop(subscription_key, None)
            await _save_watches(subscriptions)
            return True, f"已取消 Steam 愿望单「{profile['alias']}」的降价提醒"

        if normalized_action == "check_now":
            service = SteamWishlistService(self.plugin)
            return await service.query_profile(
                profile_alias=profile["alias"],
                minimum_discount=max(0, min(minimum_discount, 100)),
                include_non_sale=False,
                maximum_games=config.query.max_games,
            )

        if not 0 <= minimum_discount <= 100:
            return False, "最低折扣必须是 0 到 100 的整数"
        subscriptions[subscription_key] = {
            "stream_id": stream_id,
            "profile_alias": profile["alias"],
            "minimum_discount": minimum_discount,
            "last_notified": {},
            "created_at": datetime.now(UTC).isoformat(),
        }
        await _save_watches(subscriptions)
        return True, {
            "message": f"已订阅 Steam 愿望单「{profile['alias']}」的降价提醒",
            "minimum_discount": minimum_discount,
            "check_interval_seconds": config.alerts.interval_seconds,
        }


@register_plugin
class SteamPublicWishlistPlugin(BasePlugin):
    """装配公开 Steam 愿望单查询和自然语言提醒 Tool。"""

    plugin_name = "steam_public_wishlist"
    plugin_description = "查询管理员配置的公开 Steam 愿望单，并按折扣阈值发送自然语言创建的降价提醒"
    plugin_version = "0.1.0"
    plugin_author = "Neo-MoFox Plugin Community"
    configs = [SteamPublicWishlistConfig]

    def __init__(self, config: SteamPublicWishlistConfig | None = None) -> None:
        """初始化插件及调度任务状态。"""

        super().__init__(config)
        self._schedule_id: str | None = None
        self._register_task_id: str | None = None

    def get_components(self) -> list[type]:
        """按插件配置返回可供 LLM 自主调用的 Tool。"""

        config = get_plugin_config(self)
        if not config.plugin.enabled:
            return []
        components: list[type] = [QuerySteamPublicWishlistTool]
        if config.alerts.enabled:
            components.append(ManageSteamWishlistWatchTool)
        return components

    async def on_plugin_loaded(self) -> None:
        """在 scheduler 就绪后注册周期性降价检查。"""

        config = get_plugin_config(self)
        if not config.plugin.enabled or not config.alerts.enabled:
            return
        task_info = get_task_manager().create_task(
            self._register_schedule_when_ready(),
            name="steam_public_wishlist_register_schedule",
            daemon=True,
        )
        self._register_task_id = task_info.task_id

    async def on_plugin_unloaded(self) -> None:
        """卸载时移除周期任务并取消等待任务。"""

        from src.kernel.scheduler import get_unified_scheduler

        if self._schedule_id:
            try:
                await get_unified_scheduler().remove_schedule(self._schedule_id)
            except Exception:  # noqa: BLE001
                pass
            self._schedule_id = None
        if self._register_task_id:
            try:
                get_task_manager().cancel_task(self._register_task_id)
            except Exception:  # noqa: BLE001
                pass
            self._register_task_id = None

    async def _register_schedule_when_ready(self) -> None:
        """等待框架 scheduler 启动后注册周期提醒检查。"""

        from src.kernel.scheduler import TriggerType, get_unified_scheduler

        config = get_plugin_config(self)
        scheduler = get_unified_scheduler()
        for _ in range(600):
            try:
                self._schedule_id = await scheduler.create_schedule(
                    callback=self._run_price_watch_checks,
                    trigger_type=TriggerType.TIME,
                    trigger_config={"interval_seconds": config.alerts.interval_seconds},
                    is_recurring=True,
                    task_name="steam_public_wishlist_price_watch",
                    force_overwrite=True,
                )
                logger.info("Steam 公开愿望单降价提醒任务已注册")
                return
            except RuntimeError:
                await asyncio.sleep(0.5)
            except Exception as error:  # noqa: BLE001
                logger.warning(f"注册 Steam 愿望单提醒任务失败：{error}")
                await asyncio.sleep(2.0)
        logger.warning("等待 scheduler 就绪超时，Steam 愿望单提醒任务未注册")

    async def _run_price_watch_checks(self) -> None:
        """查询全部订阅，并仅在游戏首次满足或价格变化时发送提醒。"""

        from src.app.plugin_system.api.send_api import send_text

        config = get_plugin_config(self)
        subscriptions = await _load_watches()
        if not subscriptions:
            return
        service = SteamWishlistService(self)
        changed = False
        for subscription_key, subscription in list(subscriptions.items()):
            stream_id = str(subscription.get("stream_id", "")).strip()
            profile_alias = str(subscription.get("profile_alias", "")).strip()
            minimum_discount = int(subscription.get("minimum_discount", 50) or 50)
            if not stream_id or not profile_alias:
                subscriptions.pop(subscription_key, None)
                changed = True
                continue
            success, result = await service.query_profile(
                profile_alias=profile_alias,
                minimum_discount=max(0, min(minimum_discount, 100)),
                include_non_sale=False,
                maximum_games=config.alerts.max_notifications_per_run,
            )
            if not success or not isinstance(result, dict):
                logger.warning(f"Steam 愿望单提醒查询失败（{profile_alias}）：{result}")
                continue
            games = result.get("games", [])
            if not isinstance(games, list):
                continue
            last_notified = subscription.get("last_notified", {})
            previous = last_notified if isinstance(last_notified, dict) else {}
            fresh_games = [
                game
                for game in games
                if isinstance(game, dict)
                and previous.get(str(game.get("app_id", ""))) != str(game.get("price_key", ""))
            ]
            if not fresh_games:
                continue
            notification_games = fresh_games[: config.alerts.max_notifications_per_run]
            sent = await send_text(_format_price_alert(profile_alias, notification_games), stream_id)
            if not sent:
                logger.warning(f"Steam 愿望单提醒发送失败（{profile_alias} -> {stream_id}）")
                continue
            subscription["last_notified"] = {
                str(game.get("app_id", "")): str(game.get("price_key", ""))
                for game in games
                if isinstance(game, dict)
            }
            subscription["last_checked_at"] = datetime.now(UTC).isoformat()
            subscriptions[subscription_key] = subscription
            changed = True
        if changed:
            await _save_watches(subscriptions)