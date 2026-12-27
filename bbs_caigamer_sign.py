#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bbs.caigamer.cn（菜玩社区 / Lightsns）自动签到脚本

流程：
  1. 用 Edge 打开签到页，先自动关掉欢迎弹窗 / 全站公告 / 奖励弹窗等遮挡层
  2. 检查登录状态（window.LS.is_login / LS_I18N.signedIn / 页面 DOM 三重判断）
     · 未登录且配置了账号密码 -> 自动登录
     · 未登录且没配账号     -> 打开浏览器等你手动登录（登录态会记住）
  3. 点击「立即签到」按钮，抓取 /api/user/checkin 的返回
  4. 打印签到结果（连续天数 / 累计天数 / 今日第几个 / 拿到什么奖励）
  5. 保存 logs/last_result.json 与日志，然后退出脚本

用法：
    python bbs_caigamer_sign.py            # 正常签到
    python bbs_caigamer_sign.py --login    # 只打开浏览器登录一次（保存登录态）
    python bbs_caigamer_sign.py --headless # 无头模式（后台跑，不弹窗）
    python bbs_caigamer_sign.py --status   # 只查状态，不签到
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
import threading
import time
import traceback
import random
import subprocess

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "\n[错误] 没有安装 playwright。\n"
        "请先运行「安装依赖.bat」，或执行：\n"
        "    python -m pip install -r requirements.txt\n\n"
    )
    sys.exit(2)


# ---------------------------------------------------------------- 基础环境

# 打包成 exe 后，__file__ 指向临时解包目录，不能用来存登录态/日志，
# 所以程序数据（config.json、logs、edge_profile）一律放在 exe 旁边。
if getattr(sys, "frozen", False):
    HERE = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, "_MEIPASS", HERE)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = HERE

CONFIG_PATH = os.path.join(HERE, "config.json")
BUNDLED_CONFIG_PATH = os.path.join(BUNDLE_DIR, "config.json")

SITE_ROOT = "https://bbs.caigamer.cn"
SIGN_URL = "https://bbs.caigamer.cn/sign"
LOGIN_URL = "https://bbs.caigamer.cn/login"

# 签到接口（注意要排除 checkin-calendar / checkin-treasure）
_CHECKIN_URL_RE = re.compile(r"/api/user/checkin/?(\?|$)")

DEFAULT_CONFIG = {
    "url": SIGN_URL,
    "edge_path": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "edge_channel": "msedge",
    "user_data_dir": "edge_profile",
    "headless": False,
    "username": "",
    "password": "",
    "login_wait_seconds": 180,
    "action_delay_seconds": 1.0,
    "sign_wait_seconds": 25,
    "captcha_wait_seconds": 150,
    "keep_open_seconds": 5,
    "auto_close_seconds": 5,
    "humanize": True,
    "log_dir": "logs",
    "log_keep_days": 30,
    "verify_after_sign": True,
    "stall_timeout_seconds": 180,
    "launch_retries": 4,
}

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------- 日志

_LOG_FILE = None


def _log_path():
    global _LOG_FILE
    if _LOG_FILE is None:
        d = os.path.join(HERE, "logs")
        os.makedirs(d, exist_ok=True)
        today = _dt.datetime.now().strftime("%Y-%m-%d")
        _LOG_FILE = os.path.join(d, "sign-%s.log" % today)
    return _LOG_FILE


def log(msg="", level="INFO"):
    """打印 + 落盘。level 只用于控制台前缀。"""
    _touch()
    stamp = _dt.datetime.now().strftime("%H:%M:%S")
    line = "[%s] %s" % (stamp, msg)
    print(line, flush=True)
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write("%s [%s] %s\n" % (_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), level, msg))
    except Exception:
        pass


# ---------------------------------------------------------------- 防卡死看门狗
# 用户一登录完就把浏览器窗口关掉时，Playwright 的驱动有时会直接崩掉，
# 后续的调用会永远等下去，命令行窗口就卡住不动了。
# 这里用一个后台线程盯着「多久没有新日志」，超时就自己结束进程，保证窗口一定会关。

_LAST_PROGRESS = [time.time()]
_WATCHDOG_ON = [False]


def _touch():
    _LAST_PROGRESS[0] = time.time()


