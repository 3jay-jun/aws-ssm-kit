"""PySide6 shell for profiles, authentication, MFA, and the dashboard."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from aws_connect import APPLICATION_NAME
from aws_connect.application.activity_log_service import ActivityLogService
from aws_connect.application.app_updates import AppUpdateService, DownloadedUpdate
from aws_connect.application.authenticated_operation import AuthenticatedOperationCoordinator
from aws_connect.application.authentication_service import (
    AuthenticationService,
    AuthenticationStatus,
    OperationCoordinator,
)
from aws_connect.application.connection_lifecycle import (
    ProfileConnectionLifecycleService,
    ProfileConnections,
)
from aws_connect.application.dashboard_service import DashboardService
from aws_connect.application.ec2_service import Ec2Service
from aws_connect.application.operations import OperationResult, OperationState
from aws_connect.application.profile_service import (
    ProfileService,
    ProfileSummary,
    SaveProfileRequest,
)
from aws_connect.application.rds_endpoint_service import RdsEndpointService
from aws_connect.application.rds_tunnel_operation import RdsTunnelOperationCoordinator
from aws_connect.application.rds_tunnel_service import TunnelSessionService
from aws_connect.application.s3_drive_service import S3DriveService
from aws_connect.application.s3_service import S3LocationService, S3Service
from aws_connect.application.secrets_service import SecretsService
from aws_connect.application.settings_service import DiagnosticLogService, SettingsService
from aws_connect.application.winfsp_runtime import WinFspRuntimeService
from aws_connect.domain.aws_profile import (
    DEFAULT_SESSION_DURATION_HOURS,
    SESSION_DURATION_HOURS,
    default_mfa_arn,
    is_long_session_duration,
)
from aws_connect.domain.errors import ApplicationError, ConfigurationError
from aws_connect.presentation.gui.app_updates import AppUpdateDialog
from aws_connect.presentation.gui.dashboard import DashboardPage
from aws_connect.presentation.gui.ec2_rds import Ec2Page, RdsPage
from aws_connect.presentation.gui.errors import (
    GuiErrorPresentation,
    GuiErrorViewModel,
    map_error,
)
from aws_connect.presentation.gui.icons import (
    NAVIGATION_ICON_SIZE,
    gui_asset_path,
    gui_icon,
    icon_text,
    set_button_icon,
)
from aws_connect.presentation.gui.list_rows import (
    set_compact_list_row,
    update_list_row_separators,
)
from aws_connect.presentation.gui.logs import LogsSettingsPage
from aws_connect.presentation.gui.page_layout import apply_page_layout, page_heading
from aws_connect.presentation.gui.s3 import S3Page
from aws_connect.presentation.gui.s3_drives import S3DrivesPage
from aws_connect.presentation.gui.secrets import SecretsPage
from aws_connect.presentation.gui.styles import APP_STYLE, NAVIGATION_WIDTH
from aws_connect.presentation.gui.tasks import GuiTaskRunner
from aws_connect.presentation.gui.view_models import (
    AuthenticationHeaderViewModel,
    build_authentication_header,
    checking_authentication_header,
    empty_authentication_header,
)

MfaCodeProvider = Callable[[QWidget, str], str | None]
DeleteConfirmation = Callable[[QWidget, int], bool]
ActiveDeleteConfirmation = Callable[[QWidget, ProfileConnections], bool]
ProfileCloneNameProvider = Callable[[QWidget, str], tuple[str, bool]]

PAGE_HOME = 0
PAGE_EC2 = 1
PAGE_RDS = 2
PAGE_SECRETS = 3
PAGE_S3_FILES = 4
PAGE_ACTIVITY = 5
PAGE_S3_MOUNTS = 6


class ProfileSelector(QFrame):
    """Compact accessible profile summary that opens the shared profile menu."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar_profile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip("AWS 프로필 선택")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 9, 9, 9)
        layout.setSpacing(9)

        self.icon_label = QLabel()
        self.icon_label.setObjectName("sidebar_profile_icon")
        self.icon_label.setFixedSize(34, 34)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setPixmap(
            gui_icon("common-profile.svg", color="#2563eb", size=18).pixmap(18, 18)
        )
        layout.addWidget(self.icon_label)

        copy = QVBoxLayout()
        copy.setContentsMargins(0, 0, 0, 0)
        copy.setSpacing(2)
        self.name_label = QLabel("프로필 없음")
        self.name_label.setObjectName("sidebar_profile_name")
        self.status_label = QLabel("○ 인증정보 없음 · —")
        self.status_label.setObjectName("sidebar_profile_status")
        copy.addWidget(self.name_label)
        copy.addWidget(self.status_label)
        layout.addLayout(copy, 1)

        self.chevron = QLabel()
        self.chevron.setObjectName("sidebar_profile_chevron")
        self.chevron.setPixmap(gui_icon("chevron-down.svg").pixmap(12, 8))
        layout.addWidget(self.chevron)

    def set_summary(
        self,
        profile_name: str,
        state_text: str,
        expiry_text: str,
        *,
        authenticated: bool,
    ) -> None:
        self.name_label.setText(profile_name)
        indicator = "●" if authenticated else "○"
        self.status_label.setText(f"{indicator} {state_text} · {expiry_text}")
        self.status_label.setProperty("authenticated", authenticated)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.setAccessibleName(f"AWS 프로필 {profile_name}, {state_text}, {expiry_text}")

    def text(self) -> str:
        """Return the visible summary for tests and assistive adapters."""

        return f"{self.name_label.text()}\n{self.status_label.text()}"

    def icon(self) -> QIcon:
        """Return the visible profile icon for the shared shell contract."""

        pixmap = self.icon_label.pixmap()
        return QIcon(pixmap) if pixmap is not None else QIcon()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() is Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
        ):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class SidebarAccordionButton(QPushButton):
    """Navigation button with a packaged chevron instead of text glyphs."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        down = gui_icon("chevron-down.svg").pixmap(12, 8)
        self._expanded_chevron = down
        self._collapsed_chevron = down.transformed(
            QTransform().rotate(-90), Qt.TransformationMode.SmoothTransformation
        )
        self._expanded = True

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        pixmap = self._expanded_chevron if self._expanded else self._collapsed_chevron
        painter = QPainter(self)
        painter.drawPixmap(
            self.width() - pixmap.width() - 13,
            (self.height() - pixmap.height()) // 2,
            pixmap,
        )


class MfaDialog(QDialog):
    """Small credential-safe modal used only for the six-digit MFA code."""

    def __init__(self, parent: QWidget, device_arn: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("MFA 인증")
        self.setModal(True)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"MFA 장치: {device_arn}"))
        layout.addWidget(QLabel("인증 앱에 표시된 6자리 코드를 입력하세요."))
        self.code = QLineEdit()
        self.code.setObjectName("mfa_code")
        self.code.setInputMask("000000")
        self.code.setEchoMode(QLineEdit.EchoMode.Password)
        self.code.setAccessibleName("MFA 코드")
        layout.addWidget(self.code)
        actions = QHBoxLayout()
        cancel = QPushButton("취소")
        confirm = QPushButton("인증")
        confirm.setDefault(True)
        cancel.clicked.connect(self.reject)
        confirm.clicked.connect(self.accept)
        actions.addStretch()
        actions.addWidget(cancel)
        actions.addWidget(confirm)
        layout.addLayout(actions)

    @classmethod
    def request(cls, parent: QWidget, device_arn: str) -> str | None:
        dialog = cls(parent, device_arn)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.code.text()


class ProfileDialog(QDialog):
    """Profile editor; secret values are never populated back into fields."""

    save_requested = Signal(object)
    delete_requested = Signal(int)
    connect_requested = Signal(int)
    clone_requested = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("profile_dialog")
        self.setWindowTitle("AWS 프로필 관리")
        self.setModal(True)
        self.setMaximumWidth(920)
        self.setMaximumHeight(720)
        self.setMinimumHeight(620)
        self.resize(920, 680)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        dialog_header = QFrame()
        dialog_header.setObjectName("profile_dialog_header")
        dialog_header.setFixedHeight(76)
        header_layout = QHBoxLayout(dialog_header)
        header_layout.setContentsMargins(20, 14, 20, 14)
        header_copy = QVBoxLayout()
        header_copy.setSpacing(3)
        dialog_title = QLabel("AWS 프로필 관리")
        dialog_title.setObjectName("section_title")
        dialog_subtitle = QLabel("저장된 AWS 프로필을 관리하고 사용할 프로필을 선택합니다.")
        dialog_subtitle.setObjectName("page_subtitle")
        header_copy.addWidget(dialog_title)
        header_copy.addWidget(dialog_subtitle)
        header_layout.addLayout(header_copy)
        header_layout.addStretch()
        root.addWidget(dialog_header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        profile_panel = QFrame()
        profile_panel.setObjectName("profile_list_panel")
        left = QVBoxLayout(profile_panel)
        left.setContentsMargins(14, 14, 14, 14)
        left.setSpacing(4)
        self.profile_list = QListWidget()
        self.profile_list.setObjectName("profile_list")
        self.new_button = QPushButton("+ 새 프로필")
        self.new_button.setObjectName("profile_new_button")
        self.new_button.setProperty("variant", "primary")
        self.new_button.clicked.connect(self.new_profile)
        left.addWidget(self.new_button)
        left.addWidget(self.profile_list, 1)
        body.addWidget(profile_panel)

        editor_panel = QWidget()
        editor_panel.setObjectName("profile_editor")
        editor = QVBoxLayout(editor_panel)
        editor.setContentsMargins(22, 22, 22, 22)
        editor.setSpacing(5)
        self.name = QLineEdit()
        self.name.setObjectName("profile_name_input")
        self.account = QLineEdit()
        self.account.setObjectName("profile_account_input")
        self.user = QLineEdit()
        self.user.setObjectName("profile_user_input")
        self.region = QLineEdit("ap-northeast-2", editor_panel)
        self.region.setObjectName("profile_region_input")
        self.region.textChanged.connect(lambda _value: self._clear_field_error(self.region))
        self.region.hide()
        self.access_key = QLineEdit()
        self.access_key.setObjectName("profile_access_key_input")
        self.secret_key = QLineEdit()
        self.secret_key.setObjectName("profile_secret_key_input")
        self.access_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_key.setEchoMode(QLineEdit.EchoMode.Password)
        for field in (self.access_key, self.secret_key):
            self._add_credential_toggle(field)
        self._show_new_credential_placeholders()
        self.access_key.setAccessibleName("Access Key ID")
        self.secret_key.setAccessibleName("Secret Access Key")
        self.mfa_enabled = QCheckBox("세션 토큰 발급 시 MFA 사용 (선택)")
        self.mfa_enabled.setObjectName("profile_mfa_enabled")
        self.mfa_enabled.setChecked(True)
        self._mfa_override: str | None = None
        self.mfa_device_button = QPushButton("MFA 장치 설정…")
        self.mfa_device_button.setObjectName("profile_mfa_device_button")
        self.mfa_device_button.clicked.connect(self._edit_mfa_device)
        self.mfa_enabled.toggled.connect(self.mfa_device_button.setEnabled)
        self.session_duration = QComboBox()
        self.session_duration.setObjectName("profile_session_duration")
        self.session_duration.setAccessibleName("인증 유지 시간")
        for hours in SESSION_DURATION_HOURS:
            suffix = " (기본)" if hours == DEFAULT_SESSION_DURATION_HOURS else ""
            self.session_duration.addItem(f"{hours}시간{suffix}", hours)
        self.session_duration.setCurrentIndex(
            self.session_duration.findData(DEFAULT_SESSION_DURATION_HOURS)
        )
        self.session_duration.currentIndexChanged.connect(self._session_duration_changed)
        self.session_duration_warning = QLabel(
            "장시간 인증은 기기 분실·탈취 시 접근 가능 시간이 길어집니다."
        )
        self.session_duration_warning.setObjectName("profile_session_duration_warning")
        self.session_duration_warning.setWordWrap(True)
        self.session_duration_warning.hide()
        form = QGridLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(14)

        def add_field(label: str, field: QLineEdit, row: int, column: int, span: int = 1) -> None:
            block = QWidget()
            block_layout = QVBoxLayout(block)
            block_layout.setContentsMargins(0, 0, 0, 0)
            block_layout.setSpacing(6)
            caption = QLabel(label)
            caption.setObjectName("field_label")
            block_layout.addWidget(caption)
            block_layout.addWidget(field)
            form.addWidget(block, row, column, 1, span)
            field.textChanged.connect(
                lambda _value, selected=field: self._clear_field_error(selected)
            )

        add_field("프로필명", self.name, 0, 0, 2)
        add_field("Account ID", self.account, 1, 0)
        add_field("IAM 사용자", self.user, 1, 1)
        add_field("Access Key ID", self.access_key, 2, 0, 2)
        add_field("Secret Access Key", self.secret_key, 3, 0, 2)
        editor.addLayout(form)
        mfa_actions = QHBoxLayout()
        mfa_actions.addWidget(self.mfa_enabled, 1)
        mfa_actions.addWidget(self.mfa_device_button)
        editor.addLayout(mfa_actions)
        duration_block = QWidget()
        duration_layout = QVBoxLayout(duration_block)
        duration_layout.setContentsMargins(0, 4, 0, 0)
        duration_layout.setSpacing(6)
        duration_label = QLabel("인증 유지 시간")
        duration_label.setObjectName("field_label")
        duration_layout.addWidget(duration_label)
        duration_layout.addWidget(self.session_duration)
        duration_layout.addWidget(self.session_duration_warning)
        editor.addWidget(duration_block)
        notice = icon_text(
            "common-lock.svg",
            "Secret Access Key와 세션 토큰은 현재 Windows 사용자 범위로 암호화해 "
            "로컬 SQLite에 저장합니다.",
            color="#2563eb",
        )
        notice.setObjectName("profile_notice")
        notice_label = notice.findChild(QLabel, "icon_text_label")
        if notice_label is None:
            raise RuntimeError("프로필 보안 안내를 초기화하지 못했습니다.")
        notice_label.setWordWrap(True)
        notice_layout = notice.layout()
        if not isinstance(notice_layout, QHBoxLayout):
            raise RuntimeError("프로필 보안 안내 레이아웃을 초기화하지 못했습니다.")
        notice_layout.setStretch(1, 1)
        notice_layout.setContentsMargins(14, 12, 14, 12)
        editor.addWidget(notice)
        editor.addStretch()
        actions = QHBoxLayout()
        self.save_button = QPushButton("저장")
        self.connect_button = QPushButton("이 프로필로 연결")
        self.connect_button.setProperty("variant", "primary")
        for button, icon, label, color in (
            (self.save_button, "common-save.svg", "저장", None),
            (self.connect_button, "common-start.svg", "이 프로필로 연결", "#ffffff"),
        ):
            set_button_icon(button, icon, tooltip=label, color=color)
        self.save_button.clicked.connect(self._request_save)
        self.connect_button.clicked.connect(self._request_connect)
        actions.addStretch()
        actions.addWidget(self.save_button)
        actions.addWidget(self.connect_button)
        editor.addLayout(actions)
        body.addWidget(editor_panel, 1)
        root.addLayout(body, 1)
        self.profile_list.currentItemChanged.connect(self._select_item)
        self._profiles: dict[int, ProfileSummary] = {}
        self._selected_id: int | None = None
        self.new_profile()

    def set_profiles(self, profiles: list[ProfileSummary], selected_id: int | None = None) -> None:
        self._profiles = {profile.id: profile for profile in profiles}
        self.profile_list.clear()
        for profile in profiles:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, profile.id)
            self.profile_list.addItem(item)
            set_compact_list_row(
                self.profile_list,
                item,
                profile.name + (" · 사용 중" if profile.is_default else ""),
                (f"Account ID  {profile.account_id}", f"IAM 사용자  {profile.user_id}"),
                connected=profile.is_default,
                show_status=True,
                trailing=self._profile_menu_button(item),
                status_alignment=Qt.AlignmentFlag.AlignTop,
            )
            if profile.id == selected_id:
                self.profile_list.setCurrentItem(item)
        if self.profile_list.currentItem() is None and self.profile_list.count():
            self.profile_list.setCurrentRow(0)
        update_list_row_separators(self.profile_list)

    def new_profile(self) -> None:
        draft = next(
            (
                self.profile_list.item(index)
                for index in range(self.profile_list.count())
                if self.profile_list.item(index).data(Qt.ItemDataRole.UserRole) is None
            ),
            None,
        )
        if draft is None:
            draft = QListWidgetItem()
            draft.setData(Qt.ItemDataRole.UserRole, None)
            self.profile_list.insertItem(0, draft)
            set_compact_list_row(
                self.profile_list,
                draft,
                "새 프로필",
                ("저장되지 않음",),
                show_status=True,
                trailing=self._profile_menu_button(draft),
            )
            update_list_row_separators(self.profile_list)
        self.profile_list.setCurrentItem(draft)
        self._show_new_editor()

    def _show_new_editor(self) -> None:
        self._selected_id = None
        self._mfa_override = None
        for field in (
            self.name,
            self.account,
            self.user,
            self.access_key,
            self.secret_key,
        ):
            field.clear()
        self._show_new_credential_placeholders()
        self.region.setText("ap-northeast-2")
        self.mfa_enabled.setChecked(True)
        self.session_duration.setCurrentIndex(
            self.session_duration.findData(DEFAULT_SESSION_DURATION_HOURS)
        )
        self.connect_button.setEnabled(False)

    def _select_item(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if current is None:
            return
        selected_data = current.data(Qt.ItemDataRole.UserRole)
        if selected_data is None:
            self._show_new_editor()
            return
        profile_id = int(selected_data)
        profile = self._profiles[profile_id]
        self._selected_id = profile_id
        self._mfa_override = None
        self.name.setText(profile.name)
        self.account.setText(profile.account_id)
        self.user.setText(profile.user_id)
        self.region.setText(profile.region)
        self.mfa_enabled.setChecked(profile.mfa_enabled)
        self.session_duration.setCurrentIndex(
            self.session_duration.findData(profile.session_duration_hours)
        )
        self.access_key.clear()
        self.secret_key.clear()
        self._show_saved_credential_placeholders()
        self.connect_button.setEnabled(True)

    def _request_save(self) -> None:
        access_key = self.access_key.text() or None
        secret_key = self.secret_key.text() or None
        mfa_arn = self._mfa_override
        if mfa_arn == "":
            mfa_arn = default_mfa_arn(self.account.text().strip(), self.user.text().strip())
        self.save_requested.emit(
            SaveProfileRequest(
                name=self.name.text().strip(),
                region=self.region.text().strip(),
                account_id=self.account.text().strip(),
                user_id=self.user.text().strip(),
                access_key=access_key,
                secret_key=secret_key,
                mfa_arn=mfa_arn,
                mfa_enabled=self.mfa_enabled.isChecked(),
                session_duration_hours=int(self.session_duration.currentData()),
                profile_id=self._selected_id,
            )
        )

    def _edit_mfa_device(self) -> None:
        selected_id = self._selected_id
        profile = self._profiles.get(selected_id) if selected_id is not None else None
        current = self._mfa_override
        if current is None:
            current = profile.mfa_arn if profile is not None else ""
        value, accepted = QInputDialog.getText(
            self,
            "MFA 장치 설정",
            "장치 ARN (비워 두면 기본 장치 사용)",
            text=current,
        )
        if accepted:
            self._mfa_override = value.strip()

    def _session_duration_changed(self, _index: int) -> None:
        value = self.session_duration.currentData()
        self.session_duration_warning.setVisible(
            value is not None and is_long_session_duration(int(value))
        )

    def _add_credential_toggle(self, field: QLineEdit) -> None:
        action = field.addAction(
            gui_icon("common-eye.svg"), QLineEdit.ActionPosition.TrailingPosition
        )
        action.setCheckable(True)
        action.setText("입력값 표시")
        action.setToolTip("새로 입력한 값 표시")

        def toggle(visible: bool) -> None:
            field.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
            action.setText("입력값 숨기기" if visible else "입력값 표시")
            action.setToolTip("새로 입력한 값 숨기기" if visible else "새로 입력한 값 표시")

        def changed(value: str) -> None:
            action.setEnabled(bool(value))
            if not value:
                action.setChecked(False)
                field.setEchoMode(QLineEdit.EchoMode.Password)

        action.toggled.connect(toggle)
        field.textChanged.connect(changed)
        changed(field.text())

    def _profile_menu_button(self, item: QListWidgetItem) -> QPushButton:
        button = QPushButton()
        button.setObjectName("profile_row_more")
        set_button_icon(button, "common-more.svg", tooltip="프로필 작업")
        button.clicked.connect(lambda: self._show_profile_menu(item, button))
        return button

    def _show_profile_menu(self, item: QListWidgetItem, button: QPushButton) -> None:
        self.profile_list.setCurrentItem(item)
        menu = QMenu(button)
        menu.setObjectName("profile_row_menu")
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        clone = menu.addAction(gui_icon("common-copy.svg"), "프로필 복제")
        clone.setEnabled(self._selected_id is not None)
        clone.triggered.connect(self._request_clone)
        delete = QWidgetAction(menu)
        delete.setText("프로필 삭제")
        delete_button = QPushButton("프로필 삭제")
        delete_button.setObjectName("profile_menu_delete")
        set_button_icon(delete_button, "common-delete.svg", color="#d92d20")
        delete.setDefaultWidget(delete_button)
        delete.triggered.connect(self._request_delete)
        delete_button.clicked.connect(delete.trigger)
        delete_button.clicked.connect(menu.close)
        menu.addAction(delete)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _show_new_credential_placeholders(self) -> None:
        self.access_key.setPlaceholderText("Access Key ID 입력")
        self.secret_key.setPlaceholderText("Secret Access Key 입력")

    def _show_saved_credential_placeholders(self) -> None:
        masked = "•••••••••••••••• · 등록됨 (변경 시에만 입력)"
        self.access_key.setPlaceholderText(masked)
        self.secret_key.setPlaceholderText(masked)

    def _request_delete(self) -> None:
        if self._selected_id is not None:
            self.delete_requested.emit(self._selected_id)
            return
        draft = self.profile_list.currentItem()
        if draft is None or draft.data(Qt.ItemDataRole.UserRole) is not None:
            return
        self.profile_list.takeItem(self.profile_list.row(draft))
        update_list_row_separators(self.profile_list)
        if self.profile_list.count():
            self.profile_list.setCurrentRow(0)
        else:
            self.new_profile()

    def _request_connect(self) -> None:
        if self._selected_id is not None:
            self.connect_requested.emit(self._selected_id)

    def _request_clone(self) -> None:
        if self._selected_id is not None:
            self.clone_requested.emit(self._selected_id)

    @staticmethod
    def _clear_field_error(field: QLineEdit) -> None:
        if not field.property("application_error"):
            return
        field.setProperty("application_error", False)
        field.setToolTip("")
        field.style().unpolish(field)
        field.style().polish(field)


class MainWindow(QMainWindow):
    """The Phase 4 application shell backed only by Application Services."""

    shutdown_finished = Signal()

    def __init__(
        self,
        profiles: ProfileService,
        authentication: AuthenticationService,
        operations: OperationCoordinator,
        ec2: Ec2Service | None = None,
        tunnel_sessions: TunnelSessionService | None = None,
        rds_tunnels: RdsTunnelOperationCoordinator | None = None,
        secrets: SecretsService | None = None,
        s3_locations: S3LocationService | None = None,
        s3: S3Service | None = None,
        settings: SettingsService | None = None,
        activity_logs: ActivityLogService | None = None,
        diagnostic_logs: DiagnosticLogService | None = None,
        rds_endpoints: RdsEndpointService | None = None,
        *,
        connection_lifecycle: ProfileConnectionLifecycleService,
        app_updates: AppUpdateService | None = None,
        dashboard: DashboardService | None = None,
        s3_drives: S3DriveService | None = None,
        winfsp_runtime: WinFspRuntimeService | None = None,
        authenticated_operations: AuthenticatedOperationCoordinator | None = None,
        task_runner: GuiTaskRunner | None = None,
        mfa_code_provider: MfaCodeProvider | None = None,
        delete_confirmation: DeleteConfirmation | None = None,
        active_delete_confirmation: ActiveDeleteConfirmation | None = None,
        profile_clone_name_provider: ProfileCloneNameProvider | None = None,
        auto_start: bool = True,
    ) -> None:
        super().__init__()
        self._dashboard_service = dashboard
        self._profiles = profiles
        self._authentication = authentication
        self._operations = operations
        self._ec2 = ec2
        self._tunnel_sessions = tunnel_sessions
        self._rds_tunnels = rds_tunnels
        self._secrets = secrets
        self._s3_locations = s3_locations
        self._s3 = s3
        self._s3_drives = s3_drives
        self._winfsp_runtime = winfsp_runtime
        self._tray: QSystemTrayIcon | None = None
        self._close_confirmation: QMessageBox | None = None
        self._settings = settings
        self._activity_logs = activity_logs
        self._diagnostic_logs = diagnostic_logs
        self._rds_endpoints = rds_endpoints
        self._authenticated_operations = authenticated_operations
        self._runner = task_runner or GuiTaskRunner()
        self._app_updates = app_updates
        self._update_dialog = (
            AppUpdateDialog(app_updates, self._runner, self._install_update, self)
            if app_updates is not None
            else None
        )
        self._mfa_code_provider = mfa_code_provider or MfaDialog.request
        self._delete_confirmation = delete_confirmation or _confirm_profile_delete
        self._active_delete_confirmation = (
            active_delete_confirmation or _confirm_active_profile_delete
        )
        self._profile_clone_name_provider = profile_clone_name_provider or _ask_profile_clone_name
        self._connection_lifecycle = connection_lifecycle
        self._profile_summaries: list[ProfileSummary] = []
        self._active_profile_id: int | None = None
        self._switching_profile = False
        self._saving_profile = False
        self._after_profile_switch: Callable[[], None] | None = None
        self.feature_data_revision = 0
        self.last_error: GuiErrorViewModel | None = None
        self.error_dialog: QMessageBox | None = None
        self.activity_log_error_code: str | None = None
        self._closing = False
        self._allow_close = False
        self.setWindowTitle(APPLICATION_NAME)
        self.setMinimumSize(1024, 720)
        self.resize(1424, 894)
        self._build_ui()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray = QSystemTrayIcon(gui_icon("logo.ico"), self)
            self._tray.setToolTip(APPLICATION_NAME)
            menu = QMenu(self)
            menu.addAction("AWS-SSM-KIT 열기", self.show_main_window)
            menu.addAction("완전 종료", self._confirm_close)
            self._tray.setContextMenu(menu)
            self._tray.activated.connect(
                lambda reason: (
                    self.show_main_window()
                    if reason == QSystemTrayIcon.ActivationReason.DoubleClick
                    else None
                )
            )
            self._tray.show()
        self.pages.currentChanged.connect(
            lambda index: self._load_dashboard_recent() if index == PAGE_HOME else None
        )
        self._apply_header(empty_authentication_header())
        if auto_start:
            QTimer.singleShot(0, self.reload_profiles)
            QTimer.singleShot(0, self._recover_rds_cleanup)

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("prototype_background")
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        app_shell = QFrame()
        app_shell.setObjectName("app_shell")
        app_layout = QVBoxLayout(app_shell)
        app_layout.setContentsMargins(0, 0, 0, 0)
        app_layout.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.pages = QStackedWidget()
        self.pages.setObjectName("workspace")
        body.addWidget(self._build_navigation())
        self.pages.addWidget(self._build_dashboard())
        self.ec2_page: Ec2Page | None = None
        self.rds_page: RdsPage | None = None
        self.secrets_page: SecretsPage | None = None
        self.s3_page: S3Page | None = None
        self.logs_page: LogsSettingsPage | None = None
        self.s3_drives_page: S3DrivesPage | None = None
        if self._ec2 is not None:
            self.ec2_page = Ec2Page(
                self._ec2,
                self._runner,
                self._authenticated_operations,
                self._mfa_code_provider,
            )
            self.ec2_page.error_raised.connect(self._show_error)
            self.ec2_page.notice_raised.connect(self._notify)
            self.ec2_page.profile_requested.connect(self.open_profiles)
            self.ec2_page.target_requested.connect(self._show_ec2_target)
            self.ec2_page.profile_name = self._profile_name
            self.pages.addWidget(self.ec2_page)
        else:
            self.pages.addWidget(self._placeholder("EC2"))
        if (
            self._ec2 is not None
            and self._tunnel_sessions is not None
            and self._rds_tunnels is not None
        ):
            self.rds_page = RdsPage(
                self._tunnel_sessions,
                self._rds_tunnels,
                self._ec2,
                self._runner,
                self._mfa_code_provider,
                _confirm_tunnel_delete,
                authenticated=self._authenticated_operations,
                endpoints=self._rds_endpoints,
            )
            self.rds_page.error_raised.connect(self._show_error)
            self.rds_page.notice_raised.connect(self._notify)
            self.rds_page.profile_name = self._profile_name
            self.pages.addWidget(self.rds_page)
        else:
            self.pages.addWidget(self._placeholder("RDS"))
        if self._secrets is not None:
            self.secrets_page = SecretsPage(
                self._secrets,
                self._runner,
                self._authenticated_operations,
                self._mfa_code_provider,
                ec2=self._ec2,
            )
            self.secrets_page.error_raised.connect(self._show_error)
            self.secrets_page.notice_raised.connect(self._notify)
            self.secrets_page.profile_requested.connect(self.open_profiles)
            self.secrets_page.rds_values_selected.connect(self._prefill_rds_endpoint)
            self.pages.addWidget(self.secrets_page)
        else:
            self.pages.addWidget(self._placeholder("Secrets"))
        if self._s3_locations is not None and self._s3 is not None:
            self.s3_page = S3Page(
                self._s3_locations,
                self._s3,
                self._runner,
                authenticated=self._authenticated_operations,
                mfa_code_provider=self._mfa_code_provider,
            )
            self.s3_page.error_raised.connect(self._show_error)
            self.s3_page.notice_raised.connect(self._notify)
            self.s3_page.profile_requested.connect(self.open_profiles)
            self.pages.addWidget(self.s3_page)
        else:
            self.pages.addWidget(self._placeholder("S3 파일"))
        if (
            self._settings is not None
            and self._activity_logs is not None
            and self._diagnostic_logs is not None
        ):
            self.logs_page = LogsSettingsPage(
                self._settings,
                self._activity_logs,
                self._diagnostic_logs,
                self._runner,
                runtime=self._winfsp_runtime,
            )
            self.logs_page.error_raised.connect(self._show_error)
            self.logs_page.notice_raised.connect(self._notify)
            self.pages.addWidget(self.logs_page)
            QTimer.singleShot(0, self.logs_page.refresh)
        else:
            self.pages.addWidget(self._placeholder("작업 기록"))
        if self._s3_drives is not None:
            self.s3_drives_page = S3DrivesPage(
                self._s3_drives,
                self._s3,
                self._runner,
                self._authenticated_operations,
                self._mfa_code_provider,
                runtime=self._winfsp_runtime,
            )
            self.s3_drives_page.error_raised.connect(self._show_error)
            self.pages.addWidget(self.s3_drives_page)
        if (
            self._winfsp_runtime is not None
            and self.logs_page is not None
            and self.s3_drives_page is not None
        ):
            diagnostic = self.logs_page.runtime_setup
            mount = self.s3_drives_page.runtime_setup
            diagnostic.status_changed.connect(mount.apply_shared_status)
            mount.status_changed.connect(diagnostic.apply_shared_status)
            diagnostic.installing_changed.connect(mount.observe_installation)
            mount.installing_changed.connect(diagnostic.observe_installation)
        body.addWidget(self.pages, 1)
        app_layout.addLayout(body, 1)
        root_layout.addWidget(app_shell, 1)
        self.setCentralWidget(root)
        self.profile_dialog = ProfileDialog(self)
        self.profile_dialog.save_requested.connect(self.save_profile)
        self.profile_dialog.delete_requested.connect(self.delete_profile)
        self.profile_dialog.connect_requested.connect(self.connect_profile)
        self.profile_dialog.clone_requested.connect(self.clone_profile)
        self.toast = QLabel(root)
        self.toast.setObjectName("toast")
        self.toast.hide()
        self.setStyleSheet(APP_STYLE)

    @staticmethod
    def _placeholder(title: str) -> QWidget:
        placeholder = QWidget()
        layout = QVBoxLayout(placeholder)
        apply_page_layout(layout)
        layout.addLayout(
            page_heading(title, "이 기능은 다음 구현 단계에서 공통 서비스를 연결합니다.")
        )
        layout.addStretch()
        return placeholder

    @staticmethod
    def _build_brand() -> QWidget:
        brand_panel = QWidget()
        brand_panel.setObjectName("brand_panel")
        brand_layout = QHBoxLayout(brand_panel)
        brand_layout.setContentsMargins(1, 0, 1, 0)
        brand_logo = QLabel()
        brand_logo.setObjectName("brand_logo")
        logo = QPixmap(gui_asset_path("logo.png"))
        logo = logo.copy(68, 340, 1325, 353).scaled(
            190,
            52,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        brand_logo.setPixmap(logo)
        brand_logo.setFixedSize(190, 52)
        brand_logo.setAccessibleName(APPLICATION_NAME)
        brand_layout.addWidget(brand_logo)
        brand_layout.addStretch()
        return brand_panel

    def _build_navigation(self) -> QWidget:
        navigation = QFrame()
        navigation.setObjectName("navigation")
        navigation.setFixedWidth(NAVIGATION_WIDTH)
        layout = QVBoxLayout(navigation)
        layout.setContentsMargins(14, 18, 14, 18)
        layout.setSpacing(6)
        layout.addWidget(self._build_brand())

        self.profile_button = ProfileSelector()
        self.profile_button.clicked.connect(self._show_profile_menu)
        layout.addWidget(self.profile_button)

        self.profile_menu = QMenu(self.profile_button)
        self.profile_menu.setObjectName("profile_selector_menu")
        self.refresh_action = QAction("인증 갱신", self.profile_menu)
        self.refresh_action.setObjectName("profile_refresh_action")
        self.refresh_action.triggered.connect(self.refresh_token)

        group = QButtonGroup(navigation)
        group.setExclusive(True)
        entries: tuple[tuple[int, str, str], ...] = (
            (PAGE_HOME, "tab-dashboard.svg", "홈"),
            (PAGE_EC2, "tab-ec2.svg", "EC2"),
            (PAGE_RDS, "tab-rds.svg", "RDS"),
            (PAGE_SECRETS, "tab-secrets.svg", "Secrets"),
        )
        for index, icon_filename, title in entries:
            button = QPushButton(title)
            button.setObjectName(f"nav_{index}")
            button.setAccessibleName(title)
            set_button_icon(button, icon_filename, size=NAVIGATION_ICON_SIZE)
            button.setCheckable(True)
            button.setChecked(index == 0)
            group.addButton(button, index)
            button.clicked.connect(
                lambda _checked=False, page=index: self.pages.setCurrentIndex(page)
            )
            layout.addWidget(button)

        self.s3_navigation_button = SidebarAccordionButton("S3")
        self.s3_navigation_button.setObjectName("nav_s3")
        self.s3_navigation_button.setAccessibleName("S3 메뉴")
        set_button_icon(self.s3_navigation_button, "tab-s3.svg", size=NAVIGATION_ICON_SIZE)
        self.s3_navigation_button.setCheckable(True)
        self.s3_navigation_button.setChecked(True)
        self.s3_navigation_button.clicked.connect(self._toggle_s3_navigation)
        layout.addWidget(self.s3_navigation_button)

        self.s3_navigation_children = QWidget()
        self.s3_navigation_children.setObjectName("s3_navigation_children")
        s3_layout = QVBoxLayout(self.s3_navigation_children)
        s3_layout.setContentsMargins(18, 0, 0, 0)
        s3_layout.setSpacing(4)
        s3_entries = [(PAGE_S3_FILES, "파일")]
        if self._s3_drives is not None:
            s3_entries.append((PAGE_S3_MOUNTS, "마운트"))
        self._s3_page_indexes = {index for index, _title in s3_entries}
        for index, title in s3_entries:
            button = QPushButton(title)
            button.setObjectName(f"nav_{index}")
            button.setAccessibleName(f"S3 {title}")
            button.setCheckable(True)
            group.addButton(button, index)
            button.clicked.connect(
                lambda _checked=False, page=index: self.pages.setCurrentIndex(page)
            )
            s3_layout.addWidget(button)
        layout.addWidget(self.s3_navigation_children)

        layout.addStretch()
        logs_button = QPushButton("작업 기록")
        logs_button.setObjectName(f"nav_{PAGE_ACTIVITY}")
        logs_button.setAccessibleName("작업 기록")
        set_button_icon(logs_button, "tab-log.svg", size=NAVIGATION_ICON_SIZE)
        logs_button.setCheckable(True)
        group.addButton(logs_button, PAGE_ACTIVITY)
        logs_button.clicked.connect(
            lambda _checked=False: self.pages.setCurrentIndex(PAGE_ACTIVITY)
        )
        layout.addWidget(logs_button)
        if self._update_dialog is not None:
            update_button = QPushButton("프로그램 업데이트")
            update_button.setObjectName("nav_app_update")
            update_button.clicked.connect(self._update_dialog.open)
            layout.addWidget(update_button)

        self._navigation_group = group
        self.pages.currentChanged.connect(self._sync_navigation)
        self._sync_navigation(PAGE_HOME)
        return navigation

    def _toggle_s3_navigation(self, expanded: bool) -> None:
        if self.pages.currentIndex() in self._s3_page_indexes:
            expanded = True
            self.s3_navigation_button.setChecked(True)
        self.s3_navigation_children.setVisible(expanded)
        self.s3_navigation_button.set_expanded(expanded)

    def _sync_navigation(self, index: int) -> None:
        button = self._navigation_group.button(index)
        if button is not None:
            button.setChecked(True)
        is_s3_page = index in self._s3_page_indexes
        self.s3_navigation_button.setProperty("active", is_s3_page)
        self.s3_navigation_button.style().unpolish(self.s3_navigation_button)
        self.s3_navigation_button.style().polish(self.s3_navigation_button)
        if is_s3_page:
            self.s3_navigation_button.setChecked(True)
            self._toggle_s3_navigation(True)

    def _show_profile_menu(self) -> None:
        self._rebuild_profile_menu()
        position = self.profile_button.mapToGlobal(QPoint(0, self.profile_button.height()))
        self.profile_menu.popup(position)

    def _rebuild_profile_menu(self) -> None:
        self.profile_menu.clear()
        if not self._profile_summaries:
            empty = self.profile_menu.addAction("등록된 프로필 없음")
            empty.setEnabled(False)
        for profile in self._profile_summaries:
            action = self.profile_menu.addAction(profile.name)
            action.setObjectName(f"profile_select_{profile.id}")
            if profile.id == self._active_profile_id:
                action.setIcon(gui_icon("common-check.svg", color="#2563eb"))
            action.triggered.connect(
                lambda _checked=False, profile_id=profile.id: self.connect_profile(profile_id)
            )
        self.profile_menu.addSeparator()
        details = self.profile_menu.addAction(
            gui_icon("common-info.svg", color="#526074"), "인증 정보 확인"
        )
        details.setObjectName("profile_details_action")
        details.triggered.connect(self.open_profiles)
        self.refresh_action = self.profile_menu.addAction(
            gui_icon("common-refresh.svg", color="#526074"), "인증 갱신"
        )
        self.refresh_action.setObjectName("profile_refresh_action")
        self.refresh_action.setEnabled(self._active_profile_id is not None)
        self.refresh_action.triggered.connect(self.refresh_token)

    def _build_dashboard(self) -> QWidget:
        self.dashboard_page = DashboardPage(
            self._dashboard_service, self._activity_logs, self._runner
        )
        routes = {
            "ec2": PAGE_EC2,
            "rds": PAGE_RDS,
            "secrets": PAGE_SECRETS,
            "s3": PAGE_S3_FILES,
            "logs": PAGE_ACTIVITY,
        }
        self.dashboard_page.activated.connect(
            lambda route: self.pages.setCurrentIndex(routes[route])
        )
        self.dashboard_page.error_raised.connect(self._show_error)
        self.dashboard_page.add_profile_requested.connect(self._new_profile)
        return self.dashboard_page

    def _load_dashboard_recent(self) -> None:
        self.dashboard_page.refresh()

    def reload_profiles(
        self,
        selected_id: int | None = None,
        *,
        on_finished: Callable[[], None] | None = None,
    ) -> None:
        def loaded(profiles: list[ProfileSummary]) -> None:
            self._profiles_loaded(profiles, selected_id)
            if on_finished is not None:
                on_finished()

        def failed(error: ApplicationError) -> None:
            if on_finished is not None:
                on_finished()
            self._show_error(error)

        self._runner.submit(self._profiles.list, loaded, failed)

    def _profiles_loaded(self, value: Any, selected_id: int | None) -> None:
        profiles = list(value)
        self._profile_summaries = profiles
        self.dashboard_page.set_profiles_available(bool(profiles))
        selected = next(
            (item for item in profiles if item.id == self._active_profile_id),
            next((item for item in profiles if item.is_default), None),
        )
        self.profile_dialog.set_profiles(
            profiles, selected_id or (selected.id if selected else None)
        )
        if self._switching_profile:
            return
        if self.s3_drives_page is not None:
            self.s3_drives_page.set_profile(selected.id if selected else None)
        if selected is None:
            self._active_profile_id = None
            self._rebuild_profile_menu()
            self._apply_header(empty_authentication_header())
            self.refresh_action.setEnabled(False)
            self._refresh_feature_data(None)
            return
        self.dashboard_page.set_profile(selected.id)
        self._active_profile_id = selected.id
        self._rebuild_profile_menu()
        self.refresh_action.setEnabled(True)
        self._apply_header(checking_authentication_header(selected))
        # Local status is rendered first; network validation is a distinct background task.
        self._runner.submit(
            lambda: self._authentication.status(selected.id),
            self._local_status_loaded,
            self._show_error,
        )

    def _local_status_loaded(self, value: Any) -> None:
        status = value
        if self._switching_profile or status.profile.id != self._active_profile_id:
            return
        self._apply_header(build_authentication_header(status))
        self._runner.submit(
            lambda: self._authentication.validate(status.profile.id),
            self._validated,
            self._show_error,
        )

    def _validated(self, value: Any) -> None:
        status = value
        if self._switching_profile or status.profile.id != self._active_profile_id:
            return
        self._apply_header(build_authentication_header(status))
        if status.reusable:
            self._refresh_feature_data(status.profile.id)

    def open_profiles(self) -> None:
        self.profile_dialog.set_profiles(self._profile_summaries, self._active_profile_id)
        self.profile_dialog.open()

    def _new_profile(self) -> None:
        self.open_profiles()
        self.profile_dialog.new_profile()

    def _set_saving_profile(self, saving: bool) -> None:
        self._saving_profile = saving
        button = self.profile_dialog.save_button
        button.setEnabled(not saving)
        button.setText("저장 중…" if saving else "저장")
        button.setToolTip(button.text())
        button.setAccessibleName(button.text())

    def save_profile(self, request: SaveProfileRequest) -> None:
        if self._saving_profile or self._switching_profile:
            return

        def operation() -> ProfileSummary:
            if request.profile_id is not None:
                return self._profiles.update(request)
            return self._profiles.create(request)

        def failed(error: ApplicationError) -> None:
            self._set_saving_profile(False)
            self._show_error(error)

        self._set_saving_profile(True)
        self._runner.submit(operation, self._profile_saved, failed)

    def _profile_saved(self, profile: ProfileSummary) -> None:
        # Keep the saved ID in the editor even if the list reload fails.
        profiles = {item.id: item for item in self._profile_summaries}
        profiles[profile.id] = profile
        self._profile_summaries = list(profiles.values())
        self.profile_dialog.set_profiles(self._profile_summaries, profile.id)
        self.dashboard_page.set_profiles_available(True)
        self._rebuild_profile_menu()
        self._notify("프로필을 저장했습니다. 이 프로필로 연결을 눌러 인증을 완료하세요.")
        self.reload_profiles(profile.id, on_finished=lambda: self._set_saving_profile(False))

    def clone_profile(self, profile_id: int) -> None:
        source = next((item for item in self._profile_summaries if item.id == profile_id), None)
        if source is None:
            self._show_error(
                ConfigurationError("profile.not_found", "Profile clone source missing")
            )
            return
        name, confirmed = self._profile_clone_name_provider(self, source.name)
        if not confirmed:
            return
        self._runner.submit(
            lambda: self._profiles.clone(profile_id, name.strip()),
            self._profile_cloned,
            self._show_error,
        )

    def _profile_cloned(self, value: Any) -> None:
        profile = value
        self._notify("프로필을 복제했습니다.")
        self.reload_profiles(profile.id)

    def delete_profile(self, profile_id: int) -> None:
        lifecycle = self._connection_lifecycle
        self._runner.submit(
            lambda: lifecycle.active(profile_id),
            lambda active: self._confirm_profile_delete_after_query(profile_id, active, lifecycle),
            self._show_error,
        )

    def _confirm_profile_delete_after_query(
        self,
        profile_id: int,
        active: ProfileConnections,
        lifecycle: ProfileConnectionLifecycleService,
    ) -> None:
        if active.has_active:
            if not self._active_delete_confirmation(self, active):
                return
            stop_active = True
        else:
            if not self._delete_confirmation(self, profile_id):
                return
            stop_active = False
        self._runner.submit(
            lambda: lifecycle.delete(profile_id, stop_active=stop_active),
            lambda _value: self._profile_deleted(profile_id),
            self._show_error,
        )

    def _profile_deleted(self, profile_id: int) -> None:
        self._notify("프로필을 삭제했습니다.")
        selected_id = None if profile_id == self._active_profile_id else self._active_profile_id
        self.reload_profiles(selected_id)

    def connect_profile(self, profile_id: int, after: Callable[[], None] | None = None) -> None:
        if self._switching_profile or self._saving_profile or self._closing:
            return
        if not self._confirm_profile_switch(profile_id):
            return
        self._after_profile_switch = after
        self._set_switching_profile(True)
        self._runner.submit(
            lambda: self._authentication.validate(profile_id),
            self._connected_identity_validated,
            self._profile_switch_failed,
        )

    def _confirm_profile_switch(self, profile_id: int) -> bool:
        if profile_id == self._active_profile_id:
            return True
        has_files = self.s3_page is not None and self.s3_page.has_pending_work
        has_mount_edits = self.s3_drives_page is not None and self.s3_drives_page.has_unsaved_edits
        if not (has_files or has_mount_edits):
            return True
        parent = self.profile_dialog if self.profile_dialog.isVisible() else self
        result = QMessageBox.question(
            parent,
            "AWS 프로필 전환",
            "프로필을 바꾸면 진행 중인 S3 전송을 취소하고 "
            "대기열과 마운트의 미저장 입력을 비웁니다. 계속할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return result == QMessageBox.StandardButton.Yes

    def _set_switching_profile(self, switching: bool) -> None:
        self._switching_profile = switching
        self.pages.setEnabled(not switching)
        self.profile_button.setEnabled(not switching)
        self.profile_dialog.setEnabled(not switching)
        self.refresh_action.setEnabled(not switching and self._active_profile_id is not None)

    def _profile_switch_failed(self, error: ApplicationError | None) -> None:
        self._after_profile_switch = None
        self._set_switching_profile(False)
        if error is not None:
            self._show_error(error)

    def _commit_profile(self, status: AuthenticationStatus) -> None:
        self._runner.submit(
            lambda: self._profiles.use(status.profile.id),
            lambda profile: self._profile_selected(profile, status),
            self._profile_switch_failed,
        )

    def _profile_selected(self, value: Any, status: AuthenticationStatus) -> None:
        profile = value
        self.dashboard_page.set_profile(profile.id)
        self._active_profile_id = profile.id
        self.feature_data_revision += 1
        self.profile_dialog.close()
        self._profile_summaries = [
            replace(item, is_default=item.id == profile.id) for item in self._profile_summaries
        ]
        self.profile_dialog.set_profiles(self._profile_summaries, profile.id)
        self._rebuild_profile_menu()
        self._apply_header(build_authentication_header(status))
        self._refresh_feature_data(profile.id)
        self._set_switching_profile(False)
        self._notify("프로필 연결을 확인했습니다.")
        self._recover_rds_cleanup(profile.id)
        after, self._after_profile_switch = self._after_profile_switch, None
        if after is not None:
            after()

    def _connected_identity_validated(self, value: Any) -> None:
        status = value
        if not status.reusable:
            self._start_refresh(
                status.profile.id, self._commit_profile, self._profile_switch_failed
            )
        else:
            self._commit_profile(status)

    def refresh_token(self) -> None:
        if self._active_profile_id is not None and not self._switching_profile:
            self._start_refresh(
                self._active_profile_id,
                self._refresh_completed,
                discard_cached_session=True,
            )

    def _start_refresh(
        self,
        profile_id: int,
        on_completed: Callable[[AuthenticationStatus], None],
        on_failed: Callable[[ApplicationError | None], None] | None = None,
        *,
        discard_cached_session: bool = False,
    ) -> None:
        def failed(error: ApplicationError | None) -> None:
            self.refresh_action.setEnabled(not self._switching_profile)
            if on_failed is not None:
                on_failed(error)
            elif error is not None:
                self._show_error(error)

        self.refresh_action.setEnabled(False)
        self._runner.submit(
            lambda: self._operations.start_refresh(
                profile_id,
                discard_cached_session=discard_cached_session,
            ),
            lambda result: self._refresh_started(result, on_completed, failed),
            failed,
        )

    def _refresh_started(
        self,
        value: Any,
        on_completed: Callable[[AuthenticationStatus], None],
        on_failed: Callable[[ApplicationError | None], None],
    ) -> None:
        result = value
        if result.state is OperationState.SUCCEEDED and result.value is not None:
            self.refresh_action.setEnabled(not self._switching_profile)
            on_completed(result.value)
            return
        if result.state is not OperationState.MFA_REQUIRED or result.challenge is None:
            on_failed(result.error)
            return
        code = self._mfa_code_provider(self, result.challenge.device_arn)
        self._runner.submit(
            lambda: self._operations.resume(result.operation_id, code),
            lambda resumed: self._refresh_resumed(resumed, on_completed, on_failed),
            on_failed,
        )

    def _refresh_resumed(
        self,
        value: Any,
        on_completed: Callable[[AuthenticationStatus], None],
        on_failed: Callable[[ApplicationError | None], None],
    ) -> None:
        result: OperationResult[AuthenticationStatus] = value
        self.refresh_action.setEnabled(not self._switching_profile)
        if result.state is OperationState.SUCCEEDED and result.value is not None:
            on_completed(result.value)
        elif result.state is OperationState.CANCELLED:
            on_failed(None)
            self._notify("MFA 인증을 취소했습니다.")
        else:
            on_failed(result.error)

    def _refresh_completed(self, status: AuthenticationStatus) -> None:
        if self._switching_profile or status.profile.id != self._active_profile_id:
            return
        self._apply_header(build_authentication_header(status))
        self.feature_data_revision += 1
        self._refresh_feature_data(status.profile.id)
        self._notify("토큰을 재발급했습니다.")
        self._recover_rds_cleanup(status.profile.id)

    def _recover_rds_cleanup(self, profile_id: int | None = None) -> None:
        tunnels = self._rds_tunnels
        if tunnels is not None:
            self._runner.submit(
                lambda: tunnels.recover_pending_cleanup(profile_id),
                lambda _value: None,
                self._show_error,
            )

    def _profile_name(self, profile_id: int) -> str:
        return next(
            (profile.name for profile in self._profile_summaries if profile.id == profile_id),
            f"프로필 #{profile_id}",
        )

    def _show_ec2_target(self, profile_id: int, region: str, instance_id: str) -> None:
        def show() -> None:
            if self.ec2_page is not None:
                self.pages.setCurrentIndex(PAGE_EC2)
                self.ec2_page.show_target(region, instance_id)

        if profile_id == self._active_profile_id:
            show()
        elif any(profile.id == profile_id for profile in self._profile_summaries):
            self.connect_profile(profile_id, show)
        else:
            self._notify("이 연결에 사용한 AWS 프로필을 찾을 수 없습니다.")

    def _refresh_feature_data(self, profile_id: int | None) -> None:
        self.dashboard_page.set_profile(profile_id)
        self._load_dashboard_recent()
        profile = next(
            (item for item in self._profile_summaries if item.id == profile_id),
            None,
        )
        if self.ec2_page is not None:
            self.ec2_page.set_profile(profile_id, profile.region if profile is not None else None)
        if self.rds_page is not None:
            self.rds_page.set_profile(profile_id)
        if self.secrets_page is not None:
            self.secrets_page.set_profile(profile_id)
        if self.s3_page is not None:
            self.s3_page.set_profile(profile_id)
        if self.s3_drives_page is not None:
            self.s3_drives_page.set_profile(profile_id)

    def _prefill_rds_endpoint(self, host: str, port: int) -> None:
        if self.rds_page is None:
            return
        self.rds_page.prefill_endpoint(host, port)
        self.pages.setCurrentWidget(self.rds_page)
        self._notify("RDS endpoint를 편집기에 복사했습니다. 세션명과 중계 EC2를 확인해 저장하세요.")

    def _apply_header(self, view_model: AuthenticationHeaderViewModel) -> None:
        self.profile_button.set_summary(
            view_model.profile_name,
            view_model.state_text,
            view_model.expiry_text,
            authenticated=view_model.authenticated,
        )

    def _show_error(self, error: ApplicationError) -> None:
        self.last_error = map_error(error)
        if not error.execution_logged:
            self._record_activity(
                result="failed",
                message_code=error.message_code,
                correlation_id=error.correlation_id,
                aws_service=error.aws_service,
                aws_action=error.aws_action,
                retryable=error.retryable,
                masked_detail=error.technical_cause,
            )
        if self._closing:
            return
        self.refresh_action.setEnabled(self._active_profile_id is not None)
        if self.last_error.presentation is GuiErrorPresentation.FIELD:
            self._show_field_error(self.last_error)
        elif self.last_error.presentation is GuiErrorPresentation.TOAST:
            self._show_toast(f"{self.last_error.title}: {self.last_error.message}")
        else:
            self._show_error_dialog(self.last_error)

    def _show_field_error(self, view_model: GuiErrorViewModel) -> None:
        field = self.findChild(QWidget, view_model.field_name or "")
        if field is None:
            self._show_error_dialog(view_model)
            return
        field.setProperty("application_error", True)
        field.setToolTip(view_model.message)
        field.style().unpolish(field)
        field.style().polish(field)
        field.setFocus(Qt.FocusReason.OtherFocusReason)
        self._show_toast(f"{view_model.title}: {view_model.message}")

    def _show_error_dialog(self, view_model: GuiErrorViewModel) -> None:
        dialog = QMessageBox(
            QMessageBox.Icon.Critical,
            view_model.title,
            view_model.message,
            QMessageBox.StandardButton.Ok,
            self,
        )
        dialog.setObjectName("application_error_dialog")
        if self.logs_page is not None:
            logs_page = self.logs_page
            details = dialog.addButton("관련 작업 기록", QMessageBox.ButtonRole.ActionRole)

            def show_details() -> None:
                self.pages.setCurrentIndex(PAGE_ACTIVITY)
                logs_page.show_related(view_model.correlation_id)

            details.clicked.connect(show_details)
        dialog.setModal(True)
        dialog.open()
        self.error_dialog = dialog

    def _notify(self, message: str) -> None:
        self._show_toast(message)

    def _show_toast(self, message: str) -> None:
        self.toast.setText(message)
        self.toast.adjustSize()
        self.toast.move(max(12, self.width() - self.toast.width() - 24), self.height() - 58)
        self.toast.show()
        QTimer.singleShot(3500, self.toast.hide)

    def _record_activity(
        self,
        *,
        result: str,
        message_code: str,
        correlation_id: str | None = None,
        operation_id: str | None = None,
        aws_service: str | None = None,
        aws_action: str | None = None,
        retryable: bool | None = None,
        masked_detail: str | None = None,
    ) -> None:
        if self._activity_logs is None:
            return
        activity_logs = self._activity_logs
        targets = ("dashboard", "ec2", "rds", "secrets", "s3", "logs", "s3_drives")
        current = self.pages.currentIndex()
        target = targets[current] if 0 <= current < len(targets) else "window"

        def record() -> None:
            fields: dict[str, Any] = {
                "feature": target,
                "target": target,
                "result": result,
                "message_code": message_code,
                "correlation_id": correlation_id,
            }
            optional = {
                "operation_id": operation_id,
                "aws_service": aws_service,
                "aws_action": aws_action,
                "retryable": retryable,
                "masked_detail": masked_detail,
            }
            fields.update({key: value for key, value in optional.items() if value is not None})
            activity_logs.record(**fields)

        self._runner.submit(
            record,
            lambda _value: self._activity_recorded(),
            self._activity_record_failed,
        )

    def _activity_recorded(self) -> None:
        self.activity_log_error_code = None
        if (
            self.logs_page is not None
            and self.pages.currentIndex() == PAGE_ACTIVITY
            and not self._closing
        ):
            self.logs_page.refresh()

    def _activity_record_failed(self, error: ApplicationError) -> None:
        # Logging must never take down or recursively notify the GUI.
        self.activity_log_error_code = error.message_code

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self._confirm_close()

    def _confirm_close(self) -> None:
        if self._closing:
            return
        if self._close_confirmation is not None:
            self._close_confirmation.activateWindow()
            return

        dialog = QMessageBox(self)
        dialog.setObjectName("close_confirmation_dialog")
        dialog.setWindowTitle("프로그램 종료")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setText("프로그램을 종료할까요?")
        summary = (
            "완전 종료하면 앱이 관리하는 RDS 터널과 S3 작업을 정리합니다. "
            "외부 EC2 터미널은 계속 실행됩니다."
        )
        minimize = None
        if self._tray is not None:
            summary += "\n트레이로 최소화하면 연결과 작업이 계속됩니다."
            minimize = dialog.addButton("트레이로 최소화", QMessageBox.ButtonRole.ActionRole)
        dialog.setInformativeText(summary)
        quit_button = dialog.addButton("완전 종료", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        cancel.setText("취소")
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)

        def apply_choice(_result: int) -> None:
            chosen = dialog.clickedButton()
            self._close_confirmation = None
            dialog.deleteLater()
            if chosen is quit_button:
                self.request_quit()
            elif minimize is not None and chosen is minimize:
                self.hide()

        self._close_confirmation = dialog
        dialog.finished.connect(apply_choice)
        dialog.open()

    def show_main_window(self) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        active_window = self._close_confirmation or self
        active_window.raise_()
        active_window.activateWindow()

    def _install_update(self, download: DownloadedUpdate) -> None:
        if self._app_updates is not None:
            updater = self._app_updates
            self.request_quit(start_setup=lambda: updater.launch(download))

    def request_quit(self, *, start_setup: Callable[[], None] | None = None) -> None:
        if self._closing:
            return
        if any(
            page is not None and hasattr(page, "runtime_setup") and page.runtime_setup._busy
            for page in (self.s3_drives_page, self.logs_page)
        ):
            self.show_main_window()
            self._notify("WinFsp 설치를 관측 중입니다. 설치 완료 후 완전 종료해 주세요.")
            return
        self._closing = True
        if self._update_dialog is not None:
            self._update_dialog.cancel_download()
        progress = QProgressDialog("연결 정리 중…", "", 0, 0, self)
        progress.setWindowTitle("업데이트 준비" if start_setup is not None else "프로그램 종료")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        progress.setCancelButton(None)
        progress.setAutoClose(False)
        progress.show()

        def close_after_shutdown() -> None:
            progress.close()
            progress.deleteLater()
            self.close()
            self.shutdown_finished.emit()

        def finish(_value: object = None) -> None:
            self._allow_close = True
            if self._tray is not None:
                self._tray.hide()
            QTimer.singleShot(0, close_after_shutdown)

        def failed(error: ApplicationError) -> None:
            self._closing = False
            progress.close()
            progress.deleteLater()
            if start_setup is not None:
                if self.s3_drives_page is not None:
                    self.s3_drives_page.resume_after_shutdown()
                if self.s3_page is not None:
                    self.s3_page.resume_after_shutdown()
                if self.rds_page is not None:
                    self.rds_page.resume_after_shutdown()
            self.show_main_window()
            self._show_error(error)

        def ready() -> None:
            if start_setup is None:
                finish()
            else:
                progress.setLabelText("서명을 다시 확인하고 설치 프로그램을 여는 중…")
                self._runner.submit(start_setup, finish, failed)

        def stop_tunnels() -> None:
            if self.rds_page is None:
                ready()
            elif start_setup is not None:
                self.rds_page.shutdown(ready, failed)
            else:
                self.rds_page.shutdown(ready)

        def stop_transfers() -> None:
            if self.s3_page is None:
                stop_tunnels()
            else:
                self.s3_page.shutdown(stop_tunnels)

        if self.s3_drives_page is None:
            stop_transfers()
        else:
            self.s3_drives_page.shutdown(stop_transfers, failed)


def _confirm_profile_delete(parent: QWidget, _profile_id: int) -> bool:
    answer = QMessageBox.question(
        parent,
        "프로필 삭제",
        "선택한 프로필을 삭제할까요? 저장된 토큰도 함께 삭제됩니다.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def _ask_profile_clone_name(parent: QWidget, source_name: str) -> tuple[str, bool]:
    return QInputDialog.getText(
        parent,
        "프로필 복제",
        "새 프로필 ID",
        QLineEdit.EchoMode.Normal,
        f"{source_name} 복사본",
    )


def _confirm_active_profile_delete(parent: QWidget, active: ProfileConnections) -> bool:
    answer = QMessageBox.question(
        parent,
        "활성 연결 종료 후 프로필 삭제",
        (
            f"EC2 세션 {active.ec2_count}개와 RDS 터널 {active.rds_count}개가 실행 중입니다.\n"
            f"S3 마운트 {active.s3_drive_count}개도 안전하게 정리합니다.\n"
            "모든 연결을 종료한 뒤 프로필을 삭제할까요?"
        ),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )
    return answer == QMessageBox.StandardButton.Yes


def _confirm_tunnel_delete(parent: QWidget, _tunnel_id: int) -> bool:
    answer = QMessageBox.question(
        parent,
        "RDS 터널 세션 삭제",
        "선택한 저장 세션을 삭제할까요?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes
