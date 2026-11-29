# 05 · 做成 GUI 控制台

> 迭代记录 · ScreenEnlight · 第 5 段
> 原始标题：第五段：做成 GUI 控制台（用户反馈"点击完还是这个"）

窗口化、引擎进后台线程、Toplevel 化标定窗、pythonw 下 stdout 为 None。

---

用户双击 run.bat 只看到控制台日志，不知道该干什么。要求"完满的引导程序，包括采样和替换开启"。

**新增 `app/appui.py`**：620×700 控制台窗口
- 状态胶囊（未开启灰 / 运行中绿 / 失败红）
- 目标显示器卡片：型号、坏点类型、坐标、k/L、结论
- 主按钮（开始引导 / 开启遮盖 / 关闭遮盖）
- 次级：重新采样 / 唤醒 20 分钟 / **隐藏补丁（对照）** / 刷新
- 晕圈 − / + （停止时把当前值写回 manifest）
- 实时日志（同时落盘 logs/ui.log）
- 状态相关的一句话提示（`l_tip`）

**关键 UX 洞察**：补丁生效时用户**本来就看不见变化**，所以必须有「隐藏补丁」对照开关——这正是他以为"没反应"的原因。提示文案也直接写明了这一点。

**引擎改造**：新增 `EngineHandle`，把 `prepare()+run()` 整个放进后台线程（窗口必须由跑消息循环的线程创建），`ready` Event 等就绪，`stop()` join。`theta_scale` 作为热调通道。

**Tkl 改造**：`Locator` / `RampSampler` / `choose_monitor` / `strobe` 全部支持 `master=`，有 master 时用 `Toplevel + wait_window()`，否则 `Tk + mainloop()`。避免同进程多解释器。

**pythonw 陷阱**：`pythonw` 下 `sys.stdout is None`，`print` 直接 AttributeError。`_safe_console()` 里替换成 devnull。`run.bat` 无参数时优先 `start "" pythonw -m app.main`（不弹黑框），带参数才走控制台。

**截图验证的坑**：自写截图脚本没调 `dpi_aware()`，在 150% 缩放下窗口被 Windows 虚拟化，抓到的是 1/1.5 的左上角，看起来像"布局被截断"。实际是 620 Tk 单位 = 620 物理像素。补上 `w32.dpi_aware()` 后正常。

**验证**：`engine alive: True`、pill=运行中、日志有 `补丁自检：写入(255,191,255) 抓回(255,191,255) OK`、`on_stop()` 后 handle=None。截图存 `docs/images/ui-idle.png` / `ui-running.png`。

**用户当前配置**：`(1028,596) partial k=[1,0.6,1] L=[0,140,0] theta=0.12` —— 是**旧算法**（亮度档位）产出的，建议用新的 10 档采样重做一遍。

---
