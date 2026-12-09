"""CPU Usage Track - 主窗口

深色主题 PyQt5 桌面应用，pyqtgraph 实时曲线，
控制面板 + 配置区 + 告警日志列表。
"""
import csv
import time
from datetime import datetime

from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QSpinBox, QLineEdit, QListWidget, QListWidgetItem,
    QFileDialog, QFrame, QSizePolicy, QApplication, QCheckBox, QComboBox,
    QMessageBox, QCompleter
)
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QColor, QIcon

from config import AppConfig, default_config
from monitor import CPUMonitorThread
from logger import AlertLogger
from settings_store import UserPrefs
from fps_monitor import (FPSMonitorThread, list_running_exe_names,
                         list_active_exe_names, presentmon_available,
                         diagnose_no_frame)

# Windows PDH 模块（可选）
try:
    from win_pdh import init_cpu_utility, get_cpu_utility
    _HAS_PDH = True
except ImportError:
    _HAS_PDH = False


# ─── 颜色常量 ─────────────────────────────────────────────
BG_DARK = "#0D1117"
BG_MID = "#161B22"
BG_CARD = "#1C2333"
BG_BORDER = "#21262D"
TEXT_PRIMARY = "#E6EDF3"
TEXT_SECONDARY = "#8B949E"
TEXT_DIM = "#484F58"
COLOR_PRIMARY = "#00D4FF"
COLOR_GREEN = "#3FB950"
COLOR_RED = "#F85149"
COLOR_ORANGE = "#D29922"
COLOR_BLUE = "#0078D4"


# ─── 全局 QSS 样式 ────────────────────────────────────────
GLOBAL_QSS = f"""
QMainWindow {{
    background-color: {BG_DARK};
}}
QWidget {{
    color: {TEXT_PRIMARY};
    font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
    font-size: 13px;
}}
QLabel {{
    background: transparent;
}}
QPushButton {{
    border: 1px solid {BG_BORDER};
    border-radius: 6px;
    padding: 8px 20px;
    font-weight: 600;
    font-size: 13px;
    min-width: 80px;
}}
QPushButton:hover {{
    border-color: {COLOR_PRIMARY};
}}
QPushButton:disabled {{
    background-color: {BG_BORDER};
    color: {TEXT_DIM};
    border-color: {BG_BORDER};
}}
QSpinBox {{
    background-color: {BG_CARD};
    border: 1px solid {BG_BORDER};
    border-radius: 4px;
    padding: 4px 8px;
    color: {TEXT_PRIMARY};
    min-width: 60px;
}}
QSpinBox:focus {{
    border-color: {COLOR_PRIMARY};
}}
QSpinBox::up-button, QSpinBox::down-button {{
    background-color: {BG_BORDER};
    border: none;
    width: 16px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {COLOR_PRIMARY};
}}
QComboBox {{
    background-color: {BG_CARD};
    border: 1px solid {BG_BORDER};
    border-radius: 4px;
    padding: 4px 8px;
    color: {TEXT_PRIMARY};
    min-width: 160px;
}}
QComboBox:focus, QComboBox:on {{
    border-color: {COLOR_PRIMARY};
}}
QComboBox::drop-down {{
    width: 0px;
    border: none;
}}
QComboBox QAbstractItemView {{
    background-color: {BG_CARD};
    border: 1px solid {BG_BORDER};
    color: {TEXT_PRIMARY};
    selection-background-color: {COLOR_PRIMARY};
    selection-color: {BG_DARK};
}}
QListWidget {{
    background-color: {BG_MID};
    border: 1px solid {BG_BORDER};
    border-radius: 4px;
    outline: none;
}}
QListWidget::item {{
    padding: 6px 10px;
    border-bottom: 1px solid {BG_BORDER};
}}
QListWidget::item:hover {{
    background-color: {BG_CARD};
}}
QCheckBox {{
    color: {TEXT_SECONDARY};
    font-size: 12px;
    spacing: 4px;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {BG_BORDER};
    border-radius: 3px;
    background-color: {BG_CARD};
}}
QCheckBox::indicator:checked {{
    background-color: {COLOR_PRIMARY};
    border-color: {COLOR_PRIMARY};
}}
QCheckBox::indicator:hover {{
    border-color: {COLOR_PRIMARY};
}}
"""


