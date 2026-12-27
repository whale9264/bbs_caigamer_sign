# 菜玩社区自动签到（bbs_caigamer_sign）

一个运行在 Windows 本机的菜玩社区（[bbs.caigamer.cn](https://bbs.caigamer.cn/sign)）自动签到小工具：用本机 **Edge** 浏览器打开签到页并点击签到，读取结果后关闭浏览器退出。

> 菜玩新站是 **Lightsns** 单页应用，本项目面向新站编写，与旧版 XiunoBBS 时代的脚本不通用。

## 功能特性

- 使用本机已安装的 Edge（Playwright 持久化上下文），无需额外下载浏览器
- 首次手动登录一次（支持微信扫码或密码登录），登录态保存在本地 `edge_profile\`
- 自动关闭全站公告、奖励弹窗、通用模态框、搜索面板、心情选择弹窗
- 多重登录态判断：`window.LS.is_login()`、`window.LS_I18N.signedIn` 与页面按钮 DOM
- 点击「立即签到」，并抓取 `POST /api/user/checkin` 返回结果
- 输出连续签到天数、累计签到天数、本月已签天数、今日签到人数与本次奖励明细
- 另开标签页复核「已签到」，复核失败不影响已保存的签到结果
- 遇到图片验证时暂停并提示手动完成，脚本自动等待并继续
- 自动清理 30 天前的历史日志
- 可选填账号密码实现自动登录（默认留空，推荐手动登录）

## 下载与使用

到 [Releases](../../releases/latest) 下载 `bbs_caigamer_sign-v1.0.0-win64.7z`（用 7-Zip 或支持 `.7z` 的解压软件解压），解压到任意普通目录后双击 `菜玩签到.exe`。

> 推荐使用「免安装版」（文件夹版，启动时无需把 Playwright 解压到临时目录，最不容易被杀毒软件误拦）。发布包不含任何账号信息与登录态，首次使用需要自行登录。

首次使用：

1. 双击 `菜玩签到.exe`，程序会用 Edge 打开签到页；如果尚未登录，会在窗口中等待你手动登录（支持扫码，或点「密码登录」）。
2. 登录成功后脚本自动继续签到，并在控制台打印本次结果。
3. 登录态保存在 exe 同目录的 `edge_profile\`，之后直接双击即可免登录签到。
4. 跑完后浏览器保留几秒供核对，命令行窗口倒计时结束后自动关闭。

运行后会在 exe 同目录自动生成：

```
菜玩签到.exe
config.json      ← 首次运行自动生成，可修改 headless / 账号等
edge_profile\    ← 登录态，首次登录后生成
logs\            ← 运行日志与 last_result.json
_temp\           ← 浏览器临时目录
```

> 登录态会过期（一般几周到几个月）。过期后脚本会提示「登录态无效」，重新在浏览器窗口登录一次即可；换机器或换目录后同样需要重新登录。

### 命令行参数

```bat
菜玩签到.exe                 :: 正常签到（带界面）
菜玩签到.exe --login         :: 只登录，保存登录态
菜玩签到.exe --status        :: 只查状态，不签到
菜玩签到.exe --headless      :: 无头模式，后台运行（需已有登录态）
菜玩签到.exe --no-pause      :: 结束后不等待按键（适合计划任务）
```

退出码：`0` 成功或已签到，`1` 失败，`2` 环境/依赖问题。

## 配置文件 `config.json`

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `url` | `https://bbs.caigamer.cn/sign` | 签到页地址 |
| `edge_path` | `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` | Edge 可执行文件路径；找不到时用 `edge_channel` 兜底 |
| `edge_channel` | `msedge` | Playwright 浏览器通道 |
| `user_data_dir` | `edge_profile` | 登录态保存目录（相对 exe / 脚本所在目录） |
| `headless` | `false` | 是否无头模式 |
| `username` / `password` | 空 | 账号密码；**留空则手动登录（推荐）** |
| `login_wait_seconds` | `900` | 等待手动登录的最长秒数 |
| `action_delay_seconds` | `1.5` | 每步操作间隔（秒） |
| `sign_wait_seconds` | `25` | 等待签到接口返回的最长秒数 |
| `captcha_wait_seconds` | `150` | 弹出图片验证后等待手动完成的最长秒数 |
| `keep_open_seconds` | `3` | 结束后浏览器保留秒数 |
| `auto_close_seconds` | `3` | 结束后命令行窗口倒计时秒数 |
| `log_dir` | `logs` | 日志目录 |
| `log_keep_days` | `30` | 日志保留天数（0 表示不清理） |
| `verify_after_sign` | `true` | 签到后是否新开标签页复核「已签到」 |
| `humanize` | `true` | 是否启用拟人鼠标移动与真实鼠标点击 |
| `launch_retries` | `4` | Edge 启动失败时的重试次数（设 `0` 关闭） |

### 关于账号密码

菜玩新站登录页默认是**扫码登录**，密码登录需要先点「密码登录」标签页。

- 推荐：不填账号密码，首次手动登录一次，之后长期免登录。
- 想全自动：把 `username` / `password` 填上，脚本会自动切到密码登录标签并提交。若站点开启验证码/风控，自动登录失败会自动退回「等待手动登录」。
- 账号密码只保存在本机 `config.json`，请勿把含有账号密码或 `edge_profile\` 的目录分享给他人。

### 关于图片验证

站点带一层人机验证，按浏览器指纹判定：

- **带界面运行（默认）**：使用真实 Edge 窗口与自己的 `edge_profile`，实测通常不会弹验证。
- **无头运行（`--headless`）**：容易被判定为脚本，签到接口可能返回 `code=428 请完成安全验证`，因此推荐一直使用带界面模式。

真遇到验证时脚本**不会自己破解**，而是在命令行提示「站点要求图片验证，请在浏览器窗口里手动完成验证」，并暂停等待你在验证框中操作（最多等 `captcha_wait_seconds` 秒）；页面自己的请求层会处理验证与重发，脚本接到结果后继续。超时则当作本次未签到并正常退出。

## 从源码运行与打包

需要 Python 3.9+ 与 `requirements.txt` 中的依赖（固定 `playwright==1.49.1`）：

```bat
安装依赖.bat      :: 安装 Python 依赖
登录.bat          :: 打开 Edge 登录一次
运行签到.bat      :: 执行签到
打包exe.bat       :: 用 PyInstaller 打包成 dist\菜玩签到.exe
```

也可以直接：

```bat
python bbs_caigamer_sign.py
python bbs_caigamer_sign.py --headless
python bbs_caigamer_sign.py --login
python bbs_caigamer_sign.py --status
```

打包脚本会生成单文件版（`dist\菜玩签到.exe`）与免安装文件夹版（`dist\免安装版\`）；发布时使用文件夹版，并去掉运行产生的 `edge_profile`、`logs`、`_temp`。

## 常见问题

**Q：提示「登录态无效」怎么办？**
运行 `菜玩签到.exe --login`（或源码的 `登录.bat`）重新登录一次。删掉 `edge_profile` 目录等于退出登录。

**Q：提示今天已经签到过了？**
正常提示，脚本会直接退出，不会重复签到。

**Q：签到成功但没看到奖励？**
站点当天可能没有配置奖励，页面会显示「今日暂无特殊奖励」，这不算失败。

**Q：双击 exe 没反应 / 黑窗口一闪就消失？**
多半被杀毒软件拦截了（部分杀软对 PyInstaller 生成的 exe 较敏感）。可以按顺序尝试：
1. 确认使用的是免安装文件夹版 `菜玩签到.exe`，且整个文件夹完整；
2. 把所在文件夹加入杀毒软件的信任区/白名单；
3. 仍然不行则使用源码方式 `python bbs_caigamer_sign.py` 运行。

**Q：报错 `EPERM: mkdtemp '...\playwright-artifacts-XXXXXX'`？**
系统临时目录不可写或被拦截。新版脚本会把临时目录指向程序旁边的 `_temp`，一般可自动解决。

**Q：报错 `No module named playwright`？**
源码运行前先双击 `安装依赖.bat`。

**Q：能不能开机自动签到？**
可以，用 Windows「任务计划程序」新建任务，操作填 `运行签到.bat` 或 `菜玩签到.exe --no-pause` 的完整路径。**不建议勾选「不管用户是否登录都要运行」**——那相当于无头模式，容易触发人机验证。

**Q：提示「站点要求图片验证」？**
把 `config.json` 里的 `headless` 改成 `false`（带界面运行），一般就不会再弹验证；如果确实弹出，按提示手动完成即可，可调整 `captcha_wait_seconds`。

**Q：运行时控制台出现一大段 `TargetClosedError` / `crPage.js` 堆栈？**
这是旧版 Playwright 驱动配新版 Edge 的偶发问题，签到本身可能已成功（可查看 `logs\last_result.json`）。新版已通过 `NODE_OPTIONS=--unhandled-rejections=warn`、先保存结果再另开标签页复核、以及 `launch_retries` 自动重启等方式缓解。

**Q：日志里只有一行 `BrowserType.launch_persistent_context: Target page, context or browser has been closed`？**
通常是 Edge 刚启动就被系统繁忙（更新、杀毒扫描）或旧残留进程影响。脚本会自动重试几次，并只清理占用本脚本 `edge_profile` 的残留 Edge 进程，不会碰你自己正在用的 Edge 窗口。

## 技术说明

菜玩新站签到走站内请求 `LS.request('/api/user/checkin', {mark: ''})`，成功码是 `1`（旧站 XiunoBBS 是 `0`）。业务字段在响应 `data` 中：`granted` 是本次实际发放的奖励，`rewards` 是后台配置清单。登录失效返回 `code=401` / `error_code=unauthorized`；触发人机验证返回 `code=428`，其 `data.captcha` 为加密题目包。

因此脚本**不自己拼装签到请求**，而是一律通过页面点击触发站点自己的请求层；`humanize` 开启时会模拟真实鼠标轨迹与 `isTrusted` 点击，以降低触发验证的概率。默认不使用无头模式。

## 目录结构

| 文件 | 作用 |
| --- | --- |
| `bbs_caigamer_sign.py` | 主程序 |
| `config.json` | 默认配置（账号密码留空） |
| `requirements.txt` | 依赖（`playwright==1.49.1`） |
| `安装依赖.bat` / `登录.bat` / `运行签到.bat` / `打包exe.bat` | Windows 便捷脚本 |
| `edge_profile\` | 登录态（自动生成，不纳入版本管理） |
| `logs\` | `last_result.json` 与 `sign-日期.log`（自动生成） |

## 免责声明

本项目仅供学习交流与个人账号日常签到使用，与菜玩社区官方无关。请遵守网站使用规则；使用本工具产生的一切后果由使用者自行承担。

本项目涉及的名称、商标、图标、界面截图等知识产权归各自权利人所有。**如有侵权，请及时通过 GitHub Issues 联系，我们将在核实后第一时间处理或删除相关内容。**

如在使用中遇到 Bug 或有改进建议，欢迎通过 [GitHub Issues](https://github.com/whale9264/bbs_caigamer_sign/issues) 提交反馈。
