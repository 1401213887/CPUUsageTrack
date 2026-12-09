"""高帧率 Present 负载生成器（用于测量 PresentMon 在真实高事件量下的开销）

用 PyQt5 QOpenGLWidget 持续重绘，产生真实的 DXGI Present 事件。
目标帧率可配，默认 240fps（超过常见游戏帧率，取保守上界）。
"""
import sys
import time

from PyQt5.QtWidgets import QApplication
from PyQt5.QtOpenGL import QGLWidget
from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtGui import QPainter, QColor

TARGET_FPS = int(sys.argv[1]) if len(sys.argv) > 1 else 240
DURATION = float(sys.argv[2]) if len(sys.argv) > 2 else 60.0


class Spinner(QGLWidget):
    def __init__(self):
        super().__init__()
        self.angle = 0
        self.frames = 0
        self.setWindowTitle("PresentLoadGenerator")
        self.resize(640, 480)

    def paintGL(self):
        # 用 QPainter 在 GL 上下文里绘制，结束时 Qt 会做 swap buffers，
        # 从而产生真实的 DXGI Present 事件（被 PresentMon 捕获）
        p = QPainter(self)
        a = (self.angle % 360)
        p.fillRect(self.rect(), QColor((a * 7) % 255, (a * 13) % 255, (a * 3) % 255))
        p.end()
        self.angle += 3
        self.frames += 1

    def initializeGL(self):
        pass


app = QApplication(sys.argv)
w = Spinner()
w.show()

interval_ms = max(1, int(1000 / TARGET_FPS))
timer = QTimer()
timer.timeout.connect(w.update)


def tick():
    w.update()


timer.timeout.connect(tick)
timer.start(interval_ms)

t0 = time.time()


def report():
    el = time.time() - t0
    print(f"LOADGEN frames={w.frames} elapsed={el:.1f}s actual_fps={w.frames/el:.1f}", flush=True)


def stop():
    report()
    app.quit()


rep_timer = QTimer()
rep_timer.timeout.connect(report)
rep_timer.start(5000)

QTimer.singleShot(int(DURATION * 1000), stop)

print(f"LOADGEN start target_fps={TARGET_FPS} duration={DURATION}s", flush=True)
app.exec_()
