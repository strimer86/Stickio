import logging

from PySide6.QtCore import QObject, QRect, Signal

from database.database import Database
from models.note import DEFAULT_HEIGHT, DEFAULT_WIDTH, Note
from services import i18n
from services.settings import Settings
from widgets.sticky_note import MIN_VISIBLE_HEIGHT, MIN_VISIBLE_WIDTH, StickyNote

logger = logging.getLogger(__name__)

# Шаг каскада и предел попыток подбора свободного места.
CASCADE_STEP = 28
CASCADE_LIMIT = 60
# Откуда начинаем раскладывать новые заметки.
CASCADE_START = (120, 120)


def plural_notes(count: int) -> str:
    """Форма слова «заметка» для числа — по правилам текущего языка.

    Само правило живёт в services/i18n.py: у русского три формы и второй
    десяток ведёт себя как исключение (2, 3, 4 и 22 — «заметки», но 11..14 —
    «заметок»), у английского форм две. Здесь остаётся только имя слова.
    """
    return i18n.plural("note", count)


def notes_count_label(count: int) -> str:
    """Подпись для трея: «Stickio — 3 заметки»."""
    return "Stickio — %d %s" % (count, plural_notes(count))


def rects_overlap(a: QRect, b: QRect) -> bool:
    """Пересекаются ли прямоугольники (касание границ — не пересечение)."""
    return (
        a.x() < b.x() + b.width()
        and b.x() < a.x() + a.width()
        and a.y() < b.y() + b.height()
        and b.y() < a.y() + a.height()
    )


def cascade_position(occupied, width: int, height: int, area: QRect,
                     start=CASCADE_START, step: int = CASCADE_STEP,
                     limit: int = CASCADE_LIMIT) -> tuple:
    """Свободное место для новой заметки — каскадом от стартовой точки.

    Без этого все новые заметки встают в одну точку (x/y по умолчанию из
    схемы БД) и полностью перекрывают друг друга: создаёшь вторую — видишь
    одну.

    Args:
        occupied: прямоугольники уже открытых заметок (QRect).
        area: доступная геометрия экрана.
        start: точка, от которой идёт каскад.

    Returns:
        (x, y) — левый верхний угол. Если целиком свободного места нет,
        возвращает последнюю проверенную позицию каскада: пусть заметка
        ляжет со сдвигом, чем точь-в-точь поверх первой (иначе создаёшь
        вторую — видишь одну).
    """
    span_x = max(1, area.width() - width)
    span_y = max(1, area.height() - height)
    # Стартовую точку зажимаем внутрь экрана: иначе на втором мониторе со
    # своим началом координат каскад уехал бы за пределы видимой области.
    start_x = min(max(start[0], area.left()), area.left() + span_x)
    start_y = min(max(start[1], area.top()), area.top() + span_y)

    position = (start_x, start_y)
    for index in range(limit):
        offset = index * step
        x = area.left() + (start_x - area.left() + offset) % span_x
        y = area.top() + (start_y - area.top() + offset) % span_y
        position = (x, y)
        candidate = QRect(x, y, width, height)
        if not any(rects_overlap(candidate, rect) for rect in occupied):
            return position
    return position


