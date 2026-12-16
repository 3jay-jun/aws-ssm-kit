"""A single dialog for checking, downloading, and handing off an app update."""

from collections.abc import Callable

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from aws_connect.application.app_updates import AppRelease, AppUpdateService, DownloadedUpdate
from aws_connect.application.operations import (
    CancellationToken,
    OperationContext,
    OperationResult,
    OperationState,
    ProgressEvent,
    execute_operation,
)
from aws_connect.domain.errors import ApplicationError
from aws_connect.presentation.gui.errors import map_error
from aws_connect.presentation.gui.tasks import GuiTaskRunner, TaskHandle


class AppUpdateDialog(QDialog):
    def __init__(
        self,
        service: AppUpdateService,
        runner: GuiTaskRunner,
        install: Callable[[DownloadedUpdate], None],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._runner = runner
        self._install = install
        self._release: AppRelease | None = None
        self._download: DownloadedUpdate | None = None
        self._download_task: TaskHandle | None = None
        self._busy = False
        self.setWindowTitle("프로그램 업데이트")
        self.setMinimumWidth(555)
        layout = QVBoxLayout(self)
        version = QLabel(f"현재 버전 {service.version or '확인 불가'}")
        version.setObjectName("section_title")
        layout.addWidget(version)
        self.preview = QCheckBox("프리릴리스 포함")
        self.preview.toggled.connect(self._reset)
        layout.addWidget(self.preview)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setAccessibleName("릴리스 변경사항")
        self.notes.setMinimumHeight(130)
        self.notes.hide()
        layout.addWidget(self.notes, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        self.check_button = QPushButton("업데이트 확인")
        self.download_button = QPushButton("Setup 다운로드")
        self.release_button = QPushButton("릴리스 페이지")
        self.folder_button = QPushButton("다운로드 폴더 열기")
        self.install_button = QPushButton("앱에서 설치")
        self.cancel_button = QPushButton("다운로드 취소")
        for button, action in (
            (self.check_button, self._check),
            (self.download_button, self._start_download),
            (self.release_button, self._open_release),
            (self.folder_button, self._open_folder),
            (self.install_button, self._confirm_install),
            (self.cancel_button, self.cancel_download),
        ):
            buttons.addWidget(button)
            button.clicked.connect(action)
        layout.addLayout(buttons)
        self.rejected.connect(self.cancel_download)
        self._refresh_actions()
        self.adjustSize()

    def _refresh_actions(self) -> None:
        release, download = self._release, self._download
        self.check_button.setEnabled(not self._busy)
        self.check_button.setDefault(release is None)
        self.preview.setEnabled(not self._busy)
        self.release_button.setVisible(release is not None and not self._busy)
        self.download_button.setVisible(
            self._service.installed
            and release is not None
            and release.setup is not None
            and download is None
            and not self._busy
        )
        self.folder_button.setVisible(download is not None and not self._busy)
        self.install_button.setVisible(
            download is not None and download.verified_publisher and not self._busy
        )
        self.cancel_button.setVisible(self._download_task is not None)
        self.download_button.setDefault(not self.download_button.isHidden())
        self.install_button.setDefault(not self.install_button.isHidden())

    def _reset(self) -> None:
        self._release = None
        self._download = None
        self.notes.clear()
        self.notes.hide()
        self.status.clear()
        self._refresh_actions()

    def _check(self) -> None:
        self._reset()
        self._busy = True
        self.status.setText("GitHub에서 업데이트를 확인하는 중…")
        self._refresh_actions()
        preview = self.preview.isChecked()
        self._runner.submit(
            lambda: self._service.check(include_prereleases=preview), self._checked, self._failed
        )

    def _checked(self, release: AppRelease | None) -> None:
        self._busy = False
        self._release = release
        if release is None:
            self.status.setText("현재 선택한 릴리스 유형에 더 새 버전이 없습니다.")
        else:
            channel = "프리릴리스" if release.prerelease else "정식 릴리스"
            notice = f"새 버전 {release.version} · {channel}"
            if not self._service.installed:
                notice += "\n포터블 ZIP은 릴리스 페이지에서 받아 새 폴더에 압축을 푸세요."
            elif release.setup is None:
                notice += "\n릴리스 페이지에서 설치본을 확인하세요."
            self.status.setText(notice)
            self.notes.setPlainText(release.notes)
            self.notes.setVisible(bool(release.notes.strip()))
        self._refresh_actions()

    def _start_download(self) -> None:
        release = self._release
        if release is None:
            return
        self._busy = True
        self.status.setText("Setup을 다운로드하는 중…")
        self.progress.setValue(0)
        self.progress.show()
        self._refresh_actions()

        def download(
            token: CancellationToken, progress: Callable[[object], None]
        ) -> OperationResult[DownloadedUpdate]:
            context = OperationContext(cancellation=token, progress=progress)
            return execute_operation(
                lambda current: self._service.download(release, current), context
            )

        task = self._runner.submit_cancellable(
            download, self._downloaded, self._failed, self._progress
        )
        if self._busy:
            self._download_task = task
        self._refresh_actions()

    def cancel_download(self) -> None:
        if self._download_task is not None:
            self._download_task.cancel()
            self.status.setText("다운로드를 취소하는 중…")
            self.cancel_button.setEnabled(False)

    def _progress(self, event: ProgressEvent) -> None:
        if self._busy and event.total and event.completed is not None:
            self.progress.setValue(event.completed * 100 // event.total)

    def _clear_busy(self) -> None:
        self._busy = False
        self._download_task = None
        self.cancel_button.setEnabled(True)
        self.progress.hide()
        self._refresh_actions()

    def _downloaded(self, result: OperationResult[DownloadedUpdate]) -> None:
        if result.error is not None:
            self._failed(result.error)
            return
        self._download = result.value
        self._clear_busy()
        if result.state is OperationState.CANCELLED or result.value is None:
            self.status.setText("다운로드를 취소했습니다.")
        elif result.value.verified_publisher:
            self.status.setText("다운로드와 서명 확인을 완료했습니다. ‘앱에서 설치’를 누르세요.")
        else:
            self.status.setText(
                "다운로드와 SHA-256 확인을 완료했습니다. "
                "다운로드 폴더를 열어 Setup을 직접 실행하세요."
            )

    def _failed(self, error: ApplicationError) -> None:
        self._clear_busy()
        message = map_error(error)
        self.status.setText(f"{message.title}\n{message.message}")

    def _open_release(self) -> None:
        if self._release is not None and not QDesktopServices.openUrl(QUrl(self._release.page_url)):
            self.status.setText("공식 릴리스 페이지를 열 수 없습니다.")

    def _open_folder(self) -> None:
        if self._download is not None and not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self._download.directory))
        ):
            self.status.setText("업데이트 다운로드 폴더를 열 수 없습니다.")

    def _confirm_install(self) -> None:
        download = self._download
        if download is None or not download.verified_publisher:
            return
        if (
            QMessageBox.question(
                self,
                "업데이트 설치",
                "RDS 연결과 S3 작업을 정리하고 설치를 시작할까요?\n"
                "설치 폴더를 사용하는 외부 EC2 터미널은 먼저 닫아 주세요.",
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.accept()
            self._install(download)
