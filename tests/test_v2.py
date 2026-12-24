import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QPoint, QEvent
from PySide6.QtTest import QTest
from PySide6.QtGui import QTextCursor, QTextListFormat
from PySide6.QtWidgets import QApplication, QPushButton
from app import App
from database.database import Database
from services.note_manager import NoteManager
from settings_isolation import isolated_settings
from widgets.center import Center
from widgets.search_window import apply_highlight

qt = QApplication.instance() or QApplication([])


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "test.db")
        self.settings = isolated_settings(self.temp.name)
        self.settings.settings.setValue("animations", False)
        self.settings.set_confirm_delete(False)
        self.start()

    def start(self):
        self.db = Database(self.path)
        self.m = NoteManager(self.db, settings=self.settings)
        self.m.load_all()
        self.app = SimpleNamespace(manager=self.m, database=self.db, _open_settings=lambda: None)

    def stop(self):
        self.m.close_all()
        self.db.close()

    def tearDown(self):
        self.stop()
        self.temp.cleanup()

    def test_hide_restart(self):
        first = self.m.create_note()
        second = self.m.create_note()
        first.hide_note()
        self.stop()
        self.start()
        self.assertEqual(self.m.dormant,{first.note.id})
        self.assertEqual(set(self.m.windows),{second.note.id})
        self.m.show_all()
        self.assertEqual(len(self.m.windows),2)

    def test_delete_last_restart_and_restore(self):
        self.assertTrue(self.db.first_run)
        w = self.m.create_note()
        w.editor.setPlainText("test")
        w.confirm_delete()
        self.stop()
        self.start()
        self.assertFalse(self.db.first_run)
        self.assertFalse(self.m.windows)
        self.assertFalse(self.db.get_all_notes())
        c = Center(self.app)
        c.tabs.setCurrentIndex(4)
        self.assertEqual(c.list.count(),1)
        c.restore()
        self.assertEqual(self.m.get_window(1).editor.toPlainText(),"test")
        self.assertEqual(c.list.count(),0)

    def test_archive_and_undo(self):
        w = self.m.create_note()
        self.m.deactivate(w.note.id)
        self.assertFalse(self.db.get_all_notes())
        self.m.restore(1)
        self.m.deactivate(1,trash=True)
        c = Center(self.app)
        c.undo_delete()
        self.assertTrue(self.m.get_window(1).isVisible())

    def test_expire_trash(self):
        key = self.db.create_note(content="a")
        self.db.change(key,deleted=int(time.time())-31*86400)
        self.stop()
        self.start()
        self.assertIsNone(self.db.get_note(key))
        self.assertNotIn(key,self.db.states())

    def test_revision_limit(self):
        note = self.db.get_note(self.db.create_note())
        for n in range(25):
            note.content = str(n)
            self.db.save_note(note)
        self.db.save_note(note)
        self.assertEqual(len(self.db.history(note.id)),20)
        self.assertEqual(self.db.history(note.id)[0][1],"23")
        self.assertEqual(self.db.check(),"ok")

    def test_panel_dismiss(self):
        w = self.m.create_note()
        w.toggle_toolbar()
        QTest.mouseClick(w.toolbar.font_plus, Qt.LeftButton)
        self.assertTrue(w.toolbar.isVisible())
        QTest.mouseClick(w.editor.viewport(), Qt.LeftButton)
        self.assertFalse(w.toolbar.isVisible())
        w.toggle_toolbar()
        QTest.keyClick(w.editor,Qt.Key_Escape)
        self.assertFalse(w.toolbar.isVisible())
        w.toggle_toolbar()
        QApplication.sendEvent(qt,QEvent(QEvent.ApplicationDeactivate))
        self.assertFalse(w.toolbar.isVisible())

    def test_lock_resize_fold(self):
        w = self.m.create_note()
        height = w.height()
        w.fold()
        self.assertLess(w.height(),height)
        w.save_note()
        self.assertEqual(self.db.get_note(1).height,height)
        w.fold()
        w.begin_resize(QPoint())
        w.apply_resize(QPoint(10,20))
        w.finish_resize()
        self.assertEqual(w.height(),height+20)
        w.toolbar.lock.click()
        self.assertTrue(w.editor.isReadOnly())
        w.begin_move(QPoint())
        self.assertFalse(w.moving())
        self.stop()
        self.start()
        self.assertTrue(self.m.windows[1].locked)

    def test_pending_export_and_duplicate(self):
        w = self.m.create_note()
        w.editor.setPlainText("fresh")
        self.assertIn("fresh",App.current_notes(self.app)[0].content)
        w.toolbar.duplicate.click()
        self.assertEqual(self.m.windows[2].editor.toPlainText(),"fresh")

    def test_task_and_emoji(self):
        w = self.m.create_note()
        w.editor.setPlainText("🚀 Apollo")
        apply_highlight(w.editor,"Apollo")
        selections = w.editor.extraSelections()
        self.assertEqual(selections[0].cursor.selectedText(),"Apollo")
        w.toolbar.format_text("task")
        w.toolbar.format_text("task")
        self.assertTrue(w.editor.toPlainText().startswith("☑ "))

    def test_bulk_tasks_from_selection_keep_existing_and_undo(self):
        w = self.m.create_note()
        original = "first\n☑ done\n\nthird\nuntouched"
        w.editor.setPlainText(original)
        cursor = w.editor.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(w.editor.document().lastBlock().position(), QTextCursor.KeepAnchor)
        w.editor.setTextCursor(cursor)
        button = w.toolbar.findChild(QPushButton, "task")
        button.click()
        expected = "☐ first\n☑ done\n\n☐ third\nuntouched"
        self.assertEqual(w.editor.toPlainText(), expected)
        button.click()
        self.assertEqual(w.editor.toPlainText(), expected)
        w.editor.undo()
        self.assertEqual(w.editor.toPlainText(), original)

    def test_bulk_tasks_from_reversed_selection_persist(self):
        w = self.m.create_note()
        w.editor.setPlainText("🚀 first\nsecond\n☐ existing")
        cursor = w.editor.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.movePosition(QTextCursor.Start, QTextCursor.KeepAnchor)
        w.editor.setTextCursor(cursor)
        w.toolbar.format_text("task")
        expected = "☐ 🚀 first\n☐ second\n☐ existing"
        self.assertEqual(w.editor.toPlainText(), expected)
        w.save_note()
        self.stop()
        self.start()
        self.assertEqual(self.m.windows[w.note.id].editor.toPlainText(), expected)

    def test_compact_numbering_persists(self):
        w = self.m.create_note()
        w.editor.setPlainText("first\nsecond")
        w.editor.selectAll()
        w.toolbar.format_text("Decimal")
        doc = w.editor.document()
        self.assertLess(doc.indentWidth(), 40)
        self.assertEqual(doc.firstBlock().textList().format().style(), QTextListFormat.ListDecimal)
        self.assertEqual(doc.firstBlock().textList().count(), 2)
        w.save_note()
        self.stop()
        self.start()
        doc = self.m.windows[w.note.id].editor.document()
        self.assertLess(doc.indentWidth(), 40)
        self.assertEqual(doc.firstBlock().textList().count(), 2)

    def test_center_has_stickio_window_icon(self):
        from widgets.sticky_note import load_app_icon, create_app_icon
        load_app_icon()
        center = Center(self.app)
        self.assertFalse(center.windowIcon().isNull())
        self.assertEqual(center.windowIcon().cacheKey(), create_app_icon().cacheKey())
        center.close()

    def test_write_failure_keeps_note(self):
        w = self.m.create_note()
        with patch.object(self.db,'save_note',side_effect=OSError), self.assertLogs(level="ERROR"):
            self.m.deactivate(1,trash=True)
        self.assertTrue(w.save_warning.isVisible())
        self.assertIn(1,self.m.windows)


    def test_color_clicks(self):
        qt.processEvents()
        w = self.m.create_note()
        qt.processEvents()
        w.editor.setPlainText("Test")
        w.toggle_toolbar()
        bar = w.toolbar
        qt.processEvents()
        for button, value in [(bar.background_button,"#c6f1df"),(bar.text_color_button,"#123e7a")]:
            QTest.mouseClick(button,Qt.LeftButton)
            qt.processEvents()
            popup = bar._popup
            self.assertTrue(popup.isVisible())
            QTest.mouseClick(popup.picker._buttons[value],Qt.LeftButton)
            qt.processEvents()
            self.assertTrue(bar.isVisible())
            self.assertIsNone(bar._popup)
        saved = self.db.get_note(w.note.id)
        self.assertEqual(saved.background_color,"#c6f1df")
        self.assertEqual(saved.text_color,"#123e7a")
        self.assertIn("#123e7a",saved.content.lower())
        self.stop()
        self.start()
        restored = self.m.windows[saved.id]
        self.assertEqual(restored.grab().toImage().pixelColor(30,90).name(),"#c6f1df")
        cursor = restored.editor.textCursor()
        cursor.setPosition(2)
        self.assertEqual(cursor.charFormat().foreground().color().name(),"#123e7a")
        restored.toggle_toolbar()
        bar = restored.toolbar
        for button,value in [(bar.background_button,"#c6f1df"),(bar.text_color_button,"#123e7a")]:
            QTest.mouseClick(button,Qt.LeftButton)
            qt.processEvents()
            self.assertEqual(bar._popup.picker._buttons[value].property("current"),"true")
            bar._popup.reject()
            qt.processEvents()
        QTest.mouseClick(bar.background_button,Qt.LeftButton)
        with patch("widgets.color_picker.QColorDialog.getColor",return_value=bar._current_text):
            QTest.mouseClick(bar._popup.picker.custom_button,Qt.LeftButton)
            qt.processEvents()
        self.assertEqual(self.db.get_note(saved.id).background_color,"#123e7a")

    def test_batch_and_fold_state(self):
        w = self.m.create_note()
        self.m.create_note()
        w.fold()
        size = w.size()
        calls = []
        self.m.notes_changed.connect(lambda: calls.append(1))
        self.m.hide_all()
        self.m.show_all()
        self.assertEqual(len(calls), 2)
        self.assertEqual(w.size(), size)
        self.assertTrue(w.folded)
        w.fold()
        self.assertTrue(w.editor.isVisible())

    def test_center_tracks_saves(self):
        w = self.m.create_note()
        c = Center(self.app)
        c.show()
        self.addCleanup(c.hide)
        c.refresh()
        w.editor.setPlainText("New title")
        w.save_note()
        QTest.qWait(240)
        self.assertIn("New title",c.list.item(0).text())
        w.save_note()
        self.assertTrue(c.delay.isActive())
        c.hide()
        self.assertFalse(c.delay.isActive())

    def test_locked_history(self):
        from PySide6.QtWidgets import QDialog
        w = self.m.create_note()
        for content in ("previous","current"):
            w.editor.setPlainText(content)
            w.save_note()
        w.set_locked(True)
        c = Center(self.app)
        c.refresh()
        with patch.object(QDialog,"exec",return_value=1):
            c.history()
        self.assertEqual(w.editor.toPlainText(),"current")

    def test_legacy_read_does_not_restore_inactive(self):
        import sqlite3
        for key in (1,2,3):
            self.m.create_note()
        self.m.deactivate(1,trash=True)
        self.m.deactivate(2)
        self.stop()
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(conn.execute("SELECT id FROM notes").fetchall(),[(3,)])
            conn.execute("INSERT INTO notes(content) VALUES ('legacy')")
            conn.commit()
        finally:
            conn.close()
        self.start()
        self.assertEqual(len(self.db.get_all_notes(True)),4)
        self.m.restore(1)
        self.m.restore(2)
        self.assertEqual(len(self.db.get_all_notes()),4)
        self.assertIn("legacy", self.db.get_note(4).content)

    def test_before_upgrade_snapshot(self):
        import sqlite3
        from pathlib import Path
        from contextlib import closing
        legacy = Path(self.temp.name)/"legacy.db"
        with closing(sqlite3.connect(legacy)) as conn:
            conn.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT)")
            conn.execute("INSERT INTO notes(content) VALUES ('legacy')")
            conn.commit()
        for _ in range(2):
            upgraded = Database(str(legacy))
            self.assertEqual(upgraded.get_note(1).content,"legacy")
            upgraded.close()
        snapshots = list(legacy.parent.glob("notes-before-2.0-*.db"))
        self.assertEqual(len(snapshots),1)
        with closing(sqlite3.connect(snapshots[0])) as conn:
            self.assertEqual(conn.execute("SELECT * FROM notes").fetchall(),[(1,"legacy")])
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0],"ok")

    def test_recover_archive_without_trash(self):
        from services.transfer import backup_database
        from PySide6.QtWidgets import QMessageBox
        dest = os.path.join(self.temp.name, "backup.db")
        for text in ("trash","archive","active"):
            w = self.m.create_note()
            w.editor.setPlainText(text)
            w.save_note()
        self.m.deactivate(1,trash=True)
        self.m.deactivate(2)
        backup_database(self.db,dest)
        c = Center(self.app)
        with patch("widgets.center.QFileDialog.getOpenFileName",return_value=(dest,"")), patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            c.recover()
        self.assertEqual(sorted(w.editor.toPlainText() for w in self.m.windows.values()),["active","active","archive"])

    def test_failed_backup_preserves_previous(self):
        from services.transfer import backup_database,TransferError
        from pathlib import Path
        dest = Path(self.temp.name)/"backup.db"
        dest.write_bytes(b"previous")
        with patch.object(self.db,"backup_to",side_effect=OSError):
            with self.assertRaises(OSError):
                backup_database(self.db,str(dest))
        self.assertEqual(dest.read_bytes(),b"previous")
        with self.assertRaises(TransferError):
            backup_database(self.db,self.path)

    def test_failed_visibility_keeps_window(self):
        w = self.m.create_note()
        errors = []
        self.m.write_failed.connect(lambda: errors.append(True))
        with patch.object(self.db,"set_visibility",side_effect=OSError),self.assertLogs(level="ERROR"):
            self.m.hide_all()
        self.assertTrue(w.isVisible())
        self.assertTrue(errors)

    def test_startup_warning(self):
        from app import SettingsDialog
        with patch.object(self.settings,"autostart_blocked",return_value=True), patch.object(self.settings,"autostart_enabled",return_value=True):
            dialog = SettingsDialog(self.settings)
            self.assertFalse(dialog.startup_warning.isHidden())
            dialog.autostart.setChecked(False)
            self.assertTrue(dialog.startup_warning.isHidden())
            dialog.close()

    def test_system_hide_during_shutdown_keeps_user_choice(self):
        visible = self.m.create_note()
        hidden = self.m.create_note()
        hidden.hide_note()
        visible.hide()
        self.stop()
        self.start()
        self.assertEqual(set(self.m.windows),{1})
        self.assertEqual(self.m.dormant,{2})
        self.m.get_window(2).reveal()
        for w in self.m.windows.values():
            w.close()
        self.stop()
        self.start()
        self.assertEqual(set(self.m.windows),{1,2})

    def test_tray_cycle_persists_only_selected_window(self):
        self.m.create_note()
        self.m.create_note()
        self.m.show_one()
        self.m.show_one()
        self.stop()
        self.start()
        self.assertEqual(set(self.m.windows),{2})
        self.assertEqual(self.m.dormant,{1})

    def test_bulk_visibility_survives_system_hide(self):
        self.m.create_note()
        self.m.create_note()
        self.m.hide_all()
        self.stop()
        self.start()
        self.assertFalse(self.m.windows)
        self.m.show_all()
        for w in self.m.windows.values():
            w.hide()
        self.stop()
        self.start()
        self.assertEqual(set(self.m.windows),{1,2})
