"""Панель инструментов заметки.

Два ряда: верхний — оформление, нижний — прозрачность. Кнопки одной высоты
с текстом, содержимое центрировано. «Удалить» — компактная кнопка с иконкой
корзины, а не крупная надпись (раньше она доминировала и провоцировала промахи).
"""

from PySide6.QtCore import QRectF, Qt, QPoint, QSize, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QGridLayout, QLabel, QPushButton, QSlider, QSpinBox, QWidget,
)

from PySide6.QtCore import QEvent, QPropertyAnimation
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QTextListFormat, QTextCharFormat, QTextCursor
from services import i18n
from widgets.color_picker import ColorPopup

# Высота одной кнопки. Меньше 24 — у B/A/«14» текст уезжает вверх из-за
# центровки относительно обрезанного sizeHint, больше — панель становится
# выше, чем нужно для такого количества элементов.
BTN_H = 32

# Радиус скругления самой панели.
PANEL_RADIUS = 14

# Цветовой образец рисуется прямо в paintEvent кнопки. Любые вложенные
# виджеты внутри QPushButton сдвигаются непредсказуемо: setFixedSize родителя
# или ребёнка могут сбросить позицию в (0,0), а QGridLayout внутри QPushButton
# игнорирует alignment. Проще нарисовать цвет самому, чем воевать с layout'ом.
SWATCH_RADIUS = 6