class NoteManager(QObject):
    # Набор заметок изменился (создана, удалена, загружена). Подпись трея
    # подписывается на него, чтобы счётчик не пришлось обновлять вручную из
    # каждого места: забыть это сделать — самый вероятный способ получить
    # устаревшее число.
    notes_changed = Signal()
    content_changed = Signal()
    write_failed = Signal()

    def __init__(self, database: Database, parent=None, settings=None):
        super().__init__(parent)
        self.database = database
        self.settings = settings or Settings()
        self.dormant = set()
        self.stopping = False
        self._batch = False
        self.deleted = []
        self.windows: dict[int, StickyNote] = {}
        # Кто был виден на момент последнего hide_all — чтобы Ctrl+Shift+H
        # возвращал ровно ту картину, что была, а не «включить всё».
        self._visible_before_hide: list[int] = []

    def load_all(self):
        saved = self.database.get_all_notes()
        if not saved:
            return
        states = self.database.states()
        for note in saved:
            if states.get(note.id, {}).get("hidden"):
                self.dormant.add(note.id)
            else:
                self._open_window(note, show=True)
        self.notes_changed.emit()

    def create_note(self) -> StickyNote | None:
        # Настройки задают вид НОВОЙ заметки; у уже сохранённых свои цвета.
        fields = self.settings.note_defaults()
        # Размер берём из настроек, а не из констант модели: cascade_position
        # подбирает место под конкретный прямоугольник, и если посчитать
        # позицию для одного размера, а записать другой, увеличившаяся заметка
        # налезет на соседнюю.
        width = fields.get("width", DEFAULT_WIDTH)
        height = fields.get("height", DEFAULT_HEIGHT)
        x, y = self._free_position(width, height)
        fields["x"], fields["y"] = x, y
        try:
            note_id = self.database.create_note(**fields)
        except Exception:
            logger.exception("Could not create note")
            self.write_failed.emit()
            return None
        note = self.database.get_note(note_id)
        window = self._open_window(note, show=True)
        self._raise_window(window)
        self.notes_changed.emit()
        return window

    def _free_position(self, width: int, height: int) -> tuple:
        """Подбирает место, где новая заметка никого не перекроет."""
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication

        screen = QApplication.screenAt(QCursor.pos())
        if screen is None:
            screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

        occupied = [
            QRect(window.note.x, window.note.y, window.note.width, window.note.height)
            for window in self.windows.values()
            if window.isVisible()
        ]
        return cascade_position(occupied, width, height, area)

    def import_notes(self, records) -> list:
        """Добавляет заметки из файла экспорта. Возвращает созданные окна.

        Именно ДОБАВЛЯЕТ, а не заменяет: файл может быть выгрузкой с другого
        компьютера, и затирать текущие заметки было бы потерей данных.

        Координаты из файла не переносим, если они привели бы к наложению:
        выгрузка сделана на экране другого размера, и заметка целиком за
        границей нового выглядела бы как «импорт ничего не дал».
        """
        created = []
        for fields in records:
            fields = dict(fields)
            width = fields.get("width", DEFAULT_WIDTH)
            height = fields.get("height", DEFAULT_HEIGHT)
            if not self._position_visible(fields.get("x"), fields.get("y"), width, height):
                x, y = self._free_position(width, height)
                fields["x"], fields["y"] = x, y
            try:
                note_id = self.database.create_note(**fields)
            except Exception:
                logger.exception("Failed to import note from file")
                continue
            note = self.database.get_note(note_id)
            created.append(self._open_window(note, show=True))
        logger.info("Imported %d notes", len(created))
        if created:
            self.notes_changed.emit()
        return created

    def _position_visible(self, x, y, width: int, height: int) -> bool:
        """Поместится ли заметка из файла на какой-нибудь из экранов.

        Проверяем только видимость: если координаты пересекаются с уже
        открытыми заметками, это не ошибка — пользователь сам разложит их.
        """
        from PySide6.QtWidgets import QApplication

        if x is None or y is None:
            return False
        rect = QRect(int(x), int(y), int(width), int(height))
        for screen in QApplication.screens():
            avail = screen.availableGeometry()
            inter = avail.intersected(rect)
            if inter.width() < MIN_VISIBLE_WIDTH or inter.height() < MIN_VISIBLE_HEIGHT:
                continue
            if rect.top() < avail.top():
                continue
            return True
        return False

    def _open_window(self, note: Note, show: bool) -> StickyNote:
        window = StickyNote(note, self.database, settings=self.settings)
        window.delete_requested.connect(self.delete_window)
        window.new_note_requested.connect(self.create_note)
        self.dormant.discard(note.id)
        self.windows[note.id] = window
        window.set_locked(self.database.locked(note.id), persist=False)
        window.duplicate_requested.connect(self.duplicate)
        window.visibility_changed.connect(self.visibility)
        window.saved.connect(self.content_changed)
        if show:
            window.show()
        window._registered = True
        return window

    def visibility(self, key, visible):
        if self.stopping or self._batch or key not in self.windows:
            return
        try:
            self.database.change(key, hidden=int(not visible))
        except Exception:
            logger.exception("Visibility update failed")
            self.write_failed.emit()
        self.notes_changed.emit()

    def duplicate(self, window):
        if window.save_note() is False:
            return
        fields = vars(window.note).copy()
        fields.pop('id')
        fields['x'], fields['y'] = self._free_position(fields['width'], fields['height'])
        try:
            key = self.database.create_note(**fields)
        except Exception:
            logger.exception("Could not duplicate note")
            self.write_failed.emit()
            return
        self._raise_window(self._open_window(self.database.get_note(key), True))
        self.notes_changed.emit()

    def get_window(self, key):
        if key in self.dormant:
            return self._open_window(self.database.get_note(key), False)
        return self.windows[key]

    def deactivate(self, key, trash=False):
        import time
        window = self.windows.get(key)
        if window and window.save_note() is False:
            return
        self.database.change(key, deleted=int(time.time()) if trash else 0,
                             archived=int(not trash), hidden=1)
        if trash:
            self.deleted.append(key)
        self.dormant.discard(key)
        if window:
            self.windows.pop(key)
            window.hide()
            window.deleteLater()
        self.notes_changed.emit()

    def restore(self,key):
        self.database.change(key, archived=0,deleted=0,hidden=0)
        self.deleted = [item for item in self.deleted if item != key]
        self.dormant.add(key)
        self.get_window(key).reveal()
        self.notes_changed.emit()

    def delete_window(self, window: StickyNote):
        """Удаляет заметку: сначала БД, потом UI.

        Если удаление из БД упало — окно оставляем открытым, чтобы данные
        не «оживали» при следующем запуске (зомби-заметка).
        """
        try:
            self.deactivate(window.note.id, trash=True)
        except Exception:
            logger.exception("Failed to delete note id=%s from database", window.note.id)
            self.write_failed.emit()
            return


    def _visible_ids(self) -> list[int]:
        """ID видимых заметок в стабильном (по id) порядке."""
        return [i for i in self.windows if self.windows[i].isVisible()]

    def show_one(self):
        """Циклически показывает заметки по одной (клик по иконке трея).

        Если все заметки скрыты — показывает первую. Если одна показана —
        скрывает её и показывает следующую. Последняя → снова первая.
        """
        ids = sorted(set(self.windows) | self.dormant)
        if not ids:
            return

        visible = self._visible_ids()
        if not visible:
            self._raise_window(self.get_window(ids[0]))
            return

        if len(visible) > 1:
            # Несколько видно (после show_all или хоткея) — сворачиваем к одной
            for i in visible[1:]:
                self.windows[i].hide()
            self._raise_window(self.windows[visible[0]])
            return

        current = visible[0]
        if len(ids) == 1:
            # Одна заметка во всём приложении: клик работает как переключатель
            self.windows[current].hide()
            return

        # Следующая считаем по порядку id, но стартуем от реально видимой —
        # раньше индекс брался от начала списка, из-за чего клик по трею
        # с заметки #5 открывал #1, а не #6.
        idx = ids.index(current)
        next_id = ids[(idx + 1) % len(ids)]
        self.windows[current].hide()
        self._raise_window(self.get_window(next_id))

    def hide_all(self):
        """Скрывает все заметки, запоминая текущий видимый набор."""
        visible = self._visible_ids()
        if visible and self._set_visible([self.windows[i] for i in visible], False):
            self._visible_before_hide = visible

    def _set_visible(self, windows, visible):
        if not windows:
            return True
        if self.database is not None:
            try:
                self.database.set_visibility([w.note.id for w in windows], visible)
            except Exception:
                logger.exception("Could not save visibility")
                self.write_failed.emit()
                return False
        self._batch = True
        try:
            for window in windows:
                if visible:
                    window.show()
                    window.raise_()
                else:
                    window.hide()
        finally:
            self._batch = False
        self.notes_changed.emit()
        return True

    def show_all(self):
        """Возвращает то, что было видно до последнего hide_all.

        Если скрывать было нечего (заметки гасили по одной) — показываем все:
        для пользователя хоткей должен что-то сделать, а не молча ничего.
        """
        target = [
            self.windows[i] for i in self._visible_before_hide
            if i in self.windows
        ]
        if not target:
            for key in list(self.dormant):
                self.get_window(key)
            target = list(self.windows.values())
        if not self._set_visible(target, True):
            return
        self._visible_before_hide = []
        if target:
            target[0].activateWindow()

    def close_all(self):
        self.stopping = True
        for window in list(self.windows.values()):
            window.close()

    @staticmethod
    def _raise_window(window: StickyNote):
        window.show()
        window.raise_()
        window.activateWindow()
