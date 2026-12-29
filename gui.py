import threading
from itertools import pairwise
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .diagnostics import log_failure
from .engine import Engine
from .evaluation import export_csv
from .models import Config, Verification
from .strategies import available

STYLE = """
QMainWindow, QWidget { background: #8998a3; color: #11181d; font-family: Verdana, "DejaVu Sans"; font-size: 12px; }
QPushButton { background: #d6d9d5; color: #000; border: 2px outset #eef1f2; padding: 6px 10px; }
QPushButton:pressed { border-style: inset; }
QPushButton:disabled { color: #6a7276; }
QPushButton#start { background: #a21c0b; color: #fff; border-color: #e88b78; font-weight: bold; }
QPushButton#start:disabled { background: #7b5650; color: #e3d5d2; }
QSpinBox, QDoubleSpinBox, QComboBox { background: #fff; color: #000; padding: 3px; border: 2px inset #c3ced5; }
QPlainTextEdit { background: #2b0503; color: #ffc9b3; border: 2px inset #c3ced5; }
QProgressBar { background: #2b0503; border: 2px inset #c3ced5; height: 12px; color: transparent; }
QProgressBar::chunk { background: #ff5a36; width: 8px; margin: 1px; }
QStatusBar { background: #3b4852; color: #fff; }
"""


class Worker(QObject):
    frame = Signal(object)
    completed = Signal(object)
    failed = Signal()
    finished = Signal()

    def __init__(self, config, database, delay, scenario=None):
        super().__init__()
        self.config = config
        self.database = database
        self.delay = delay
        self.scenario = scenario
        self.resume = threading.Event()
        self.resume.set()
        self.stop = threading.Event()

    @Slot()
    def run(self):
        try:
            events = Engine(self.config, self.database, self.scenario).stream()
            for kind, payload in events:
                while not self.resume.wait(0.05):
                    if self.stop.is_set():
                        break
                if self.stop.is_set():
                    break
                if kind == 'frame':
                    self.frame.emit(payload)
                    if self.stop.wait(self.delay):
                        break
                else:
                    self.completed.emit(payload)
        except Exception as error:
            log_failure('desktop_run_failed', error)
            self.failed.emit()
        finally:
            self.finished.emit()

