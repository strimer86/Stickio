"""Stickio desktop, note library and local reminders."""
import sqlite3
import time
from pathlib import Path

from PySide6.QtCore import QDateTime, QTimer, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QTabBar, QVBoxLayout)
from services.i18n import tr
from services.search import plain_text
from services import transfer
from widgets.sticky_note import create_app_icon


def date(stamp):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(stamp))


class Desktop:
    def __init__(self, app):
        self.app = app
        self.center = None
        self.timer = QTimer(app.app)
        self.timer.timeout.connect(self.check_reminders)
        self.timer.start(15000)
        app.app.screenRemoved.connect(self.reposition)
        from PySide6.QtNetwork import QLocalServer
        self.server = QLocalServer(app.app)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self.activate)
        self.server.listen("Stickio.Launch.2")

    def activate(self):
        while self.server.hasPendingConnections():
            self.server.nextPendingConnection().deleteLater()
        self.open()

    def reposition(self, *_):
        for window in self.app.manager.windows.values():
            if window.isVisible():
                window._ensure_on_screen()

    def open(self):
        if not self.center:
            self.center = Center(self.app)
        self.center.refresh()
        self.center.show()
        self.center.raise_()
        self.center.activateWindow()
        self.center.query.setFocus()

    def check_reminders(self):
        try:
            self.remind()
        except sqlite3.Error as exc:
            self.timer.stop()
            QMessageBox.warning(self.center, "Stickio", str(exc))
            self.timer.start(60000)

    def remind(self):
        for key, state in self.app.database.states().items():
            if state['archived'] or state['deleted']:
                continue
            if 0 < state['reminder'] <= time.time():
                window = self.app.manager.get_window(key)
                window.reveal()
                self.app._notify(tr("Напоминание"), window.editor.toPlainText()[:120])
                self.app.database.change(key, reminder=0)
                if self.center:
                    self.center.queue()


