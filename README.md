# ScreenEnlight

> 给坏掉的副屏做一块"数字面纱"——不改硬件，只改显卡送出去的光。

一台用了两年的副屏开始整体发绿：黑场是墨绿、白场是奶绿，播视频时某些颜色还会冒出绿线。
换屏要钱，忍着难受。这个工具把软件能做的那部分做完了：**在显卡输出前改查表**，
让偏色回到中性，让刺眼的地方不再刺眼，并且如实告诉你哪些做不到。

Windows 10/11 · 纯 Python + ctypes · **零第三方依赖** · 可打包成单文件 exe

---

## 它能处理的两类故障

| 症状 | 本质 | 本工具的做法 |
|---|---|---|
| **整块屏偏色**（发绿/发黄/发蓝），暗部也带色 | 面板/驱动的整体响应偏了 | 改 GPU gamma LUT（每通道 256 项曲线），零开销、全屏通吃 |
| **个别像素卡死/亮点** | 单个子像素对驱动无响应 | 微型置顶窗 + 环形采样 + 邻域重建 |

两类故障的物理机制完全不同，所以是两套引擎、两个页签。

![控制台](docs/images/ui_filter.png)

---

## 先说清楚：它能做什么、不能做什么

这是我花时间最多的部分，写在最前面，免得你抱着错误期待用。

### 面板是自发光器件

程序只能改**送进去的驱动值**，改不了**发出来的光**。单通道模型：

```
实际发光  D′ = clamp(k · F + L)       k = 响应系数, L = 泄漏电平
想要显示 D   F  = (D − L) / k         可行域 D ≥ L
```

- `k ≈ 1`（弱漏光）→ **可以完全修掉**
- `k ≈ 0`（完全卡死）→ **任何软件都改不了那个像素**
- 目标色比 `L` 暗 → 需要"负光"，不存在

### 所以有三条硬边界

1. **黑位救不回来。** 黑场本身发绿 = 绿色子像素在驱动 0 时仍在发光。软件只能加光不能减光，
   所以黑永远是"深灰偏绿"，只能让中高调重新变中性。
2. **显卡查表是每通道一条曲线。** 它表达不了"同一个 G 值，在 R 高时应该更低"。
   逐色精确映射需要 3D LUT（ICC/ACM 或抓屏重绘），不在本工具范围内。
3. **竖纹修不了。** 如果竖线肉眼可见（不是手机拍照的摩尔纹），那是面板源极驱动/排线故障。
   **这种情况请直接保修**，软件只能减轻。

> 判断摩尔纹：退后一步、用手机 2× 变焦再拍。退后拍就没了 → 是相机和像素栅格打架，屏没坏。

---

## 功能

### ① 灰阶曲线 → `config/grayscale.json`

全屏五条灰阶（0/25/50/75/100%），键盘实时调：

- `R` `G` `B` 选通道，`↑` `↓` 调增益，`[` `]` 调黑位
- `O` 对照（临时旁路），`Enter` 保存，`Esc` 取消并还原

调完黑白灰是中性色。适合**偏移型**（黑场就发色）和**增益型**（越亮越偏）两种偏色。

![灰阶调色](docs/images/ui_cal.png)

### ② 颜色映射 → `config/mapping.json`

灰阶调好后如果某些颜色还发绿，进色块网格逐色点名：

- **3 个色盘**（R×G / G×B / R×B 三个切面族）× **16 层** × 每页 **640 色**
  = 48 页、30720 个采样位
- 方向键移动，`Shift+方向键` 精调到单级，`1/2/3` 换色盘，`PgUp/PgDn` 换层
- `Enter` 标记原色 → 选目标色 → `Enter` **立即生效**
- `Backspace` 撤销（曲线一起回退）

每标记一次，弹出**改前/改后对比块** + **曲线前后对比图** + **牵动区间**：

![改动对比](docs/images/ui_grid_flash.png)

「改前」不是示意图——它用新曲线的**逆**回放旧值（查表单调可逆），
屏幕上真的是"改之前的样子"。

### ③ 单点修补 → `config/defects.json`

对个别卡死像素：全屏黑场 + 空心取景框定位 → 选颜色 → 选亮度 →
**分色阶取样 10 档**，自动反解 `k/L`，直接告诉你"这个点能不能修"。