class MainWindow(QMainWindow):
    def __init__(self, database: Path, scenario: Path | None = None):
        super().__init__()
        self.database = database
        self.scenario = scenario
        self.metrics = None
        self.runner = None
        self.worker = None
        self.traces: list[str] = []
        self.setWindowTitle('Autonomous Reconnaissance Laboratory')
        self.resize(1380, 850)
        self.setStyleSheet(STYLE)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        header = QHBoxLayout()
        self.steps = QSpinBox()
        self.steps.setRange(1, 200)
        self.steps.setValue(60)
        self.agents = QSpinBox()
        self.agents.setRange(1, 16)
        self.agents.setValue(4)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0.01, 1.0)
        self.threshold.setSingleStep(0.05)
        self.threshold.setValue(0.72)
        self.speed = QSlider(Qt.Orientation.Horizontal)
        self.speed.setRange(1, 20)
        self.speed.setValue(5)
        self.speed.setFixedWidth(115)
        self.strategy = QComboBox()
        for info in available():
            self.strategy.addItem(info.title, info.name)
            self.strategy.setItemData(self.strategy.count() - 1, info.summary, Qt.ItemDataRole.ToolTipRole)
        self.faulty = QSpinBox()
        self.faulty.setRange(0, self.agents.value() - 1)
        self.agents.valueChanged.connect(lambda count: self.faulty.setMaximum(count - 1))
        self.oracle = QCheckBox('Filter by real network')
        for label, control in [('Steps', self.steps), ('Agents', self.agents), ('Confidence', self.threshold), ('Speed', self.speed), ('Method', self.strategy), ('Faulty', self.faulty)]:
            header.addWidget(QLabel(label))
            header.addWidget(control)
        header.addWidget(self.oracle)
        header.addStretch()
        buttons = QHBoxLayout()
        self.run_button = QPushButton('Start run')
        self.run_button.setObjectName('start')
        self.run_button.clicked.connect(self.start)
        self.pause_button = QPushButton('Pause')
        self.pause_button.setEnabled(False)
        self.pause_button.clicked.connect(self.pause)
        self.stop_button = QPushButton('Stop')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop)
        self.export_button = QPushButton('Save CSV')
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export)
        for button in (self.run_button, self.pause_button, self.stop_button, self.export_button):
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(header)
        layout.addLayout(buttons)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.progress)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.plot = pg.PlotWidget()
        self.plot.setBackground('#2b0503')
        self.plot.showGrid(x=True, y=True, alpha=0.12)
        self.plot.setAspectLocked(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlainText('Ready. Everything here is simulated.')
        splitter.addWidget(self.plot)
        splitter.addWidget(self.log)
        splitter.setSizes([980, 360])
        layout.addWidget(splitter)
        self.statusBar().showMessage('Ready. No outside contact.')

    @Slot()
    def start(self):
        if self.runner is not None:
            return
        self.metrics = None
        self.traces = []
        self.progress.setValue(0)
        self.log.clear()
        self.run_button.setEnabled(False)
        self.pause_button.setEnabled(True)
        self.stop_button.setEnabled(True)
        self.export_button.setEnabled(False)
        config = Config(steps=self.steps.value(), agents=self.agents.value(), threshold=self.threshold.value(),
            strategy=self.strategy.currentData(), faulty_agents=self.faulty.value(),
            verification=Verification.oracle if self.oracle.isChecked() else Verification.evidence)
        self.runner = QThread(self)
        self.worker = Worker(config, self.database, 0.9 / self.speed.value(), self.scenario)
        self.worker.moveToThread(self.runner)
        self.runner.started.connect(self.worker.run)
        self.worker.frame.connect(self.display_frame)
        self.worker.completed.connect(self.display)
        self.worker.failed.connect(self.failure)
        self.worker.finished.connect(self.runner.quit)
        self.runner.finished.connect(self.ready)
        self.runner.finished.connect(self.runner.deleteLater)
        self.runner.start()
        self.statusBar().showMessage('Agents exploring the simulated environment')

    @Slot()
    def pause(self):
        if self.worker is None:
            return
        if self.worker.resume.is_set():
            self.worker.resume.clear()
            self.pause_button.setText('Resume')
            self.statusBar().showMessage('Paused')
        else:
            self.worker.resume.set()
            self.pause_button.setText('Pause')
            self.statusBar().showMessage('Running')

    @Slot()
    def stop(self):
        if self.worker is not None:
            self.worker.stop.set()
            self.worker.resume.set()
            self.statusBar().showMessage('Stopping simulation')

    @Slot()
    def ready(self):
        self.runner = None
        self.worker = None
        self.run_button.setEnabled(True)
        self.pause_button.setEnabled(False)
        self.pause_button.setText('Pause')
        self.stop_button.setEnabled(False)

    @Slot()
    def failure(self):
        self.log.appendPlainText('The run failed. Check the scenario file, then try again.')
        self.statusBar().showMessage('Simulation failed')

    @Slot(object)
    def display_frame(self, frame):
        self.progress.setValue(round(100 * frame['step'] / frame['total']))
        self.plot.clear()
        positions = {name: (x + 0.25 * z, y + 0.15 * z) for name, x, y, z, _, _ in frame['nodes']}
        for source, destination, active, _ in frame['edges']:
            a, b = positions[source], positions[destination]
            color = '#b83420' if active else '#6d1a0e'
            self.plot.plot([a[0], b[0]], [a[1], b[1]], pen=pg.mkPen(color, width=1.5, style=Qt.PenStyle.SolidLine if active else Qt.PenStyle.DashLine))
        for path in frame['paths']:
            for a, b in pairwise(path['path']):
                x, y = positions[a], positions[b]
                self.plot.plot([x[0], y[0]], [x[1], y[1]], pen=pg.mkPen('#ffe3cf', width=3))
        for name, _, _, _, target, active in frame['nodes']:
            color = '#ff5a36' if active else '#6d1a0e'
            if target:
                color = '#ffb38a' if active else '#7a4a35'
            self.plot.plot([positions[name][0]], [positions[name][1]], pen=None, symbol='o', symbolSize=19,
                symbolBrush=pg.mkBrush(color), symbolPen=pg.mkPen('#ffe3cf', width=1))
            label = pg.TextItem(name, color='#ffe3cf', anchor=(0.5, -0.35))
            label.setPos(*positions[name])
            self.plot.addItem(label)
        palette = ['#ffffff', '#ffd23f', '#9fd3ff', '#ffa6c9', '#c4f07a', '#d9c2ff']
        for i, node in enumerate(frame['agents']):
            x, y = positions[node]
            offset = (i % 4 - 1.5) * 0.24
            self.plot.plot([x + offset], [y + 0.38 + (i // 4) * 0.2], pen=None, symbol='t', symbolSize=18,
                symbolBrush=pg.mkBrush(palette[i % len(palette)]), symbolPen=pg.mkPen('#ffffff', width=1))
        self.traces.extend(frame['events'])
        self.traces = self.traces[-160:]
        summary = [f"Step {frame['step']}/{frame['total']}, world changes {frame['epoch']}",
            f"Readings: {frame['expanded']}", f"Accepted paths: {len(frame['paths'])}", '']
        summary.extend(' → '.join(item['path']) for item in frame['paths'][:8])
        summary.extend(['', 'Agent activity', *self.traces[-45:]])
        self.log.setPlainText('\n'.join(summary))
        scrollbar = self.log.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.statusBar().showMessage(f"Step {frame['step']}/{frame['total']} with {len(frame['paths'])} accepted paths")

    @Slot(object)
    def display(self, result):
        _, findings, metrics, episode = result
        self.metrics = metrics
        self.export_button.setEnabled(True)
        self.log.appendPlainText(f'\nRun {episode} complete')
        for metric in metrics:
            self.log.appendPlainText(f'{metric.method}: coverage={metric.coverage:.2%}, FPR={metric.false_positive_rate:.2%}, expanded={metric.nodes_expanded}, time={metric.wall_seconds:.4f}s')
        self.statusBar().showMessage('Simulation complete')

    @Slot()
    def export(self):
        if self.metrics is None:
            return
        filename, _ = QFileDialog.getSaveFileName(self, 'Export metrics', 'evaluation.csv', 'CSV (*.csv)')
        if filename:
            try:
                export_csv(Path(filename), self.metrics)
                self.statusBar().showMessage('Metrics exported')
            except OSError:
                self.statusBar().showMessage('Export failed')

    def closeEvent(self, event):
        if self.runner is not None:
            runner = self.runner
            self.stop()
            runner.quit()
            if not runner.wait(5000):
                event.ignore()
                self.statusBar().showMessage('Still stopping. Close again in a moment.')
                return
        event.accept()


def launch(database: Path, scenario: Path | None = None) -> int:
    app = QApplication.instance() or QApplication([])
    window = MainWindow(database, scenario)
    window.show()
    return app.exec()
