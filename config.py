"""Steam 公开愿望单插件的配置模型。"""

from __future__ import annotations

from typing import Any, ClassVar

from src.app.plugin_system.base import BaseConfig, Field, SectionBase, config_section


class SteamPublicWishlistConfig(BaseConfig):
    """定义 Steam 公开愿望单、ITAD API 与 MCP 查询配置。"""

    name: ClassVar[str] = "config"
    description: ClassVar[str] = "Steam 公开愿望单与降价提醒插件配置"

    @config_section("plugin", title="插件设置", tag="plugin")
    class PluginSection(SectionBase):
        """插件级开关。"""

        enabled: bool = Field(
            default=True,
            description="是否向聊天模型暴露 Steam 公开愿望单查询与提醒工具。",
            label="启用插件",
            tag="plugin",
        )

    @config_section("provider", title="查询后端", tag="network")
    class ProviderSection(SectionBase):
        """公开抓取、ITAD API 与 MCP 的后端选择。"""

        mode: str = Field(
            default="steam_public",
            description=(
                "查询后端：steam_public 抓取公开 Steam 愿望单；"
                "itad_api 以 ITAD API 增强价格和历史低价；mcp 转交给已连接的 MCP 工具。"
            ),
            label="查询后端",
            input_type="select",
            choices=["steam_public", "itad_api", "mcp"],
            tag="network",
        )
        timeout_seconds: float = Field(
            default=10.0,
            description="单次外部请求的最大等待时间（秒）。",
            label="查询超时",
            ge=2.0,
            le=60.0,
            step=1.0,
            tag="network",
        )
        steam_store_base_url: str = Field(
            default="https://store.steampowered.com",
            description="公开 Steam 商店根地址。通常保持默认值。",
            label="Steam 商店地址",
            tag="network",
            depends_on="mode",
            depends_value="steam_public",
        )
        public_user_agent: str = Field(
            default="Neo-MoFox Steam Public Wishlist/1.0",
            description="公开愿望单请求使用的 User-Agent。不得设置为登录态或伪造浏览器凭据。",
            label="公开请求 User-Agent",
            tag="network",
            depends_on="mode",
            depends_value="steam_public",
        )
        itad_base_url: str = Field(
            default="https://api.isthereanydeal.com",
            description="IsThereAnyDeal API 根地址。",
            label="ITAD API 地址",
            tag="network",
            depends_on="mode",
            depends_value="itad_api",
        )
        itad_api_key: str = Field(
            default="",
            description="ITAD API Key。推荐改用 itad_api_key_env_var，避免将密钥写入配置。",
            label="ITAD API Key",
            input_type="password",
            tag="security",
            depends_on="mode",
            depends_value="itad_api",
        )
        itad_api_key_env_var: str = Field(
            default="",
            description="保存 ITAD API Key 的环境变量名称，设置后优先于 itad_api_key。",
            label="ITAD API Key 环境变量",
            tag="security",
            depends_on="mode",
            depends_value="itad_api",
        )
        itad_country: str = Field(
            default="CN",
            description="ITAD 价格查询使用的 ISO 3166-1 两位国家/地区代码。",
            label="ITAD 地区",
            tag="network",
            depends_on="mode",
            depends_value="itad_api",
        )
        itad_shops: list[int] = Field(
            default_factory=lambda: [61],
            description="ITAD 查询限定的商店 ID；61 为 Steam。留空表示由 ITAD 返回全部商店。",
            label="ITAD 商店 ID",
            input_type="list",
            item_type="int",
            tag="network",
            depends_on="mode",
            depends_value="itad_api",
        )
        mcp_server_name: str = Field(
            default="",
            description="mode 为 mcp 时使用的已连接 MCP 服务器名称。",
            label="MCP 服务器名称",
            tag="network",
            depends_on="mode",
            depends_value="mcp",
        )
        mcp_tool_name: str = Field(
            default="",
            description="mode 为 mcp 时调用的 MCP 工具名称。",
            label="MCP 工具名称",
            tag="network",
            depends_on="mode",
            depends_value="mcp",
        )
        mcp_static_arguments: dict[str, Any] = Field(
            default_factory=dict,
            description="额外传给 MCP 工具的管理员固定参数。",
            label="MCP 固定参数",
            tag="network",
            depends_on="mode",
            depends_value="mcp",
        )

    @config_section("profiles", title="公开 Steam 愿望单", tag="network")
    class ProfilesSection(SectionBase):
        """定义管理员维护的公开 Steam Profile 白名单。"""

        profiles: dict[str, dict[str, Any]] = Field(
            default_factory=dict,
            description=(
                "Profile 别名映射。每项需要 identifier，profile_type 可为 steam_id 或 vanity；"
                "例如 { alice = { identifier = '7656119...', profile_type = 'steam_id' } }。"
            ),
            label="公开 Profile 白名单",
            tag="network",
        )

    @config_section("query", title="查询限制", tag="performance")
    class QuerySection(SectionBase):
        """定义公开抓取速率和输出边界。"""

        max_pages: int = Field(
            default=2,
            description="一次公开愿望单查询最多抓取的页面数，降低对 Steam 页面的压力。",
            label="最大抓取页数",
            ge=1,
            le=10,
            tag="performance",
        )
        cache_ttl_seconds: int = Field(
            default=21600,
            description="公开愿望单结果的内存缓存时长（秒），建议不少于 6 小时。",
            label="缓存时长",
            ge=300,
            le=86400,
            tag="performance",
        )
        max_games: int = Field(
            default=30,
            description="单次返回给模型的最大游戏数量。",
            label="最大游戏数",
            ge=1,
            le=100,
            tag="performance",
        )

    @config_section("alerts", title="降价提醒", tag="timer")
    class AlertsSection(SectionBase):
        """定义由 Tool 创建的提醒订阅的周期检查规则。"""

        enabled: bool = Field(
            default=True,
            description="是否允许用户通过 Tool 创建 Steam 愿望单降价提醒。",
            label="启用降价提醒",
            tag="timer",
        )
        interval_seconds: int = Field(
            default=21600,
            description="检查已订阅公开愿望单的间隔（秒）。公开抓取建议至少 6 小时。",
            label="检查间隔",
            ge=3600,
            le=86400,
            tag="timer",
            depends_on="enabled",
            depends_value=True,
        )
        max_notifications_per_run: int = Field(
            default=10,
            description="每次订阅检查向同一聊天流发送的最大游戏条数。",
            label="单次最大通知数",
            ge=1,
            le=30,
            tag="performance",
            depends_on="enabled",
            depends_value=True,
        )

    plugin: PluginSection = Field(default_factory=PluginSection)
    provider: ProviderSection = Field(default_factory=ProviderSection)
    profiles: ProfilesSection = Field(default_factory=ProfilesSection)
    query: QuerySection = Field(default_factory=QuerySection)
    alerts: AlertsSection = Field(default_factory=AlertsSection)