def start_watchdog(limit_seconds):
    """没有任何进展超过 limit_seconds 秒就强制退出（<=0 表示不启用）。"""
    try:
        limit = float(limit_seconds or 0)
    except Exception:
        limit = 0
    if limit <= 0 or _WATCHDOG_ON[0]:
        return
    _WATCHDOG_ON[0] = True
    _touch()

    def _loop():
        while True:
            time.sleep(3)
            idle = time.time() - _LAST_PROGRESS[0]
            if idle > limit:
                msg = ("[提示] 已经 %d 秒没有任何进展，可能是浏览器窗口被关闭"
                       "或浏览器驱动异常退出了，脚本现在自动结束。" % int(idle))
                try:
                    with open(_log_path(), "a", encoding="utf-8") as f:
                        f.write("%s [WARN] %s\n" % (
                            _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
                except Exception:
                    pass
                try:
                    sys.stdout.write("\n" + msg + "\n")
                    sys.stdout.flush()
                except Exception:
                    pass
                os._exit(3)

    t = threading.Thread(target=_loop, name="watchdog")
    t.daemon = True
    t.start()


def banner(text):
    log("")
    log("=" * 62)
    log(text)
    log("=" * 62)


# 签到日志命名：sign-2026-11-01.log
_LOG_NAME_RE = re.compile(r"^sign-(\d{4}-\d{2}-\d{2})\.log$")


def cleanup_old_logs(days):
    """只保留最近 N 天的签到日志，返回删除了几个文件。"""
    try:
        days = int(days)
    except Exception:
        days = 30
    if days <= 0:
        return 0

    d = os.path.join(HERE, "logs")
    if not os.path.isdir(d):
        return 0

    cutoff = _dt.date.today() - _dt.timedelta(days=days)
    removed = 0
    for name in sorted(os.listdir(d)):
        m = _LOG_NAME_RE.match(name)
        if not m:
            continue
        try:
            day = _dt.datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                os.remove(os.path.join(d, name))
                removed += 1
            except OSError:
                pass
    return removed


def load_config():
    cfg = dict(DEFAULT_CONFIG)

    # exe 旁边没有 config.json 时，把打包进去的默认配置释放出来，方便用户改
    if getattr(sys, "frozen", False) and not os.path.exists(CONFIG_PATH) \
            and os.path.exists(BUNDLED_CONFIG_PATH):
        try:
            import shutil
            shutil.copyfile(BUNDLED_CONFIG_PATH, CONFIG_PATH)
            log("已在程序目录生成默认配置文件：%s" % CONFIG_PATH)
        except Exception as e:
            log("[警告] 释放默认 config.json 失败：%s" % e)

    path = CONFIG_PATH
    if not os.path.exists(path):
        path = BUNDLED_CONFIG_PATH
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                cfg.update(json.load(f) or {})
        except Exception as e:
            log("[警告] config.json 读取失败（%s），使用默认配置" % e)
    # 相对路径按脚本目录解析
    for key in ("user_data_dir", "log_dir"):
        v = cfg.get(key) or ""
        if v and not os.path.isabs(v):
            cfg[key] = os.path.join(HERE, v)
    return cfg


# ---------------------------------------------------------------- 浏览器

def ensure_local_temp():
    """
    把临时目录指到程序目录下的 _temp。

    有些机器系统 %TEMP% 不可写（或被安全软件拦），浏览器驱动就会
    报 EPERM: mkdtemp '...\\playwright-artifacts-XXXXXX' 起不来；
    指定自己的临时目录可以绕开这个坑。
    """
    d = os.path.join(HERE, "_temp")
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".w")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except Exception:
        return None
    os.environ["TEMP"] = d
    os.environ["TMP"] = d
    return d


def _short_err(e, limit=260):
    """把 Playwright 的超长报错压成一行，方便写进日志和命令行。"""
    lines = [x.strip() for x in str(e).splitlines() if x.strip()]
    first = lines[0] if lines else e.__class__.__name__
    return first[:limit]


def _recycle_orphan_edge(profile):
    """
    结束仍占用自动化专用配置目录（edge_profile）的残留 msedge 进程。

    只匹配命令行里带有该配置目录的 msedge.exe，绝不会碰用户自己正在用的 Edge。
    返回被结束的进程号列表；环境不允许时返回空列表。
    """
    if os.name != "nt":
        return []
    try:
        env = os.environ.copy()
        env["SIGN_PROFILE"] = os.path.abspath(profile)
        ps = (
            "$ErrorActionPreference='SilentlyContinue';"
            "$p = $env:SIGN_PROFILE.ToLower();"
            "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
            "Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($p) } | "
            "ForEach-Object { $procId = $_.ProcessId; "
            "try { Stop-Process -Id $procId -Force -ErrorAction Stop; $procId } catch {} }"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, env=env, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = r.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "ignore")
        return [x for x in out.split() if x.isdigit()]
    except Exception:
        return []


def launch_browser(p, cfg, headless):
    profile = cfg["user_data_dir"]
    os.makedirs(profile, exist_ok=True)

    kwargs = dict(
        user_data_dir=profile,
        headless=headless,
        viewport={"width": 1440, "height": 940},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        accept_downloads=False,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
        ],
    )

    edge_exe = cfg.get("edge_path") or ""
    if edge_exe and os.path.exists(edge_exe):
        kwargs["executable_path"] = edge_exe
        log("使用 Edge：%s" % edge_exe)
    else:
        kwargs["channel"] = cfg.get("edge_channel") or "msedge"
        log("使用 Edge 通道：%s" % kwargs["channel"])

    # Edge 偶尔会在刚拉起时自己退出（系统正忙、更新扫描、配置目录被上一次的
    # 残留进程占着等），Playwright 会报 TargetClosedError: ... has been closed。
    # 这类启动失败大多几秒后重来一次就好，所以这里自动重试。
    try:
        retries = max(0, int(cfg.get("launch_retries", 4)))
    except Exception:
        retries = 4
    delays = [2, 4, 6, 8]
    ctx = None
    for attempt in range(1, retries + 2):
        try:
            ctx = p.chromium.launch_persistent_context(**kwargs)
            if attempt > 1:
                log("Edge 已成功启动（第 %d 次尝试）" % attempt)
            break
        except Exception as e:
            if attempt > retries:
                raise
            delay = delays[min(attempt - 1, len(delays) - 1)]
            log("[警告] Edge 启动失败（第 %d/%d 次尝试）：%s" % (attempt, retries + 1, _short_err(e)))
            killed = _recycle_orphan_edge(profile)
            if killed:
                log("[警告] 已结束占用自动化配置目录的残留 Edge 进程：%s" % ", ".join(killed))
            log("等待 %d 秒后重新启动 Edge..." % delay)
            time.sleep(delay)

    ctx.set_default_timeout(30000)

    # 弱化 webdriver 特征
    ctx.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
    )

    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


def goto(page, url, wait_ms=1500):
    log("打开页面：%s" % url)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        _wait_idle(page, 3000)
        page.wait_for_timeout(int(wait_ms))
    except Exception as e:
        # 浏览器被关掉 / 连接断开都在这里收口，避免抛到上层把进程卡死
        if _page_alive(page):
            log("[警告] 页面加载异常：%s" % e)


def _page_alive(page):
    """页面/浏览器还活着吗（被用户关掉窗口时 evaluate 会抛异常）。"""
    if page is None:
        return False
    try:
        page.evaluate("1")
        return True
    except Exception:
        return False


def _wait_idle(page, max_ms=6000):
    try:
        page.wait_for_load_state("networkidle", timeout=max_ms)
    except Exception:
        pass


# ---------------------------------------------------------------- 弹窗处理

# : 新站所有遮挡层
#    .lssn-card        全站公告（右下角「欢迎」卡片），关闭按钮 .lssn-brief-close
#    .ls-grant-mask    奖励弹窗，关闭按钮 .ls-grant-close
#    .ls-modal         LS.ui.modal 通用模态，内含 .ls-modal-overlay + 关闭按钮
#    #searchModal      搜索面板（默认隐藏，若残留会挡住点击）
#    .ls-sign-mood-modal 心情选择弹窗（首页挂件签到才会有）
POPUP_CLOSE_JS = r"""
() => {
  const closed = [];
  const click = (el, tag) => {
    if (!el) return;
    try { el.click(); closed.push(tag); } catch (e) {}
  };

  // 1) 全站公告 / 欢迎卡片
  document.querySelectorAll('.lssn-brief-close').forEach(b => click(b, '公告卡片'));
  document.querySelectorAll('.lssn-card').forEach(c => {
    if (c.parentNode) { c.parentNode.removeChild(c); closed.push('公告卡片(移除)'); }
  });

  // 2) 签到奖励弹窗
  document.querySelectorAll('.ls-grant-close').forEach(b => click(b, '奖励弹窗'));
  document.querySelectorAll('.ls-grant-mask').forEach(m => {
    if (m.parentNode && !m.classList.contains('ls-show')) { m.parentNode.removeChild(m); }
  });

  // 3) 通用模态（登录框、公告详情、各种确认框）
  document.querySelectorAll('.ls-modal').forEach(m => {
    const btn = m.querySelector(
      '.ls-modal-close, .ls-modal-header .ls-modal-close, .ls-modal-header .close,'
      + ' .ls-modal-footer .ls-modal-close, [aria-label="关闭"], [class*="close"]'
    );
    if (btn) { click(btn, '模态框'); return; }
    // 没有关闭按钮就点遮罩
    const ov = m.querySelector('.ls-modal-overlay');
    if (ov) { click(ov, '模态遮罩'); return; }
    m.style.display = 'none';
    closed.push('模态框(隐藏)');
  });

  // 4) 心情选择弹窗（首页挂件路径的兜底）
  document.querySelectorAll('.ls-sign-mood-modal').forEach(m => {
    const item = m.querySelector('.ls-sign-mood-item');
    if (item) { click(item, '心情选择'); }
  });

  // 5) 搜索面板
  const sm = document.querySelector('#searchModal');
  if (sm && (sm.offsetWidth || sm.offsetHeight)) {
    sm.style.display = 'none';
    closed.push('搜索面板');
  }

  return closed;
}
"""


