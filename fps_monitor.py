"""FPS 监控模块 - 基于 PresentMon（零注入外部采集）

通过 Intel 开源 PresentMon 被动订阅 Windows ETW 的 DXGI Present 事件来计算
指定进程的实时帧率。全程不向目标进程注入任何代码/DLL，符合"包体零注入"要求。

工具来源：https://github.com/GameTechDev/PresentMon (MIT License)
随包携带 tools/PresentMon-1.10.0-x64.exe（纯命令行版，无需安装常驻服务）。

设计与 monitor.py 的 CPUMonitorThread 保持同一风格：
- QThread + Event 实现可中断停止
- 通过 pyqtSignal 把数据安全传回主线程
"""
import csv
import os
import sys
import threading
import time
import subprocess

from PyQt5.QtCore import QThread, pyqtSignal

IS_WINDOWS = sys.platform.startswith('win')


def get_presentmon_path() -> str:
    """定位随包携带的 PresentMon 可执行文件

    兼容两种运行场景：
    - 源码直接运行：相对于本文件所在目录
    - PyInstaller 打包后运行：相对于解压临时目录 sys._MEIPASS
    """
    if getattr(sys, 'frozen', False):
        base_dir = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_dir, 'tools', 'PresentMon-1.10.0-x64.exe')


def presentmon_available() -> bool:
    """检查 PresentMon 可执行文件是否存在（Windows 下才有意义）"""
    return IS_WINDOWS and os.path.isfile(get_presentmon_path())


def list_running_exe_names() -> list:
    """枚举当前系统正在运行的进程 exe 文件名（去重、按字母排序）

    供 UI 下拉框展示，方便用户直接选择而不必手输进程名。
    """
    import psutil
    names = set()
    for proc in psutil.process_iter(attrs=['name']):
        try:
            name = proc.info.get('name') or ''
            if name:
                names.add(name)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return sorted(names, key=str.lower)


def list_active_exe_names(active_threshold: float = 0.05) -> list:
    """按「活跃度」排序的进程 exe 名列表

    系统里常有 170+ 个进程，纯字母序会让 UnrealEditor、S1Game 这类目标
    排在最后面，用户要滚很久。这里把 CPU 占用高的排到最前，
    其余仍按字母序追加，保证既不遗漏、又容易找到。

    Args:
        active_threshold: 单核 CPU 百分比超过此值视为「活跃」，
                          会被优先排到列表前部

    Returns:
        进程 exe 名列表（活跃的在前，其余按字母序）
    """
    import psutil
    import time as _time

    # 系统伪进程：其 CPU 值实际代表「空闲率」，排在最前会误导用户
    skip = {'System Idle Process', 'Idle', 'kernel_task'}

    # 第一轮预热：psutil 的 cpu_percent 需要两次调用才有有效值
    for proc in psutil.process_iter(attrs=['name']):
        try:
            proc.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    _time.sleep(0.25)   # 采样窗口，兼顾准确度与启动速度

    # 第二轮：读取真实占用，同名进程取最大值
    usage = {}
    for proc in psutil.process_iter(attrs=['name']):
        try:
            name = proc.info.get('name') or ''
            if not name or name in skip:
                continue
            pct = proc.cpu_percent(None)
            if pct is None:
                continue
            if name not in usage or pct > usage[name]:
                usage[name] = pct
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    active = sorted(
        ((n, c) for n, c in usage.items() if c >= active_threshold),
        key=lambda kv: (-kv[1], kv[0].lower()),
    )
    active_names = [n for n, _ in active]
    active_set = set(active_names)
    rest = sorted((n for n in usage if n not in active_set), key=str.lower)
    return active_names + rest


def probe_target_window(process_name: str) -> dict:
    """探测目标进程的窗口状态，用于诊断「为什么没有帧」

    很多程序（尤其 UE 编辑器）在失焦/最小化时会停止渲染，
    此时 PresentMon 天然抓不到任何 Present，需要把这个原因明确告诉用户，
    而不是让用户以为工具坏了。

    Returns:
        {
          'found': 进程是否在运行,
          'pid': 首个匹配进程的 pid,
          'has_window': 是否存在可见的顶层窗口,
          'is_minimized': 窗口是否最小化,
          'is_foreground': 窗口是否为当前前台窗口,
          'title': 窗口标题,
        }
    """
    result = {'found': False, 'pid': None, 'has_window': False,
              'is_minimized': False, 'is_foreground': False, 'title': ''}
    if not IS_WINDOWS:
        return result

    try:
        import psutil
    except ImportError:
        return result

    target = process_name.lower()
    pids = set()
    for proc in psutil.process_iter(attrs=['pid', 'name']):
        try:
            name = (proc.info.get('name') or '').lower()
            if name == target:
                pids.add(proc.info['pid'])
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    if not pids:
        return result
    result['found'] = True
    result['pid'] = min(pids)

    import ctypes
    import ctypes.wintypes as wt
    u = ctypes.windll.user32
    fg = u.GetForegroundWindow()

    best = None

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, lparam):
        nonlocal best
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        if not u.IsWindowVisible(hwnd):
            return True
        n = u.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        rect = wt.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        area = (rect.right - rect.left) * (rect.bottom - rect.top)
        if best is None or area > best[0]:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            best = (area, hwnd, buf.value)
        return True

    u.EnumWindows(cb, 0)

    if best is not None:
        _, hwnd, title = best
        result['has_window'] = True
        result['title'] = title
        result['is_minimized'] = bool(u.IsIconic(hwnd))
        result['is_foreground'] = (hwnd == fg)

    return result