class _SnapshotThread(QThread):
    """后台线程：采集 CPU Top 20 进程快照

    psutil 的进程 cpu_percent 需要两次调用才有有效值，
    中间需要 sleep ~1 秒。用 QThread + pyqtSignal 避免阻塞主线程。
    """
    finished_signal = pyqtSignal(float, list)

    # 不应出现在 Top 列表中的系统伪进程
    _SKIP_NAMES = {'System Idle Process', 'Idle', 'kernel_task'}

    @staticmethod
    def _get_file_description(exe_path: str) -> str:
        """读取 exe 文件的 FileDescription（中文进程描述名）

        使用 ctypes 调 Windows Version API，零外部依赖。
        失败时返回空字符串。
        """
        if not exe_path:
            return ''
        try:
            import ctypes
            from ctypes import wintypes

            version_dll = ctypes.windll.version

            # GetFileVersionInfoSizeW
            size = version_dll.GetFileVersionInfoSizeW(exe_path, None)
            if not size:
                return ''

            # GetFileVersionInfoW
            buf = ctypes.create_string_buffer(size)
            if not version_dll.GetFileVersionInfoW(exe_path, 0, size, buf):
                return ''

            # VerQueryValueW - 先查翻译表
            p_translate = ctypes.c_void_p()
            translate_len = wintypes.UINT()
            if not version_dll.VerQueryValueW(
                buf, r'\VarFileInfo\Translation',
                ctypes.byref(p_translate), ctypes.byref(translate_len)
            ):
                return ''

            if translate_len.value < 4:
                return ''

            # 读取 language + codepage
            lang = ctypes.cast(p_translate, ctypes.POINTER(wintypes.WORD))[0]
            codepage = ctypes.cast(p_translate, ctypes.POINTER(wintypes.WORD))[1]

            # VerQueryValueW - 查 FileDescription
            sub_block = f'\\StringFileInfo\\{lang:04x}{codepage:04x}\\FileDescription'
            p_desc = ctypes.c_wchar_p()
            desc_len = wintypes.UINT()
            if not version_dll.VerQueryValueW(
                buf, sub_block,
                ctypes.byref(p_desc), ctypes.byref(desc_len)
            ):
                return ''

            return p_desc.value.strip() if p_desc.value else ''
        except Exception:
            return ''

    def run(self):
        import psutil as _psutil
        import time as _time
        import os as _os

        num_cores = _psutil.cpu_count(logical=True) or 1

        # 初始化 PDH（用于总体 CPU，与任务管理器一致）
        use_pdh = False
        if _HAS_PDH:
            use_pdh = init_cpu_utility()

        # ── 第一轮：预热，收集进程快照 ──
        _psutil.cpu_percent(interval=None)

        proc_snapshot = {}  # pid -> (proc, name, exe_path)
        for proc in _psutil.process_iter():
            try:
                pid = proc.pid
                if pid == 0:
                    continue
                proc.cpu_percent()
                try:
                    raw_name = proc.name() or ''
                except (_psutil.NoSuchProcess, _psutil.AccessDenied):
                    raw_name = ''
                try:
                    exe_path = proc.exe() or ''
                except (_psutil.NoSuchProcess, _psutil.AccessDenied):
                    exe_path = ''
                proc_snapshot[pid] = (proc, raw_name, exe_path)
            except (_psutil.NoSuchProcess, _psutil.AccessDenied, _psutil.ZombieProcess):
                continue

        # ── 等待采样窗口 ──
        _time.sleep(1.0)

        # ── 第二轮：采集真实值 ──
        # 总体 CPU：优先 PDH Utility（与任务管理器一致）
        psu_time = _psutil.cpu_percent(interval=None)

        if use_pdh:
            cpu_pct = get_cpu_utility()
            if cpu_pct < 0:
                cpu_pct = psu_time
        else:
            cpu_pct = psu_time

        # 先收集所有进程的原始 CPU 值
        raw_procs = []
        raw_sum = 0.0
        for pid, (proc, raw_name, exe_path) in proc_snapshot.items():
            try:
                pct = proc.cpu_percent()
                if pct is None:
                    continue

                name = raw_name
                if not name and exe_path:
                    name = _os.path.basename(exe_path)
                if not name:
                    name = f'[PID:{pid}]'

                if name in self._SKIP_NAMES:
                    continue

                raw_pct = pct / num_cores
                raw_sum += raw_pct

                display_name = self._get_file_description(exe_path) or name
                raw_procs.append({
                    'pid': pid,
                    'name': display_name,
                    'raw_pct': raw_pct
                })
            except (_psutil.NoSuchProcess, _psutil.AccessDenied, _psutil.ZombieProcess):
                continue

        # 按比例分配：进程 CPU = (raw_pct / raw_sum) * total_cpu
        # 保证进程累加值 = 总体 CPU，不存在 freq_factor 波动
        procs = []
        for p in raw_procs:
            if raw_sum > 0.01:
                adjusted_pct = p['raw_pct'] / raw_sum * cpu_pct
            else:
                adjusted_pct = p['raw_pct']
            procs.append({
                'pid': p['pid'],
                'name': p['name'],
                'cpu_percent': round(min(100.0, adjusted_pct), 2)
            })

        procs.sort(key=lambda x: x['cpu_percent'], reverse=True)

        # 显式清理进程对象引用，释放 psutil.Process 内部缓存
        proc_snapshot.clear()
        raw_procs.clear()

        self.finished_signal.emit(cpu_pct, procs[:20])