def dismiss_popups(page, label=""):
    """关掉所有遮挡弹窗，返回关掉了什么。"""
    closed_total = []
    for _ in range(3):
        try:
            closed = page.evaluate(POPUP_CLOSE_JS) or []
        except Exception:
            closed = []
        # 去掉重复，保留顺序
        for c in closed:
            if c not in closed_total:
                closed_total.append(c)
        if not closed:
            break
        page.wait_for_timeout(250)

    try:
        page.keyboard.press("Escape")
    except Exception:
        pass

    if closed_total:
        log("%s关闭弹窗：%s" % ("[%s] " % label if label else "", "、".join(closed_total)))
    else:
        log("%s无弹窗遮挡" % ("[%s] " % label if label else ""))
    return closed_total


def unblock_overlays(page):
    """点击前再兜底一次：把还在遮住页面的透明层收掉。"""
    try:
        page.evaluate(
            r"""
            () => {
              document.querySelectorAll('.ls-modal-overlay, .ls-grant-mask').forEach(o => {
                if (o.offsetWidth || o.offsetHeight) {
                  const st = getComputedStyle(o);
                  if (st.display !== 'none' && st.visibility !== 'hidden') o.style.pointerEvents = 'none';
                }
              });
            }
            """
        )
    except Exception:
        pass


# ---------------------------------------------------------------- 登录态

LOGIN_STATE_JS = r"""
() => {
  const out = {logged_in: false, signals: {}, sign_btn: false, guest_text: false};
  const set = (k, v) => { if (v !== undefined && v !== null) out.signals[k] = v; };

  try { if (window.LS_I18N) set('signedIn', window.LS_I18N.signedIn); } catch (e) {}
  try { if (window.LS && typeof LS.is_login === 'function') set('LS.is_login', !!LS.is_login()); } catch (e) {}
  try { if (window.ls && window.ls.is_login !== undefined) set('ls.is_login', !!window.ls.is_login); } catch (e) {}

  const s = out.signals;
  if (typeof s['LS.is_login'] === 'boolean') out.logged_in = s['LS.is_login'];
  else if (typeof s.signedIn === 'boolean') out.logged_in = s.signedIn;
  else if (typeof s['ls.is_login'] === 'boolean') out.logged_in = s['ls.is_login'];

  // DOM 交叉验证
  out.sign_btn = !!document.querySelector('.ls-sign-action-btn[data-action="sign"]');
  const bodyText = (document.body && document.body.innerText) || '';
  out.guest_text = bodyText.indexOf('请先登录后签到') !== -1;

  if (out.sign_btn) out.logged_in = true;
  if (out.guest_text) out.logged_in = false;
  return out;
}
"""


def get_login_state(page):
    try:
        return page.evaluate(LOGIN_STATE_JS) or {}
    except Exception as e:
        log("[警告] 读取登录态失败：%s" % e)
        return {"logged_in": False, "signals": {}, "sign_btn": False, "guest_text": False}


def describe_signals(state):
    sig = state.get("signals") or {}
    if not sig:
        return "无信号"
    return ", ".join("%s=%s" % (k, v) for k, v in sig.items())


# ---------------------------------------------------------------- 自动登录

# 登录页改版后（2026-11）输入框没有 name/id，只能按 placeholder + class 认。
LOGIN_FORM_JS = """
() => {
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const box = (e) => {
    const r = e.getBoundingClientRect();
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
  };
  const tabs = Array.from(document.querySelectorAll('button.ls-login-tab'));
  const pwdTab = tabs.find((t) => (t.textContent || '').indexOf('密码') >= 0) || null;
  const inputs = Array.from(document.querySelectorAll('input')).filter(vis);
  const userInput = inputs.find((i) => i.type === 'text' && /账号|手机|邮箱/.test(i.placeholder || ''))
                 || inputs.find((i) => i.type === 'text') || null;
  const pwdInput = inputs.find((i) => i.type === 'password') || null;
  const submit = Array.from(document.querySelectorAll('button.ls-login-submit-btn')).filter(vis)[0] || null;
  // 「阅读并同意」是个 div 画的小方块，不是原生 checkbox
  const termsCb = document.querySelector('#ls-login-terms-cb, .ls-login-terms-checkbox');
  return {
    hasTab: !!pwdTab,
    tabText: pwdTab ? (pwdTab.textContent || '').trim() : '',
    tabBox: pwdTab ? box(pwdTab) : null,
    hasUser: !!userInput,
    userBox: userInput ? box(userInput) : null,
    hasPwd: !!pwdInput,
    pwdBox: pwdInput ? box(pwdInput) : null,
    hasTerms: !!(termsCb && vis(termsCb)),
    termsBox: (termsCb && vis(termsCb)) ? box(termsCb) : null,
    termsChecked: termsCb ? /checked|active|is-on|selected/.test(String(termsCb.className || '')) : null,
    hasSubmit: !!submit,
    submitText: submit ? (submit.textContent || '').trim() : '',
    submitBox: submit ? box(submit) : null
  };
}
"""


def _login_form_info(page):
    """返回登录表单的可视状态与元素坐标，失败返回 None。"""
    try:
        return page.evaluate(LOGIN_FORM_JS)
    except Exception as e:
        log("[警告] 读取登录表单失败：%s" % e)
        return None


def _mouse_click_box(page, box, jitter=2):
    """按页面坐标用真实鼠标点击（产生 isTrusted=true 的事件）。"""
    if not box:
        return False
    try:
        x = float(box.get("x") or 0)
        y = float(box.get("y") or 0)
        if jitter:
            x += random.uniform(-jitter, jitter)
            y += random.uniform(-jitter, jitter)
        page.mouse.move(x, y, steps=random.randint(6, 12))
        page.wait_for_timeout(random.randint(60, 160))
        page.mouse.down()
        page.wait_for_timeout(random.randint(45, 110))
        page.mouse.up()
        return True
    except Exception as e:
        log("[警告] 鼠标点击失败：%s" % e)
        return False


