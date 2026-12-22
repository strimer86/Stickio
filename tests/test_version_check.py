import unittest
from widgets.version_check import numbers, published_version


class ReleaseTests(unittest.TestCase):
    def test_numeric(self):
        self.assertGreater(numbers("2.10.0"),numbers("2.9.9"))
        self.assertEqual(numbers("2.0.0"),numbers("2.0.0.0"))
        self.assertLess(numbers("1.2.0"),numbers("2.0.0"))

    def test_metadata(self):
        self.assertEqual(published_version(b'{"version":"2.1.0"}'),"2.1.0")
        self.assertEqual(published_version(b'<script>{"softwareVersion": "1.2.0"}</script>',True),"1.2.0")

    def test_invalid(self):
        for body in (b"",b"null",b"[]",b"{}",b'{"version":"-1"}',b'{"version":"<a>"}',
                     b'{"version":"2.1.0-beta"}',b'{"version":123}'):
            with self.assertRaises(ValueError):
                published_version(body)
        with self.assertRaises(ValueError):
            published_version(b"<html>404</html>",True)


    def test_dialog_new_and_unavailable(self):
        import os
        from unittest.mock import Mock,patch
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        from PySide6.QtWidgets import QApplication
        from widgets.version_check import VersionCheck,QNetworkReply
        app = QApplication.instance() or QApplication([])
        for status in (200,503):
            with patch.object(VersionCheck,"request"):
                dialog = VersionCheck()
                reply = Mock()
                reply.attribute.return_value=status
                reply.error.return_value=QNetworkReply.NoError
                reply.bytesAvailable.return_value=20
                reply.readAll.return_value=b'{"version":"2.2.0"}'
                dialog.reply=reply
                dialog.complete(False)
                self.assertEqual(not dialog.link.isHidden(),status==200)
                self.assertEqual("2.2.0" in dialog.message.text(),status==200)
                dialog.reject()
