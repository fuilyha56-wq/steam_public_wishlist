# Steam Public Wishlist

`steam_public_wishlist` 是 Neo-MoFox 的自然语言 Tool 插件，不提供斜杠命令。它只读取管理员配置过且**公开可见**的 Steam 愿望单；不会存储 Cookie、密码或登录凭据。

## 后端选择

- `steam_public`：免费读取 Steam 的非官方公开 `wishlistdata` 页面。Profile 和愿望单必须公开，页面结构或反爬策略变化时可能失效。
- `itad_api`：先读取公开 Steam 愿望单，再用 IsThereAnyDeal API 补充价格、商店优惠和历史低价。需要 ITAD API Key。
- `mcp`：把已配置的 Profile 别名转交给受信任的 MCP Tool。

## 配置公开 Profile

启动一次后编辑 `config/plugins/steam_public_wishlist/config.toml`：

```toml
[provider]
mode = "steam_public"
timeout_seconds = 10.0

[profiles]
profiles = { alice = { identifier = "76561198000000000", profile_type = "steam_id" }, bob = { identifier = "example_vanity_name", profile_type = "vanity" } }
```

若使用 `itad_api`，建议在 Bot 进程环境中设置 API Key：

```toml
[provider]
mode = "itad_api"
itad_api_key_env_var = "ITAD_API_KEY"
itad_country = "CN"
itad_shops = [61]
```

## 自然语言提醒

当用户明确说“关注 alice 的 Steam 愿望单，五折提醒我”时，模型可调用 `manage_steam_wishlist_watch` 创建当前聊天流的订阅。订阅数据保存在 `data/json_storage/steam_public_wishlist/`，插件重启后会继续检查。

公开抓取默认每 6 小时检查一次，不应调低到高频。提醒只会在某款游戏首次满足阈值或价格发生变化时发送。