def do_auto_login(page, cfg):
    """用配置里的账号密码登录。成功返回 True。"""
    user = (cfg.get("username") or "").strip()
    pwd = cfg.get("password") or ""
    if not user or not pwd:
        return False

    log("尝试用配置的账号自动登录（%s）..." % user)
    goto(page, LOGIN_URL)
    dismiss_popups(page, "登录页")

    # 登录页改版后备注：输入框没有 name 属性，只能按 placeholder / class 定位
    info = _login_form_info(page)
    if info and not info.get("hasSubmit") and info.get("tabBox"):
        _mouse_click_box(page, info["tabBox"])
        page.wait_for_timeout(700)
        log("已切换到「%s」" % (info.get("tabText") or "密码登录"))
        info = _login_form_info(page)

    if not info or not info.get("hasUser") or not info.get("hasPwd"):
        log("[警告] 没找到账号/密码输入框（登录页结构可能又变了）")
        return False

    try:
        # 真实鼠标点进输入框 + 真实键盘输入，保证事件 isTrusted
        _mouse_click_box(page, info["userBox"])
        page.wait_for_timeout(120)
        page.keyboard.press("Control+A")
        page.keyboard.press("Delete")
        page.keyboard.type(user, delay=55)
        page.wait_for_timeout(150)
        _mouse_click_box(page, info["pwdBox"])
        page.wait_for_timeout(120)
        page.keyboard.press("Control+A")
        page.keyboard.press("Delete")
        page.keyboard.type(pwd, delay=55)
        page.wait_for_timeout(150)
        log("已填写账号和密码")
    except Exception as e:
        log("[警告] 填写登录表单失败：%s" % e)
        return False

    # 勾选「阅读并同意」（不勾的话点登录没反应）
    info = _login_form_info(page) or {}
    if info.get("termsBox") and not info.get("termsChecked"):
        if _mouse_click_box(page, info["termsBox"]):
            page.wait_for_timeout(350)
            after = _login_form_info(page) or {}
            if after.get("termsChecked"):
                log("已勾选「阅读并同意」")
            else:
                log("[提示] 没确认到勾选状态，继续尝试登录")
    elif info.get("termsChecked"):
        log("「阅读并同意」已是勾选状态")

    # 提交按钮：取当前可见的那个（「登 录」）
    clicked = False
    info = _login_form_info(page)
    if info and info.get("submitBox"):
        clicked = _mouse_click_box(page, info["submitBox"])
        if clicked:
            log("已点击登录按钮（真实鼠标点击）")
    if not clicked:
        try:
            page.keyboard.press("Enter")
            clicked = True
            log("已按回车提交登录")
        except Exception:
            pass
    if not clicked:
        log("[警告] 没找到登录按钮")
        return False

    page.wait_for_timeout(2500)
    _wait_idle(page, 6000)
    dismiss_popups(page, "登录后")

    state = get_login_state(page)
    if state.get("logged_in"):
        log("自动登录成功")
        return True

    log("[警告] 自动登录未成功（可能需要验证码/扫码），转为手动登录")
    return False


def wait_manual_login(page, cfg, headless):
    """打开浏览器等待用户手动登录，登录成功后返回 True。"""
    if headless:
        log("[错误] 当前是无头模式（--headless），无法手动登录。")
        log("       请先运行一次「python bbs_caigamer_sign.py --login」保存登录态。")
        return False

    wait_s = int(cfg.get("login_wait_seconds") or 180)
    if not page.url.startswith(LOGIN_URL):
        try:
            goto(page, LOGIN_URL)
            dismiss_popups(page, "登录页")
        except Exception:
            pass

    log("")
    log("  ┌─────────────────────────────────────────────────┐")
    log("  │  当前未登录，请在打开的浏览器窗口里登录一次      │")
    log("  │  登录态会自动保存在 edge_profile 里，下次免登录  │")
    log("  │  最长等待 %3d 秒                                │" % wait_s)
    log("  └─────────────────────────────────────────────────┘")
    log("")

    deadline = time.time() + wait_s
    last_note = 0
    while time.time() < deadline:
        if not _page_alive(page):
            log("[提示] 浏览器窗口被关闭了，登录等待中断。")
            return False
        state = get_login_state(page)
        if state.get("logged_in"):
            log("检测到已登录")
            return True
        if time.time() - last_note >= 15:
            left = int(deadline - time.time())
            log("  等待登录中... 剩余 %d 秒" % left)
            last_note = time.time()
        try:
            page.wait_for_timeout(2000)
        except Exception:
            return False

    log("[超时] 等待登录超时（%d 秒）" % wait_s)
    return False


def _ensure_page(page, restart):
    """页面被关掉时用 restart() 重新开一个；restart 返回新 page。"""
    if _page_alive(page) or restart is None:
        return page
    log("[提示] 浏览器窗口被关闭了，正在重新打开...")
    try:
        return restart() or page
    except Exception as e:
        log("[警告] 重新打开浏览器失败：%s" % e)
        return page


def _resume_after_login(page, restart, tries=3):
    """登录完成后恢复可用页面。

    很常见的操作是：用户一登录成功就把浏览器窗口关掉（提示里也这么写了），
    这时旧页面已经死了，必须用保存好的登录态重新开一个浏览器。
    """
    if _page_alive(page):
        return page
    for _ in range(max(1, tries)):
        if restart is None:
            return page
        log("[提示] 浏览器窗口已经被关闭，正在重新打开（登录态已保存，不用重新登录）...")
        try:
            page = restart() or page
        except Exception as e:
            log("[警告] 重新打开浏览器失败：%s" % e)
            time.sleep(1.5)
            continue
        if _page_alive(page):
            log("[提示] 浏览器已重新打开。")
            return page
        time.sleep(1.0)
    return page


def ensure_login(page, cfg, headless, restart=None, allow_manual=True):
    """确保处于登录状态。返回 (ok, state)。"""
    goto(page, SIGN_URL)
    dismiss_popups(page, "签到页")
    state = get_login_state(page)

    if state.get("logged_in"):
        log("登录状态：已登录（%s）" % describe_signals(state))
        return True, state

    log("登录状态：未登录（%s）" % describe_signals(state))

    if do_auto_login(page, cfg):
        goto(page, SIGN_URL)
        dismiss_popups(page, "签到页")
        state = get_login_state(page)
        return bool(state.get("logged_in")), state

    if not allow_manual:
        # --status 之类的「只看看」模式：不为了一个查询卡住十几分钟
        log("提示：当前未登录。要看登录后的状态，请先运行「登录.bat」登录一次。")
        return False, state

    for attempt in (1, 2):
        if wait_manual_login(page, cfg, headless):
            # 用户可能一登录完就把窗口关了：确认页面还活着，必要时重开（登录态已落盘）
            page = _resume_after_login(page, restart)
            if not _page_alive(page):
                log("[警告] 浏览器已不可用，本次无法继续。")
                return False, state
            try:
                goto(page, SIGN_URL)
                dismiss_popups(page, "签到页")
                state = get_login_state(page)
            except Exception as e:
                log("[警告] 登录后读取签到页失败：%s" % e)
                page = _resume_after_login(page, restart)
                if not _page_alive(page):
                    return False, state
                goto(page, SIGN_URL)
                dismiss_popups(page, "签到页")
                state = get_login_state(page)
            return bool(state.get("logged_in")), state
        if attempt == 1 and restart is not None and not _page_alive(page):
            page = _ensure_page(page, restart)
            try:
                goto(page, LOGIN_URL)
                dismiss_popups(page, "登录页")
            except Exception:
                pass
            continue
        break

    return False, state


# ---------------------------------------------------------------- 读取页面信息