![单点修补](docs/images/ui_pixel.png)

取样时每档都做**邻域分析**（抓坏点外围一圈，算均值与均匀度），确认背景是干净的单色，
免得一次被遮挡的取样毁掉整份配置。

### ④ 像素唤醒

RGB 高频翻转 20 分钟。卡住的液晶有机会被重新驱动回来，成本极低，**建议先试这个**。

---

## 快速开始

### 方式一：跑 exe

下载 `ScreenEnlight.exe`，双击。第一次自动进入标定流程。

**关闭窗口 = 收进托盘**，后台继续工作。托盘右键菜单可以直接切「应用灰阶 / 应用映射 / 停用」。
开机自启：把 `ScreenEnlight.exe --minimized` 的快捷方式丢进 `shell:startup`。

### 方式二：源码运行

需要 Python 3.9+ 且带 tkinter（python.org 官方安装包默认带）。

```bat
run.bat                          :: 双击即可，不弹黑框
:: 或
python -m app.main               :: 打开控制台窗口
python -m app.main list          :: 看有哪几块屏、uid 是什么
python -m app.main run           :: 只常驻单点遮盖（无界面）
python -m app.main selftest      :: 合成帧自检，不需要副屏
```

### 首次使用建议顺序

```
1. 像素唤醒（如果是个别坏点）
2. 灰阶调色 → 应用灰阶
3. 还有颜色发绿 → 按颜色… → 应用映射
4. 单点修补（如果还有卡死像素）
```

---

## 它是怎么工作的

### 信号链

```
应用渲染 → DWM 合成 → 帧缓冲 ─┬─→ 显卡查表(LUT) → 面板驱动 → 发光 → 你看到的光
        ↑                     │
   我们能改这里                └── 这里之后完全不可控
```

整屏滤镜改的是 LUT（`SetDeviceGammaRamp(hdc, ramp)`），在扫描输出前生效：
**零 CPU、零延迟、全屏通吃、可逆**。

单点修补改的是帧缓冲：微型分层窗盖在坏点上，中心是不透明重建色，外圈是半透明晕圈
（叠在**实时**内容上，只染色不遮挡），所以不会出现"补丁比周围慢半拍"的块状感。

### 两份配置，两个按钮

| 文件 | 内容 | 按钮 |
|---|---|---|
| `config/grayscale.json` | 灰阶曲线 gain / offset / gamma | **应用灰阶** |
| `config/mapping.json` | 颜色锚点 + 768 项 ramp | **应用映射** |

两者**互斥**：映射是在灰阶基础上做出来的，同时开会校正两次。
运行时可随时切换、随时对照。

### 几个来自实测的取舍

| 实测结论 | 带来的设计 |
|---|---|
| 一次 BitBlt 固定约 6 ms（≈1 帧），与面积几乎无关 | 一帧只抓一次，多个坏点合并成外接矩形 |
| `UpdateLayeredWindow` 0.037 ms，不透明窗自绘 9.5 ms | 输出一律走微型分层窗 |
| 抓屏**会**抓到自己画的补丁 | 只读补丁外一圈，绝不读内部（环形采样） |
| `WDA_EXCLUDEFROMCAPTURE` 在不同显卡上行为不一致 | 弃用，不依赖任何"捕获排除" |
| 显卡查表上限 3×256 项 | 颜色映射只能做 1D 最优拟合，冲突时如实报告 |

实测环境：笔记本内屏 2560×1600@165Hz（Intel UHD）+ 外接 1920×1080@75Hz（RTX 5060）。
完整数据见 [docs/02](docs/02-技术路线与实测依据.md) 与 `probes/probe_report.txt`。

---

## 项目结构

