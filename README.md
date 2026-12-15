# WHU HPC Desktop Controller

[![CI](https://github.com/yy21120/WHU-HPC-Desktop/actions/workflows/ci.yml/badge.svg)](https://github.com/yy21120/WHU-HPC-Desktop/actions)

一个面向武汉大学高性能计算平台日常使用场景的 Windows 桌面客户端，将 SSH 终端、SFTP 文件管理、Slurm 作业提交与追踪、日志检查和队列监控整合到统一界面中。

> 本项目为个人开发项目，并非武汉大学官方软件。

## 下载 Windows v20

1. 从 [v20 发布页](https://github.com/yy21120/WHU-HPC-Desktop/releases/tag/v20) 下载 `WHU-HPC-Desktop-v20-windows-x64.zip`。推荐 Windows 10 或 11（64 位）。
2. 完整解压 ZIP，打开 `WHU-HPC-Desktop` 文件夹并双击 `WHU-HPC-Desktop.exe`。运行库在同目录的 `_internal` 中，请保留整个文件夹。
3. 在登录窗口填写获授权的超算账号以及管理员提供的 SSH、SFTP 地址和端口。按所在单位要求连接校园网或 VPN，并选择密码或 SSH 密钥认证。

便携版已包含 Python、Tcl/Tk、Paramiko、keyring 和 tkinterdnd2。Xshell 和 Xftp 是可选的外部工具。Slurm 由超算服务器提供。从源码运行或重新打包时，按下方环境准备安装对应依赖。

## 项目亮点

- 统一管理多个 HPC 登录配置与连接会话
- 基于 Paramiko 实现 SSH 命令执行和 SFTP 文件传输
- 集成 Slurm 作业模板、提交、取消、追踪和日志报警
- 支持交互终端、批量终端以及远程文件拖拽上传
- 密码通过 Windows 凭据管理器保存，不写入明文配置文件
- 使用 PyInstaller 生成可分发的 Windows 桌面程序
- 配置 GitHub Actions 自动检查 Python 和 Shell 脚本语法

## 技术栈

`Python` · `Tkinter` · `Paramiko` · `SFTP` · `Slurm` · `PyInstaller` · `GitHub Actions`

## 界面预览

### 主界面

![主界面](docs/images/overview.png)

### 文件管理

![SFTP 文件管理](docs/images/file-manager.png)

### 作业追踪

![Slurm 作业追踪](docs/images/job-dashboard.png)

## 系统架构

```mermaid
flowchart LR
    UI["Tkinter 桌面界面"] --> CLIENT["HPC Client"]
    CLIENT --> SSH["SSH 命令与终端"]
    CLIENT --> SFTP["SFTP 文件管理"]
    SSH --> SLURM["Slurm 作业系统"]
    UI --> KEYRING["Windows 凭据管理器"]
    UI --> TEMPLATES["作业脚本模板"]
```

## 1. 环境准备

源码运行推荐 Python 3.12（64 位）。安装 Python 时勾选 `Tcl/Tk and IDLE`，并确认 `python` 命令可用。`requirements.txt` 会安装 SSH/SFTP 依赖 Paramiko、系统凭据依赖 keyring 和拖拽依赖 tkinterdnd2。重新打包还需要 `requirements-build.txt` 中的 PyInstaller。

先检查 Tkinter 是否正常：

```powershell
python -c "import tkinter as tk; root=tk.Tk(); root.destroy(); print('Tkinter OK')"
```

如果报 `Can't find a usable init.tcl`，请修复或重装 Python，并勾选 `Tcl/Tk and IDLE`。

安装依赖：

```powershell
pip install -r requirements.txt
```

源码方式运行：

```powershell
python run.py
```

## 2. 打包 exe

不要直接使用裸 PyInstaller 命令。请在项目根目录运行：

```powershell
pip install -r requirements-build.txt
```

然后执行：

```powershell
.\build_windows.bat
```

脚本会先检查 Tkinter，然后使用 `WHU-HPC-Desktop.spec` 打包。生成文件位于：

```text
dist\WHU-HPC-Desktop\WHU-HPC-Desktop.exe
```

如果 exe 启动失败，错误日志会写入以下位置之一：

```text
%LOCALAPPDATA%\WHU_HPC_Desktop\startup_error.log
exe 同目录\startup_error.log
%TEMP%\WHU_HPC_Desktop\startup_error.log
```

## 3. 首次登录配置

启动后会先出现登录窗口。填写或选择一个账户配置后点击“登录并打开主界面”。登录窗口不会锁住桌面，你可以最小化它或切换到其他软件继续操作。登录成功后，主界面只保留精简账户工具栏，详细主机、端口、密码、路径等配置统一在登录窗口中编辑。

常用字段说明：

- 配置名：本地显示名称，例如 `yy-team`、`个人账号-登录节点1`。
- 用户名：超算账号用户名。
- 密码/私钥口令：密码登录时填写超算密码；密钥登录时填写私钥口令。
- SSH 主机和端口：用于终端、命令执行、作业查询。
- SFTP 主机和端口：用于文件浏览、上传、下载。
- 远程目录：默认进入的远程工作目录，例如 `~/work`。
- 本地目录：默认下载和同步到本机的目录。
- 认证方式：支持 `password`、`key`、`key+password`。
- SSH 私钥：选择 OpenSSH 格式私钥，例如 `id_rsa`、`id_ed25519`。
- 保存密码：通过 Windows 凭据管理器保存，不写入明文配置文件。
- 保存修改：修改当前账户配置后点击保存，不必立即登录。
- 删除账户：删除本地账户配置和对应保存凭据；正在连接的账户需要先断开后再删除。

配置会保存到：

```text
%USERPROFILE%\.whu_hpc_desktop\profiles.json
```

密码不会保存到这个 JSON 文件中。

## 4. 多账户使用

主界面顶部有“当前连接”下拉框。

- 点击“编辑/登录”可以打开登录窗口修改账户配置。
- 点击“保存配置”保存当前配置修改，点击“删除配置”删除未连接的账户配置。
- 点击“连接/添加账户”可以把当前配置加入连接列表。
- 下拉选择账户后点击“切换”，文件管理、终端、命令执行、上传、脚本保存、作业查询都会使用当前账户。
- 切换账户不会关闭已经打开的交互终端和批量终端；原账户终端会继续在后台运行并追踪输出。
- 点击“断开当前”会关闭当前账户连接，并关闭该账户下的交互终端和批量终端。

## 5. 文件管理

“文件管理”页用于 SFTP 操作。

常用操作：

- 跳转/刷新：进入远程目录或刷新当前目录。
- 双击目录：进入目录。
- 文件列表显示图片图标、名称、类型、自动单位大小、修改日期和远程路径。
- 大小按 `B`、`KB`、`MB`、`GB`、`TB` 自动显示。
- 点击表头排序：点击“名称”按首字母排序，点击“类型”按文件类型排序，点击“大小”按实际字节数排序，点击“修改日期”按时间排序；再次点击同一表头会反向排序。
- 右键菜单：上传文件、上传脚本、上传文件夹、下载选中、同步本地到远程、同步远程到本地、新建文件夹、新建文件、编辑/查看、提交脚本、设为接续脚本、删除选中、移动选中到目录、重命名、复制选中、粘贴到当前目录。
- 拖拽上传：把本地文件或文件夹拖到文件列表中即可上传到当前远程目录。
- 传输进度：上传、下载、同步时，底部进度条会显示当前文件、百分比、已传/总大小和网络传输速度，例如 `12.30 MB/S`。
- 传输任务：上传、下载、同步会进入“传输任务”列表；右键任务可选择“暂停”“继续”“删除任务”。删除任务表示取消当前传输并从任务列表移除，不会自动删除已经传完的远程或本地文件。
- 多选：支持 `Ctrl` 点选、`Shift` 选择头尾范围、`Ctrl+Shift` 追加范围。

注意：删除远程目录会递归删除，请确认路径后再执行。

## 6. 作业脚本

“作业脚本”页用于查看、编辑和保存 Slurm 模板。

使用流程：

1. 在“预设脚本”列表中选择模板。
2. 在编辑器中修改分区、时间、CPU/GPU、模块加载和运行命令。
3. 填写“远程保存路径”。
4. 点击“保存到服务器”上传脚本。
5. 需要提交时，可在“文件管理”页右键该脚本并选择“提交选中脚本”。

接续脚本：

- 接续脚本现在使用服务器上的远程脚本，不再从本地选择。
- 在“文件管理”页右键远程 `.sh` 或 `.sbatch`，选择“设为接续脚本并绑定JobID”。
- 弹窗输入一个或多个 JobID 后，作业成功结束时会直接提交该远程脚本。
- 可以把同一个脚本设为多个 JobID 的接续脚本。
- 作业脚本页底部也可以填写远程脚本路径并绑定 JobID。

模板位置：

```text
job_scripts\basic
job_scripts\apps
job_scripts\helpers
```

## 7. 交互终端

“交互终端”类似一个简化版 Xshell，使用当前连接账户打开 SSH shell。

使用方式：

- 点击“打开交互终端”。
- 点击终端大区域，让光标焦点进入终端。
- 直接输入命令，按 `Enter` 发送。
- 终端使用远端 shell 的回显和提示符，交互逻辑接近 Xshell/系统终端。
- 点击“关闭终端”关闭当前账户的 shell。
- 点击“清屏”清空本地显示。
- 切换到其他账户时，当前账户终端不会停止；切回该账户后会恢复该账户终端输出。
- 终端会自动过滤远端发送的标题控制码和颜色控制码，例如 `ESC ] 0;...`，避免提示符前出现乱码。

键盘和粘贴：

- 普通字符会直接发送到当前账户的交互终端。
- `Enter` 发送回车。
- `Backspace`、方向键、`Tab` 会发送到远端 shell，用于删除、历史命令和补全。
- `Ctrl+V` 或 `Shift+Insert` 会把剪贴板内容直接粘贴到远端终端。
- 选中文本后按 `Ctrl+C` 会复制选中文本。
- 未选中文本时按 `Ctrl+C` 会向远端发送中断信号。
- 也可以右键终端区域，使用“复制”或“粘贴到终端”。

如果输入或粘贴后没有反应，请先确认已经点击“打开交互终端”，并确认顶部“当前连接”是目标账户。

## 8. 批量终端

“批量终端”用于在一个界面中同时打开多个独立 SSH shell，适合并行启动多份 Matlab、Python 或 shell 任务。每个编号终端都有自己的标签页和独立输出。

常用流程：

1. 设置“起始”和“结束”，例如 `1` 到 `8`。
2. 点击“打开编号终端”，软件会打开 1 到 8 号终端。
3. 如果要进入 Matlab，在“公共命令”中填写 `matlab`，点击“发送到全部”。
4. 等每个标签页出现 Matlab 提示符后，在“编号模板”中填写命令模板。
5. 点击“发送到编号范围”，软件会把 `{i}` 替换成对应编号后分别发送。

Matlab 模板示例：

```matlab
run('/data62/your_username/Match/Main_GGMMN_Match_Classify{i}.m');
```

编号 `1..8` 会分别变成：

```matlab
run('/data62/your_username/Match/Main_GGMMN_Match_Classify1.m');
run('/data62/your_username/Match/Main_GGMMN_Match_Classify2.m');
...
run('/data62/your_username/Match/Main_GGMMN_Match_Classify8.m');
```

如果你不想先进入 Matlab，也可以把模板写成完整 shell 命令，例如：

```bash
matlab -nodisplay -nosplash -nodesktop -r "try, run('/data62/your_username/Match/Main_GGMMN_Match_Classify{i}.m'); catch e, disp(getReport(e,'extended')); exit(1); end; exit(0);"
```

控制按钮：

- 中断选中：向当前标签页发送 `Ctrl+C`。
- 每个批量终端标签页右侧有小 `x`，鼠标移到关闭区域会高亮为 `[x]`；点击后需要确认才会关闭当前终端。
- 右键批量终端标签页：中断当前、中断所有、关闭所有。
- 中断当前账号全部：只向当前账户的批量终端发送 `Ctrl+C`。
- 关闭当前账号全部：只关闭当前账户的批量终端。
- 保存输出：把每个终端的输出分别保存为 `.log` 文件。

切换账户时，原账户的批量终端不会停止，会继续在后台输出；断开当前账户时，才会关闭该账户下的批量终端。

## 9. 命令执行

“命令执行”页用于执行一次性命令，不进入交互 shell。

示例：

```bash
squeue -u $USER
sacct -j 123456 --format=JobID,JobName,State,Elapsed,ExitCode
module avail matlab
```

命令返回非零退出码时，软件会弹窗提醒并展示 stderr。

## 10. 任务追踪

“任务追踪”页用于查询和自动追踪 Slurm 作业。

功能：

- 刷新 squeue：查看当前账户排队和运行中的作业。
- 查询近 7 天 sacct：查看近期历史作业。
- 追踪多个 JobID：输入多个 JobID，软件每 20 秒检查状态。
- 诊断失败作业：自动汇总 `sacct`、日志路径和日志尾部内容。
- 停止已提交任务：输入一个或多个 JobID，软件会在服务器上执行 `scancel` 停止排队或运行中的 Slurm 作业。
- 开始自动追踪/停止：控制后台追踪循环。

提交作业成功后，如果输出包含 `Submitted batch job 123456`，软件会自动记录 JobID 并开始追踪。

## 11. 日志报警

“日志报警”页用于拉取和扫描作业日志。

功能：

- 按 JobID 拉取日志：从远程 `logs` 目录中查找包含 JobID 的日志并下载。
- 扫描当前日志目录：按关键词扫描远程日志目录。

关键词在账户配置中的“日志关键词”字段设置，默认包括：

```text
ERROR,FAILED,Traceback,Exception
```

## 12. 队列仪表盘

“队列仪表盘”页调用 `sinfo` 展示集群队列状态。

界面包含：

- 顶部摘要：显示状态行数量、节点合计和当前账户。
- 节点状态分布图：按 `alloc`、`idle`、`mix`、`down` 等状态显示比例。
- 队列表格：展示分区、可用状态、时限、节点数、状态、节点列表。
- 原始 sinfo 输出：保留命令原始输出，便于复制排查。

队列表格字段说明：

- 分区：Slurm partition 名称，例如 `hpxg`、`gpu`、`cpu`。提交脚本中的 `#SBATCH -p` 通常要填写这里的分区名。
- 可用：分区是否可用，常见值为 `up` 或 `down`。`up` 表示当前可提交，`down` 表示该分区不可用或维护中。
- 时限：该分区允许的最长运行时间，例如 `1-00:00:00` 表示 1 天。
- 节点数：当前这一行状态覆盖的节点数量。
- 状态：节点当前状态。`idle` 表示空闲，`alloc` 表示已被作业占用，`mix` 表示部分资源被占用且仍可能有剩余资源，`down` 表示不可用，`drain` 表示正在排空不再接新作业，`maint` 表示维护，`resv` 表示被预约，`comp` 表示作业完成清理中，`fail` 表示故障。
- 节点列表：这一行对应的节点名称或范围，例如 `n[0334,0342,0349]`。

使用建议：

- 先看分布图：`idle` 多说明资源较空，`alloc/mix` 多说明集群较忙，`down/drain/maint` 多说明维护或故障节点较多。
- 再看目标分区：确认“可用”为 `up`，并检查“时限”是否满足脚本运行时间。
- 如果某个分区只有 `mix`，仍可能可以跑小资源作业；如果只有 `alloc`，通常需要排队。

表格和原始输出都有横向/纵向滚动条，窗口变小时不会把底部内容挤没。

## 13. Xshell / Xftp

如果你仍希望使用原有工具，可以在账户配置中填写：

- Xshell 路径
- Xftp 路径

然后在主界面点击 `Xshell8` 或 `Xftp8` 打开外部工具。

## 14. 清理个人数据并分发

如果要把软件打包发给别人，建议用干净源码重新打包，不要直接把自己运行过的整个目录压缩给别人。

清理项目目录：

```powershell
Remove-Item -Recurse -Force .\build, .\dist, .\__pycache__ -ErrorAction SilentlyContinue
Get-ChildItem -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
```

清理本机账户配置：

```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.whu_hpc_desktop" -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\WHU_HPC_Desktop" -ErrorAction SilentlyContinue
```

清理已保存密码：

- 软件密码通过 Windows 凭据管理器保存，不会写入项目目录。
- 打开“控制面板 -> 凭据管理器 -> Windows 凭据”，删除名称中包含 `WHU_HPC_Desktop` 的条目。
- 如果你安装了 keyring 命令，也可以用 keyring/系统凭据管理工具删除对应凭据。

分发建议：

1. 确认 `README.md` 中没有你的账号、IP、远程目录或本地目录。
2. 确认 `job_scripts` 里没有个人路径、课题组私有脚本或敏感参数。
3. 运行 `build_windows.bat` 重新生成 exe。
4. 只分发 `dist\WHU-HPC-Desktop` 目录，或分发清理后的源码包。

## 15. 常见问题

### exe 双击无反应

先在任务管理器结束旧的 `WHU-HPC-Desktop.exe` 后台进程，再检查日志。

常见原因是 Python 的 Tkinter/Tcl 损坏。运行：

```powershell
python -c "import tkinter as tk; root=tk.Tk(); root.destroy(); print('Tkinter OK')"
```

如果失败，请修复或重装 Python。

### 终端粘贴无反应

请确认：

1. 已点击“打开交互终端”。
2. 顶部“当前连接”是目标账户。
3. 点击终端大区域后按 `Ctrl+V`。
4. 如果需要中断远端程序，先取消文本选择，再按 `Ctrl+C`。

### 双击文件夹或跳转提示 Garbage packet received

这是 SFTP 通道收到异常数据包，常见原因有：

1. SFTP 主机或端口填错，例如填到了不支持 SFTP 的服务端口。
2. 上传/下载/刷新目录同时并发使用同一个 SFTP 通道。
3. 服务器临时断开 SFTP 会话。

新版已经对 SFTP 操作加了串行保护和一次自动重连。仍然报错时，请先确认“登录窗口”里的 SFTP 主机和 SFTP 端口正确，通常端口为 `22`；然后断开当前账户并重新连接。

### sbatch 成功但 squeue 看不到

如果看到：

```bash
Submitted batch job 2375345
```

但 `squeue` 中看不到，通常是作业很快完成或失败。请使用：

```bash
sacct -j 2375345 --format=JobID,JobName,State,Elapsed,ExitCode
```

也可以在界面中点击“诊断失败作业”。

### Matlab 作业几秒 FAILED

优先检查：

1. 是否加载了正确 Matlab 模块。
2. `.sbatch` 和 `.m` 是否在同一工作目录。
3. Windows 编辑的脚本是否为 LF 换行。
4. Matlab 命令是否能把异常返回给 Slurm。

推荐命令示例：

```bash
matlab -nodisplay -nosplash -r "try, run('main.m'); catch e, disp(getReport(e, 'extended')); exit(1); end; exit(0);"
```