READ_STATE_JS = r"""
() => {
  const txt = el => el ? (el.innerText || el.textContent || '').trim() : '';
  const num = el => {
    const t = txt(el).replace(/[^\d]/g, '');
    return t ? parseInt(t, 10) : null;
  };
  const one = s => document.querySelector(s);

  const btn = one('.ls-sign-action-btn[data-action="sign"]')
           || one('.ls-sign-action-btn');

  const out = {};

  // 用户信息
  const nameEl = one('.ls-sign-user-name');
  out.nickname = nameEl ? txt(nameEl).replace(/^欢迎回来[，,]\s*/, '') : '';
  out.total_days = num(one('.js-sign-total-days'));
  out.streak_days = num(one('.js-sign-streak-days'));

  // 签到按钮状态
  out.has_sign_btn = !!one('.ls-sign-action-btn[data-action="sign"]');
  out.btn_text = txt(btn);
  out.signed = !!(btn && btn.classList.contains('signed'))
            || /已签到/.test(txt(btn))
            || !!one('.ls-sign-action-btn.signed');
  out.btn_class = btn ? btn.className : '';

  // 今日奖励
  out.rewards = Array.from(document.querySelectorAll('.ls-sign-reward-item')).map(e => txt(e)).filter(Boolean);
  out.reward_empty = !!one('.ls-sign-reward-empty');

  // 日历
  const cal = one('#sign-calendar');
  out.calendar_month = cal ? cal.getAttribute('data-month') : null;
  out.calendar_year = cal ? cal.getAttribute('data-year') : null;
  out.month_signed = document.querySelectorAll('#sign-calendar .d.ok').length;
  const cc = one('#calendar-count'), cd = one('#calendar-days');
  out.calendar_count_text = cc ? txt(cc) : '';
  out.calendar_days_text = cd ? txt(cd) : '';

  // 今日签到人数
  const rs = one('.ls-sign-rank-summary');
  out.rank_summary = rs ? txt(rs).replace(/\s+/g, ' ') : '';
  const m = out.rank_summary.match(/今日\s*(\d+)\s*人签到/);
  out.today_count_dom = m ? parseInt(m[1], 10) : null;

  // 宝箱
  out.chests = Array.from(document.querySelectorAll('.ls-sign-chest-item')).map(e => ({
    text: txt(e).replace(/\s+/g, ' '),
    claimable: !!e.querySelector('button.claim:not([disabled])')
  }));

  // 页面上的结果提示条（toast 文本，可能已消失）
  out.toasts = Array.from(document.querySelectorAll('.ls-toast, .ls-ui-toast, [class*="toast"]'))
    .map(e => txt(e)).filter(t => t && t.length < 100).slice(0, 5);

  return out;
}
"""


def read_state(page):
    try:
        return page.evaluate(READ_STATE_JS) or {}
    except Exception as e:
        log("[警告] 读取页面信息失败：%s" % e)
        return {}


# ---------------------------------------------------------------- 点签到

CLICK_SIGN_JS = r"""
() => {
  const btn = document.querySelector('.ls-sign-action-btn[data-action="sign"]');
  if (!btn) return {ok: false, reason: 'no-sign-button'};
  if (btn.classList.contains('signed')) return {ok: false, reason: 'already-signed', text: (btn.innerText||'').trim()};
  btn.scrollIntoView({block: 'center'});
  btn.click();
  return {ok: true, text: (btn.innerText||'').trim()};
}
"""

SIGN_BTN_BOX_JS = r"""
() => {
  const btn = document.querySelector('.ls-sign-action-btn[data-action="sign"]');
  if (!btn) return {ok: false, reason: 'no-sign-button'};
  if (btn.classList.contains('signed')) {
    return {ok: false, reason: 'already-signed', text: (btn.innerText || '').trim()};
  }
  btn.scrollIntoView({block: 'center', behavior: 'instant'});
  const r = btn.getBoundingClientRect();
  if (!r.width || !r.height) return {ok: false, reason: 'invisible'};
  return {ok: true, x: r.left + r.width / 2, y: r.top + r.height / 2,
          text: (btn.innerText || '').trim()};
}
"""

API_SIGN_JS = r"""
async () => {
  if (!window.LS || typeof LS.request !== 'function') {
    return {__error: 'LS.request 不可用'};
  }
  try {
    const res = await Promise.resolve(LS.request('/api/user/checkin', {mark: ''}));
    return res || {__error: '空响应'};
  } catch (e) {
    return {__error: String(e)};
  }
}
"""


def _json_of(resp):
    try:
        return resp.json()
    except Exception:
        try:
            return json.loads(resp.text())
        except Exception:
            return None


def capture_checkin(page, captured):
    """从已捕获的响应里取出签到接口结果。"""
    for item in captured:
        if _CHECKIN_URL_RE.search(item.get("url", "")):
            return item.get("json")
    return None


def _is_captcha_payload(payload):
    """判断这一包返回是不是「要求人机验证」。"""
    if not isinstance(payload, dict):
        return False
    try:
        code = int(payload.get("code"))
    except Exception:
        code = None
    data = payload.get("data")
    return code == 428 or (isinstance(data, dict) and "captcha" in data)


def _wait_decisive(page, captured, start, deadline, cfg, headless, seen_flag):
    """
    轮询已捕获的响应，返回第一个「决定性」的签到结果（跳过 428 人机验证那一包）。

    站点的人机验证是请求层的活儿：服务端回 428 → 页面弹验证框 → 你手动做完后，
    请求层会自动带上 captcha_token 把这次请求原样重发，所以真正的结果晚一步到。
    这里只负责提醒你去验证，并把重发后的结果接住。
    """
    captcha_wait = float(cfg.get("captcha_wait_seconds") or 150)
    idx = start
    captcha_deadline = None
    while True:
        while idx < len(captured):
            payload = captured[idx].get("json")
            idx += 1
            if _is_captcha_payload(payload):
                if not seen_flag["captcha"]:
                    seen_flag["captcha"] = True
                    captcha_deadline = time.time() + captcha_wait
                    log("")
                    log("！站点要求图片验证（%s）"
                        % ((payload or {}).get("msg") or "请完成安全验证"))
                    if headless:
                        log("  提示：无头模式没有浏览器窗口，没法手动验证；"
                            "请把 config 里的 headless 改成 false 再运行。")
                    else:
                        log("  请在打开的浏览器窗口里手动完成验证"
                            "（拖动滑块 / 按顺序点图标），完成后脚本会自动继续。")
                    log("  最长等待 %d 秒。" % max(1, int(captcha_wait)))
                continue
            return payload
        if seen_flag["captcha"]:
            if captcha_deadline and time.time() > captcha_deadline:
                log("  [超时] 等了 %d 秒还没验证通过，本次放弃。" % max(1, int(captcha_wait)))
                return None
        elif time.time() > deadline:
            return None
        page.wait_for_timeout(400)


def humanize(page, cfg):
    """
    先像真人一样晃鼠标、滚一滚再点。

    站点的 X-LS-Proof 只在页面上发生过**可信交互**后才有内容，而且里面带着
    轨迹（移动点数 n、位移 d、最后一次交互距今 dt）。脚本一进页面就点，
    proof 要么是空串、要么 tr=0（程序化点击 isTrusted=false），服务端就容易
    判定成脚本 → 返回 428 要人机验证。
    """
    if not cfg.get("humanize", True):
        return
    try:
        vp = page.viewport_size or {"width": 1280, "height": 800}
        w, h = int(vp.get("width") or 1280), int(vp.get("height") or 800)
        page.mouse.move(w * 0.5, h * 0.5, steps=4)
        for _ in range(3):
            tx = random.randint(int(w * 0.15), int(w * 0.85))
            ty = random.randint(int(h * 0.15), int(h * 0.75))
            page.mouse.move(tx, ty, steps=random.randint(10, 20))
            page.wait_for_timeout(random.randint(120, 300))
        page.mouse.wheel(0, random.randint(90, 240))
        page.wait_for_timeout(random.randint(200, 450))
        page.mouse.wheel(0, -random.randint(90, 240))
        page.wait_for_timeout(random.randint(350, 800))
    except Exception as e:
        log("[警告] 模拟真人操作失败（不影响继续）：%s" % e)


