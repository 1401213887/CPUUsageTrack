"""FpsAccumulator 单元测试

覆盖 FPS 计算的全部规则与边界：
- 正常 60fps / 30fps / 144fps 的换算正确性
- 列头 BOM 与空格容错
- 缺失 msBetweenPresents 列时安全降级
- 0 / 负 / 非数值帧间隔被过滤
- 行字段数不足不崩
- 窗口未满返回 None，窗口满才返回一次
- 空窗口（全是无效值）返回 0.0 而非除零
"""
import sys
import unittest

sys.path.insert(0, r"d:\CPUUsageTrack")
from fps_monitor import FpsAccumulator


class TestFeedHeader(unittest.TestCase):
    def test_normal_header(self):
        acc = FpsAccumulator()
        self.assertTrue(acc.feed_header(
            ['Application', 'ProcessID', 'msBetweenPresents', 'Dropped']))

    def test_header_with_bom_and_spaces(self):
        acc = FpsAccumulator()
        self.assertTrue(acc.feed_header(
            ['\ufeffApplication', ' msBetweenPresents ', 'Dropped']))

    def test_missing_column(self):
        acc = FpsAccumulator()
        self.assertFalse(acc.feed_header(['Application', 'ProcessID', 'Dropped']))

    def test_row_before_header_is_safe(self):
        acc = FpsAccumulator()
        self.assertIsNone(acc.feed_row(['game.exe', '16.67'], now=0.0))


class TestFpsCalculation(unittest.TestCase):
    def _make(self, window=1.0):
        acc = FpsAccumulator(window)
        acc.feed_header(['Application', 'msBetweenPresents'])
        return acc

    def test_60fps(self):
        acc = self._make(window=1.0)
        ms = 16.666666666666668
        emitted = []
        # 喂到跨过 1 秒窗口（60 帧只有 0.983s，需要 61 帧）
        for i in range(62):
            r = acc.feed_row(['game.exe', str(ms)], now=i * ms / 1000.0)
            if r is not None:
                emitted.append(r)
        self.assertEqual(len(emitted), 1)
        self.assertAlmostEqual(emitted[0], 1000.0 / ms, places=4)

    def test_30fps(self):
        acc = self._make(window=1.0)
        ms = 33.333333333333336
        emitted = []
        for i in range(32):
            r = acc.feed_row(['game.exe', str(ms)], now=i * ms / 1000.0)
            if r is not None:
                emitted.append(r)
        self.assertEqual(len(emitted), 1)
        self.assertAlmostEqual(emitted[0], 1000.0 / ms, places=4)

    def test_144fps(self):
        acc = self._make(window=1.0)
        ms = 1000.0 / 144.0
        emitted = []
        for i in range(146):
            r = acc.feed_row(['game.exe', str(ms)], now=i * ms / 1000.0)
            if r is not None:
                emitted.append(r)
        self.assertGreaterEqual(len(emitted), 1)
        self.assertAlmostEqual(emitted[0], 144.0, places=2)

    def test_window_not_full_returns_none(self):
        acc = self._make(window=1.0)
        self.assertIsNone(acc.feed_row(['game.exe', '16.6'], now=0.0))
        self.assertIsNone(acc.feed_row(['game.exe', '16.6'], now=0.1))


class TestEdgeCases(unittest.TestCase):
    def _make(self, window=1.0):
        acc = FpsAccumulator(window)
        acc.feed_header(['Application', 'msBetweenPresents'])
        return acc

    def test_zero_and_negative_filtered(self):
        acc = self._make(window=1.0)
        seen = []
        # 每个时间步喂：0 / 负 / 有效 20ms，时间轴推进 0.05s
        for i in range(25):
            t = i * 0.05
            seen.append(acc.feed_row(['g', '0'], now=t))
            seen.append(acc.feed_row(['g', '-5'], now=t + 0.001))
            seen.append(acc.feed_row(['g', '20.0'], now=t + 0.002))
        # 窗口满时平均值只能来自有效样本（20ms），即 50fps
        non_none = [v for v in seen if v is not None]
        self.assertTrue(len(non_none) >= 1)
        self.assertAlmostEqual(non_none[-1], 50.0, places=4)

    def test_all_invalid_samples_returns_zero_not_crash(self):
        acc = self._make(window=1.0)
        emitted = []
        for i in range(30):
            r = acc.feed_row(['g', 'bad'], now=i * 0.05)
            if r is not None:
                emitted.append(r)
        self.assertGreaterEqual(len(emitted), 1)
        self.assertEqual(emitted[0], 0.0)

    def test_short_row_safe(self):
        acc = FpsAccumulator()
        acc.feed_header(['Application', 'msBetweenPresents'])
        self.assertIsNone(acc.feed_row(['g'], now=0.0))

    def test_float_parse_error_safe(self):
        acc = self._make()
        self.assertIsNone(acc.feed_row(['g', 'nan?'], now=0.0))

    def test_window_resets_after_emit(self):
        acc = self._make(window=0.5)
        self.assertIsNone(acc.feed_row(['g', '20.0'], now=0.0))
        r1 = acc.feed_row(['g', '20.0'], now=0.6)
        self.assertIsNotNone(r1)
        # 发出一次后立即重置窗口，下一次不该马上又发
        self.assertIsNone(acc.feed_row(['g', '20.0'], now=0.7))


if __name__ == '__main__':
    unittest.main(verbosity=2)
