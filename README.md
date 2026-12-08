# Azure 系统信息（astrbot_plugin_azuresysinfo）

在聊天里查看 **运行 AstrBot 的那台机器** 的实时状态：CPU、内存、磁盘、网络、运行时长、进程占用。

卡片是 **液态玻璃** 风格：整张卡片是一块磨砂玻璃，压在内置的极光壁纸（或你上传的图片）上，靠 Chromium 的 `backdrop-filter` 做真实模糊和折射高光。渲染走 HTML + Playwright，和 [`astrbot_plugin_azuresignin`](https://github.com/Aoi-Karlin/astrbot_plugin_azuresignin) 同一条路子；没有浏览器环境时自动退回 Pillow 卡片，再不行降级为纯文本。

![简要状态卡片](docs/preview_brief.jpg)

## 指令

| 指令 | 说明 |
| --- | --- |
| `/sysinfo`、`状态`、`系统状态`、`系统信息` | 输出简要状态卡片 |
| `/sysinfo detail`、`/sysinfo 详情` | 追加磁盘分区、逐核负载、Top 进程、系统信息与趋势图（默认仅管理员） |
| `/sysinfo help` | 查看帮助 |

配置了唤醒前缀 `!` 时写成 `!sysinfo`。

![详细状态卡片](docs/preview_detail.jpg)

浅色主题（背景用 CSS 渐变，无需图片）：

![浅色主题](docs/preview_light.jpg)

在插件配置页上传自己的图后，卡片会用它做底图（多张随机），主题按图片明暗自动切换：

![自定义背景](docs/preview_uploaded.jpg)

## 配置项

在 WebUI 的插件配置页修改，配置会写入 `data/config/astrbot_plugin_azuresysinfo_config.json`。

### 卡片渲染

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `mode` | `auto` | `auto` 优先玻璃卡片、失败退回 Pillow；`html` 只用玻璃卡片；`pillow` 只用兜底卡片 |
| `theme` | `auto` | `auto` 按背景图平均亮度决定深浅；也可强制 `dark` / `light` |
| `background_file` | 空 | 在配置页直接上传，可传多张（每张卡片随机用一张）；留空用内置极光壁纸 |
| `background_position` | 空 | 背景取景位置，如 `50% 20%`、`top`，竖图放横版卡片时用 |
| `background_url` | 空 | 背景图直链，没有上传图片时生效 |

### 显示

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `image_output` | `true` | 关闭后只发纯文本报告 |
| `image_format` | `jpeg` | `jpeg` 体积小，`png` 无损 |
| `jpeg_quality` | `92` | JPEG 质量 |
| `accent_color` | `#63d8ff` | 小标题、徽记的强调色 |
| `font_path` | 空 | 仅 Pillow 兜底卡片使用 |
| `show_processes` | `true` | 详细视图是否显示进程 Top |
| `show_ip` | `false` | 详细视图是否显示主网卡内网 IP |

### 权限 / 高级

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `admin_only` | `false` | 所有指令仅管理员可用 |
| `detail_admin_only` | `true` | 详细模式仅管理员 |
| `allow_group` | `true` | 允许群聊触发 |
| `cache_seconds` | `3` | 结果缓存秒数 |
| `history_points` | `30` | 趋势折线保留的采样点数 |
| `llm_tool_enable` | `true` | 是否允许模型调用 `get_system_status` |

## 依赖

* `psutil`、`pillow`、`jinja2`：AstrBot 自带；
* **玻璃卡片**额外需要 Playwright + Chromium：

  ```bash
  pip install playwright
  playwright install chromium
  ```

  没装也能用：`mode=auto` 会自动退回 Pillow 卡片，只是外观是深色纯绘图版本。

## LLM 工具

插件注册了 `get_system_status` 工具，模型可以在对话中自行查询服务器状态（例如「服务器现在负载高吗」），参数 `detail` 控制是否返回分区、负载与进程明细。

## 实现说明

* **采集**：`psutil` 读取 CPU / 内存 / 交换分区 / 分区占用 / 磁盘 IO / 网卡速率 / 启动时间 / 电池；Windows 下读注册表拿 CPU 型号，并把 build ≥ 22000 识别为 Windows 11。
* **进程榜**：Windows 上逐个进程取 `memory_info()` 可能被安全软件拖慢（实测单机遍历近 10 秒），所以进程采样放在后台线程轮转进行，请求路径只读缓存，单次指令稳定在 0.4 秒左右。
* **渲染**：HTML 模板 + Chromium 截图，1.5 倍像素密度；浏览器实例常驻复用，首次渲染约 2 秒，之后约 1 秒。
* **主题**：`auto` 会把背景图缩成 24×24 灰度图算平均亮度，暗图配深色玻璃，亮图配乳白玻璃。
* **网络速率**：在一次 0.35 秒的测量窗口内取两次网卡计数器差值，避免显示开机以来的平均值。

## 常见问题

**玻璃卡片没出来，图是深色版？**
说明 Playwright 或 Chromium 没装好，插件已自动回退 Pillow。执行 `playwright install chromium` 后重载插件即可。

**中文显示成方块？**
Pillow 兜底卡片依赖系统中文字体（Windows 自带微软雅黑；Linux 装 `fonts-noto-cjk`），或在配置里指定 `font_path`。玻璃卡片走浏览器字体，一般不会缺字。

**在 WebUI 的聊天页发 `/sysinfo detail` 被拒绝？**
详细模式默认只有 AstrBot 管理员能用，而 WebUI 聊天（WebChat 平台）里的账号不算管理员。用 QQ / 其他平台的管理员账号测试，或把 `detail_admin_only` 关掉。

**进程列表一开始是空的？**
进程采样在后台进行，插件加载后约 1 分钟内才会覆盖全部进程；稍等再查即可。

**卡片里的「AstrBot 进程」是什么？**
就是运行本插件的 AstrBot 主进程（PID、常驻内存、CPU、线程数），用来判断机器人自身有没有吃满资源。

## 许可

AGPL-3.0