def trusted_click_sign(page, cfg):
    """
    用真实鼠标点签到按钮（Playwright 的 mouse.click 会让浏览器产生
    isTrusted=true 的事件，等同于人手点）。返回 (ok, info)。
    """
    box = None
    try:
        box = page.evaluate(SIGN_BTN_BOX_JS)
    except Exception as e:
        return False, {"reason": "box-failed", "err": str(e)}

    if not isinstance(box, dict) or not box.get("ok"):
        return False, box or {"reason": "box-failed"}

    try:
        # 先移动到按钮附近再落下，轨迹更自然
        page.mouse.move(box["x"] - random.randint(30, 90),
                        box["y"] + random.randint(-30, 30), steps=random.randint(6, 12))
        page.wait_for_timeout(random.randint(80, 200))
        page.mouse.move(box["x"], box["y"], steps=random.randint(4, 9))
        page.wait_for_timeout(random.randint(60, 160))
        page.mouse.click(box["x"], box["y"])
        return True, box
    except Exception as e:
        return False, {"reason": "click-failed", "err": str(e)}


def do_sign(page, cfg, headless=False):
    """
    点击签到并返回结果 dict：
      {status: 'success'|'already'|'failed'|'need_login'|'need_captcha', message, data, via}
    """
    sign_wait = float(cfg.get("sign_wait_seconds") or 25)
    captcha_wait = float(cfg.get("captcha_wait_seconds") or 150)
    delay = float(cfg.get("action_delay_seconds") or 1.0)

    captured = []
    failures = []

    def on_response(resp):
        try:
            if _CHECKIN_URL_RE.search(resp.url):
                captured.append({"url": resp.url, "status": resp.status, "json": _json_of(resp)})
        except Exception:
            pass

    page.on("response", on_response)

    try:
        dismiss_popups(page, "签到前")
        unblock_overlays(page)
        page.wait_for_timeout(int(delay * 1000))

        # 先像真人那样晃鼠标/滚动/停留，再点：这样请求里的 X-LS-Proof 才带真实交互
        humanize(page, cfg)

        ok_click, info = trusted_click_sign(page, cfg)
        if ok_click:
            result = {"ok": True, "text": (info or {}).get("text")}
            log("点击签到按钮（真实鼠标点击）：%s" % json.dumps(result, ensure_ascii=False))
        elif (info or {}).get("reason") in ("already-signed", "no-sign-button"):
            result = info
            log("点击签到按钮：%s" % json.dumps(result, ensure_ascii=False))
        else:
            log("[警告] 真实鼠标点击没成功（%s），改用程序化点击" % (info or {}).get("reason"))
            result = page.evaluate(CLICK_SIGN_JS)
            log("点击签到按钮：%s" % json.dumps(result, ensure_ascii=False))

        if not result.get("ok"):
            reason = result.get("reason")
            if reason == "already-signed":
                return {"status": "already", "message": "今天已经签到过了", "data": None, "via": "按钮状态"}
            if reason == "no-sign-button":
                # 可能没登录，或页面没渲染完
                return {"status": "need_login", "message": "页面上没有签到按钮（可能未登录）", "data": None, "via": "按钮状态"}

        # 等接口返回（遇到 428 人机验证会提示你在窗口里手动完成）
        seen_captcha = {"captcha": False, "skipped": False}
        payload = _wait_decisive(page, captured, 0, time.time() + sign_wait,
                                 cfg, headless, seen_captcha)

        if payload is None and not seen_captcha["captcha"]:
            # 可能有心情选择弹窗挡着，先关掉再点一次
            log("未捕获到签到接口返回，检查是否有心情选择弹窗...")
            dismissed = dismiss_popups(page, "签到后")
            if dismissed:
                page.wait_for_timeout(800)
                if not trusted_click_sign(page, cfg)[0]:
                    page.evaluate(CLICK_SIGN_JS)
                payload = _wait_decisive(page, captured, len(captured),
                                         time.time() + sign_wait, cfg,
                                         headless, seen_captcha)
                unblock_overlays(page)

        if payload is None and not seen_captcha["captcha"]:
            # 兜底：直接调站内请求封装（不 await，结果仍由响应监听收集）
            log("点击方式未拿到结果，改用站内接口直调兜底...")
            fired = page.evaluate(FIRE_API_SIGN_JS)
            if not (isinstance(fired, dict) and fired.get("ok")):
                failures.append(str(fired))
                err = (fired or {}).get("err") if isinstance(fired, dict) else None
                return {"status": "failed",
                        "message": "签到失败：%s" % (err or "无法调用站内接口"),
                        "data": None, "via": "接口兜底"}
            payload = _wait_decisive(page, captured, len(captured),
                                     time.time() + sign_wait, cfg,
                                     headless, seen_captcha)
            if payload is not None:
                return _judge(payload, "接口兜底")

        if payload is None:
            if seen_captcha["captcha"]:
                return {"status": "need_captcha",
                        "message": "站点要求人机验证，验证未在限定时间内完成",
                        "data": None, "via": "人机验证"}
            return {"status": "failed", "message": "签到请求没有拿到返回（超时）", "data": None, "via": "超时"}

        return _judge(payload, "点击按钮")

    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass


def _judge(payload, via):
    """把接口返回翻译成结论。"""
    if not isinstance(payload, dict):
        return {"status": "failed", "message": "返回格式无法解析", "data": payload, "via": via}

    code = payload.get("code")
    msg = payload.get("msg") or payload.get("message") or ""
    data = payload.get("data")

    try:
        ok = int(code) == 1
    except Exception:
        ok = False

    if not ok:
        # 428 = 站点要求人机验证
        if _is_captcha_payload(payload):
            return {"status": "need_captcha", "message": msg or "请完成安全验证", "data": data, "via": via}
        # 401 / unauthorized = 登录态失效
        err_code = str(payload.get("error_code") or "")
        if str(code) in ("401", "403") or err_code == "unauthorized":
            return {"status": "need_login", "message": msg or "请先登录", "data": data, "via": via}
        return {"status": "failed", "message": msg or ("接口返回 code=%s" % code), "data": data, "via": via}

    signed = bool((data or {}).get("signed", True))
    return {
        "status": "success" if signed else "failed",
        "message": msg or ("签到成功" if signed else "签到未生效"),
        "data": data,
        "via": via,
    }


# ---------------------------------------------------------------- 结果整理

