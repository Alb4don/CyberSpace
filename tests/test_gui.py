import pytest

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from cybersim.gui import MainWindow


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    application = QApplication.instance() or QApplication([])
    main = MainWindow(tmp_path / "gui.db")
    main.show()
    yield main
    main.close()
    application.processEvents()


def wait_until(condition):
    for _ in range(200):
        if condition():
            return
        QTest.qWait(25)
    pytest.fail("Timed out")


def test_desktop_run_pause_and_finish(window):
    window.steps.setValue(20)
    window.speed.setValue(20)
    window.start()
    wait_until(lambda: window.progress.value() > 0)
    window.pause()
    assert window.pause_button.text() == "Resume"
    window.pause()
    wait_until(lambda: window.runner is None)
    assert window.metrics
    assert window.export_button.isEnabled()


def test_closing_during_a_paused_run_is_clean(window):
    window.steps.setValue(200)
    window.start()
    wait_until(lambda: window.progress.value() > 0)
    window.pause()
    assert window.close()
    assert window.metrics is None