class _SwatchButton(QPushButton):
    """Кнопка-образец: белая подложка с цветным квадратом внутри."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("swatchBackdrop")
        self._swatch_color = QColor("#FFF4A8")
        self.setStyleSheet(
            "QPushButton#swatchBackdrop { padding: 0;"
            " border: 1px solid rgba(0,0,0,110); border-radius: %dpx;"
            " background: #ffffff; }"
            "QPushButton#swatchBackdrop:hover { border-color: #1a1a1a; }"
            % SWATCH_RADIUS
        )

    def set_swatch_color(self, color: QColor):
        self._swatch_color = QColor(color)
        self.update()

    def paintEvent(self, event):
        # Сначала рисуем QSS-фон подложки, потом — цветной квадрат сверху.
        super().paintEvent(event)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        margin = 3
        color_path = QPainterPath()
        color_path.addRoundedRect(
            margin + 0.5, margin + 0.5,
            self.width() - 2 * margin - 1,
            self.height() - 2 * margin - 1,
            SWATCH_RADIUS - 2, SWATCH_RADIUS - 2,
        )
        painter.fillPath(color_path, self._swatch_color)


def trash_icon(color: str = "#ffffff") -> QIcon:
    """Иконка корзины 16×16 — вместо надписи «Удалить»."""
    pm = QPixmap(16, 16)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(2, 3, 12, 2, 1, 1)  # крышка
    p.drawRoundedRect(5, 1, 6, 2, 1, 1)   # ручка
    p.drawRoundedRect(3, 6, 10, 9, 1, 1)  # корпус
    p.end()
    return QIcon(pm)


def pin_icon(color: str = "#1f1f1f") -> QIcon:
    """Значок булавки 16×16 — вместо надписи «Закрепить».

    Надпись не влезла бы в квадрат 24×24 рядом с B/A/±, а иконка
    читается и в нажатом состоянии: цвет меняет QSS, не рисунок.
    """
    pm = QPixmap(16, 16)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color), 1.6))
    p.setBrush(QColor(color))
    # шляпка: круг сверху
    p.drawEllipse(5, 1, 6, 5)
    # игла: diagonal down
    p.drawLine(8, 6, 8, 14)
    # tip
    p.setPen(QPen(QColor(color), 1.6))
    p.drawPoint(8, 15)
    p.end()
    return QIcon(pm)


class Toolbar(QWidget):
    """Панель инструментов для настройки внешнего вида заметки."""

    background_color_selected = Signal(QColor)
    text_color_selected = Signal(QColor)
    font_size_changed = Signal(int)
    bold_toggled = Signal(bool)
    opacity_changed = Signal(int)
    delete_requested = Signal()
    pin_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint,
        )
        self._popup = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # Без прозрачности фон окна заливается сплошным прямоугольником
        # поверх QSS-рамки: border-radius: 8px рисуется, но углы всё равно
        # остаются квадратными (проверено рендером на цветную подложку).
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        grid = QGridLayout(self)
        grid.setContentsMargins(14, 14, 14, 14)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(10)
        # Фон панели рисуется в paintEvent, а не через QSS: у top-level окна
        # border-radius из стилей не делает углы прозрачными — они всё равно
        # заливаются фоном окна (проверено рендером на цветную подложку).
        self.panel_style = (
            "Toolbar { color: #1f1f1f; }"
            "QPushButton { color: #1f1f1f; background: #ffffff;"
            " border: 1px solid rgba(0,0,0,32); border-radius: 5px;"
            " padding: 0 6px;"
            " font-size: 12px; }"
            "QPushButton:hover { background: #f0f0f2; border-color: #1a1a1a; }"
            "QPushButton:pressed { background: #e2e2e6; }"
            "QPushButton:checked { background: #c8efe1;"
            " border: 1px solid #319985; }"
            "QPushButton#boldButton { font-weight: 700; font-size: 13px;"
            " padding: 0; }"
            "QPushButton#stepButton { font-size: 14px; font-weight: 700;"
            " padding: 0; }"
            "QPushButton#deleteButton { background: #c0392b;"
            " border: 1px solid #8e2a1e; padding: 0; }"
            "QPushButton#deleteButton:hover { background: #d64534;"
            " border-color: #6f2117; }"
            "QPushButton#deleteButton:pressed { background: #a52f23; }"
            "QSpinBox, QLabel { color: #1f1f1f; font-size: 12px; }"
            "QSpinBox { background: #ffffff;"
            " border: 1px solid rgba(0,0,0,32); border-radius: 5px;"
            " padding: 0 4px;"
            " min-width: 36px; }"
            "QSlider::groove:horizontal { height: 4px; background: #d6d6d9;"
            " border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 12px; margin: -4px 0;"
            " background: #ffffff; border: 1px solid #6f6f6f;"
            " border-radius: 6px; }"
            "QSlider::sub-page:horizontal { background: #267664;"
            " border-radius: 2px; }"
        )

        # --- верхняя строка: оформление -------------------------------
        # Образец фона внутри белой рамки: иначе на жёлтой/голубой заметке
        # образец сливается с фоном. Подложка — обычная кнопка, цвет рисуется
        # в её paintEvent напрямую через QPainter: любые вложенные виджеты
        # внутри QPushButton сдвигаются по-разному в зависимости от того,
        # кто первым зовёт setFixedSize/move.
        self.apply_theme()
        self.background_button = _SwatchButton()
        self.background_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.background_button.setFixedSize(40, BTN_H)
        self.background_button.clicked.connect(self._choose_background)
        grid.addWidget(self.background_button, 0, 0)

        self.text_color_button = QPushButton("A")
        self.text_color_button.setObjectName("textColorButton")
        self.text_color_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text_color_button.setFixedSize(BTN_H, BTN_H)
        self.text_color_button.clicked.connect(self._choose_text_color)
        grid.addWidget(self.text_color_button, 0, 1)

        self.font_minus = QPushButton("\u2212")
        self.font_minus.setObjectName("stepButton")
        self.font_minus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.font_minus.setFixedSize(BTN_H, BTN_H)
        grid.addWidget(self.font_minus, 0, 2)

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(8, 72)
        self.font_size_spin.setValue(18)
        self.font_size_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.font_size_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.font_size_spin.setContentsMargins(0, 0, 0, 0)
        # Размер шрифта обязан совпадать с «B»/«A» (13px). QSpinBox центрирует
        # текст внутри своего lineEdit, а QPushButton — относительно всей
        # кнопки, поэтому при 12px цифры уезжали на 1px вверх относительно
        # соседей. Одинаковый кегль выравнивает базовые линии сам; подгонять
        # padding-top не нужно и вредно — он ломает симметрию сверху/снизу.
        self.font_size_spin.setStyleSheet(
            "QSpinBox { font-size: 13px; padding: 0 4px;"
            " min-width: 36px; }"
            "QSpinBox::up-button, QSpinBox::down-button { width: 0; height: 0; }"
        )
        self.font_size_spin.valueChanged.connect(self.font_size_changed)
        self.font_size_spin.setFixedHeight(BTN_H)
        self.font_size_spin.setFixedWidth(40)
        grid.addWidget(self.font_size_spin, 0, 3)
        # ± подключаем после создания спинбокса
        self.font_minus.clicked.connect(self.font_size_spin.stepDown)

        self.font_plus = QPushButton("+")
        self.font_plus.setObjectName("stepButton")
        self.font_plus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.font_plus.setFixedSize(BTN_H, BTN_H)
        self.font_plus.clicked.connect(self.font_size_spin.stepUp)
        grid.addWidget(self.font_plus, 0, 4)

        self.bold_button = QPushButton("B")
        self.bold_button.setObjectName("boldButton")
        self.bold_button.setCheckable(True)
        self.bold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bold_button.setFixedSize(BTN_H, BTN_H)
        self.bold_button.toggled.connect(self.bold_toggled)
        grid.addWidget(self.bold_button, 0, 5)
        for column, color in [(6,"#FAFAF7"),(7,"#292B30")]:
            swatch = QPushButton()
            swatch.setFixedSize(30,30)
            swatch.setStyleSheet("border:1px solid #aeb8b6;border-radius:15px;background:"+color)
            swatch.clicked.connect(lambda _,v=color:self.background_color_selected.emit(QColor(v)))
            grid.addWidget(swatch,0,column)
        self.swatches = [grid.itemAtPosition(0,i).widget() for i in (6,7)]

        # Закрепление стоит перед «Удалить»: часто используемую кнопку
        # ставим ближе к центру, а удаление остаётся на отлёте справа.
        self.pin_button = QPushButton()
        self.pin_button.setObjectName("pinButton")
        self.pin_button.setIcon(pin_icon("#1f1f1f"))
        self.pin_button.setIconSize(QSize(12, 12))
        self.pin_button.setCheckable(True)
        self.pin_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_button.setFixedSize(BTN_H, BTN_H)
        self.pin_button.toggled.connect(self.pin_toggled)
        # Подсказку обновляем после отправки сигнала наружу, чтобы текст
        # соответствовал новому состоянию, а не предыдущему.
        self.pin_button.toggled.connect(self._update_pin_tooltip)
        grid.addWidget(self.pin_button, 2, 6)

        self.delete_button = QPushButton()
        self.delete_button.setObjectName("deleteButton")
        self.delete_button.setIcon(trash_icon("#ffffff"))
        self.delete_button.setIconSize(QSize(12, 12))
        self.delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_button.setFixedSize(BTN_H + 4, BTN_H)
        self.delete_button.clicked.connect(self.delete_requested)
        grid.addWidget(self.delete_button, 2, 7)

        # --- нижняя строка: прозрачность ------------------------------
        self.opacity_title = QLabel()
        self.opacity_title.setMinimumWidth(82)
        grid.addWidget(self.opacity_title, 1, 0, 1, 2)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(20, 100)
        self.opacity_slider.setValue(100)
        self.opacity_slider.setMinimumWidth(60)
        self.opacity_slider.setMaximumWidth(190)
        self.opacity_slider.setFixedHeight(BTN_H)
        self.opacity_slider.valueChanged.connect(self._update_opacity_label)
        self.opacity_slider.valueChanged.connect(self.opacity_changed)
        grid.addWidget(self.opacity_slider, 1, 2, 1, 4)

        self.opacity_label = QLabel("100%")
        self.opacity_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.opacity_label.setMinimumWidth(34)
        grid.addWidget(self.opacity_label, 1, 6, 1, 2)

        self.edit_controls = [self.bold_button, self.font_size_spin, self.font_minus,
                              self.font_plus, self.text_color_button,self.background_button]
        for col, (name, action) in enumerate([
            ("I", "Italic"), ("U","Underline"), ("S","StrikeOut"), ("•","Disc"),
            ("1.","Decimal"), ("☐","task")]):
            button = QPushButton(name)
            button.setFixedSize(32,32)
            button.setStyleSheet("padding:0;font-size:15px")
            font = button.font()
            font.setItalic(action=="Italic")
            font.setUnderline(action=="Underline")
            font.setStrikeOut(action=="StrikeOut")
            if action=="task":
                font.setFamily("Segoe UI Symbol")
            button.setFont(font)
            button.setObjectName(action)
            button.clicked.connect(lambda _,a=action:self.format_text(a))
            grid.addWidget(button, 2, col)
            self.edit_controls.append(button)
        self.edit_controls.extend(self.swatches)
        self.lock = QPushButton()
        self.lock.setCheckable(True)
        self.lock.toggled.connect(lambda checked: self.parent().set_locked(checked))
        self.duplicate = QPushButton()
        self.duplicate.clicked.connect(lambda: self.parent().duplicate_requested.emit(self.parent()))
        self.reset = QPushButton()
        self.reset.clicked.connect(self.reset_size)
        self.edit_controls.append(self.reset)
        for b,col,span in ((self.lock,0,3),(self.duplicate,3,3),(self.reset,6,2)):
            b.setMinimumHeight(30)
            grid.addWidget(b,3,col,1,span)
        for column in range(8):
            grid.setColumnStretch(column, 0)

        # Подписи ставим одним вызовом, а не по месту создания кнопок:
        # смена языка переиспользует ровно этот же код.
        self.retranslate()

        self.set_background_color(QColor("#FFF4A8"))
        self.set_text_color(QColor("#222222"))
        self.adjustSize()
        self.setFixedSize(self.sizeHint())

    def apply_theme(self):
        dark = QApplication.palette().window().color().lightness() < 128
        style = self.panel_style
        self.panel_color = QColor("#25292e" if dark else "#fafafa")
        if dark:
            for light, replacement in (("#1f1f1f","#f4f6f7"),("#ffffff","#373e45"),
                    ("#f0f0f2","#475059"),("#e2e2e6","#4b565f"),("#c8efe1","#22665a"),
                    ("#d6d6d9","#626b71"),("#267664","#49b397")):
                style = style.replace(light,replacement)
        if self.styleSheet() != style:
            self.setStyleSheet(style)
        if hasattr(self, "pin_button"):
            self.pin_button.setIcon(pin_icon("#ffffff" if dark else "#1f1f1f"))

    def paintEvent(self, event):
        """Скруглённый фон панели — вручную, чтобы углы были с гладким краем."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(
            QRectF(0.5, 0.5, self.width() - 1, self.height() - 1),
            PANEL_RADIUS, PANEL_RADIUS,
        )
        painter.fillPath(path, self.panel_color)
        painter.setPen(QColor(0, 0, 0, 110))
        painter.drawPath(path)

    def retranslate(self):
        """Ставит подписи панели под текущий язык интерфейса.

        Панель целиком состоит из подсказок, поэтому перевести её дешевле,
        чем пересоздать: пересоздание потеряло бы подобранный размер и
        положение относительно заметки.
        """
        self.lock.setText(i18n.tr("Блокировка"))
        self.duplicate.setText(i18n.tr("Дублировать"))
        self.reset.setText(i18n.tr("Размер"))
        self.reset.setToolTip(i18n.tr("Размер по умолчанию"))
        for button,label in zip(self.edit_controls[6:12],("Курсив","Подчёркнутый","Зачёркнутый","Список","Нумерация","Задача")):
            button.setToolTip(i18n.tr(label))
        self.background_button.setToolTip(i18n.tr("Цвет фона"))
        self.text_color_button.setToolTip(i18n.tr("Цвет текста"))
        self.font_minus.setToolTip(i18n.tr("Уменьшить текст"))
        self.font_size_spin.setToolTip(i18n.tr("Размер шрифта"))
        self.font_plus.setToolTip(i18n.tr("Увеличить текст"))
        self.bold_button.setToolTip(i18n.tr("Жирный"))
        self._update_pin_tooltip()
        self.delete_button.setToolTip(i18n.tr("Удалить заметку"))
        self.opacity_title.setText(i18n.tr("Прозрачность"))
        self.opacity_title.setToolTip(i18n.tr("Прозрачность заметки"))
        self.opacity_slider.setToolTip(i18n.tr("Прозрачность"))
        # В подсказках образцов есть и сам цвет — их надо переставить заново,
        # иначе там остался бы прежний язык.
        if getattr(self, "_current_background", None) is not None:
            self.set_background_color(self._current_background)
        if getattr(self, "_current_text", None) is not None:
            self.set_text_color(self._current_text)

    # --- синхронизация состояния --------------------------------------
    def set_background_color(self, color: QColor):
        name = color.name()
        self._current_background = QColor(color)
        self.background_button.set_swatch_color(color)
        self.background_button.setToolTip(
            i18n.tr("Цвет фона — %s") % name.upper()
        )

    def set_text_color(self, color: QColor):
        name = color.name()
        self._current_text = QColor(color)
        backdrop = "#25292e" if color.lightness() > 150 else "#ffffff"
        self.text_color_button.setStyleSheet(
            "color: %s; font-weight: 700; font-size: 13px; padding: 0;"
            " background: %s; border: 1px solid rgba(0,0,0,32);"
            " border-radius: 5px;" % (name,backdrop)
        )
        self.text_color_button.setToolTip(
            i18n.tr("Цвет текста — %s") % name.upper()
        )

    def set_bold_checked(self, checked: bool):
        self.bold_button.blockSignals(True)
        self.bold_button.setChecked(checked)
        self.bold_button.blockSignals(False)

    def _update_pin_tooltip(self):
        """Подсказка булавки зависит от её состояния.

        Подсказка обязана говорить, что произойдёт, а не что включено:
        «Открепить» на нажатой кнопке понятнее, чем «Закрепить» с галочкой.
        """
        checked = self.pin_button.isChecked()
        self.pin_button.setToolTip(
            i18n.tr("Открепить заметку") if checked
            else i18n.tr("Закрепить заметку поверх всех окон")
        )

    def set_pin_checked(self, checked: bool):
        """Ставит булавку в состояние заметки, не вызывая сигнал.

        blockSignals обязателен: при загрузке окна заметки состояние
        приходит из базы, и без блокировки получился бы «клик», который
        тут же перезаписал бы базу тем же значением — а при восстановлении
        видимости это запустило бы лишнее сохранение.
        """
        self.pin_button.blockSignals(True)
        self.pin_button.setChecked(checked)
        self.pin_button.blockSignals(False)
        self._update_pin_tooltip()

    def _update_opacity_label(self, value: int):
        self.opacity_label.setText("{}%".format(value))

    def set_opacity_value(self, value: int):
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(value)
        self.opacity_slider.blockSignals(False)
        self.opacity_label.setText("{}%".format(value))

    def set_current_colors(self, background: QColor, text: QColor):
        self._current_background = QColor(background)
        self._current_text = QColor(text)
        self.set_background_color(self._current_background)
        self.set_text_color(self._current_text)

    # --- всплывающие палитры -------------------------------------------
    def _choose_background(self):
        self._open_popup(
            self.background_button,
            self.background_color_selected,
            for_text=False,
            current=getattr(self, "_current_background", None),
        )

    def _choose_text_color(self):
        self._open_popup(
            self.text_color_button,
            self.text_color_selected,
            for_text=True,
            current=getattr(self, "_current_text", None),
        )

    def _open_popup(self, anchor: QWidget, signal, for_text: bool, current=None):
        self._close_popup()
        popup = ColorPopup(self, for_text=for_text)
        if current is not None:
            popup.set_current(current)
        popup.color_selected.connect(signal)
        popup.finished.connect(self._forget_popup)
        popup.finished.connect(popup.deleteLater)
        self._popup = popup
        self._place_popup(popup, anchor)

    def _close_popup(self):
        popup = getattr(self, "_popup", None)
        if popup is not None:
            self._popup = None
            popup.close()

    def _forget_popup(self, *_args):
        if self.sender() is self._popup:
            self._popup = None

    def reset_size(self):
        w = self.parent()
        if w.folded:
            w.fold()
        defaults = w.settings.note_defaults()
        w.resize(defaults['width'], defaults['height'])
        w.save_note()

    def format_text(self,action):
        editor = self.parent().editor
        c = editor.textCursor()
        if action in ("Disc","Decimal"):
            c.createList(getattr(QTextListFormat.Style,"List"+action))
        elif action=="task":
            if c.hasSelection() and "\u2029" in c.selectedText():
                document = editor.document()
                first = document.findBlock(c.selectionStart())
                # A selection ending at the start of the next line excludes it.
                last = document.findBlock(c.selectionEnd() - 1)
                start = first.position()
                end = last.position() + last.length() - 1
                positions = []
                block = first
                while block.isValid() and block.position() <= last.position():
                    text = block.text()
                    if text.strip() and not text.startswith(("☐ ", "☑ ")):
                        positions.append(block.position())
                    block = block.next()
                edit = QTextCursor(document)
                edit.beginEditBlock()
                try:
                    for position in reversed(positions):
                        edit.setPosition(position)
                        edit.insertText("☐ ")
                finally:
                    edit.endEditBlock()
                c.setPosition(start)
                c.setPosition(end + 2 * len(positions), QTextCursor.KeepAnchor)
                editor.setTextCursor(c)
            else:
                c.movePosition(QTextCursor.StartOfBlock)
                marker = c.block().text()[:2]
                if marker in ("☐ ","☑ "):
                    c.movePosition(QTextCursor.NextCharacter,QTextCursor.KeepAnchor,2)
                c.insertText("☑ " if marker=="☐ " else "☐ ")
                editor.setTextCursor(c)
        else:
            fmt = QTextCharFormat()
            getattr(fmt,"setFont"+action)(not getattr(editor.currentCharFormat(),"font"+action)())
            editor.mergeCurrentCharFormat(fmt)
        editor.setFocus()

    def showEvent(self,event):
        self.apply_theme()
        super().showEvent(event)
        QApplication.instance().installEventFilter(self)
        parent = self.parent()
        if parent and hasattr(parent,"settings") and parent.settings.settings.value("animations",True,type=bool):
            self.fade = getattr(self,"fade",None) or QPropertyAnimation(self,b"windowOpacity",self)
            self.fade.stop()
            self.fade.setDuration(135)
            self.fade.setStartValue(0.35)
            self.fade.setEndValue(1.)
            self.fade.start()

    def eventFilter(self,obj,event):
        if event.type()==QEvent.ApplicationDeactivate:
            self.hide()
        elif event.type()==QEvent.KeyPress and event.key()==Qt.Key_Escape and not self._popup:
            self.hide()
            return True
        elif event.type()==QEvent.MouseButtonPress and isinstance(obj,QWidget):
            # The palette is a separate Qt.Popup window, not a child in
            # the toolbar's window hierarchy. Let it receive the full click.
            if obj.window() in (self, self._popup):
                return False
            if obj is getattr(self.parent(), "toggle_button", None):
                return False
            if not QApplication.activeModalWidget():
                self.hide()
        return False

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        if hasattr(self,"fade"):
            self.fade.stop()
            self.setWindowOpacity(1.)
        self._close_popup()
        super().hideEvent(event)
        if hasattr(self.parent(),"controls"):
            self.parent().controls(self.parent().underMouse())

    @staticmethod
    def _place_popup(popup: ColorPopup, anchor: QWidget):
        """Ставит попап сбоку от панели, не перекрывая её."""
        place_popup(popup, anchor)