def collect_grant_popup(page):
    """签到后网站会弹奖励窗，顺手读一下里面发了什么。"""
    try:
        return page.evaluate(
            r"""
            () => {
              const mask = document.querySelector('.ls-grant-mask');
              if (!mask) return null;
              const rows = Array.from(mask.querySelectorAll('.ls-grant-row')).map(r => {
                const t = (r.innerText || '').replace(/\s+/g, ' ').trim();
                return t;
              }).filter(Boolean);
              const title = (mask.querySelector('.ls-grant-title') || {}).innerText || '';
              return {title: (title || '').trim(), rows: rows};
            }
            """
        )
    except Exception:
        return None


def close_grant_popup(page):
    try:
        page.evaluate(
            """() => document.querySelectorAll('.ls-grant-close').forEach(b => { try { b.click(); } catch(e){} })"""
        )
    except Exception:
        pass


def build_result(cfg, sign_res, pre, post, login_state):
    data = (sign_res or {}).get("data") or {}

    granted = data.get("granted") or []
    reward_names = []
    for g in granted:
        if isinstance(g, dict):
            name = g.get("title") or g.get("name") or ""
            val = g.get("value") or g.get("amount") or ""
            reward_names.append(("%s %s" % (name, val)).strip())
        elif isinstance(g, str):
            reward_names.append(g)

    result = {
        "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "site": SITE_ROOT,
        "status": (sign_res or {}).get("status"),
        "message": (sign_res or {}).get("message"),
        "via": (sign_res or {}).get("via"),
        "nickname": (post or {}).get("nickname") or (pre or {}).get("nickname"),
        "signed": data.get("signed"),
        "continuous_days": data.get("continuous_days"),
        "today_count": data.get("today_count"),
        "streak_days_dom": (post or {}).get("streak_days"),
        "total_days_dom": (post or {}).get("total_days"),
        "month_signed_dom": (post or {}).get("month_signed"),
        "rank_summary": (post or {}).get("rank_summary"),
        "granted": reward_names,
        "today_rewards": (post or {}).get("rewards") or [],
        "rank_item": data.get("rank_item"),
        "login_signals": (login_state or {}).get("signals"),
        "raw": data,
    }
    return result


def print_result(result):
    status = result.get("status")
    title = {
        "success": "签到成功",
        "already": "今天已签到（无需重复）",
        "need_login": "签到失败：登录态无效",
        "need_captcha": "签到失败：站点要求人机验证",
        "failed": "签到失败",
    }.get(status, "签到结果未知")

    log("")
    log("┌──────────────── 签到结果 ────────────────")
    if result.get("nickname"):
        log("│ 账号      : %s" % result["nickname"])
    log("│ 状态      : %s" % title)
    if result.get("message"):
        log("│ 站点提示  : %s" % result["message"])
    if result.get("via"):
        log("│ 执行方式  : %s" % result["via"])

    if result.get("continuous_days") is not None:
        log("│ 连续签到  : %s 天" % result["continuous_days"])
    elif result.get("streak_days_dom") is not None:
        log("│ 连续签到  : %s 天" % result["streak_days_dom"])

    if result.get("total_days_dom") is not None:
        log("│ 累计签到  : %s 天" % result["total_days_dom"])
    if result.get("today_count") is not None:
        log("│ 今日人次  : 第 %s 个签到" % result["today_count"])
    elif result.get("rank_summary"):
        log("│ 今日人次  : %s" % result["rank_summary"])
    if result.get("month_signed_dom"):
        log("│ 本月已签  : %s 天" % result["month_signed_dom"])

    granted = result.get("granted") or []
    if granted:
        log("│ 本次奖励  : %s" % "、".join(granted))
    elif result.get("today_rewards"):
        log("│ 今日奖励  : %s" % "、".join(result["today_rewards"][:6]))
    log("└──────────────────────────────────────────")
    if status == "need_captcha":
        log("")
        log("提示：站点要求图片验证，需要你在浏览器窗口里手动完成（拖动滑块 / 按顺序点图标）。")
        log("      脚本会等你做完（config.json 的 captcha_wait_seconds，默认 150 秒），验证通过后自动继续签到。")
        log("      如果提示是「无头模式」相关，把 config.json 里的 \"headless\" 改成 false 再运行。")
    log("")


