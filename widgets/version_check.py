"""On-demand release lookup. No installer is downloaded or run."""
import json
import re

from PySide6.QtCore import QUrl, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from services.app_info import APP_SITE, app_version
from services.i18n import tr


def numbers(version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2,3}", version):
        raise ValueError("Invalid version")
    parts = tuple(map(int,version.split(".")))
    return parts + (0,) * (4-len(parts))


def published_version(data, page=False):
    if page:
        match = re.search(rb'"softwareVersion"\s*:\s*"([0-9.]+)"', data)
        if not match:
            raise ValueError("Missing version")
        value = match[1].decode("ascii")
    else:
        info = json.loads(data)
        value = info.get("version") if isinstance(info,dict) else None
    numbers(value)
    return value


class VersionCheck(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Проверить обновления"))
        self.setMinimumWidth(355)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22,20,22,20)
        layout.setSpacing(14)
        title = QLabel("Stickio  " + app_version())
        title.setStyleSheet("font:600 16pt 'Segoe UI'")
        layout.addWidget(title)
        self.message = QLabel(tr("Проверяем версию на stickio.tumioai.ru…"))
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.link = QPushButton(tr("Открыть страницу загрузки"))
        self.link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(APP_SITE+"/#download")))
        layout.addWidget(self.link)
        self.link.hide()
        close = QPushButton(tr("Закрыть"))
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self.network = QNetworkAccessManager(self)
        self.timer = QTimer(self,singleShot=True,interval=12000)
        self.timer.timeout.connect(self.cancel)
        self.finished.connect(self.cancel)
        self.reply = None
        self.timer.start()
        self.request(False)

    def cancel(self,*_):
        self.timer.stop()
        if self.reply and self.reply.isRunning():
            self.reply.abort()

    def request(self,page):
        req = QNetworkRequest(QUrl(APP_SITE+("/" if page else "/version.json")))
        req.setAttribute(QNetworkRequest.RedirectPolicyAttribute,QNetworkRequest.ManualRedirectPolicy)
        req.setRawHeader(b"User-Agent",b"Stickio")
        req.setRawHeader(b"Cache-Control",b"no-cache")
        self.reply = self.network.get(req)
        self.reply.downloadProgress.connect(self.limit)
        self.reply.finished.connect(lambda: self.complete(page))

    def limit(self,received,total):
        if max(received,total)>512*1024 and self.reply and self.reply.isRunning():
            self.reply.abort()

    def complete(self,page):
        reply,self.reply = self.reply,None
        reply.deleteLater()
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        if not page and status==404 and self.timer.isActive():
            self.request(True)
            return
        self.timer.stop()
        try:
            if status!=200 or reply.error()!=QNetworkReply.NoError or reply.bytesAvailable()>512*1024:
                raise ValueError("HTTP")
            remote = published_version(bytes(reply.readAll()),page)
            if numbers(remote)>numbers(app_version()):
                self.message.setText(tr("Доступна версия %s. Скачать её можно вручную на сайте.") % remote)
                self.link.show()
            else:
                self.message.setText(tr("Новых версий нет. На сайте опубликована версия %s.") % remote)
        except (ValueError,RecursionError):
            self.message.setText(tr("Не удалось проверить версию. Проверьте подключение и повторите позже."))

