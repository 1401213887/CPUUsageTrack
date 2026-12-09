"""为手册截取界面（当前桌面环境不产生 Present，FPS 数值由 UI 层直接注入）

说明：这里喂的是构造数据，但走的是真实的 UI 渲染路径
（_on_fps_data / _on_cpu_data 都是产品代码自己的 slot）。
截出来的是真实界面，只是数值不是现场采集的。
"""

import math
import os
import sys
import time

sys.path.insert(0, r"d:\CPUUsageTrack")

from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtCore import QTimer

QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
from app import MainWindow

OUT = r"d:\CPUUsageTrack\docs\images"
os.makedirs(OUT, exist_ok=True)

w = MainWindow()
w.resize(1200, 700)
w.setAttribute(__import__("PyQt5.QtCore", fromlist=["Qt"]).Qt.WA_ShowWithoutActivating, True)
w.show()

saved = []


def snap(name):
    w.update()
    app.processEvents()
    w.grab().save(os.path.join(OUT, name + ".png"), "PNG")
    saved.append(name)
    print(f"  [snap] {name}.png", flush=True)


# 1) 初始状态
def shot_idle():
    snap("01_idle")


# 2) 运行中：CPU 有历史数据 + FPS 有值
def fill_data():
    now = time.time()
    # 造一段有起伏的 CPU 历史（走真实 slot，图表和卡片会正常更新）
    for i in range(90):
        cpu = 38 + 22 * math.sin(i / 7.0) + 6 * math.sin(i / 2.3)
        cpu = max(5.0, min(95.0, cpu))
        w._on_cpu_data(now - (90 - i), cpu)

    w._fps_target_process = w._config.fps_target
    w._fps_enabled = True
    w._fps_got_any_data = True
    w._on_fps_data(59.8, "ok")
    # 告警条目要显示 FPS，靠的是 _get_current_fps_snapshot() 去问采集线程。
    # 这里没有真实线程，直接给它一个固定快照，保证截图里告警带帧率。
    w._get_current_fps_snapshot = lambda: {
        "process": w._config.fps_target, "fps": 59.8, "status": "ok"}
    w._set_fps_status("监控中", f"正在监控 {w._config.fps_target}（1 秒窗口平均帧率）")
    w._is_running = True
    w._start_time = time.time() - 132
    w._update_button_states()
    w._update_duration()


def shot_running():
    snap("03_fps_running")


# 3) 告警
def trigger_alert():
    w._alert_list.clear()
    w._alert_count = 0
    w._alert_label['value'].setText("0")
    procs = [
        {"pid": 15164, "name": "S1Game-Win64-Shipping.exe", "cpu_percent": 88.42},
        {"pid": 108124, "name": "UnrealEditor.exe", "cpu_percent": 31.06},
        {"pid": 2116, "name": "dwm.exe", "cpu_percent": 9.78},
    ]
    w._on_alert(96.4, procs)


def shot_alert():
    snap("04_alert")


# 4) 曲线
def enable_chart():
    w._chk_chart.setChecked(True)


def shot_chart():
    # 图表刚创建，补一次数据让曲线出来
    now = time.time()
    for i in range(120):
        cpu = 40 + 25 * math.sin(i / 8.0) + 5 * math.sin(i / 2.0)
        cpu = max(5.0, min(95.0, cpu))
        w._on_cpu_data(now - (120 - i), cpu)
    w._chart_dirty = True
    w._refresh_chart()
    app.processEvents()
    snap("05_chart")


def disable_chart():
    w._chk_chart.setChecked(False)


# 5) 诊断
def force_diagnosis():
    w._fps_target_process = w._config.fps_target
    w._fps_enabled = True
    w._fps_started_at = time.time() - 18
    w._fps_got_any_data = False
    w._fps_warned = False
    w._on_fps_watchdog()


def shot_diag():
    snap("06_diagnosis")


def finish():
    print(f"\n共 {len(saved)} 张: {saved}", flush=True)
    app.quit()


QTimer.singleShot(700, shot_idle)
QTimer.singleShot(1100, fill_data)
QTimer.singleShot(1600, shot_running)
QTimer.singleShot(2100, trigger_alert)
QTimer.singleShot(2600, shot_alert)
QTimer.singleShot(3100, enable_chart)
QTimer.singleShot(6000, shot_chart)
QTimer.singleShot(6500, disable_chart)
QTimer.singleShot(7000, force_diagnosis)
QTimer.singleShot(7500, shot_diag)
QTimer.singleShot(8200, finish)

app.exec_()