def save_result(result, quiet=False):
    path = os.path.join(HERE, "logs", "last_result.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        if not quiet:
            log("结果已保存：%s" % path)
    except Exception as e:
        log("[警告] 保存结果失败：%s" % e)


def verify_after_sign(ctx, cfg):
    """
    复核：在同一浏览器里另开一个标签页，重新打开签到页，确认服务端确实是「已签到」。

    这里刻意不再对正在显示的那一页调用 page.reload()：旧版本在签到成功后的页面上
    刷新，偶尔会把 Edge 的页面会话整个带崩（Playwright 驱动跟着异常退出，报
    TargetClosedError），结果签到其实成功了，窗口却卡住、结果也没来得及打印。

    新标签页只是只读地看一眼，任何异常都只记一条警告并返回 None，不影响签到结果。
    """
    p2 = None
    try:
        p2 = ctx.new_page()
        p2.goto(SIGN_URL, wait_until="domcontentloaded", timeout=40000)
        _wait_idle(p2, 5000)
        p2.wait_for_timeout(1200)
        dismiss_popups(p2, "复核")
        post2 = read_state(p2)
        if not post2:
            log("[警告] 复核没读到页面信息（不影响签到结果）")
            return None
        log("复核（新标签页重新打开后）：%s" % _brief(post2))
        return post2
    except Exception as e:
        log("[警告] 复核失败（不影响签到结果）：%s" % e)
        return None
    finally:
        try:
            if p2 is not None:
                p2.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 主流程

def run(args):
    cfg = load_config()
    headless = True if args.headless else bool(cfg.get("headless"))

    # 防止「浏览器被关掉 + 驱动挂掉」时命令行窗口卡死不动
    if not args.no_pause:
        start_watchdog(cfg.get("stall_timeout_seconds", 180))

    banner("菜玩社区 bbs.caigamer.cn 自动签到")
    log("时间：%s" % _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    log("模式：%s" % ("无头（后台）" if headless else "带界面（可见窗口）"))

    keep_days = cfg.get("log_keep_days")
    try:
        if int(keep_days) > 0:
            removed = cleanup_old_logs(keep_days)
            if removed:
                log("已清理 %d 个超过 %s 天的旧签到日志" % (removed, keep_days))
    except Exception:
        pass

    result = {"status": "failed", "message": "未知错误"}

    local_temp = ensure_local_temp()
    if local_temp:
        log("临时目录：%s" % local_temp)

    # 加固：旧版 Playwright 的 Node 驱动偶尔会出现未处理的 Promise 拒绝
    # （典型报错 crPage.js:497 TargetClosedError）。Node 22 默认会因此直接退出，
    # 导致 Python 这边的调用一直等不到回应，只能等看门狗超时收场。
    # 让驱动进程只打印警告、不退出，偶发的驱动抖动就不会再拖住整个脚本。
    _node_opts = os.environ.get("NODE_OPTIONS", "")
    if "--unhandled-rejections=warn" not in _node_opts:
        os.environ["NODE_OPTIONS"] = (_node_opts + " --unhandled-rejections=warn").strip()

    with sync_playwright() as p:
        ctx = page = None

        def _restart():
            """浏览器被用户关掉后重新打开（登录态在 edge_profile 里，不用重登）。"""
            nonlocal ctx, page
            try:
                if ctx:
                    ctx.close()
            except Exception:
                pass
            ctx, page = launch_browser(p, cfg, headless)
            return page

        try:
            ctx, page = launch_browser(p, cfg, headless)

            if args.login:
                # 只登录，不签到
                ok, state = ensure_login(page, cfg, headless, _restart)
                if ok:
                    log("登录态已保存，可以关闭窗口了。")
                else:
                    log("登录未完成。")
                _hold(cfg, headless)
                return 0 if ok else 1

            ok, login_state = ensure_login(page, cfg, headless, _restart,
                                           allow_manual=not args.status)
            if not ok:
                result = {
                    "status": "need_login",
                    "message": "未能登录，无法签到",
                    "login_signals": (login_state or {}).get("signals"),
                    "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
                print_result(result)
                save_result(result)
                _hold(cfg, headless)
                return 1

            page.wait_for_timeout(int(float(cfg.get("action_delay_seconds") or 1.0) * 1000))
            pre = read_state(page)
            log("签到前：%s" % _brief(pre))

            if args.status:
                result = {
                    "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "status": "already" if pre.get("signed") else "idle",
                    "message": "已签到" if pre.get("signed") else "尚未签到",
                    "nickname": pre.get("nickname"),
                    "streak_days_dom": pre.get("streak_days"),
                    "total_days_dom": pre.get("total_days"),
                    "month_signed_dom": pre.get("month_signed"),
                    "rank_summary": pre.get("rank_summary"),
                    "today_rewards": pre.get("rewards"),
                }
                print_result(result)
                save_result(result)
                _hold(cfg, headless)
                return 0

            if pre.get("signed"):
                log("网站显示今天已经签到过了，直接退出。")
                result = {
                    "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "status": "already",
                    "message": "今天已经签到过了",
                    "nickname": pre.get("nickname"),
                    "streak_days_dom": pre.get("streak_days"),
                    "total_days_dom": pre.get("total_days"),
                    "month_signed_dom": pre.get("month_signed"),
                    "rank_summary": pre.get("rank_summary"),
                    "today_rewards": pre.get("rewards"),
                }
                print_result(result)
                save_result(result)
                _hold(cfg, headless)
                return 0

            sign_res = do_sign(page, cfg, headless)
            log("签到返回：%s" % json.dumps(
                {k: v for k, v in (sign_res or {}).items() if k != "data"}, ensure_ascii=False))

            grant = collect_grant_popup(page)
            if grant and (grant.get("rows") or grant.get("title")):
                log("奖励弹窗：%s %s" % (grant.get("title") or "获得奖励", grant.get("rows") or ""))
            close_grant_popup(page)

            page.wait_for_timeout(1500)
            post = read_state(page)
            log("签到后：%s" % _brief(post))

            # 先把结果定下来、打印并落盘 —— 后面的复核只是锦上添花，
            # 就算复核时浏览器出什么状况，用户也已经拿到完整的签到结果。
            result = build_result(cfg, sign_res, pre, post, login_state)
            print_result(result)
            save_result(result)

            if sign_res.get("status") == "need_login":
                login_state2 = get_login_state(page)
                if not login_state2.get("logged_in"):
                    log("[提示] 登录态在签到过程中失效了，请重新运行脚本登录。")

            # 复核：另开一个标签页重新打开签到页确认，不再刷新当前页
            if cfg.get("verify_after_sign") and (sign_res or {}).get("status") == "success":
                post2 = verify_after_sign(ctx, cfg)
                if post2:
                    if post2.get("signed"):
                        log("复核通过：重新打开后页面显示「已签到」")
                        # 用复核后的数据补全已保存的结果（结果框不重复打印）
                        result2 = build_result(cfg, sign_res, pre, post2, login_state)
                        result2["verified"] = True
                        save_result(result2, quiet=True)
                        result = result2
                    else:
                        log("[警告] 复核未通过：重新打开后页面没显示已签到（不影响上面的签到结果）")

            _hold(cfg, headless)
            return 0 if result.get("status") in ("success", "already") else 1

        except Exception as e:
            log("[异常] %s" % e)
            log(traceback.format_exc())
            result = {
                "status": "failed",
                "message": "脚本异常：%s" % e,
                "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            print_result(result)
            save_result(result)
            _hold(cfg, headless)
            return 1
        finally:
            try:
                if ctx:
                    ctx.close()
            except Exception:
                pass


def _brief(state):
    if not state:
        return "读取失败"
    parts = []
    if state.get("nickname"):
        parts.append(state["nickname"])
    parts.append("已签到" if state.get("signed") else "未签到")
    if state.get("streak_days") is not None:
        parts.append("连续%s天" % state["streak_days"])
    if state.get("total_days") is not None:
        parts.append("累计%s天" % state["total_days"])
    if state.get("today_count_dom") is not None:
        parts.append("今日%s人" % state["today_count_dom"])
    return " / ".join(parts)


def _hold(cfg, headless):
    """签到完成后稍等一下再关窗口，让人能看见结果。"""
    secs = int(cfg.get("keep_open_seconds") or 0)
    if secs > 0:
        log("%d 秒后自动关闭浏览器..." % secs)
        time.sleep(secs)


def _wait_exit(seconds):
    """结束前停一下让人看清结果：倒计时结束自动关窗口，按回车立即关。"""
    seconds = max(0, int(seconds or 0))
    if seconds <= 0:
        return
    try:
        import msvcrt
    except Exception:
        msvcrt = None

    sys.stdout.write("\n")
    sys.stdout.flush()
    deadline = time.time() + seconds
    while True:
        left = max(0, int(deadline - time.time() + 0.99))
        sys.stdout.write("\r按回车立即关闭窗口，%d 秒后自动关闭...   " % left)
        sys.stdout.flush()
        if msvcrt is not None:
            try:
                if msvcrt.kbhit():
                    msvcrt.getch()
                    break
            except Exception:
                pass
        if time.time() >= deadline:
            break
        time.sleep(0.2)
    sys.stdout.write("\r" + " " * 46 + "\r")
    sys.stdout.flush()


def main():
    ap = argparse.ArgumentParser(description="菜玩社区 bbs.caigamer.cn 自动签到")
    ap.add_argument("--login", action="store_true", help="只打开浏览器登录并保存登录态，不签到")
    ap.add_argument("--headless", action="store_true", help="无头模式（不弹出浏览器窗口）")
    ap.add_argument("--status", action="store_true", help="只查看签到状态，不执行签到")
    ap.add_argument("--no-pause", action="store_true", help="结束后不等待按键（双击 exe 时默认会停一下）")
    args = ap.parse_args()

    rc = run(args)

    # 双击 exe 时控制台会瞬间消失，这里倒计时几秒再自动关闭；
    # 带参数运行（计划任务、bat 调用）不停留。
    if getattr(sys, "frozen", False) and not args.no_pause and len(sys.argv) <= 1:
        try:
            _wait_exit(load_config().get("auto_close_seconds", 5))
        except Exception:
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
