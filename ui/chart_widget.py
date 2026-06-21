from PySide6.QtCharts import (
    QChart,
    QChartView,
    QPieSeries,
    QHorizontalBarSeries,
    QBarSet,
    QBarCategoryAxis,
    QValueAxis,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from common.constants import BAR_CHART_TOP_N
from common.utils import format_size


class ChartWidget(QChartView):
    """支持饼图（子目录占比）和条形图（扩展名占比）的通用图表组件。"""

    def __init__(self, title: str = "", chart_type: str = "pie", parent=None):
        super().__init__(parent)
        self._chart_type = chart_type
        self._base_title = title
        self.setRenderHint(QPainter.Antialiasing)
        self.chart = QChart()
        self.chart.setTitle(title)
        self.chart.setAnimationOptions(QChart.SeriesAnimations)
        self.setChart(self.chart)

    def set_data(self, data: dict):
        """data: {label: size_bytes}。"""
        self.chart.removeAllSeries()
        for axis in self.chart.axes():
            self.chart.removeAxis(axis)

        if not data:
            self.chart.setTitle(f"{self._base_title}（无数据）")
            return

        self.chart.setTitle(self._base_title)

        if self._chart_type == "pie":
            self._build_pie(data)
        else:
            self._build_bar(data)

    def _build_pie(self, data: dict):
        series = QPieSeries()
        total = sum(data.values())
        for label, size in sorted(data.items(), key=lambda x: x[1], reverse=True):
            text = f"{label}\n{format_size(size, unit='GB')}"
            slice_ = series.append(text, size)
            slice_.setLabelVisible(True)
        self.chart.addSeries(series)
        self.chart.legend().setAlignment(Qt.AlignRight)

    def _build_bar(self, data: dict):
        # 只显示前 N 个最大的扩展名，单位为 GB；按升序排列，使最大的显示在最上方
        sorted_items = sorted(data.items(), key=lambda x: x[1])[-BAR_CHART_TOP_N:]
        bar_set = QBarSet("大小")
        categories = []
        for label, size in sorted_items:
            gb = size / (1024 * 1024 * 1024)
            bar_set.append(gb)
            categories.append(label)

        series = QHorizontalBarSeries()
        series.append(bar_set)
        self.chart.addSeries(series)

        axis_y = QBarCategoryAxis()
        axis_y.append(categories)
        font = self.font()
        font.setPointSize(12)
        axis_y.setLabelsFont(font)
        self.chart.addAxis(axis_y, Qt.AlignLeft)
        series.attachAxis(axis_y)

        axis_x = QValueAxis()
        axis_x.setLabelFormat("%.2f")
        axis_x.setTitleText("GB")
        self.chart.addAxis(axis_x, Qt.AlignBottom)
        series.attachAxis(axis_x)

        self.chart.legend().hide()