def place_popup(popup: ColorPopup, anchor: QWidget):
    """Ставит попап сбоку от окна-якоря, не перекрывая его.

    Отдельная функция, а не метод: палитру открывают и панель заметки, и
    диалог настроек, а размещать её одинаково нужно в обоих случаях.
    """
    from PySide6.QtWidgets import QApplication

    popup.adjustSize()
    panel = anchor.window()
    screen = QApplication.screenAt(
        panel.mapToGlobal(QPoint(panel.width() // 2, 0))
    ) or QApplication.primaryScreen()
    area = screen.availableGeometry()

    popup.resize(
        popup.width(), min(popup.height(), max(160, area.height() - 16))
    )

    anchor_top = anchor.mapToGlobal(QPoint(0, 0))
    gap = 6
    right_x = panel.mapToGlobal(QPoint(panel.width(), 0)).x() + gap
    left_x = panel.mapToGlobal(QPoint(0, 0)).x() - popup.width() - gap

    if right_x + popup.width() <= area.right() + 1:
        x = right_x
    elif left_x >= area.left():
        x = left_x
    else:
        x = min(
            max(right_x, area.left()),
            area.right() - popup.width() + 1,
        )

    y = anchor_top.y()
    if y + popup.height() > area.bottom() + 1:
        y = max(area.top(), area.bottom() - popup.height() + 1)
    popup.move(QPoint(x, y))
    popup.show()