class Center(QDialog):
    def __init__(self, app):
        super().__init__()
        self.setWindowIcon(create_app_icon())
        self.app = app
        self.db = app.database
        self.manager = app.manager
        self.setWindowTitle("Stickio  ·  " + tr("Все заметки"))
        self.resize(660, 540)
        self.setStyleSheet("""
            QDialog {font: 10pt 'Segoe UI';}
            QListWidget, QLineEdit {border:1px solid palette(midlight);border-radius:10px;padding:8px}
            QLineEdit:focus {border:1px solid #30947e}
            QComboBox {padding:6px;border:1px solid palette(midlight);border-radius:7px}
            QPushButton#remove {color:#cf4b4b}
            QPushButton#recover {border:none;text-align:left;padding-left:0}
            QPushButton#recover:hover {color:#30947e}
            QTabBar::tab:hover {border-bottom:2px solid #91b9af}
            QListWidget::item {padding:10px;border-radius:6px}
            QListWidget::item:selected {background:#256758;color:white}
            QPushButton {border:1px solid palette(mid); border-radius:7px; padding:7px 10px}
            QPushButton:hover {border-color:#319985}
            QPushButton#new {background:#256758;color:white}
            QTabBar::tab {padding:8px; border-bottom:2px solid transparent}
            QTabBar::tab:selected {border-bottom:2px solid #319985}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(20,18,20,18)
        root.setSpacing(12)
        top = QHBoxLayout()
        title = QLabel("Stickio")
        title.setStyleSheet("font:600 19pt 'Segoe UI'")
        top.addWidget(title)
        top.addStretch()
        top.addWidget(self.button(tr("Проверить обновления"), lambda: app.check_version(self)))
        top.addWidget(self.button(tr("Настройки"), app._open_settings))
        new = self.button("+  " + tr("Новая заметка"), self.manager.create_note)
        new.setObjectName("new")
        top.addWidget(new)
        root.addLayout(top)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText(tr("Поиск по тексту"))
        self.query.setClearButtonEnabled(True)
        row.addWidget(self.query)
        self.sort = QComboBox()
        self.sort.addItems([tr("По изменению"), tr("По цвету"), tr("Сначала новые")])
        row.addWidget(self.sort)
        root.addLayout(row)
        self.tabs = QTabBar()
        for label in [tr("Все"), tr("Видимые"), tr("Скрытые"), tr("Архив"), tr("Корзина")]:
            self.tabs.addTab(label)
        root.addWidget(self.tabs)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setSpacing(2)
        root.addWidget(self.list)
        self.status = QLabel()
        root.addWidget(self.status)
        self.actions = QHBoxLayout()
        root.addLayout(self.actions)
        self.buttons = []
        for label, fn in [(tr("Открыть"),self.show_note),(tr("Скрыть"),self.hide_note),
                          (tr("В архив"),self.archive),(tr("История"),self.history),
                          (tr("Напомнить"),self.schedule),(tr("Удалить"),self.trash),
                          (tr("Вернуть"),self.restore)]:
            b = self.button(label,fn)
            if fn == self.trash:
                b.setObjectName("remove")
            self.buttons.append(b)
            self.actions.addWidget(b)
        self.undo = self.button(tr("Отменить удаление"),self.undo_delete)
        self.actions.addStretch()
        root.addWidget(self.undo)
        recover = self.button(tr("Восстановить из копии SQLite…"),self.recover)
        recover.setObjectName("recover")
        root.addWidget(recover)
        self.list.itemActivated.connect(lambda *_: self.run_action(self.primary))
        self.query.returnPressed.connect(lambda: self.run_action(self.primary))
        self.delay = QTimer(self, singleShot=True, interval=140)
        self.delay.timeout.connect(self.refresh)
        self.query.textChanged.connect(lambda: self.delay.start())
        self.tabs.currentChanged.connect(self.refresh)
        self.sort.currentIndexChanged.connect(self.refresh)
        self.manager.notes_changed.connect(self.queue)
        self.manager.content_changed.connect(self.schedule_refresh)

    def hideEvent(self, event):
        self.delay.stop()
        super().hideEvent(event)

    def schedule_refresh(self):
        if self.isVisible():
            self.delay.start()

    def button(self, label, fn):
        b = QPushButton(label)
        b.setAutoDefault(False)
        b.clicked.connect(lambda: self.run_action(fn))
        return b

    def run_action(self, fn):
        try:
            fn()
        except (sqlite3.Error, OSError) as exc:
            QMessageBox.warning(self, "Stickio", str(exc))

    def queue(self):
        if self.isVisible():
            self.refresh()

    def key(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def refresh(self,*_):
        self.delay.stop()
        if self.manager.stopping:
            return
        prev = self.key()
        self.list.clear()
        tab = self.tabs.currentIndex()
        states = self.db.states()
        notes = self.db.get_all_notes(True)
        notes.sort(key=lambda n: ((-states.get(n.id,{}).get('modified',0),-n.id),
                                  n.background_color,-n.id)[self.sort.currentIndex()])
        for n in notes:
            s = states.get(n.id,{})
            w = self.manager.windows.get(n.id)
            group = 4 if s.get('deleted') else 3 if s.get('archived') else 1 if w and w.isVisible() else 2
            if tab != group and (tab or group > 2):
                continue
            content = (w.editor.toPlainText() if w else plain_text(n.content)).strip()
            if self.query.text().casefold() not in content.casefold():
                continue
            lines = content.splitlines()
            title = lines[0][:58] if lines else tr("Без названия")
            detail = self.tabs.tabText(group)
            if s.get('reminder'):
                detail += "   ·   " + date(s['reminder'])
            swatch = QPixmap(16,16)
            swatch.fill(QColor(n.background_color))
            item = QListWidgetItem(QIcon(swatch), title + "\n" + detail + "   " + " ".join(lines[1:])[:45])
            item.setData(Qt.UserRole,n.id)
            self.list.addItem(item)
            if n.id == prev:
                self.list.setCurrentItem(item)
        if not self.list.currentItem():
            self.list.setCurrentRow(0)
        self.undo.setVisible(bool(self.manager.deleted))
        label = tr("Найдено: %d") % self.list.count() if self.list.count() else tr("Здесь пока нет заметок")
        self.status.setText(label + ("   ·   "+tr("Хранение 30 дней") if tab==4 else ""))
        for index,b in enumerate(self.buttons):
            b.setVisible(index==6 if tab>=3 else index!=6)
            b.setEnabled(bool(self.key()) and not (index==1 and tab==2))

    def primary(self):
        if self.delay.isActive():
            self.refresh()
        if self.key():
            self.restore() if self.tabs.currentIndex()>=3 else self.show_note()

    def show_note(self):
        if self.key() in self.manager.windows or self.key() in self.manager.dormant:
            self.manager.get_window(self.key()).reveal()
        else:
            self.refresh()

    def hide_note(self):
        if self.key() in self.manager.windows:
            self.manager.windows[self.key()].hide_note()

    def archive(self):
        self.manager.deactivate(self.key())
        self.refresh()

    def trash(self):
        if self.key() in self.manager.windows or self.key() in self.manager.dormant:
            self.manager.get_window(self.key()).confirm_delete()
        self.refresh()

    def restore(self):
        key = self.key()
        self.manager.restore(key)
        self.refresh()

    def undo_delete(self):
        if self.manager.deleted:
            self.manager.restore(self.manager.deleted[-1])
            self.refresh()

    def schedule(self):
        key = self.key()
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Напоминание"))
        layout = QVBoxLayout(dlg)
        current = self.db.states().get(key,{}).get('reminder')
        edit = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(current) if current else QDateTime.currentDateTime().addSecs(3600))
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy  HH:mm")
        layout.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Reset)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        buttons.button(QDialogButtonBox.Reset).clicked.connect(lambda:dlg.done(2))
        layout.addWidget(buttons)
        result = dlg.exec()
        if result:
            self.db.change(key, reminder=0 if result==2 else edit.dateTime().toSecsSinceEpoch())
            self.refresh()

    def history(self):
        window = self.manager.get_window(self.key())
        if window.save_note() is False:
            return
        rows = self.db.history(window.note.id)
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("История"))
        dlg.resize(480,360)
        layout = QVBoxLayout(dlg)
        versions = QListWidget()
        for stamp,html in rows:
            versions.addItem(date(stamp)+"\n"+plain_text(html)[:150])
        layout.addWidget(versions)
        versions.setCurrentRow(0)
        restore = self.button(tr("Вернуть"),dlg.accept)
        restore.setEnabled(bool(rows) and not window.locked)
        layout.addWidget(restore)
        if dlg.exec() and not window.locked and versions.currentRow()>=0:
            window.editor.setHtml(rows[versions.currentRow()][1])
            window.save_note()
            window.reveal()

    def recover(self):
        path,_ = QFileDialog.getOpenFileName(self,"SQLite",str(Path(self.db.path).parent),"SQLite (*.db *.bak.*)")
        if not path:
            return
        try:
            conn = sqlite3.connect(Path(path).as_uri()+"?mode=ro",uri=True)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA trusted_schema=OFF")
                if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("SQLite")
                if not {'id','content'} <= {r[1] for r in conn.execute('PRAGMA table_info(notes)')}:
                    raise ValueError("Stickio")
                query = 'SELECT * FROM notes'
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='state'").fetchone():
                    query += ' WHERE id NOT IN (SELECT id FROM state WHERE deleted)'
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='inactive_notes'").fetchone():
                    from database.database import NOTE_FIELDS
                    query = (f"SELECT {NOTE_FIELDS} FROM notes UNION ALL SELECT {NOTE_FIELDS} "
                             "FROM inactive_notes WHERE id NOT IN (SELECT id FROM state WHERE deleted)")
                records = [transfer.note_from_dict(dict(row)) for row in conn.execute(query)]
            finally:
                conn.close()
            if records and QMessageBox.question(self,"Stickio",tr("Добавить копии заметок без замены текущих?") + "  " + str(len(records))) == QMessageBox.Yes:
                created = self.manager.import_notes(records)
                if len(created) != len(records):
                    QMessageBox.warning(self, "Stickio", tr("Добавлено заметок: %d") % len(created))
                self.tabs.setCurrentIndex(0)
                self.refresh()
        except (sqlite3.Error,TypeError,ValueError,OSError,transfer.TransferError) as exc:
            QMessageBox.warning(self,"Stickio",str(exc))