```
app/
├─ main.py        入口：CLI + 默认打开 GUI
├─ appui.py       控制台窗口（两个页签）
├─ gamma.py       整屏 LUT：建表 / 写入 / 读回 / 保活
├─ filterui.py    灰阶调色台（五条灰阶）
├─ colorgrid.py   颜色网格（3 色盘 × 16 层 × 640 色）
├─ colorfit.py    曲线拟合（保序回归 PAVA + 单点增量）
├─ calib.py       单点标定（定位 / 颜色 / 亮度 / 分色阶取样）
├─ sampler.py     分色阶取样与邻域分析
├─ engine.py      单点遮盖引擎（后台线程）
├─ pixels.py      环形采样 → 重建 → k/L 反解 → 晕圈
├─ model.py       数据结构与 defects.json
├─ stores.py      grayscale.json / mapping.json
├─ paths.py       冻结 / 源码两种模式的路径解析
├─ w32.py         Win32 绑定（纯 ctypes）
└─ selftest.py    15 项自检（不需要副屏）
docs/             设计文档（原理、实测、架构、路线图）
docs/history/     十次迭代的过程记录（为什么改、踩了什么坑）
docs/images/      截图
probes/           环境探针（显示器 / 抓屏代价 / 窗口代价实测）
tools/            图标生成
config/           运行期配置（只带一个示例，真实配置在 exe 同目录生成）
```

> 发布用的 `ScreenEnlight.exe` 不放在源码目录里，它和它的 `config/`、`logs/`
> 单独放一个文件夹（exe 的配置读的是**自己所在目录**）。

## 打包

```bat
python -m venv .venv
.venv\Scripts\pip install pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
python tools\make_icon.py
.venv\Scripts\pyinstaller --noconfirm --clean --onefile --windowed ^
    --name ScreenEnlight --icon assets\icon.ico app\main.py
```

产物在 `dist\ScreenEnlight.exe`。配置和日志写在 **exe 同目录**的 `config\` 和 `logs\`
（`paths.py` 专门处理了冻结模式 `_MEIPASS` 指向临时目录的问题）。

## 自检

```bat
python -m app.main selftest
```

15 项，覆盖：正反解往返、环形采样隔离、边角安全、k/L 反解、颜色锚点拟合、
单点增量与牵动区间、灰阶∘映射复合、配置分文件读写、LUT 写入读回、
命令行默认路径、补丁是否真的画到屏幕上、点击穿透、不抢焦点。

---

## 已知限制

- 独占全屏游戏里覆盖窗可能不可见（LUT 仍然生效）
- HDR 开启时 SDR 覆盖层会偏色，建议关掉
- 视频播放走 **MPO** 时可能绕过 gamma LUT —— 见 [docs/07](docs/07-整屏偏色滤镜.md) §7.6
- 截图**看不出**滤镜效果（LUT 在帧缓冲之后），要展示只能拍屏
- 退出程序后 LUT 会留在显卡里，重启或切分辨率才恢复

## 文档

| 文档 | 内容 |
|---|---|
| [docs/01-问题拆解与物理边界.md](docs/01-问题拆解与物理边界.md) | 信号链、单通道模型、五类缺陷、可修复判据 |
| [docs/02-技术路线与实测依据.md](docs/02-技术路线与实测依据.md) | 四条路线对比、本机实测数据、被否掉的假设 |
| [docs/03-架构与数据契约.md](docs/03-架构与数据契约.md) | 模块划分、单帧时序、性能预算、数据格式 |
| [docs/04-规则采集设计.md](docs/04-规则采集设计.md) | 定位、分档取样、k/L 测量 |
| [docs/05-套用引擎设计.md](docs/05-套用引擎设计.md) | 环形采样、重建核、晕圈、调度 |
| [docs/06-路线图与验收.md](docs/06-路线图与验收.md) | 里程碑、验收标准、风险 |
| [docs/07-整屏偏色滤镜.md](docs/07-整屏偏色滤镜.md) | 整屏偏色的原理与天花板、颜色锚点、MPO 误判 |
| [docs/history/](docs/history/README.md) | **十次迭代的过程记录**：为什么这么改、踩了什么坑、怎么验证 |
| [使用说明.md](使用说明.md) | 手把手操作 |

## 许可

MIT。拿去改，不用问。

## 一句实话

如果你是**整屏偏色**，这工具能把它从"无法忍受"降到"基本能看"，但降不到"像新的一样"。
面板的物理响应坏了，软件只能补偿，不能修复。**能保修就去保修。**

---

<sub>English: ScreenEnlight is a Windows display-repair toolkit. It compensates global color
casts via GPU gamma LUTs, and conceals stuck pixels with tiny layered overlay windows.
Pure Python + ctypes, zero third-party dependencies. It does not "fix" a broken panel —
it compensates what software can reach, and is explicit about the rest.</sub>
