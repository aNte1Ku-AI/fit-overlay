# fit-overlay · 运动视频数据叠加工具

把运动手表 / 码表 / 运动 App 导出的 **跑步、徒步、骑行** 数据（佳明 Garmin、高驰 COROS、颂拓 SUUNTO、Wahoo、Bryton、Strava 等 **FIT / GPX**）叠加到视频上：**透明数据图层、视频↔数据自动对齐、实时预览可拖拽编辑、Whisper 中文字幕、区段进度条**。默认只输出剪映专业版能直接用的素材（透明 `.mov` + `.srt`），最终合成在剪映里完成。

![主界面](docs/screenshot-main.png)

## 主要功能

- **数据挂件（跑步 / 徒步 / 骑行）**：时间卡（总用时 / 本圈·本段·本组用时 / 第几圈）、数值卡（距离、本圈距离、配速、平均配速、速度、平均速度、心率、步频、踏频、步幅、功率、平均功率、海拔、累计爬升）、曲线图（含功率曲线）、海拔剖面、轨迹图、区段名称、日期时间、实时天气事件。全部是独立挂件，可任意增删、拖拽位置、缩放、调透明度。
- **徒步 / 骑行专用图层**：按数据文件自动识别运动类型——FIT 读 `sport/sub_sport`，GPX 读 `<type>`，没有标注时按平均速度保守推断。骑行默认挂件为 **距离 / 速度 km/h / 心率 / 踏频 rpm / 功率 W / 海拔**（无功率数据时自动换成累计爬升，不含步幅）；徒步默认挂件为 **距离 / 配速 / 心率 / 步频 spm / 累计爬升 / 海拔**；量词自动切换（骑行=圈、徒步=段、跑步=组）。挂件页顶部可随时「运动模板」一键套用跑步 / 徒步 / 骑行默认布局；若当前还是出厂默认布局，首次载入骑行或徒步数据会自动套用对应模板（外观、输出、路径设置不变）。FIT 的 `power` 字段与 GPX 轨迹点扩展里的心率 / 踏频 / 功率都会读取；跑步 / 徒步的 FIT 单侧步频会自动换算成双脚合计 spm（Garmin 写入的是 RPM 口径，例如原始 91 → 显示 182 spm）。
- **文件输入**：支持把视频 / FIT / GPX **直接拖进窗口**（也可以拖入文件夹），或从目录选择；支持一个数据文件对应多个视频片段。
- **佳明账号自动下载 FIT**：左栏「佳明账号…」绑定佳明账号后，添加视频会自动按拍摄时间查询佳明活动，只下载时间区段有重合的 FIT 并自动配对（不用再手动导出 FIT）；开始生成时若仍有片段缺数据会先补下载再配对。**图层生成完成、停止或关闭程序后自动删除下载的 FIT**（只删程序自己的 `runtime/garmin_cache/`，不动你「数据」目录里的文件；下次生成会自动重新下载）。密码只用于换取登录令牌、不保存；令牌存本机 `runtime/`，支持两步验证码和中国区账号（`connect.garmin.cn`）。
- **设备与格式通用**：不挑拍摄设备——DJI（Osmo Nano / Action / Pocket / Air 等）、影石 Insta360、GoPro 等运动相机，相机，手机横拍 / 竖拍，以及录屏、剪辑软件导出的视频都能用。支持 `.mp4 .mov .m4v .mkv .avi .mts .m2ts .ts .3gp .3g2 .wmv .flv .webm .mpg .mpeg .vob .mod .tod`（ffmpeg 能解的都在列表内，拖进窗口即可）。竖拍 / 旋转元数据会自动转正，预览、透明图层、字幕坐标与合成成品方向一致；拍摄时间按「容器拍摄时间 → 文件名 `DJI_` / `VID_` / `IMG_` / `PXL_` 等」自动识别，容器把本地时间误写成 UTC 时以文件名为准；`.ts` / `.m2ts` 等格式抽帧内置兼容回退。
- **自动对齐**：按「视频拍摄时间区段」与「FIT 记录区段」是否重合计偏移，也可以手动微调；没有 FIT 的片段仍能按视频时间显示日期 / 天气，或输出全透明。
- **批量任务**：一次添加多条视频 / 数据，各自自动对齐、各自渲染；失败不影响其他片段；产物按 `01.mov`、`01.srt` 编号。
- **字幕**：faster-whisper（默认 `large-v3` / `distil-large-v3`），词级时间戳切分长句、确定性解码、SRT 带 BOM 直接导入剪映；不需要字幕功能时无需下载模型。片段里识别不到任何语音（纯脚步 / 风噪）时**不生成空的 `.srt` / `.ass` 文件**，同名旧字幕会一并清掉。
- **进度条**：支持按时间 / 距离 / 百分比，自定义分段与颜色；可合并进同一个透明图层，也可单独输出。
- **界面**：无边框现代化三栏布局（自绘标题栏：拖动移动、双击最大化/还原、四边拖拽缩放，最小化 / 最大化 / 关闭按钮在标题栏右侧），4 套界面皮肤（石墨 / 云白 / 深海 / 星云）、6 套图层风格、实时预览、时间轴播放与跳转、快捷键（空格播放、方向键微调挂件、Del 删除）；窗口尺寸随屏幕分辨率与缩放比自适应。
- **输出**：透明图层默认 `qtrle`（剪映支持 Alpha），可选 ProRes 4444 / PNG 序列；默认不合成成片，也可勾选「另外输出完整成品视频」。

