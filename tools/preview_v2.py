"""Run a local Windows preview with a private database and no system shortcuts."""
from pathlib import Path
import sys
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QPushButton
from app import App, SettingsDialog
from main import SingleInstanceChecker
from database.database import Database
from services.settings import Settings
from services import i18n
from widgets.sticky_note import load_app_icon

folder = root / ".venv" / ("preview-colors" if "--colors" in sys.argv else "preview")
folder.mkdir(exist_ok=True)
sys.stderr = (folder/"preview.log").open("a", encoding="utf8", buffering=1)


class PreviewSettings(Settings):
    def autostart_enabled(self):
        return False

    def set_autostart(self, enabled):
        raise RuntimeError("Preview")


class PreviewDialog(SettingsDialog):
    def __init__(self, settings):
        super().__init__(settings)
        self.autostart.setEnabled(False)


class Preview(App):
    def apply_hotkeys(self, mapping=None):
        pass

    def _refresh_note_count(self):
        if self.tray:
            self.tray.setToolTip("Stickio 2.0 · Тест")


# All demo variants share a guard. Never compete with the installed app for its IPC endpoint.
guard = SingleInstanceChecker("Stickio.Preview.2")
if guard.is_running:
    guard.close()
    sys.exit(0)
import atexit
atexit.register(guard.close)
q = QApplication([])
q.setQuitOnLastWindowClosed(False)
q.setApplicationName("Stickio 2.0 · Тест")
load_app_icon()
settings = PreviewSettings(QSettings(str(folder/"preview.ini"),QSettings.IniFormat))
i18n.set_language(settings.language())
db = Database(str(folder/"notes.db"))
with patch("app.Database",return_value=db), patch("app.Settings",return_value=settings), patch("app.SettingsDialog",PreviewDialog):
    app = Preview(q)
    from PySide6.QtNetwork import QLocalServer
    with patch.object(QLocalServer,"listen",return_value=False):
        app.start()
    if db.first_run:
        w = app.manager.windows[1]
        w.editor.setPlainText("Stickio 2.0 · Тест\n\n☐ Перетащить за шесть точек\n☐ Потянуть за нижний угол\n☐ Открыть ⋯ и кликнуть вне панели")
        w.save_note()
    app.desktop.open()
    center = app.desktop.center
    center.setWindowTitle("Stickio 2.0 · Проверка цвета" if "--colors" in sys.argv else "Stickio 2.0 · Тестовая база")
    if "--colors" in sys.argv and app.manager.windows:
        sample = next(iter(app.manager.windows.values()))
        if db.first_run:
            sample.editor.setPlainText("Проверка цвета\n\nВыберите фон и цвет текста через ⋯")
            sample.save_note()
        sample.reveal()
    exit_button = QPushButton("Завершить тест Stickio 2.0")
    exit_button.clicked.connect(app.quit)
    center.layout().addWidget(exit_button)
    area = q.primaryScreen().availableGeometry()
    center.move(max(area.x(),area.right()-center.width()-45),area.y()+35)
    def verify():
        assert center.isVisible()
        print("Preview ready",center.list.count(),file=sys.stderr)
    QTimer.singleShot(500,verify)
    q.exec()
    db.close()

