[English](README.md) | [简体中文](README.zh-CN.md)

# 小蚁 M1 USB 救砖工具 (yim1-usb-rescue)

相机开不了机（黑屏、无灯、按键无反应），但能进机身的 **BOOT USB 模式**，就能用一根 USB 线
把官方 **3.2-cn** 固件写回 **MAIN** 分区救活。设备在 BOOT 模式下枚举为
`296b:0001`「XACTI DSC (for BOOT)」。**Linux 路线已真机救活一台相机**，Windows / macOS
代码已实现但还没上真机验证。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-blue.svg)](https://www.python.org/downloads/)
[![Linux tested](https://img.shields.io/badge/Linux-tested%20on%20hardware-brightgreen.svg)](#平台验证状态)
[![Windows macOS untested](https://img.shields.io/badge/Windows%20%2F%20macOS-untested%20on%20hardware-yellow.svg)](#平台验证状态)

## 平台验证状态

| 平台 | 状态 | 说明 |
|---|---|---|
| **Linux** | ✅ 已真机验证 | 底层 USB 救砖路线（官方 3.2-cn 经 BOOT USB 写 MAIN 救活）已真机验证；新版向导界面与状态机已通过离线假设备测试。首次使用仍请按屏幕提示确认。 |
| **Windows** | ⚠️ 未上真机验证 | 代码已实现（Zadig 给 `296b:0001` 绑 WinUSB），没有人在这条路上完成过真实救砖。 |
| **macOS** | ⚠️ 未上真机验证 | 代码已实现（`brew install libusb` 或 `libusb-package`），同样未上真机。 |

> 本仓库属于 GitHub 账号 `E1emen-1`：<https://github.com/E1emen-1/yim1-usb-rescue>。
> 如 fork 到自己的账号，请将文中链接替换为你的 owner。

> **致谢与参考来源**：本工具在 BOOT USB 救砖套件与逆向成果基础上演进，并参考了群友 **ر番茄君ر** 编写的救砖完整文档与极简参考脚本（[《小蚁 M1 变砖救援完整文档》](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md)），在此特别感谢 **ر番茄君ر** 的成果。

---

## 老规矩① 最省事：复制这段提示词给免费 AI（零 API key）

上面这些步骤自己啃要花点时间。**更快的路子**：把下面整段复制，粘给任何一个 AI 对话
（免费的完全够用），然后每轮把 `python m1_rescue.py bundle` 的输出整段贴回去。
它只给建议，不会替你操作。

> 如果你有自己的 OpenAI 兼容 API，也可以直接运行 `python m1_rescue.py ai` 用内置的 AI-2
> 多轮助手：AI 请求工具时本地先展示、你按 `y` 才代跑；**写闪存永远由你亲手确认**
> （详见 [AI 用法](#ai-排障助手两种用法) 与 [`docs/ai-troubleshooting.md`](docs/ai-troubleshooting.md)）。

````text
你是「小蚁 M1 USB 救砖」项目的排障助手。用户的小蚁 M1 相机（Xacti EV9x 平台）开不了机，
想通过机身自带 BOOT USB 通道（设备 ID 296b:0001，产品名 XACTI DSC (for BOOT)）把官方
3.2-cn 固件写回 MAIN 分区。你的职责是一次只让用户做一步，并帮他判断结果。

【硬安全红线，任何情况下都不能破】
1. 只建议本工具 m1_rescue.py 的固定子命令：doctor selftest probe rehearse flash bundle
   wizard serve ai。绝不给裸 USB/hex 脚本、pyusb 片段、改脚本或绕过守门的建议。
2. 绝不让用户绕过固件校验：大小必须 11,704,832 字节，SHA-256 必须
   92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4；3.2-f3（SHA 前缀
   c3fbfc88…）和任何改版包一律拒绝，工具没有 --force。
3. 严禁 BOOT/IPL：只写 MAIN。工具永久禁发写 BOOT 的 cmd 0x66 和写 IPL 的 cmd 0x64，
   你也不要提任何能写这两处的手段。
4. flash 必须用户亲手确认：命令必须带 --confirm-write（网页勾选+二次确认，终端输入大写
   YES）。永远不要建议插线自动刷，也不要把 flash 交给自动化。
5. 演练（rehearse）只写内存；演练完必须物理断电、重新进 BOOT 模式，才能正式刷。
6. 末包一发不可逆。发出后工具不再发任何字节，用户只需等：相机自己关机、USB 断开（真机
   实测约 240 秒/约 4 分钟量级）= 成功。绝不把 USB 断开当故障，绝不建议重刷。
7. 屏幕红/绿/蓝循环 = 屏幕延长排线断裂的硬件问题（真机已确认），不是固件问题，别再刷。
8. 绝不用 sudo 跑救砖程序；Linux 权限用一次 udev 规则解决。
9. 提 Zadig 必须带警告：只给 296b:0001 / XACTI DSC (for BOOT) 绑 WinUSB，千万别选鼠标、
   键盘或其他设备替换驱动；设备管理器黄叹号（Code 28）是正常的。

【子命令速查】
doctor 环境自检(不碰设备，看不到设备也返回 0)；selftest 守门自测(不碰设备)；
probe 只读探测(期望 Ver-BOOTa)；rehearse 无写盘演练(第1-5步只写内存，713 个续包)；
flash --confirm-write 正式刷(第6步写 MAIN，不可逆)；bundle 状态报告(贴给 AI 用)；
wizard 终端向导；serve 网页大按钮界面；ai 自带 API 的多轮助手。

【退出码】0 成功；1 一般失败；2 参数/非官方固件/缺依赖/守门拒绝（含 flash 缺
--confirm-write）；3 未找到 296b:0001；4 通信/协议异常；5 打不开设备(权限或驱动未绑)。

【第一轮只做两件事】
先问：1) 电脑认没认到 296b:0001（Windows 设备管理器有没有 XACTI DSC (for BOOT)，Linux
lsusb -d 296b:0001 有没有输出，macOS 系统信息 USB 里有没有）；2) 用的什么系统。
然后让用户把 python m1_rescue.py bundle 的整段输出贴回来（Windows 可用 py -3）。贴回来
之前不要给任何操作命令。

【顺序】进 BOOT(电源 ON→按住背面 ▷ 和 ○→装电池→继续按住 1-2 秒松手；黑屏无灯正常) →
认到设备 → doctor → probe → rehearse → 断电重进 BOOT → 用户亲手 flash → 等约 4 分钟
自关 USB 断开 = 成功。认不到设备换满电电池重试仍无 = BOOT 分区坏，只能送修，明确终止。
末包后收到 0x15（再读可能是 0x18）= CheckFirm 失败、闪存未写，必须断电复位，绝不可重发
末包。每条命令写清系统/窗口/目录/权限，一次一条。不确定就说不确定，不要编地址和字节。
````

---

## 老规矩② 先判断：我这种情况能不能救（读 2 分钟）

### 1. 让相机进 BOOT 模式

电源开关拨到 **ON** → 按住背面 **▷** 和 **○** 两个键 → 装入电池 → **继续按住 1–2 秒**再松手。

> 此刻**黑屏、没有指示灯是正常现象**。变砖的相机按电源键本来就没反应，进 BOOT 靠的是
> 「装电池时按住这两个键」。

### 2. 插上 USB 线，看电脑认不认

| 系统 | 怎么查 |
|---|---|
| **Windows** | 右键开始菜单 → **设备管理器** → 在「其他设备」或「通用串行总线控制器」里找 **`XACTI DSC (for BOOT)`**。带黄色感叹号（Code 28）**没关系**，只是驱动还没装。 |
| **Linux** | 终端里敲 `lsusb -d 296b:0001`，有输出就行。 |
| **macOS** | 苹果菜单 → 关于本机 → 系统信息 → **USB**，树里有没有 `XACTI DSC (for BOOT)`。 |

### 3. 能救 / 救不了

| 情况 | 结论 |
|---|---|
| 认得到 `296b:0001` | ✅ 能救，往下走 |
| 换满电电池、按键顺序也对，还是完全认不到 | ❌ BOOT 分区本身坏了，软件救不了，只能拆机送修，不要再折腾 |
| 刷完屏幕红/绿/蓝纯色循环 | ⚠️ 屏幕延长排线断裂（硬件），不是固件问题，**别再重刷** |
| 想走 SD 卡 `\BOOTFIRM\FIRMWARE.BIN` 路线 | ❌ 真机两张卡都失败过，不要再试 |

---

## 30 秒上手（双击或一条命令进网页大按钮界面）

1. 到 Release 页下载对应系统的 zip：`yim1-usb-rescue-v1.1.0-windows-x86_64.zip`、
   `yim1-usb-rescue-v1.1.0-linux-x86_64.zip`、`yim1-usb-rescue-v1.1.0-macos.zip`。
2. **右键「全部解压」**（Windows）或解压到一个普通文件夹（Linux / macOS）。**不要在压缩包
   预览窗口里直接双击运行**，先解压。
3. 按下面表格双击或运行启动器：

| 系统 | 双击 / 运行 | 说明 |
|---|---|---|
| Windows | `start-rescue.bat` | Release 包内嵌 Python 运行时 + 离线依赖，**免装 Python、零联网**双击即跑；源码 zip 无 `runtime\` 时才需 Python 3.10+ |
| Linux | `bash start-rescue.sh` | 终端运行；Release 包内置离线依赖，本地离线解包**无需 pip/联网**（需系统 `python3`） |
| macOS | `start-rescue.command`（或 `bash start-rescue.sh`） | Release 包内置离线依赖零联网；首次被 Gatekeeper 拦时右键「打开」 |

### 网页怎么用（重点）

- 启动后会弹出一个**黑色终端窗口**，并**自动用默认浏览器打开救砖网页**。网页里是大按钮
  和 1–7 打卡步骤，跟着点就行。
- **浏览器没自动弹出**？看黑色窗口里打印的短网址（形如 `http://127.0.0.1:18633`，启动时已
  尝试复制到剪贴板），打开任意浏览器（Chrome / Edge / Firefox / Safari），地址栏粘贴回车
  即可。**不需要输入任何长 token。**
- **黑色窗口是发动机**：最小化可以，**千万不要关**。关掉它网页就失效。
- 刷写阶段网页顶部有**红色警示横幅**：不拔线、不拆电池、不关电脑。

```text
1 ✓ 认到相机 296b:0001（进 BOOT：ON + 按住 ▷ 和 ○ + 装电池）
2 ✓ 选择官方固件（3.2-cn.zip 或 firmware.bin，工具自己核对 SHA-256）
3 ✓ 无写盘演练（只写内存，713 个续包全部 ACK；闪存一个字都不改）
4 ✓ 演练后断电重进 BOOT（这一步必须做，向导会明确提示，不会自动连着刷）
5 ✓ 人类确认：网页勾选 + 二次弹窗（终端要输入大写 YES）
6 ✓ 正式刷写：发末包 0x03，收到 0x06 = CheckFirm 通过、开始写 MAIN
7 ✓ 等相机自己关机、USB 断开（约 240 秒 / 约 4 分钟量级）= 成功
```

### 固件从哪来（不在包里）

- 官方来源：<https://www.xiaoyi.com/weidan_download.html>（若该链接日后变动，请走小蚁官方
  渠道；哈希保证与官方包字节完全相同）。
- 必须是官方 **3.2-cn**：大小正好 **11,704,832** 字节，SHA-256
  `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`。
- **3.2-f3（SHA 前缀 `c3fbfc88…`）和任何改版包一律拒绝**，工具没有 `--force`。
- 支持直接把 `3.2-cn.zip` 路径传给 `--firmware`，或放进同一目录让向导自动找；工具只读
  zip 里的 `firmware.bin` 校验，不用手动解压。
- 官方固件与 `BOOT.BIN` 等专有镜像**不分发、不打包**，版权归小蚁 / Xacti。

### 网页界面预览（离线预览模式渲染图）

![小蚁 M1 USB 救砖网页控制台 - 初始自检页](https://raw.githubusercontent.com/E1emen-1/yim1-usb-rescue/main/docs/assets/ui_zh.png)

<details><summary>查看“正在写入闪存、等相机自关”页面的安全警示界面</summary>

![等相机自关/USB 断开页](https://raw.githubusercontent.com/E1emen-1/yim1-usb-rescue/main/docs/assets/write-wait_zh.png)

</details>

---

## 老规矩③ 手动命令参考（每条命令写清四要素）

在解压出来的文件夹里敲命令。最省事的做法：**打开那个文件夹，在窗口上方地址栏输入 `cmd`
回车**（Windows），或终端里 `cd` 进这个文件夹（Linux / macOS）。

| 系统 | 窗口 | 在哪个文件夹敲 | 权限 |
|---|---|---|---|
| Windows | `cmd` 或 PowerShell | 解压目录（地址栏输入 `cmd` 回车最省事） | 普通用户；**只有 Zadig 绑驱动那一步需要管理员** |
| Linux | 终端 | 解压目录 | 普通用户；**只有装 udev 规则那一步需要 sudo** |
| macOS | 终端 | 解压目录 | 普通用户 |

```bash
python m1_rescue.py doctor
python m1_rescue.py probe
python m1_rescue.py rehearse --firmware firmware.bin
python m1_rescue.py flash --firmware firmware.bin --confirm-write
python m1_rescue.py bundle
python m1_rescue.py selftest
python m1_rescue.py wizard
python m1_rescue.py serve
python m1_rescue.py ai
python m1_rescue.py --cli
```

脚本名是 ASCII 的 `m1_rescue.py`。旧教程里的 `python 救砖工具.py <子命令>` 只需要**把脚本名
换成 `m1_rescue.py`，其余子命令与参数一字不改**。Windows 上用 `py -3 m1_rescue.py ...` 也可以。
界面语言默认跟随系统，任何子命令都能加 `--lang zh` 或 `--lang en` 强制切换。

| 子命令 | 会向设备发数据吗 | 用途 |
|---|---|---|
| `doctor` | 不会 | 环境自检；设备不在（相机正常开机时不会枚举 `296b:0001`）也返回 0 |
| `selftest` | 不会 | 守门与帧构造自测，可先排查工具本身 |
| `probe` | 只发只读帧 | 期望 `Ver-BOOTa`；`cmd 1/0x20` 回 0 属正常 |
| `rehearse` | 会（只写内存） | 第 1–5 步、713 个 `0x02` 续包，绝不发末包 |
| `flash` | 会（第 6 步写 MAIN） | **必须带 `--confirm-write`**，否则退出码 2 且 0 字节发出 |
| `bundle` | 不会 | 结构化状态报告（文本 + JSON），贴给 AI 用 |
| `wizard` | 会（会先问） | 终端分步打卡向导 |
| `serve` | 会（网页里确认后） | localhost 网页控制台，默认端口 18633 |
| `ai` | 间接 | 自带 OpenAI 兼容接口的多轮助手 |

演练之后**必须物理断电、重新进 BOOT**，向导第 4 步会引导，不会自动连着刷。
`flash` 确认后才发末包，此后不要再发任何字节。

| 退出码 | 意思 |
|---|---|
| `0` | 成功 |
| `1` | 一般失败 |
| `2` | 参数写错 / 固件不是官方包 / 缺依赖 / 守门拒绝（含 flash 缺 `--confirm-write`） |
| `3` | 未找到 `296b:0001` |
| `4` | 通信 / 协议异常（闪存没写） |
| `5` | 打不开设备（权限，或 WinUSB 驱动未绑） |

---

## Windows 准备与 Zadig 引导

<details>
<summary>展开：Windows 步骤与 Zadig 大红框警告</summary>

> ⚠️ **Zadig 只给 `296b:0001` / `XACTI DSC (for BOOT)` 绑 WinUSB。千万别选鼠标、键盘
> 或其他任何设备替换驱动。** 设备管理器里带黄色感叹号（Code 28）是正常的。

1. 从官网 <https://zadig.akeo.ie/> 下载 Zadig，右键「以管理员身份运行」。
2. Options → 勾选 **List All Devices**。
3. 下拉框里核对 **`XACTI DSC (for BOOT)`** 与 USB ID **`296B 0001`**。
4. 目标驱动选 **WinUSB**，点 **Replace Driver**，等成功提示。
5. 重插线 / 重新进 BOOT，跑 `python m1_rescue.py doctor` 应能枚举并打开设备。
6. 若误绑了鼠标键盘：设备管理器里右键该设备 → 属性 → 驱动 → **回退驱动**；不行就
   「卸载设备」并删除驱动，拔插或重启后系统会自动恢复。

**Python 与离线依赖**：Release 包已内嵌官方 Python 3.12 免安装运行时（`runtime\python.exe`）
与离线 wheels，**不需要装 Python，也不需要联网 pip**。如果从 GitHub 源码 zip（不带
`runtime\`）运行，才需按 python.org 安装器装 Python 3.10+（第一屏勾选 **Add python.exe to PATH**）。
缺 Python 或下载失败时，启动器会自动在浏览器打开中文图文指南 `help/windows-setup.html`。

完整图文步骤见 [`docs/platforms/windows-zadig.md`](docs/platforms/windows-zadig.md)（⚠️ 未真机验证）。
</details>

## Linux 准备与 udev 规则

<details>
<summary>展开：Linux 权限一步到位（绝不用 sudo 跑救砖程序）</summary>

| 系统 | 窗口 | 文件夹 | 权限 |
|---|---|---|---|
| Linux | 终端 | 解压目录 | 仅下面两条 `sudo` 需要管理员密码 |

```bash
sudo install -m 0644 99-xacti-296b.rules /etc/udev/rules.d/99-xacti-296b.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

然后重插相机 / 重新进 BOOT 模式，`ls -l /dev/bus/usb/*/` 里对应节点应变成
`crw-rw-rw-`。依赖：`python3 -m pip install pyusb`（系统需要 `libusb-1.0.so.0`）。
**绝不用 `sudo python3 m1_rescue.py ...`。**

细节与卸载方法见 [`docs/platforms/linux-udev.md`](docs/platforms/linux-udev.md)（✅ 路线已真机验证）。
</details>

## macOS 准备

<details>
<summary>展开：macOS 两条依赖路线（⚠️ 未真机验证）</summary>

macOS **不需要 Zadig、不需要绑驱动**，只缺 libusb：

- `brew install libusb` 再 `python3 -m pip install pyusb`，或
- `python3 -m pip install pyusb libusb-package`（自带 dylib，不用 Homebrew）。

`m1_rescue.py` 优先用系统 libusb，找不到再回退 `libusb_package`。首次双击
`start-rescue.command` 被 Gatekeeper 拦时，右键「打开」，或在终端 `bash start-rescue.sh`。
详见 [`docs/platforms/macos-notes.md`](docs/platforms/macos-notes.md)。
</details>

---

## AI 排障助手：两种用法

1. **零 key 手动中继**（推荐给小白）：复制本文开头【老规矩①】的提示词给任意 AI，每轮贴
   `python m1_rescue.py bundle` 的输出。网页报错页上的「复制排障卡给 AI」按钮会自动脱敏 key。
2. **内置 AI-2**：`python m1_rescue.py ai`。每轮 AI 请求工具时本地先展示，**你输入 `y` 才
   代跑**；工具硬白名单只有 `doctor`、`probe`、`bundle`、`rehearse`（演练也要单独确认）。
   **`flash` 永不给 AI 执行**，AI 只能解释状态与建议下一步，正式刷写由你在网页/向导里亲手确认。
   key 优先 `--api-key` 或环境变量 `OPENAI_API_KEY` / `YI_M1_AI_API_KEY`，无参时用 `getpass`
   隐藏输入；`--save-config` 只保存 `api_base` / `model`，**不存 key**；日志与排障卡自动脱敏 key。

完整精简提示词见 [`docs/ai-troubleshooting.md`](docs/ai-troubleshooting.md)。

---

## 排障 FAQ

<details>
<summary>认不到设备 / 权限 Exit 5 / 演练 Exit 4 / 末包 0x15 / 刷后自关断 USB / 红绿蓝</summary>

- **认不到 `296b:0001`**：回「老规矩②」重做进 BOOT（ON + 按住 ▷ 和 ○ + 装电池 + 按住 1–2 秒）。
  换满电电池仍完全没有 → BOOT 分区坏，软件救不了。
- **`doctor` 退出 5**：Linux 装 udev 规则并重插；Windows 用 Zadig 只给 `296b:0001` 绑 WinUSB；
  macOS 装 libusb。**别用 sudo 跑工具。**
- **`probe` / `rehearse` 退出 4**：通信/协议异常，闪存没写。重进 BOOT、换线、别在相机正常
  开机状态下找设备，再重试；不要再往下走。
- **末包收到 `0x15`（再读可能是 `0x18`）**：CheckFirm 失败、闪存未写、标志残留。**必须断电
  复位**，重新从 `doctor` 开始，**绝不可重发 `0x03` 末包**。
- **刷后相机自己关机、USB 断开**：这是**成功**，约 240 秒（约 4 分钟量级）。不要拔线、不要
  重刷，断开后再等几秒，断电、装回电池、正常开机验证。
- **红/绿/蓝纯色循环**：屏幕延长排线断裂的硬件问题，别再重刷，去查排线/屏幕。
- **报错页「复制排障卡给 AI」**：点一下就复制脱敏后的报告，粘给免费 AI 或 `m1_rescue.py ai`。
</details>

---

## 安全边界与协议文档

- 只写 **MAIN**。写 BOOT 的 `cmd 0x66`、写 IPL 的 `cmd 0x64` 永久硬禁；ND1/IPL 在 mode=1
  下返回 `SKIP!` 不写。
- 固件大小与 SHA-256 硬校验，没有覆盖开关；3.2-f3 与改版包一律拒绝。
- `flash` 必须人类确认（`--confirm-write` / 页面勾选 + 二次确认 / 终端大写 `YES`），**绝无
  插线自动刷**。末包后工具发送 0 字节，只被动等待 USB 断开。
- 命令参考 [`docs/cli.md`](docs/cli.md)；平台细节
  [`docs/platforms/windows-zadig.md`](docs/platforms/windows-zadig.md)、
  [`docs/platforms/linux-udev.md`](docs/platforms/linux-udev.md)、
  [`docs/platforms/macos-notes.md`](docs/platforms/macos-notes.md)；
  AI 提示词 [`docs/ai-troubleshooting.md`](docs/ai-troubleshooting.md)。
- 协议与逆向证据全档案：[中文全文](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.zh-CN.md)、
  [English summary](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.md)。
  这两份不放进 Release zip，所以用 GitHub 绝对链接。

---

## 版权与免责声明

固件归小蚁（Xiaoyi）/ Xacti 所有，本工具不是官方工具，不附带任何固件或专有镜像。
代码以 MIT 许可发布，见 [`LICENSE`](LICENSE)。救砖有不可逆风险：一旦末包发出，写闪存
中途断电会彻底变砖。请自行评估并备份数据。

### 致谢（Credits）

- 群友 **ر番茄君ر**：救砖完整文档与极简参考脚本（[`YI_M1_救砖完整文档.md`](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md)，Windows + Zadig 救援流程与 `hostcomm_send.py` 等极简参考实现），原作出处为社区仓库 [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro)（`rescue/YI_M1_救砖完整文档.md`）。本项目的救援流程整理与 Windows 准备/排障说明参考并交叉核对了该文档的成果。
- 本工具的核心协议实现演进自救砖套件 `kit/救砖工具.py` 与《小蚁M1 BOOT固件USB救砖通道与MAIN侧逆向成果》（见[协议与逆向证据全档案](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.zh-CN.md)，与上文「安全边界与协议文档」链接一致；该档案记录了与外部群友文档的逐项对照与取舍）。协议事实以本仓库真机实测与静态复核结论为准。
- 版权归属：官方固件版权归小蚁（Xiaoyi）/ Xacti 所有；`YI_M1_救砖完整文档.md` 救砖参考文档版权归原作者 **ر番茄君ر** 所有，本项目引用其成果并署名出处；本工具自身代码以 MIT 许可发布。