def diagnose_no_frame(process_name: str) -> tuple:
    """把窗口状态翻译成 (短标签, 详细说明)

    短标签用于状态栏（必须很短，否则会挤压按钮），
    详细说明放 tooltip。
    """
    info = probe_target_window(process_name)

    if not info['found']:
        return ("进程未运行", f"{process_name} 当前没有在运行。")

    if not info['has_window']:
        return ("无可见窗口",
                f"{process_name} 正在运行，但找不到它的可见窗口。\n"
                f"它可能只跑在后台（无界面），这类进程通常不产生画面。")

    if info['is_minimized']:
        return ("窗口已最小化",
                f"{process_name} 的窗口处于最小化状态，已停止渲染画面。\n"
                f"请把它恢复显示后重试。")

    if not info['is_foreground']:
        return ("窗口不在前台",
                f"{process_name} 的窗口「{info['title']}」当前不在前台。\n"
                f"很多程序（尤其 UE 编辑器）失焦后会停止渲染视口，\n"
                f"此时抓不到任何帧属于正常现象。\n\n"
                f"解决办法：\n"
                f"  · 把该窗口切到前台再观察；\n"
                f"  · 或关闭 UE 的「Use Less CPU when in Background」\n"
                f"    （Editor Preferences → General → Performance），\n"
                f"    这样失焦后仍会持续渲染。")

    return ("前台下仍无画面",
            f"{process_name} 窗口在前台且可见，但仍未捕获到画面。\n"
            f"可能它正停在不渲染的阶段（加载中/编译中/主菜单），\n"
            f"或需要以管理员身份运行本工具。")


class FpsAccumulator:
    """把 PresentMon 的 CSV 行累积成 FPS 采样值（纯逻辑，便于单测）

    用法：
        acc = FpsAccumulator()
        acc.feed_header(['Application', 'msBetweenPresents', ...])
        fps = acc.feed_row(['game.exe', '16.67'])   # 返回 None 或 float
    """

    def __init__(self, window_seconds: float = 1.0):
        self._window_seconds = window_seconds
        self._idx_ms_between = None
        self._window = []
        self._window_start = None

    def feed_header(self, header: list) -> bool:
        """解析 CSV 列头，定位 msBetweenPresents 列

        Returns:
            True 表示找到了必需列，可以开始 feed_row
        """
        cleaned = [h.strip().lstrip('\ufeff') for h in header]
        try:
            self._idx_ms_between = cleaned.index('msBetweenPresents')
            return True
        except ValueError:
            self._idx_ms_between = None
            return False

    def feed_row(self, row: list, now: float = None) -> float | None:
        """喂一行数据

        Args:
            row: 已 split 的 CSV 行
            now: 当前时间戳（秒），默认取 time.time()

        Returns:
            None: 窗口未满，继续累积
            float: 窗口满，返回该窗口的平均 FPS
        """
        if self._idx_ms_between is None or self._idx_ms_between >= len(row):
            return None

        if now is None:
            now = time.time()
        if self._window_start is None:
            self._window_start = now

        # 解析失败不影响窗口计时：否则整秒都是脏数据时永远不产出，
        # 界面会卡在旧值上。
        ms_between = None
        try:
            ms_between = float(row[self._idx_ms_between])
        except (ValueError, TypeError, IndexError):
            ms_between = None

        # 只统计有效帧间隔（>0），过滤掉换链/异常样本
        if ms_between is not None and ms_between > 0:
            self._window.append(ms_between)

        if now - self._window_start >= self._window_seconds:
            if self._window:
                avg_ms = sum(self._window) / len(self._window)
                fps = 1000.0 / avg_ms if avg_ms > 0 else 0.0
            else:
                fps = 0.0
            self._window = []
            self._window_start = now
            return fps
        return None