## 环境要求

- Windows 10 / 11（「启动.bat」「回收站清理」等使用 Windows 接口；核心界面与命令行在 macOS / Linux 也可运行，未在真机实测）
- Python 3.10+（开发使用 3.13）
- `ffmpeg`：优先使用系统 PATH 中的 ffmpeg，没有时会使用 `imageio-ffmpeg` 自带二进制
- 推荐配合 **剪映专业版** 导入透明图层与字幕

### 不同硬件怎么跑

| 硬件 | 支持情况 | 说明 |
|---|---|---|
| CPU（任意 x64） | ✅ | 图层渲染纯 CPU（PIL + numpy）；并行进程数按 CPU 核数与可用内存自动决定 |
| 内存 8 GB+ | ✅ | 推荐；4 GB 机器建议只跑 1080p 短片（并行进程会自动收缩） |
| NVIDIA 显卡 | ✅ 加速 | 字幕 CUDA（float16）；成品合成自动用 `h264_nvenc` |
| AMD 显卡 / 核显 | ✅ 可用 | 字幕走 CPU int8（能用但较慢，界面会提示换 `medium` / `small`）；合成自动探测 `h264_amf`，不可用回退 `libx264` |
| Intel 核显 / 无独显 | ✅ 可用 | 字幕走 CPU int8；合成依次探测 `h264_qsv` → `libx264` |
| 磁盘 | ⚠️ 看帧率 | 默认 1 fps 很省空间；「与视频一致（30/60 fps）」会生成大量 PNG，生成前会二次确认，空间不足直接拦截 |

- 编码器不是只看 `ffmpeg -encoders`（那只是编译列表）：程序会**实际试编码**再决定，NVIDIA / AMD / Intel 编码器失败时自动降级 `libx264`，不会中途报错。
- 并行渲染默认值：`min(CPU核数-2, 12, 帧数/25)`，再按「可用内存 − 1GB」逐进程收缩；可用环境变量 `FIT_OVERLAY_WORKERS=4` 手动压低上限。
- 字幕加速只支持 NVIDIA CUDA（faster-whisper / CTranslate2 的限制）；没有 NVIDIA 显卡时转写直接走 CPU int8，不再反复尝试加载 CUDA。
- 极老的 CPU（不支持 AVX2）可能装不上 `faster-whisper` 依赖的 `ctranslate2` / `onnxruntime`；这种机器可以只装图层渲染所需依赖（`pip install fitparse gpxpy Pillow numpy imageio-ffmpeg tqdm PySide6`），不使用字幕功能即可。

## 安装

```bat
git clone https://github.com/aNte1Ku-AI/fit-overlay.git fit-overlay
cd fit-overlay
python -m venv .venv
.venv\Scripts\activate
pip install -e .
```

如果要用 GPU 加速字幕识别：