class MainWindow(QMainWindow):
    """主窗口"""

    def __init__(self):
        super().__init__()
        self._config = default_config()
        # 用户偏好：沿用上次的采样参数（首次运行为默认值）
        self._prefs = UserPrefs()
        self._config.interval = self._prefs.interval(self._config.interval)
        self._config.threshold = self._prefs.threshold(self._config.threshold)
        self._config.log_cooldown = self._prefs.cooldown(self._config.log_cooldown)
        self._monitor_thread = None
        self._alert_logger = AlertLogger(self._config.log_dir)

        # FPS 监控（零注入，基于 PresentMon 外部采集）
        self._fps_thread = None          # FPSMonitorThread 实例
        self._fps_target_process = ""    # 用户选择的目标进程 exe 名
        self._fps_enabled = False        # 是否已启用 FPS 监控（选中了目标进程并点了「监控」）
        self._last_fps_color = None
        self._fps_started_at = 0.0       # 本次 FPS 监控启动时间（用于等待超时提示）
        self._fps_got_any_data = False   # 是否已经采到过有效帧率
        self._fps_warned = False         # 是否已给出过「长时间无画面」提示（防重复刷）

        self._start_time = None
        self._alert_count = 0
        self._is_running = False
        self._is_paused = False
        self._paused_duration = 0.0  # 暂停期间累积的时长（秒）
        self._pause_start = None     # 本次暂停开始时间
        self._last_cpu_color = None  # CPU 显示颜色缓存，避免每秒重设样式
        self._chart_enabled = False  # 曲线绘制开关，默认关闭

        # chart 相关对象（延迟创建，勾选时才分配）
        self._chart_widget = None    # pg.PlotWidget 实例
        self._curve = None
        self._baseline = None
        self._fill = None
        self._threshold_line = None
        self._ts_buf = None          # numpy 时间戳缓冲区
        self._cpu_buf = None         # numpy CPU 缓冲区
        self._x_buf = None           # numpy 相对时间缓冲区
        self._baseline_zeros = None  # numpy 基线零数组
        self._buf_count = 0
        self._max_points = self._config.max_data_points
        self._chart_dirty = False

        # 运行时长定时器
        self._duration_timer = QTimer(self)
        self._duration_timer.setInterval(1000)
        self._duration_timer.timeout.connect(self._update_duration)

        # 曲线刷新定时器（延迟启动）
        self._chart_timer = QTimer(self)
        self._chart_timer.setInterval(2000)
        self._chart_timer.timeout.connect(self._refresh_chart)

        # FPS 监控看门狗：检测「迟迟抓不到画面」并给出排查提示
        self._fps_watchdog_timer = QTimer(self)
        self._fps_watchdog_timer.setInterval(3000)
        self._fps_watchdog_timer.timeout.connect(self._on_fps_watchdog)

        # 目标固定，不再需要切换防抖；保留 pending 变量仅为兼容旧引用
        self._pending_fps_target = None

        self._init_ui()
        self._apply_styles()
        self._update_button_states()

    def _init_ui(self):
        """构建 UI 布局"""
        self.setWindowTitle("CPU Usage Track")
        self.setMinimumSize(1024, 640)
        self.resize(1200, 700)
        # 恢复上次的窗口大小/位置（超出屏幕时 Qt 会自动约束回来）
        saved_geo = self._prefs.window_geometry()
        if saved_geo is not None:
            self.restoreGeometry(saved_geo)

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(16, 12, 16, 12)
        main_layout.setSpacing(10)

        # ── 区块1：顶部标题与数据概览 ──
        header = self._create_header()
        main_layout.addWidget(header)

        # ── 区块2：图表区域（占位容器，chart 延迟创建）──
        self._chart_container = QFrame()
        self._chart_container.setStyleSheet(f"background-color: {BG_DARK}; border-radius: 4px;")
        self._chart_container_layout = QVBoxLayout(self._chart_container)
        self._chart_container_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self._chart_container, stretch=6)

        # ── 区块3：告警日志列表 ──
        alert_section = self._create_alert_section()
        main_layout.addWidget(alert_section, stretch=2)

        # ── 区块4：底部控制面板 ──
        control = self._create_control_panel()
        main_layout.addWidget(control)

    # ─── 区块1：顶部标题与数据卡片 ─────────────────────────

    def _create_header(self) -> QWidget:
        header = QFrame()
        header.setStyleSheet(f"background-color: {BG_MID}; border-radius: 8px;")
        header.setFixedHeight(80)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 0, 20, 0)

        # 标题
        title = QLabel("CPU Usage Track")
        title.setFont(QFont("Segoe UI", 22, QFont.Bold))
        title.setStyleSheet(f"color: {TEXT_PRIMARY};")
        layout.addWidget(title)

        layout.addStretch()

        # 数据卡片
        self._cpu_label = self._make_stat_card("CPU", "0.0%")
        self._fps_label = self._make_stat_card("目标进程 FPS", "未监控")
        self._duration_label = self._make_stat_card("运行时长", "00:00:00")
        self._alert_label = self._make_stat_card("告警次数", "0")

        layout.addWidget(self._cpu_label['frame'])
        layout.addWidget(self._fps_label['frame'])
        layout.addWidget(self._duration_label['frame'])
        layout.addWidget(self._alert_label['frame'])

        return header

    def _make_stat_card(self, title: str, value: str) -> dict:
        frame = QFrame()
        frame.setFixedSize(140, 56)
        frame.setStyleSheet(
            f"background-color: {BG_CARD}; border: 1px solid {BG_BORDER}; border-radius: 8px;"
        )
        vbox = QVBoxLayout(frame)
        vbox.setContentsMargins(10, 4, 10, 4)
        vbox.setSpacing(0)

        lbl_title = QLabel(title)
        lbl_title.setFont(QFont("Segoe UI", 9))
        lbl_title.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none;")
        lbl_title.setAlignment(Qt.AlignCenter)

        lbl_value = QLabel(value)
        lbl_value.setFont(QFont("Segoe UI", 18, QFont.Bold))
        lbl_value.setStyleSheet(f"color: {COLOR_PRIMARY}; border: none;")
        lbl_value.setAlignment(Qt.AlignCenter)

        vbox.addWidget(lbl_title)
        vbox.addWidget(lbl_value)
        return {'frame': frame, 'title': lbl_title, 'value': lbl_value}

    # ─── 区块2：实时曲线图 ─────────────────────────────────

    def _create_chart_widget(self):
        """延迟创建 pyqtgraph 图表（仅在勾选「显示曲线」时调用）"""
        import pyqtgraph as pg
        import numpy as np

        # 配置 pyqtgraph 低开销模式
        pg.setConfigOptions(antialias=False, useOpenGL=False)

        chart = pg.PlotWidget()
        chart.setBackground(BG_DARK)
        chart.showGrid(x=True, y=True, alpha=0.15)
        chart.setYRange(0, 100, padding=0.02)
        chart.setXRange(0, 60, padding=0)
        chart.enableAutoRange(axis='x', enable=False)
        chart.setMouseEnabled(x=False, y=False)
        chart.hideButtons()

        # 坐标轴样式
        for axis_name in ['left', 'bottom']:
            axis = chart.getAxis(axis_name)
            axis.setPen(pg.mkPen(color=BG_BORDER))
            axis.setTextPen(pg.mkPen(color=TEXT_SECONDARY))
            axis.setStyle(tickFont=QFont("Segoe UI", 9))

        chart.getAxis('left').setLabel('CPU %', color=TEXT_SECONDARY)
        chart.getAxis('bottom').setLabel('时间', color=TEXT_SECONDARY)

        # 曲线
        pen = pg.mkPen(color=COLOR_PRIMARY, width=2)
        self._curve = chart.plot([], [], pen=pen, clipToView=True, skipFiniteCheck=True)

        # 填充基线
        self._baseline = pg.PlotDataItem([], [])

        # 填充区域
        self._fill = pg.FillBetweenItem(
            self._curve,
            self._baseline,
            brush=pg.mkBrush(0, 212, 255, 30)
        )
        chart.addItem(self._fill)

        # 阈值线
        self._threshold_line = pg.InfiniteLine(
            pos=self._config.threshold,
            angle=0,
            movable=True,
            bounds=[1, 100],
            pen=pg.mkPen(color=COLOR_RED, width=1, style=Qt.DashLine),
            hoverPen=pg.mkPen(color=COLOR_RED, width=2, style=Qt.DashLine),
            label=f'阈值 {self._config.threshold:.0f}%',
            labelOpts={'color': COLOR_RED, 'position': 0.95, 'fill': (13, 17, 23, 180)}
        )
        self._threshold_line.sigPositionChanged.connect(self._on_threshold_dragging)
        self._threshold_line.sigPositionChangeFinished.connect(self._on_threshold_drag_finished)
        chart.addItem(self._threshold_line)

        # 分配 numpy 缓冲区
        self._ts_buf = np.empty(self._max_points, dtype=np.float64)
        self._cpu_buf = np.empty(self._max_points, dtype=np.float64)
        self._x_buf = np.empty(self._max_points, dtype=np.float64)
        self._baseline_zeros = np.zeros(self._max_points, dtype=np.float64)
        self._buf_count = 0

        self._chart_widget = chart
        return chart

    def _destroy_chart_widget(self):
        """销毁 pyqtgraph 图表，释放所有关联内存"""
        if self._chart_widget is None:
            return

        # 从容器中移除
        self._chart_container_layout.removeWidget(self._chart_widget)

        # 断开信号
        if self._threshold_line is not None:
            try:
                self._threshold_line.sigPositionChanged.disconnect(self._on_threshold_dragging)
            except TypeError:
                pass
            try:
                self._threshold_line.sigPositionChangeFinished.disconnect(self._on_threshold_drag_finished)
            except TypeError:
                pass

        # 清空曲线数据（释放 pyqtgraph 内部的 numpy copy）
        if self._curve is not None:
            self._curve.setData([], [])
        if self._baseline is not None:
            self._baseline.setData([], [])

        # 销毁 widget（这会递归销毁所有子 item）
        self._chart_widget.close()
        self._chart_widget.deleteLater()
        self._chart_widget = None
        self._curve = None
        self._baseline = None
        self._fill = None
        self._threshold_line = None

        # 释放 numpy 缓冲区
        self._ts_buf = None
        self._cpu_buf = None
        self._x_buf = None
        self._baseline_zeros = None
        self._buf_count = 0

        # 强制 GC
        import gc
        gc.collect()

    # ─── 区块3：告警日志列表 ────────────────────────────────

    def _create_alert_section(self) -> QWidget:
        container = QFrame()
        container.setStyleSheet(f"background-color: transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        label = QLabel("告警日志")
        label.setFont(QFont("Segoe UI", 12, QFont.Bold))
        label.setStyleSheet(f"color: {TEXT_SECONDARY};")
        layout.addWidget(label)

        self._alert_list = QListWidget()
        self._alert_list.setMinimumHeight(80)
        self._alert_list.itemDoubleClicked.connect(self._on_alert_item_double_clicked)
        # 占位提示
        self._alert_placeholder = QLabel("暂无告警记录")
        self._alert_placeholder.setAlignment(Qt.AlignCenter)
        self._alert_placeholder.setStyleSheet(f"color: {TEXT_DIM}; font-size: 12px;")

        layout.addWidget(self._alert_list)
        layout.addWidget(self._alert_placeholder)
        self._alert_placeholder.setVisible(True)
        self._alert_list.setVisible(True)

        return container

    # ─── 区块4：底部控制面板 ────────────────────────────────

    def _create_control_panel(self) -> QWidget:
        panel = QFrame()
        panel.setFixedHeight(104)
        panel.setStyleSheet(
            f"background-color: {BG_MID}; border-radius: 8px;"
        )
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(16, 8, 16, 8)
        outer.setSpacing(6)

        row1 = QWidget()
        layout = QHBoxLayout(row1)
        layout.setContentsMargins(0, 0, 0, 0)

        # ── 按钮组（含 hover/pressed 交互效果）──
        def _btn_qss(bg: str, hover: str, pressed: str) -> str:
            return (
                f"QPushButton {{ background-color: {bg}; color: white; border: none; }}"
                f"QPushButton:hover {{ background-color: {hover}; }}"
                f"QPushButton:pressed {{ background-color: {pressed}; }}"
                f"QPushButton:disabled {{ background-color: {BG_BORDER}; color: {TEXT_DIM}; }}"
            )

        self._btn_start = QPushButton("▶ 开始")
        self._btn_start.setStyleSheet(_btn_qss(COLOR_GREEN, "#4FCF60", "#2EA043"))
        self._btn_start.setCursor(Qt.PointingHandCursor)
        self._btn_start.clicked.connect(self._on_start)

        self._btn_pause = QPushButton("⏸ 中断")
        self._btn_pause.setStyleSheet(_btn_qss(COLOR_ORANGE, "#E0A82E", "#B88A1A"))
        self._btn_pause.setCursor(Qt.PointingHandCursor)
        self._btn_pause.clicked.connect(self._on_pause_resume)

        self._btn_save = QPushButton("💾 保存")
        self._btn_save.setStyleSheet(_btn_qss(COLOR_BLUE, "#1A8AE5", "#006ABF"))
        self._btn_save.setCursor(Qt.PointingHandCursor)
        self._btn_save.clicked.connect(self._on_save)

        self._btn_snapshot = QPushButton("📋 快照")
        self._btn_snapshot.setStyleSheet(_btn_qss("#6E40C9", "#8256D9", "#5A30A8"))
        self._btn_snapshot.setCursor(Qt.PointingHandCursor)
        self._btn_snapshot.clicked.connect(self._on_snapshot)

        self._btn_stop = QPushButton("⏹ 停止")
        self._btn_stop.setStyleSheet(_btn_qss(COLOR_RED, "#FF6B61", "#D63D33"))
        self._btn_stop.setCursor(Qt.PointingHandCursor)
        self._btn_stop.clicked.connect(self._on_stop)

        for btn in [self._btn_start, self._btn_pause, self._btn_save, self._btn_snapshot, self._btn_stop]:
            layout.addWidget(btn)

        layout.addStretch()

        # ── 配置区 ──
        config_label1 = QLabel("采样间隔:")
        config_label1.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self._edit_interval = QLineEdit()
        self._edit_interval.setFixedWidth(80)
        self._edit_interval.setText(f"{self._config.interval}")
        self._edit_interval.setPlaceholderText("秒")
        self._edit_interval.setAlignment(Qt.AlignCenter)
        self._edit_interval.setStyleSheet(
            f"background-color: {BG_CARD}; border: 1px solid {BG_BORDER}; "
            f"border-radius: 4px; padding: 4px 8px; color: {TEXT_PRIMARY};"
        )
        self._edit_interval.returnPressed.connect(self._on_interval_confirmed)

        config_label2 = QLabel("告警阈值:")
        config_label2.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self._spin_threshold = QSpinBox()
        self._spin_threshold.setRange(1, 100)
        self._spin_threshold.setValue(int(self._config.threshold))
        self._spin_threshold.setSuffix(" %")
        self._spin_threshold.valueChanged.connect(self._on_threshold_changed)

        layout.addWidget(config_label1)
        layout.addWidget(self._edit_interval)
        layout.addSpacing(12)
        layout.addWidget(config_label2)
        layout.addWidget(self._spin_threshold)
        layout.addSpacing(12)

        config_label3 = QLabel("告警间隔:")
        config_label3.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self._spin_cooldown = QSpinBox()
        self._spin_cooldown.setRange(5, 600)
        self._spin_cooldown.setValue(int(self._config.log_cooldown))
        self._spin_cooldown.setSuffix(" 秒")
        self._spin_cooldown.setToolTip("连续两次告警之间的最小间隔（秒），防止高 CPU 时疯狂刷日志")
        self._spin_cooldown.valueChanged.connect(self._on_cooldown_changed)

        layout.addWidget(config_label3)
        layout.addWidget(self._spin_cooldown)
        layout.addStretch()

        outer.addWidget(row1)

        # ── 第二行：帧率监控状态（目标固定，随 CPU 录制自动启停） ──
        #
        # 设计变更：不再提供进程选择。目标写死在 config.fps_target，
        # 点「开始」录制 CPU 时自动开始采集，「停止」时自动结束。
        row2 = QWidget()
        fps_layout = QHBoxLayout(row2)
        fps_layout.setContentsMargins(0, 0, 0, 0)

        fps_label = QLabel("帧率监控:")
        fps_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        fps_layout.addWidget(fps_label)

        # 固定的目标进程名：只读展示，让用户知道在监控谁
        self._fps_target_label = QLabel(self._config.fps_target)
        self._fps_target_label.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: 600;")
        self._fps_target_label.setToolTip(
            f"固定监控：{self._config.fps_target}\n"
            f"点「▶ 开始」录制 CPU 时会自动开始采集帧率，无需单独操作。\n"
            f"目标尚未启动也没关系，它启动后会自动接上。")
        fps_layout.addWidget(self._fps_target_label)

        self._fps_status_label = QLabel("未启动")
        self._fps_status_label.setStyleSheet(f"color: {TEXT_DIM}; font-size: 12px;")
        # Ignored：空间不足时主动让位，不挤压右侧控件
        self._fps_status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._fps_status_label.setMinimumWidth(0)
        self._fps_status_label.setToolTip("帧率采集状态")
        fps_layout.addWidget(self._fps_status_label, 1)

        # ── 曲线开关 ──
        self._chk_chart = QCheckBox("显示曲线")
        self._chk_chart.setToolTip(
            "勾选后延迟加载 pyqtgraph + numpy 绘制实时曲线，\n"
            "内存会增加约 40–60 MB；取消勾选会销毁图表并释放内存。")
        self._chk_chart.setChecked(False)
        self._chk_chart.stateChanged.connect(self._on_chart_toggle)
        fps_layout.addWidget(self._chk_chart)

        # 恢复上次的曲线开关状态（延迟到窗口显示后，避免启动就加载 pyqtgraph）
        QTimer.singleShot(350, self._restore_chart_pref)

        outer.addWidget(row2)

        # 目标固定，启动时只检查一次工具是否可用
        if not presentmon_available():
            self._set_fps_status(
                "工具缺失",
                "未找到内置 PresentMon，帧率采集不可用（CPU 监控不受影响）",
                COLOR_ORANGE)

        return panel

    # ─── 样式 ──────────────────────────────────────────────

    def _apply_styles(self):
        self.setStyleSheet(GLOBAL_QSS)

    # ─── 按钮状态管理 ──────────────────────────────────────

    def _update_button_states(self):
        if not self._is_running:
            # 停止状态
            self._btn_start.setEnabled(True)
            self._btn_pause.setEnabled(False)
            self._btn_save.setEnabled(self._buf_count > 0)
            self._btn_stop.setEnabled(False)
        elif self._is_paused:
            # 暂停状态
            self._btn_start.setEnabled(False)
            self._btn_pause.setEnabled(True)
            self._btn_pause.setText("▶ 恢复")
            self._btn_save.setEnabled(True)
            self._btn_stop.setEnabled(True)
        else:
            # 运行中
            self._btn_start.setEnabled(False)
            self._btn_pause.setEnabled(True)
            self._btn_pause.setText("⏸ 中断")
            self._btn_save.setEnabled(True)
            self._btn_stop.setEnabled(True)

    # ─── 帧率监控（零注入，基于 PresentMon 外部采集）──────────
    #
    # 目标固定为 config.fps_target，界面不提供进程选择：
    # 点「开始」录制 CPU 时自动开始采集，暂停/停止时同步处理。

    def _set_fps_status(self, short: str, detail: str = "", color: str = None):
        """设置帧率状态标签

        标签只放极短的状态词（避免挤占第二行宽度），
        完整原因放进 tooltip，鼠标悬停即可看到。
        """
        self._fps_status_label.setText(short)
        self._fps_status_label.setToolTip(detail or short)
        self._fps_status_label.setStyleSheet(
            f"color: {color or TEXT_SECONDARY}; font-size: 12px;")

    def _start_fps_auto(self):
        """随 CPU 录制自动开始帧率采集（目标固定，全程无交互）

        不做「进程是否存在」的检查，也不弹任何对话框：
        - 目标已在运行 → 立刻能采到数据
        - 目标还没启动 → PresentMon 会持续等待（已实测），它起来后自动接上
        """
        if self._fps_enabled:
            return

        process_name = (self._config.fps_target or "").strip()
        if not process_name:
            self._set_fps_status(
                "未配置", "config.fps_target 为空，无法采集帧率", COLOR_ORANGE)
            return
        if not process_name.lower().endswith(".exe"):
            process_name += ".exe"

        if not presentmon_available():
            self._set_fps_status(
                "工具缺失", "未找到内置 PresentMon，无法采集帧率", COLOR_ORANGE)
            return

        self._fps_target_process = process_name
        self._fps_enabled = True
        self._fps_started_at = time.time()
        self._fps_got_any_data = False
        self._fps_warned = False
        self._last_fps_color = None
        self._pending_fps_target = None

        self._fps_label['value'].setText("采集中…")
        self._fps_label['value'].setStyleSheet(f"color: {TEXT_SECONDARY}; border: none;")
        self._set_fps_status("采集中…", f"正在对 {process_name} 启动 ETW 帧率采集")

        self._fps_thread = FPSMonitorThread(process_name)
        self._fps_thread.fps_signal.connect(self._on_fps_data)
        self._fps_thread.start()
        self._fps_watchdog_timer.start()

    def _stop_fps_auto(self, paused: bool = False):
        """随 CPU 暂停/停止收掉帧率采集

        Args:
            paused: True = 只是中断（状态显示「已暂停」）
                    False = 彻底停止（状态显示「未启动」）
        """
        self._fps_watchdog_timer.stop()
        if self._fps_thread is not None:
            try:
                self._fps_thread.fps_signal.disconnect(self._on_fps_data)
            except TypeError:
                pass
            self._fps_thread.stop()
            self._fps_thread.wait(3000)
            self._fps_thread.deleteLater()
            self._fps_thread = None

        self._fps_enabled = False
        self._fps_got_any_data = False
        self._fps_warned = False
        self._last_fps_color = None
        self._pending_fps_target = None

        self._fps_label['value'].setText("已暂停" if paused else "未监控")
        self._fps_label['value'].setStyleSheet(f"color: {TEXT_SECONDARY}; border: none;")
        if paused:
            self._set_fps_status("已暂停", "CPU 录制已中断，帧率采集同步暂停")
        else:
            self._set_fps_status("未启动", "点「▶ 开始」后会随 CPU 录制自动采集")

    def _on_fps_watchdog(self):
        """等待超时提示：迟迟抓不到 Present 时给出可操作的排查方向"""
        if not self._fps_enabled or self._fps_got_any_data:
            return
        waited = time.time() - self._fps_started_at
        if waited >= 15 and not self._fps_warned:
            self._fps_warned = True
            # 用窗口状态探测给出确定原因，而不是罗列一堆猜测
            try:
                short, detail = diagnose_no_frame(self._fps_target_process)
            except Exception:
                short = f"无画面 {int(waited)}s"
                detail = (f"已等待 {int(waited)} 秒仍未捕获到 "
                          f"{self._fps_target_process} 的画面呈现。")
            self._set_fps_status(short, detail, COLOR_ORANGE)

    def _on_fps_data(self, fps: float, status: str):
        """接收 FPS 数据（主线程 slot）"""
        if status == 'waiting':
            self._fps_label['value'].setText("等待画面…")
            self._fps_label['value'].setStyleSheet(f"color: {TEXT_SECONDARY}; border: none;")
            self._set_fps_status(
                "等待画面…",
                f"已开始采集，正在等待 {self._fps_target_process} 产生第一个画面。\n"
                f"如果长时间无数据，确认该进程确实在渲染（未最小化、不在加载界面）。")
            return

        if status == 'error':
            self._fps_label['value'].setText("采集失败")
            self._fps_label['value'].setStyleSheet(f"color: {COLOR_RED}; border: none;")
            self._set_fps_status(
                "采集失败",
                f"无法采集 {self._fps_target_process} 的帧率。\n"
                f"常见原因：进程未运行 / 权限不足 / ETW 会话冲突。\n"
                f"可尝试以管理员身份运行本工具。",
                COLOR_RED)
            self._fps_status_label.setStyleSheet(f"color: {COLOR_RED}; font-size: 12px;")
            return

        # status == 'ok'
        self._fps_got_any_data = True
        self._fps_watchdog_timer.stop()
        # 颜色必须按「显示出来的值」判断，否则 59.97 会显示成 "60.0" 却染成橙色，
        # 用户看到的是"60.0 为什么是橙色"。四舍五入后再比较即可对齐。
        shown = round(fps, 1)
        self._fps_label['value'].setText(f"{shown:.1f}")
        if shown < 30:
            color = COLOR_RED
        elif shown < 60:
            color = COLOR_ORANGE
        else:
            color = COLOR_GREEN
        if color != self._last_fps_color:
            self._last_fps_color = color
            self._fps_label['value'].setStyleSheet(f"color: {color}; border: none;")
        self._set_fps_status(
            "监控中",
            f"正在监控 {self._fps_target_process}（1 秒窗口平均帧率）")

    def _get_current_fps_snapshot(self) -> dict | None:
        """供告警日志使用：返回当前 FPS 监控快照，未启用则返回 None"""
        if not self._fps_enabled or self._fps_thread is None:
            return None
        fps, status = self._fps_thread.get_latest()
        return {
            'process': self._fps_target_process,
            'fps': fps,
            'status': status,
        }

    # ─── 控制操作 ──────────────────────────────────────────

    def _on_start(self):
        """开始监控"""
        self._buf_count = 0  # 重置缓冲区（无需清空数组，count 控制有效范围）
        self._chart_dirty = False
        self._alert_count = 0
        self._alert_label['value'].setText("0")
        self._start_time = time.time()
        self._is_running = True
        self._is_paused = False
        self._paused_duration = 0.0
        self._pause_start = None

        # 创建并启动工作线程
        self._monitor_thread = CPUMonitorThread()
        self._monitor_thread.update_config(
            self._config.interval,
            self._config.threshold,
            self._config.log_cooldown,
            self._config.alert_consecutive
        )
        self._monitor_thread.cpu_data_signal.connect(self._on_cpu_data)
        self._monitor_thread.alert_signal.connect(self._on_alert)
        self._monitor_thread.start()

        self._duration_timer.start()
        if self._chart_enabled:
            self._chart_timer.start()
        self._update_button_states()

        # 帧率采集跟随录制自动开始（目标固定，无需用户操作）
        self._start_fps_auto()

    def _on_pause_resume(self):
        """中断/恢复"""
        if not self._monitor_thread:
            return
        if self._is_paused:
            # 恢复：累加本次暂停时长
            if self._pause_start is not None:
                self._paused_duration += time.time() - self._pause_start
                self._pause_start = None
            self._monitor_thread.resume()
            self._is_paused = False
            self._duration_timer.start()
            if self._chart_enabled:
                self._chart_timer.start()
            self._start_fps_auto()      # 恢复录制时一并恢复帧率采集
        else:
            # 暂停：记录暂停开始时间
            self._pause_start = time.time()
            self._monitor_thread.pause()
            self._is_paused = True
            self._duration_timer.stop()
            self._chart_timer.stop()
            self._stop_fps_auto(paused=True)   # 中断录制时同步暂停帧率采集
        self._update_button_states()

    def _on_save(self):
        """保存数据为 CSV"""
        if self._buf_count == 0 or self._ts_buf is None:
            return
        filepath, _ = QFileDialog.getSaveFileName(
            self, "保存监控数据", f"cpu_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV 文件 (*.csv)"
        )
        if filepath:
            count = self._buf_count
            with open(filepath, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['timestamp', 'datetime', 'cpu_percent'])
                for i in range(count):
                    ts = self._ts_buf[i]
                    cpu = self._cpu_buf[i]
                    dt = datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')
                    writer.writerow([f"{ts:.3f}", dt, f"{cpu:.1f}"])

    def _on_snapshot(self):
        """手动快照：抓取 Top 20 进程并写入 .md 文件

        进程的 cpu_percent 需要两次采样才有有效值：
        用 _SnapshotThread (QThread + pyqtSignal) 在后台执行，不阻塞 UI。
        """
        # 禁用按钮防重复点击
        self._btn_snapshot.setEnabled(False)
        self._btn_snapshot.setText("📋 采集中…")

        self._snapshot_thread = _SnapshotThread()
        self._snapshot_thread.finished_signal.connect(self._finish_snapshot)
        self._snapshot_thread.start()

    def _finish_snapshot(self, cpu_pct: float, top20: list):
        """快照完成回调（主线程，由 _SnapshotThread 信号触发）"""
        # 写入 .md 文件
        filepath = self._alert_logger.write_snapshot(cpu_pct, top20)
        filename = filepath.split('/')[-1].split('\\')[-1]

        # 在告警列表中显示反馈
        now_str = datetime.now().strftime('%H:%M:%S')
        item_text = f"📋 [{now_str}] 快照已保存 | Top {len(top20)} 进程 | {filename}"
        item = QListWidgetItem(item_text)
        item.setForeground(QColor("#6E40C9"))
        item.setData(Qt.UserRole, filepath)
        self._alert_list.insertItem(0, item)
        self._alert_placeholder.setVisible(False)

        # 恢复按钮
        self._btn_snapshot.setEnabled(True)
        self._btn_snapshot.setText("📋 快照")

        # 清理线程引用（deleteLater 确保 C++ 端资源释放）
        if self._snapshot_thread is not None:
            self._snapshot_thread.deleteLater()
        self._snapshot_thread = None

    def _on_stop(self):
        """停止监控"""
        if not self._monitor_thread:
            return

        # 先断开信号，防止线程在 stop/wait 期间发射信号到已销毁的 UI
        try:
            self._monitor_thread.cpu_data_signal.disconnect(self._on_cpu_data)
        except TypeError:
            pass
        try:
            self._monitor_thread.alert_signal.disconnect(self._on_alert)
        except TypeError:
            pass

        self._monitor_thread.stop()
        self._monitor_thread.wait(3000)  # 等待线程结束，最多 3 秒
        self._monitor_thread.deleteLater()
        self._monitor_thread = None

        self._duration_timer.stop()
        self._chart_timer.stop()
        self._is_running = False
        self._is_paused = False
        self._start_time = None
        self._paused_duration = 0.0
        self._pause_start = None
        self._update_button_states()

        # 录制结束，帧率采集一并停止
        self._stop_fps_auto(paused=False)

    # ─── 数据接收 Slots ────────────────────────────────────

    def _on_cpu_data(self, timestamp: float, cpu_percent: float):
        """接收 CPU 数据（主线程 slot）— 不显示曲线时零开销"""
        # 只有 chart 存在且启用时才写缓冲区
        if self._chart_enabled and self._ts_buf is not None:
            n = self._buf_count
            if n < self._max_points:
                self._ts_buf[n] = timestamp
                self._cpu_buf[n] = cpu_percent
                self._buf_count = n + 1
            else:
                self._ts_buf[:-1] = self._ts_buf[1:]
                self._cpu_buf[:-1] = self._cpu_buf[1:]
                self._ts_buf[-1] = timestamp
                self._cpu_buf[-1] = cpu_percent
            self._chart_dirty = True

        # 更新 CPU 数值显示（仅颜色变化时重设样式）
        self._cpu_label['value'].setText(f"{cpu_percent:.2f}%")
        if cpu_percent < 60:
            color = COLOR_GREEN
        elif cpu_percent < 90:
            color = COLOR_ORANGE
        else:
            color = COLOR_RED
        if color != self._last_cpu_color:
            self._last_cpu_color = color
            self._cpu_label['value'].setStyleSheet(f"color: {color}; border: none;")

    def _refresh_chart(self):
        """定时刷新曲线（由 _chart_timer 驱动，每 2 秒一次）"""
        if not self._chart_dirty or not self._chart_enabled or self._chart_widget is None:
            return
        self._chart_dirty = False

        import numpy as np

        count = self._buf_count
        if count < 2:
            return

        ts_slice = self._ts_buf[:count]
        cpu_slice = self._cpu_buf[:count]

        # 原地计算相对时间到预分配缓冲区
        t0 = ts_slice[0]
        x_slice = self._x_buf[:count]
        np.subtract(ts_slice, t0, out=x_slice)

        self._curve.setData(x_slice, cpu_slice)
        self._baseline.setData(x_slice, self._baseline_zeros[:count])

        # X 轴滚动窗口
        x_max = x_slice[-1]
        x_start = max(0, x_max - 300)
        self._chart_widget.setXRange(x_start, x_max + 2, padding=0)

    def _on_alert_item_double_clicked(self, item: QListWidgetItem):
        """双击告警/快照条目，用系统默认程序打开日志文件"""
        filepath = item.data(Qt.UserRole)
        if filepath:
            import os
            os.startfile(filepath)

    def _on_alert(self, cpu_percent: float, processes: list, meta: dict = None):
        """接收告警信号（主线程 slot）

        cpu_percent 是「触发这次告警时的采样值」，meta 里带阈值/窗口均值/口径。
        """
        self._alert_count += 1
        self._alert_label['value'].setText(str(self._alert_count))
        self._alert_label['value'].setStyleSheet(f"color: {COLOR_RED}; border: none;")

        # 若已启用 FPS 监控，一并取当前快照写入日志/列表
        fps_snapshot = self._get_current_fps_snapshot()

        # 生成日志文件
        filepath = self._alert_logger.write_alert(cpu_percent, processes, fps_snapshot, meta)
        filename = filepath.split('/')[-1].split('\\')[-1]

        # 添加到告警列表（若有 FPS 数据，一并显示）
        now_str = datetime.now().strftime('%H:%M:%S')
        if fps_snapshot is not None and fps_snapshot['status'] == 'ok':
            fps_part = f" | {fps_snapshot['process']} FPS {fps_snapshot['fps']:.1f}"
        elif fps_snapshot is not None:
            fps_part = f" | {fps_snapshot['process']} FPS 采集中"
        else:
            fps_part = ""
        thr_part = ""
        if meta and isinstance(meta.get('threshold'), (int, float)):
            thr_part = f" / 阈值 {meta['threshold']:.0f}%"
        item_text = f"⚠ [{now_str}] CPU {cpu_percent:.1f}%{thr_part}{fps_part} | {filename}"
        item = QListWidgetItem(item_text)
        item.setForeground(QColor(COLOR_RED))
        item.setData(Qt.UserRole, filepath)
        self._alert_list.insertItem(0, item)
        self._alert_placeholder.setVisible(False)

        # 最多显示 20 条
        while self._alert_list.count() > 20:
            self._alert_list.takeItem(self._alert_list.count() - 1)

    def _update_duration(self):
        """更新运行时长（扣除暂停期间）"""
        if self._start_time:
            elapsed = int(time.time() - self._start_time - self._paused_duration)
            elapsed = max(0, elapsed)
            h = elapsed // 3600
            m = (elapsed % 3600) // 60
            s = elapsed % 60
            self._duration_label['value'].setText(f"{h:02d}:{m:02d}:{s:02d}")

    def _on_interval_confirmed(self):
        """采样间隔回车确认"""
        text = self._edit_interval.text().strip()
        try:
            val = float(text)
            if val <= 0:
                raise ValueError
        except ValueError:
            # 输入无效，恢复为当前配置值
            self._edit_interval.setText(f"{self._config.interval}")
            return

        self._config.interval = val
        self._prefs.set_interval(val)   # 记住采样间隔
        # 规范化显示（去掉多余的零，比如 "1.0" → "1.0"，"0.50" → "0.5"）
        self._edit_interval.setText(f"{val}")

        # 如果正在运行，动态更新工作线程配置
        if self._monitor_thread:
            self._monitor_thread.update_config(
                self._config.interval,
                self._config.threshold,
                self._config.log_cooldown,
                self._config.alert_consecutive
            )

    def _on_threshold_changed(self):
        """告警阈值变更（SpinBox 触发）"""
        self._config.threshold = self._spin_threshold.value()
        self._prefs.set_threshold(self._config.threshold)

        # 更新阈值线位置（chart 可能不存在）
        if self._threshold_line is not None:
            self._threshold_line.setValue(self._config.threshold)
            self._threshold_line.label.setFormat(f'阈值 {self._config.threshold:.0f}%')

        # 如果正在运行，动态更新工作线程配置
        if self._monitor_thread:
            self._monitor_thread.update_config(
                self._config.interval,
                self._config.threshold,
                self._config.log_cooldown,
                self._config.alert_consecutive
            )

    def _on_cooldown_changed(self):
        """告警间隔变更（SpinBox 触发）"""
        self._config.log_cooldown = float(self._spin_cooldown.value())
        self._prefs.set_cooldown(self._config.log_cooldown)
        # 如果正在运行，动态更新工作线程配置
        if self._monitor_thread:
            self._monitor_thread.update_config(
                self._config.interval,
                self._config.threshold,
                self._config.log_cooldown,
                self._config.alert_consecutive
            )

    def _on_threshold_dragging(self):
        """拖动阈值线过程中实时更新 label"""
        if self._threshold_line is not None:
            value = round(self._threshold_line.value())
            self._threshold_line.label.setFormat(f'阈值 {value:.0f}%')

    def _on_threshold_drag_finished(self):
        """拖动阈值线结束，同步 SpinBox / config / 监控线程"""
        if self._threshold_line is None:
            return
        value = round(self._threshold_line.value())
        value = max(1, min(100, value))

        # snap 到整数位置
        self._threshold_line.setValue(value)
        self._threshold_line.label.setFormat(f'阈值 {value:.0f}%')

        # 更新 config
        self._config.threshold = float(value)

        # 同步 SpinBox（屏蔽信号防循环）
        self._spin_threshold.blockSignals(True)
        self._spin_threshold.setValue(value)
        self._spin_threshold.blockSignals(False)

        # 如果正在运行，动态更新工作线程配置
        if self._monitor_thread:
            self._monitor_thread.update_config(
                self._config.interval,
                self._config.threshold,
                self._config.log_cooldown,
                self._config.alert_consecutive
            )

    def _restore_chart_pref(self):
        """窗口显示后恢复上次的曲线开关状态"""
        try:
            if self._prefs.chart_enabled(False) and not self._chk_chart.isChecked():
                self._chk_chart.setChecked(True)
        except Exception:
            pass

    def _on_chart_toggle(self, state):
        """曲线显示开关切换 — 勾选=创建 chart，取消=销毁 chart"""
        self._chart_enabled = (state == Qt.Checked)
        self._prefs.set_chart_enabled(self._chart_enabled)
        if self._chart_enabled:
            # 勾选：创建 chart widget，放入容器
            chart = self._create_chart_widget()
            self._chart_container_layout.addWidget(chart)
            self._chart_dirty = False
            if self._is_running and not self._is_paused:
                self._chart_timer.start()
        else:
            # 取消勾选：停止定时器，销毁 chart widget，恢复占位
            self._chart_timer.stop()
            self._destroy_chart_widget()

    def closeEvent(self, event):
        """窗口关闭时优雅停止"""
        self._prefs.set_window_geometry(self.saveGeometry())
        self._chart_timer.stop()

        if self._monitor_thread:
            # 先断开信号，防止线程发射信号到正在销毁的 UI
            try:
                self._monitor_thread.cpu_data_signal.disconnect(self._on_cpu_data)
            except TypeError:
                pass
            try:
                self._monitor_thread.alert_signal.disconnect(self._on_alert)
            except TypeError:
                pass
            self._monitor_thread.stop()
            self._monitor_thread.wait(3000)
            self._monitor_thread.deleteLater()
            self._monitor_thread = None

        # 停止帧率采集（会优雅结束 PresentMon 子进程）
        if self._fps_thread is not None:
            self._stop_fps_auto(paused=False)

        # 销毁 chart（如果存在）
        self._destroy_chart_widget()

        # 清理 PDH 资源
        if _HAS_PDH:
            from win_pdh import cleanup_cpu_utility
            cleanup_cpu_utility()

        event.accept()