class FPSMonitorThread(QThread):
    """FPS 采集线程：拉起 PresentMon 子进程，解析其 CSV 输出计算目标进程帧率

    不依赖任何对目标进程的代码注入，纯粹通过系统 ETW 被动订阅实现
    （PresentMon 内部机制），因此目标进程本身零改动、零注入。

    Signals:
        fps_signal(float, str): (fps, status)
            status:
                'waiting' - 已启动采集，等待目标进程出现/产生画面；fps 无意义（-1.0）
                'ok'      - 正常采集到数据；fps 为最近 1 秒窗口的平均帧率
                'error'   - 采集失败（进程不存在/权限不足/工具缺失等）；fps 为 -1.0
    """
    fps_signal = pyqtSignal(float, str)

    SAMPLE_WINDOW = 1.0  # 秒，FPS 计算与上报窗口

    def __init__(self, process_name: str, parent=None):
        super().__init__(parent)
        self._process_name = process_name
        self._session_name = 'CPUUsageTrack_FPS'
        self._stop_event = threading.Event()
        self._proc = None
        self._lock = threading.Lock()
        self._latest_fps = -1.0
        self._latest_status = 'waiting'

    def get_latest(self) -> tuple:
        """供主线程随时查询最近一次的 (fps, status)，无需等待信号"""
        with self._lock:
            return self._latest_fps, self._latest_status

    def stop(self):
        """请求停止：通过 PresentMon 的旁书调用终止同名 ETW 会话

        注意：不能用 CTRL_BREAK_EVENT —— 子进程是以 CREATE_NO_WINDOW 启动、
        没有自己的控制台，控制台信号送不到，会导致 PresentMon 变成僵尸进程
        并残留 ETW session。PresentMon 1.10+ 支持 `-terminate_existing
        -session_name X` 由一个独立的短命进程去停掉指定会话，实测 0.1 秒内
        让主进程正常退出（rc=0）且会话被清理干净。
        """
        self._stop_event.set()

        proc = self._proc
        if proc is None or proc.poll() is not None:
            return

        # 旁书调用终止会话。
        # 注意存在竞态：若 PresentMon 主进程刚启动、ETW 会话尚未注册完成，
        # 这一次 terminate 会"打空"，主进程不会退出。所以重试几次再判失败。
        exe_path = get_presentmon_path()
        for attempt in range(3):
            if proc.poll() is not None:
                return  # 已经退出了
            if os.path.isfile(exe_path):
                try:
                    subprocess.run(
                        [exe_path, '-terminate_existing', '-session_name', self._session_name],
                        capture_output=True,
                        timeout=5,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                except Exception:
                    pass
            # 第一次给 0.4s，会话通常已经建立、能立刻响应；
            # 若打空，后续重试间隔逐步放大再强杀。
            try:
                proc.wait(timeout=0.4 if attempt == 0 else 0.8)
                return  # 正常退出
            except Exception:
                continue

        # 兜底：还没退出就强杀。强杀留下的 ETW 会话由下次启动时的
        # -stop_existing_session 自愈（已实测验证有效）。
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception:
            pass

    def _emit_status(self, fps: float, status: str):
        with self._lock:
            self._latest_fps = fps
            self._latest_status = status
        self.fps_signal.emit(fps, status)

    def run(self):
        if not IS_WINDOWS:
            self._emit_status(-1.0, 'error')
            return

        exe_path = get_presentmon_path()
        if not os.path.isfile(exe_path):
            self._emit_status(-1.0, 'error')
            return

        cmd = [
            exe_path,
            '-process_name', self._process_name,
            '-output_stdout',
            '-no_top',
            '-stop_existing_session',  # 自愈：清理上次崩溃残留的同名会话
            '-session_name', self._session_name,
        ]

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW,
                text=True,
                bufsize=1,
                encoding='utf-8',
                errors='ignore',
            )
        except Exception:
            self._emit_status(-1.0, 'error')
            return

        self._emit_status(-1.0, 'waiting')

        acc = FpsAccumulator(self.SAMPLE_WINDOW)
        header_seen = False
        got_any_row = False

        try:
            # 注意：即使收到停止请求也必须继续读到管道 EOF。
            # 若这里 break 掉不读了，PresentMon 被 terminate 后刷新剩余 CSV 时
            # 会因管道缓冲区塞满而阻塞在 write 上永不退出，只能靠强杀收尾。
            # 读完 EOF 的开销很小（终止后管道立即关闭），换来的是优雅退出。
            for raw_line in self._proc.stdout:
                line = raw_line.strip().lstrip('\ufeff')
                if not line:
                    continue
                try:
                    row = next(csv.reader([line]))
                except Exception:
                    continue

                if not header_seen:
                    header_seen = True
                    acc.feed_header(row)
                    continue

                got_any_row = True
                if self._stop_event.is_set():
                    continue  # 已停止：只排空管道，不再计算/上报
                fps = acc.feed_row(row)
                if fps is not None:
                    self._emit_status(fps, 'ok')
        finally:
            # 无论正常读完还是异常退出，都确保子进程不残留
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    subprocess.run(
                        [exe_path, '-terminate_existing', '-session_name', self._session_name],
                        capture_output=True, timeout=5,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                except Exception:
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

        if self._stop_event.is_set():
            return  # 正常停止，不再上报状态

        if not got_any_row:
            # 从未采集到任何有效数据：进程未运行 / 权限不足 / 会话冲突等
            self._emit_status(-1.0, 'error')