```bat
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

佳明账号自动下载 FIT 需要额外装一个依赖（不装不影响手动放 FIT 文件）：

```bat
pip install garminconnect
```

> 首次使用字幕功能时会自动下载 faster-whisper 模型到 `models/`（默认走 `hf-mirror.com` 镜像并禁用 Xet）。不需要字幕功能可以不下载。

### 不会装？把下面这段话发给电脑上的 AI 助手

适用于有本机执行权限的 AI 编程助手（WorkBuddy、Codex、Claude Code、Cursor、Trae 等）。复制整段发送，让它直接帮你装好并启动：

```text
请帮我在这台 Windows 电脑上安装并启动开源项目 fit-overlay，我是小白，请直接动手执行命令，不要只给我步骤。

项目地址：https://github.com/aNte1Ku-AI/fit-overlay
安装位置：优先 D:\fit-overlay（没有 D 盘则用 %USERPROFILE%\fit-overlay，路径尽量不含中文/空格）

要求：
1. 检查是否已有 git 和 Python 3.10+（依次试 git --version、py -3 --version、python --version）。没有 git 就用 https://github.com/aNte1Ku-AI/fit-overlay/archive/refs/heads/main.zip 下载解压代替克隆；没有 Python 就用 winget install -e --id Python.Python.3.12 安装（或告诉我怎么装，记得勾选 Add to PATH）。
2. 把项目下载/克隆到安装位置；目录已存在时先问我，不要删我电脑上的其他文件。
3. 在项目目录创建虚拟环境：python -m venv .venv
4. 用虚拟环境安装依赖：
   .venv\Scripts\python.exe -m pip install --upgrade pip
   .venv\Scripts\python.exe -m pip install -e .
   - 下载慢或超时就换国内镜像：-i https://pypi.tuna.tsinghua.edu.cn/simple
   - 若因 CPU 太老（不支持 AVX2）装不上 onnxruntime/ctranslate2，改装：pip install fitparse gpxpy Pillow numpy imageio-ffmpeg tqdm PySide6（不用字幕功能也能正常叠加数据）
   - 检测到 NVIDIA 显卡时，再执行：.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12（字幕 GPU 加速用，可选）
   - 佳明账号自动下载 FIT 需要再装：.venv\Scripts\python.exe -m pip install garminconnect（可选，不装就手动放 FIT 文件）
5. 验证安装：.venv\Scripts\python.exe -c "import fit_overlay, PySide6, numpy, PIL; print('OK')"
6. 启动图形界面：.venv\Scripts\python.exe -m fit_overlay --project D:\fit-overlay gui
   首次启动会弹出「选择素材默认位置」：请告诉我选哪里（建议 D:\跑步素材，它会自动创建 视频/数据/图层/字幕/素材 子目录）。
7. 创建桌面快捷方式（让以后能像普通软件一样双击打开）：
   .venv\Scripts\python.exe -m fit_overlay --project D:\fit-overlay shortcut
   会在桌面生成 fit-overlay.lnk，双击直接进入图形界面。
8. 最后用中文总结：装到了哪里、以后怎么再次打开、哪些步骤成功了、有没有需要我手动确认的地方。

注意：不要修改项目源码；需要管理员权限或要下载大文件（如 1.5–3 GB 字幕模型）之前先问我。
```

> 提示：不确定 AI 助手有没有权限操作电脑时，先问它「你能帮我执行本机命令吗？」——能执行再发；手机端豆包等纯聊天助手只能给步骤，无法真正代装。

## 启动

图形界面（任选一种）：

```bat
fit-overlay gui
```

或：

```bat
python -m fit_overlay gui
```

也可以直接双击项目根目录的 `启动GUI.pyw`（无命令行黑窗口；若项目里有 `.venv`，会自动切换到 `.venv` 的 pythonw 启动），或运行 `启动.bat`（会按顺序自动探测：`FIT_OVERLAY_PYTHON` 环境变量 → 项目 `.venv` → 本机已装的 Python）。

想要桌面快捷方式：安装完依赖后双击项目根目录的 `创建桌面快捷方式.bat`（或执行 `fit-overlay shortcut` / `.venv\Scripts\python.exe -m fit_overlay --project <项目目录> shortcut`），会在桌面生成 `fit-overlay.lnk`（带 `icon.ico` 图标，双击直接打开图形界面、不弹黑窗口）。以后挪动了项目目录，删掉旧快捷方式重新生成即可。

**首次启动**会先弹出「选择素材默认位置」：选一个根目录（默认建议 `用户目录\跑步素材`，可新建文件夹），程序会在其下自动创建 `视频 / 数据 / 图层 / 字幕 / 素材` 五个子文件夹并把根目录写入 `layout.json`；不确认目录无法进入主界面（直接关闭对话框会退出，不会写配置）。

之后想换位置：右侧 **输出** 页 → **素材目录** → **更改目录…**，立即生效并保存到 `layout.json` 的 `paths.root`。修改其它设置后关闭窗口或点「保存布局」同样会写入项目根目录的 `layout.json`。想参考默认配置可以看 `layout.example.json`。

## 快速上手（图形界面）

1. 在左侧「任务列表」点 **管理任务…** 添加视频，或把视频 / FIT / GPX **直接拖进窗口**；数据文件会自动按时间对齐到对应视频。如果绑定了佳明账号（左栏「佳明账号…」），直接把视频加进来即可：程序会按视频拍摄时间去佳明下载时间重合的 FIT、自动配对，生成完成后自动删除下载的 FIT。
2. 在任务列表选中一条任务，中间出现实时预览：拖动挂件移动、滚轮缩放、点击选中。
3. 右侧页签调整细节：
   - **挂件**：增删挂件、改位置 / 大小 / 透明度 / 样式 / 数据项；顶部「运动模板 → 跑步 / 徒步 / 骑行 → 套用」可一键换成对应运动的默认指标布局（指标下拉也会按当前运动变化：骑行为踏频 rpm / 功率 / 平均速度，没有步幅）；
   - **区段**：填写起止时间并命名，或从 FIT 的圈一键导入，用于进度条分段；
   - **字幕**：开关、模型、语言、每行字数；
   - **输出**：素材默认位置（更改目录）、编码、帧率、是否合并图层、是否输出校对预览片；
   - **事件·天气**：事件日期时刻来源与天气选项。
4. 在左侧「运行」条选择快捷模式或勾选生成内容，点 **开始生成**。完成后点「打开图层目录」即可找到透明 `.mov`。

## 工作流：fit-overlay 只做素材，最终合成在剪映

默认 `do_composite` 关闭，只交付剪映能直接用的素材：

| 产物 | 用途 |
|---|---|
| `图层\<片名>.mov` 或 `图层\01.mov` | 数据图层（透明，拖到主轨上方） |
| `图层\进度条\<片名>.mov` | 单独输出的进度条图层 |
| `字幕\<片名>.srt`（带 BOM） | 剪映「文本 → 导入字幕」 |
| `素材\<片名>_预览.mp4` | 开头若干秒的校对片，确认对齐与排版 |
| `素材\<片名>_剪映导入说明.txt` | 可选：本次产物清单与导入步骤 |

剪映导入步骤：原始视频放主轨 → 透明图层拖到上方轨道并拉到与主轨同长、起点对齐 → 字幕走「文本 → 导入字幕」→ 按自己需要导出。图层自带 alpha 通道，**不需要抠像或混合模式**。

> 若剪映把图层显示成不透明黑底：到「输出」页把 alpha 编码换成 **ProRes 4444** 重新生成。
> 若时间轴或拖动异常：把「图层帧率」设为 **与视频一致** 再生成。

需要完整成品时，勾选左侧「另外输出完整成品视频」，字幕会一起烧录到 `素材\` 目录。

## 批量模式

左侧「任务列表」就是批量入口：

- 添加多个视频 / 数据后，按真实时间区段自动配对；一个 FIT 可以配多个视频片段；
- 行顺序 = 产物编号，可上移 / 下移；「偏移」列默认自动，双击可手填数值；
- 选中任意一行，预览区立即切到那条视频（布局所有片段共用）；
- 「开始生成」逐条处理，单条失败不影响其余片段。

批量产物命名：`图层\01.mov`、`图层\进度条\01.mov`、`字幕\01.srt`、`素材\01_说明.txt`。命令行同样可用：

```bat
python -m fit_overlay batch                          :: 视频目录 × 数据目录自动配对
python -m fit_overlay batch 01.mp4 02.mp4 --fits a.fit b.fit --subs
```

**没有 FIT 数据的时间段**，数据挂件（配速 / 心率 / 地图等）默认不再显示，不会把最后一帧数据糊在画面上；日期时间 / 事件挂件仍按视频真实时刻显示。

## 目录结构

默认都落在项目目录下（可在 `layout.json` 的 `paths` 里把 `root` 指到其他素材根目录）：

```text
fit-overlay/
├─ 视频/            原始视频
├─ 数据/            FIT / GPX 数据
├─ 图层/            输出：透明数据图层
│  └─ 进度条/       单独输出的进度条图层
├─ 字幕/            输出：配对字幕 SRT
├─ 素材/            校对预览片、导入说明、成品
├─ src/fit_overlay/ 源代码
├─ tests/           开发自检脚本
├─ docs/            界面截图
├─ 启动GUI.pyw / 启动.bat / 创建桌面快捷方式.bat
├─ pyproject.toml
├─ layout.example.json  默认布局示例
└─ layout.json      本机配置（不提交到 Git；首次保存后生成）
```

## 命令行

安装后可执行 `fit-overlay <子命令>`，或使用 `python -m fit_overlay <子命令>`：

| 命令 | 作用 |
|---|---|
| `fit <文件>` | 解析 FIT/GPX（跑步/徒步/骑行），打印运动类型 / 距离 / 配速或均速 / 心率 / 爬升 / 功率摘要 |
| `align <视频> <fit>` | 计算时间轴偏移；`--preview 600` 生成第 600 秒的校验帧 |
| `overlay <视频> <fit>` | 渲染透明数据图层 |
| `subs <视频>` | Whisper 转写 → SRT（可选 ASS） |
| `progress <视频>` | 生成进度条透明图层（`--mode time/distance/percent`） |
| `composite <视频> --layers a.mov b.mov --out x.mp4` | 把图层合成到视频（可 `--burn-subs`） |
| `all <视频> <fit>` | 一键生成图层 + 字幕 + 进度条（`--layer-only` 只出图层） |
| `batch` | 按目录批量配对，或显式指定多个视频 / FIT |
| `garmin login\|status\|logout\|fetch` | 佳明账号：`login --email 邮箱 [--cn]` 绑定（密码不回显）；`fetch [视频…]` 按拍摄时间下载重合的 FIT 到数据目录 |
| `gui` | 启动图形界面 |
| `shortcut` | 在桌面创建图形界面快捷方式（Windows；可用 `--lnk 路径 --name 名称`） |

常用参数：`--offset 秒`、`--fps 1`、`--encoder auto|h264_nvenc|h264_amf|h264_qsv|libx264|av1_nvenc`、`--cq 23`、`--clean-frames`。

## 对齐原理

- `offset` 定义为：**跑步时刻 = 视频时刻 + offset**（即 FIT 起点 − 视频拍摄起点）。
- 自动对齐优先使用视频创建时间与 FIT 起点时间；相机 / 手机 / 运动相机的拍摄时间依次取自 QuickTime 拍摄时间、容器 `mvhd`、文件名（`DJI_YYYYMMDDHHMMSS…`、`VID_YYYYMMDD_HHMMSS…`、`IMG_…`、`PXL_…` 等，按本地时区）；若容器把本地钟面时间误写成 UTC，会自动按文件名纠正并在日志里注明。都识别不到时再用 `--offset` 手动指定。
- `progress --mode distance` 依赖视频时间轴与原片一致，剪辑后请改用 `time` / `percent`。
- 输出图层时长与原视频严格对应（末帧时长按时间轴量化修正）；视频中超出 FIT 记录范围的部分，数据挂件默认不显示（可在输出页关闭「没有 FIT 数据的片段输出为全透明」）。

## 配置说明（layout.json）

- `widgets[]`：独立挂件，`type` 为 `time / value / chart / elevation / map / progress / segment / datetime / event`，各有 `x`/`y`（0~1 画布比例）、`scale`、`alpha`、`enabled`、`opts`。
- 所有尺寸按 1080p 参考像素定义，按视频高度自动缩放（720p / 1080p / 4K 通用）。
- `segments[]`：进度条区段 `{start, end, name}`（视频秒）。
- `paths`：素材根目录与各子目录位置；不配置时使用项目目录。
- `layout.json` 由程序自动读写；`layout.example.json` 是默认配置示例。

## 常见问题

- **徒步 / 骑行数据怎么用**：把该次运动导出的 `.fit` 或 `.gpx` 像跑步一样拖进窗口即可。程序自动识别运动类型并切换指标标签与单位（骑行：速度 km/h、踏频 rpm、功率 W；徒步：配速、步频、累计爬升）。如果当前是自定义的跑步挂件布局，到右侧「挂件」页顶部把「运动模板」选成徒步 / 骑行再点「套用」；批量任务里混有多种运动时，一条任务共用一套挂件布局，建议按运动类型分开生成。
- **跑步步频怎么变成 170+ 了**：FIT / Garmin GPX 对跑步和徒步写入的是单侧周期/分钟（RPM 口径），程序已自动 ×2 换算成双脚合计步频（spm），与手表表盘显示一致；骑行踏频保持 rpm 不换算。
- **佳明账号自动下载 FIT 安全吗**：密码只在绑定时用于向佳明换取登录令牌，不会写入磁盘；本机只保存登录令牌（`runtime/garmin_token.json`）和邮箱 / 昵称 / 开关（`runtime/garmin_account.json`），两者都在不进 Git 的 `runtime/` 目录。解绑会删除令牌和下载缓存。下载的 FIT 只放在 `runtime/garmin_cache/`，图层生成完成、停止或关闭程序后自动删除，不会动「数据」目录里你自己的 FIT / GPX。
- **为什么添加视频后没自动下载到 FIT**：确认左栏显示「已绑定」且打开了自动下载；视频本身要有拍摄时间（微信导出的 `mmexport` 视频被清掉拍摄时间，无法按时间匹配）；佳明活动要与视频时间区段有重合（前后 60 秒容差）。可在日志里看「[佳明]」开头的记录；登录失效时打开「佳明账号…」重新登录即可。
- **模型下载失败**：设置 `HF_ENDPOINT=https://hf-mirror.com`，或手动下载 faster-whisper 模型到 `models/`。
- **AMD / Intel 显卡能用吗**：能。合成会自动探测 `h264_amf` / `h264_qsv`（不可用就用 `libx264`），图层渲染与显卡无关；但字幕加速只支持 NVIDIA CUDA，没有 N 卡时字幕走 CPU，建议在「字幕」页选 `medium` / `small`（页面会提示并给出「改用 medium」按钮）。
- **字幕太慢**：CPU 上 `large-v3` 可能要数小时；没有 NVIDIA 显卡就选 `medium` 或 `small`。
- **生成时提示磁盘空间不足**：把「输出 → 图层帧率」改回 `1 fps`（默认）或 `2 fps`，高帧率只建议校对短片段时用。
- **字幕导入剪映乱码**：SRT 默认带 UTF-8 BOM，用「文本 → 导入字幕」导入。
- **图层文件太大**：把 alpha 编码改成 `ProRes 4444`，或勾选编码后清理中间 PNG 帧。
- **界面起不来**：在项目目录运行 `python -m fit_overlay gui` 查看报错；`启动GUI.pyw` 启动失败会在项目根生成 `启动错误.log`。`启动.bat` 为 GBK 编码，请勿另存为 UTF-8。

## 开发与自检

测试脚本位于 `tests/`，部分为无素材可跑的自检，部分依赖真实视频 / FIT 与本地 `layout.json`：

```bash
set PYTHONPATH=src
python tests/_isobmff_check.py
python tests/_pair_align_check.py
python tests/_lap_segment_check.py
python tests/_offset_direction_check.py
python tests/_value_lap_check.py
python tests/_device_compat_check.py
python tests/_sport_check.py        # 徒步 / 骑行运动类型、功率、模板与渲染
python tests/_garmin_check.py       # 佳明账号绑定、按视频时间下载 FIT、生成后自动删除
```

生成供开发用的合成 FIT：

```bash
python tests/make_test_fit.py 数据/test_run.fit
```

## 许可

[MIT](LICENSE)
