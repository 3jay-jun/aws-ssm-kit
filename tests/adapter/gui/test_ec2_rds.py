from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QWidget,
)

from aws_connect.application.ec2_service import Ec2Target, ExternalSessionHandle
from aws_connect.application.operations import OperationResult, OperationState
from aws_connect.application.ports import RdsEndpoint
from aws_connect.application.rds_tunnel_service import (
    SaveTunnelSessionRequest,
    StartTunnelRequest,
    TunnelConnectionResult,
    TunnelHandle,
    TunnelOwner,
)
from aws_connect.application.ssm_session import SessionEndReason
from aws_connect.domain.errors import ApplicationError, ConfigurationError, PluginExecutionError
from aws_connect.domain.tunnel_session import TargetMode, TunnelSession
from aws_connect.presentation.gui.ec2_rds import Ec2Page, RdsPage
from aws_connect.presentation.gui.styles import APP_STYLE
from aws_connect.presentation.gui.window import MainWindow


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class ImmediateRunner:
    def submit(
        self,
        operation: Callable[[], object],
        on_success: Callable[[Any], None],
        on_error: Callable[[ApplicationError], None],
    ) -> None:
        try:
            on_success(operation())
        except ApplicationError as error:
            on_error(error)


class QueuedRunner:
    def __init__(self) -> None:
        self.pending: list[
            tuple[
                Callable[[], object],
                Callable[[Any], None],
                Callable[[ApplicationError], None],
            ]
        ] = []

    def submit(
        self,
        operation: Callable[[], object],
        on_success: Callable[[Any], None],
        on_error: Callable[[ApplicationError], None],
    ) -> None:
        self.pending.append((operation, on_success, on_error))


class FakeEc2:
    def __init__(self) -> None:
        self.targets = [
            Ec2Target("i-0123456789abcdef0", "web-dev", "10.0.0.10", "Linux", "Online"),
            Ec2Target("i-abcdef01234567890", "worker", "10.0.0.20", "Linux", "Online"),
        ]
        self.connect_calls: list[tuple[str, int | None, str | None]] = []
        self.list_calls: list[tuple[int | None, str]] = []
        self.reap_calls = 0
        self.reaped: list[ExternalSessionHandle] = []
        self.favorite_calls: list[tuple[str, bool, int | None, str | None]] = []
        self.power_calls: list[tuple[str, str, int | None, str | None]] = []
        self.fail = False

    def list_targets(self, selector=None):
        if self.fail:
            raise ConfigurationError("profile.not_found", "test")
        return self.targets

    def list_targets_in_region(self, selector, region):
        self.list_calls.append((selector, region))
        return self.list_targets(selector)

    def connect_external(self, instance_id, selector=None, *, region=None, context=None):
        self.connect_calls.append((instance_id, selector, region))
        return ExternalSessionHandle(
            "ec2-operation",
            7001,
            "session-ec2",
            instance_id,
            int(selector or 1),
            OperationState.RUNNING,
        )

    def external_sessions(self, profile_id=None):
        return [self.connect_external("i-0123456789abcdef0", 1)]

    def reap_external_sessions(self):
        self.reap_calls += 1
        handles, self.reaped = self.reaped, []
        return handles

    def set_favorite(self, instance_id, favorite, selector=None, *, region=None):
        self.favorite_calls.append((instance_id, favorite, selector, region))

    def start_instance(self, instance_id, selector=None, *, region=None):
        self.power_calls.append(("start", instance_id, selector, region))
        return object()

    def reboot_instance(self, instance_id, selector=None, *, region=None):
        self.power_calls.append(("reboot", instance_id, selector, region))
        return object()


class FakeSavedSessions:
    def __init__(self) -> None:
        self.item = TunnelSession(
            3,
            1,
            "개발 DB",
            "db.example.internal",
            3306,
            13306,
            TargetMode.SELECT,
        )
        self.saved: list[SaveTunnelSessionRequest] = []
        self.cloned: list[tuple[int, str, int]] = []
        self.deleted: list[int] = []

    def list(self, profile=None):
        return [self.item]

    def create(self, request):
        self.saved.append(request)
        return self.item

    def update(self, request):
        self.saved.append(request)
        self.item = TunnelSession(
            request.tunnel_id,
            request.profile,
            request.name,
            request.host,
            request.remote_port,
            request.local_port,
            request.target_mode,
            request.target_instance_id,
            session_duration_hours=request.session_duration_hours
            or self.item.session_duration_hours,
        )
        return self.item

    def rename(self, selector, name, profile=None):
        from dataclasses import replace

        self.item = replace(self.item, name=name)
        return self.item

    def clone(self, selector, name, profile=None):
        self.cloned.append((selector, name, profile))
        return TunnelSession(
            4,
            self.item.profile_id,
            name,
            self.item.host,
            self.item.remote_port,
            self.item.local_port,
            self.item.target_mode,
            self.item.target_instance_id,
        )

    def delete(self, selector, profile=None):
        self.deleted.append(selector)


class FakeTunnels:
    def __init__(self, saved: FakeSavedSessions) -> None:
        self.saved = saved
        self.start_calls: list[StartTunnelRequest] = []
        self.stop_calls: list[str] = []
        self.stop_all_calls = 0
        self.active: list[TunnelConnectionResult] = []

    def local_port_available(self, port: int) -> bool:
        return True

    def start_managed(self, request):
        self.start_calls.append(request)
        result = TunnelConnectionResult(
            self.saved.item,
            "i-0123456789abcdef0",
            TunnelHandle(
                "session-rds",
                TunnelOwner.GUI,
                OperationState.RUNNING,
                "rds-operation",
                7002,
                local_port=13306,
            ),
            None,
        )
        self.active = [result]
        return OperationResult("start-operation", OperationState.SUCCEEDED, value=result)

    def resume(self, operation_id, code):
        raise AssertionError("MFA is not expected in this fake")

    def active_tunnels(self, profile_id=None):
        return self.active

    def stop(self, operation_id):
        self.stop_calls.append(operation_id)
        self.active = []
        return OperationResult(
            operation_id,
            OperationState.SUCCEEDED,
            TunnelHandle("session-rds", TunnelOwner.GUI, OperationState.CANCELLED),
        )

    def stop_all(self):
        self.stop_all_calls += 1
        self.active = []
        return []


def test_ec2_page_filters_selects_and_uses_external_application_operation() -> None:
    _app()
    ec2 = FakeEc2()
    page = Ec2Page(ec2, ImmediateRunner())  # type: ignore[arg-type]
    page.set_profile(1)
    assert page.table.rowCount() == 2
    page.region.setCurrentText("us-east-1")
    page.region.lineEdit().editingFinished.emit()

    page.filter.setText("10.0.0.20")
    assert page.table.rowCount() == 1
    page.table.selectRow(0)
    page.open_selected()

    assert page.region.currentText() == "us-east-1"
    assert page.status.currentData() == "all"
    assert ec2.list_calls[-1] == (1, "us-east-1")
    assert ec2.connect_calls[0] == (
        "i-abcdef01234567890",
        1,
        "us-east-1",
    )
    assert "선택한 인스턴스: i-abcdef01234567890 · worker" in page.session_state.text()


def test_ec2_table_separates_power_ssm_and_actions() -> None:
    app = _app()
    app.setStyleSheet(APP_STYLE)
    ec2 = FakeEc2()
    ec2.targets = [
        Ec2Target(
            "i-0123456789abcdef0",
            "web-dev",
            "10.0.0.10",
            "Linux",
            "Online",
            "running",
            True,
        ),
        Ec2Target(
            "i-abcdef01234567890",
            "worker",
            "10.0.0.20",
            "Linux",
            "Offline",
            "running",
        ),
        Ec2Target(
            "i-11111111111111111",
            "admin",
            "10.0.0.30",
            "Linux",
            "Offline",
            "stopped",
        ),
    ]
    page = Ec2Page(ec2, ImmediateRunner())  # type: ignore[arg-type]
    page.set_profile(1)

    assert page.table.columnCount() == 8
    assert [page.table.horizontalHeaderItem(i).text() for i in range(8)] == [
        "★",
        "이름",
        "Instance ID",
        "Private IP",
        "EC2 상태",
        "SSM",
        "최근 접속",
        "작업",
    ]
    assert page.region.isEditable()
    assert page.filter.placeholderText() == "이름, Instance ID, Private IP로 검색"
    assert not page.filter.actions()[0].icon().isNull()
    assert page.refresh_button.property("action_button") is True
    assert not page.table.cellWidget(0, 0).findChild(QPushButton).icon().isNull()
    action = page.table.cellWidget(0, 7).findChild(QPushButton, "ec2_row_action")
    assert action.toolTip() == "터미널 열기"
    assert action.isEnabled()
    stopped = page.table.cellWidget(1, 7).findChild(QPushButton, "ec2_row_action")
    assert stopped.toolTip() == "인스턴스 실행"
    offline = page.table.cellWidget(2, 7).findChild(QPushButton, "ec2_row_action")
    assert not offline.isEnabled()
    assert page.table.cellWidget(0, 5).findChild(QLabel, "icon_text_label").text() == "준비됨"
    assert page.table.cellWidget(2, 5).findChild(QLabel, "icon_text_label").text() == "지원 안됨"
    assert page.table.rowHeight(0) == 58
    assert page.table.horizontalHeader().sectionResizeMode(1) == QHeaderView.ResizeMode.Stretch
    page.resize(1308, 860)
    page.show()
    app.processEvents()
    assert page.table.horizontalScrollBar().maximum() == 0
    assert action.width() == action.height() == 34
    offline.click()
    assert ec2.power_calls == []
    stopped.click()
    assert ec2.power_calls == [("start", "i-11111111111111111", 1, "ap-northeast-2")]
    page.close()


def test_ec2_error_recovers_without_closing_page() -> None:
    _app()
    ec2 = FakeEc2()
    ec2.fail = True
    errors: list[ApplicationError] = []
    page = Ec2Page(ec2, ImmediateRunner())  # type: ignore[arg-type]
    page.error_raised.connect(errors.append)

    page.set_profile(1)

    assert errors[0].message_code == "profile.not_found"
    assert page.refresh_button.isEnabled()
    assert not page.isHidden() or not page.isVisible()


def test_ec2_timer_reaps_all_profiles_but_displays_only_current_profile() -> None:
    _app()
    ec2 = FakeEc2()
    prior_failure = PluginExecutionError("plugin.exit.nonzero", "exit 9")
    ec2.reaped = [
        ExternalSessionHandle(
            "prior",
            7001,
            "session-prior",
            "i-prior",
            1,
            OperationState.FAILED,
            9,
            prior_failure,
        ),
        ExternalSessionHandle(
            "current",
            7002,
            "session-current",
            "i-current",
            2,
            OperationState.RUNNING,
        ),
    ]
    errors: list[ApplicationError] = []
    page = Ec2Page(ec2, ImmediateRunner())  # type: ignore[arg-type]
    page.error_raised.connect(errors.append)
    page.set_profile(2)

    page.refresh_session_states()

    assert ec2.reap_calls == 1
    assert page.session_state.text() == "인스턴스를 선택하세요."
    assert errors == []
    dialog = page.findChild(QMessageBox, "ec2_session_ended_dialog")
    assert dialog is not None and dialog.isVisible()
    assert "i-prior" in dialog.text()
    assert "프로필 #1" in dialog.text()
    assert prior_failure.technical_cause not in dialog.text()


def test_ec2_ended_alert_stays_until_acknowledged_and_is_not_repeated() -> None:
    app = _app()
    ec2 = FakeEc2()
    page = Ec2Page(ec2, ImmediateRunner())  # type: ignore[arg-type]
    page.set_profile(1)
    page.hide()  # Monitoring also works while another page is selected.
    ended = ExternalSessionHandle(
        "ended", 7001, "session-ended", "i-ended", 1, OperationState.SUCCEEDED, 0
    )
    ec2.reaped = [ended, replace(ended, operation_id="other", instance_id="i-other")]
    page._poll_timer.start()
    page.refresh_session_states()
    app.processEvents()

    dialogs = page.findChildren(QMessageBox, "ec2_session_ended_dialog")
    assert len(dialogs) == 1
    dialog = dialogs[0]
    assert dialog.isVisible() and dialog.isModal()
    assert "연결이 종료되었습니다" in dialog.text()
    assert "i-ended" in dialog.text() and "i-other" in dialog.text()
    assert "다시 열어" in dialog.text()
    assert "유휴" not in dialog.text()
    assert not page._poll_timer.isActive()
    page.refresh_session_states()
    assert page.findChildren(QMessageBox, "ec2_session_ended_dialog") == dialogs
    dialog.button(QMessageBox.StandardButton.Ok).click()
    assert not dialog.isVisible()


def test_ec2_running_session_does_not_alert_and_poll_does_not_overlap() -> None:
    _app()
    ec2 = FakeEc2()
    runner = QueuedRunner()
    page = Ec2Page(ec2, runner)  # type: ignore[arg-type]
    ec2.reaped = [ec2.connect_external("i-running", 1)]
    page._poll_timer.start()
    page.refresh_session_states()
    page.refresh_session_states()
    assert len(runner.pending) == 1
    operation, success, _error = runner.pending.pop()
    success(operation())
    assert page.findChild(QMessageBox, "ec2_session_ended_dialog") is None
    assert page._poll_timer.isActive()
    page.refresh_session_states()
    assert len(runner.pending) == 1
    _operation, _success, error = runner.pending.pop()
    error(ConfigurationError("profile.not_found", "test"))
    page.refresh_session_states()
    assert len(runner.pending) == 1


def test_ec2_cleanup_warning_is_preserved_in_ended_alert() -> None:
    _app()
    ec2 = FakeEc2()
    page = Ec2Page(ec2, ImmediateRunner())  # type: ignore[arg-type]
    warning = PluginExecutionError("session.end.failed", "private diagnostic")
    ec2.reaped = [
        ExternalSessionHandle(
            "ended",
            7001,
            "session-ended",
            "i-ended",
            1,
            OperationState.SUCCEEDED,
            0,
            warning=warning,
        )
    ]
    page.refresh_session_states()
    dialog = page.findChild(QMessageBox, "ec2_session_ended_dialog")
    assert dialog is not None
    from aws_connect.presentation.gui.errors import map_error

    assert map_error(warning).message in dialog.text()
    assert warning.technical_cause not in dialog.text()


def test_rds_crud_start_stop_and_dashboard_projection_share_application_dtos() -> None:
    app = _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: "123456",
        lambda _parent, _id: True,
    )
    summaries: list[object] = []
    page.tunnels_changed.connect(lambda value: summaries.append(value))
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.resize(1024, 720)
    page.show()
    assert page.connection_button.text() == "연결 시작"
    assert page.connection_button.toolTip() == "연결 시작"
    assert page.connection_button.accessibleName() == "연결 시작"
    assert page.start_button is page.stop_button is page.connection_button
    page.connection_button.click()

    assert tunnels.start_calls == [StartTunnelRequest(3, 1, "i-0123456789abcdef0")]
    active_row = page.active_list.itemWidget(page.active_list.item(0))
    assert active_row is not None
    app.processEvents()
    label = active_row.findChild(QLabel, "active_tunnel_address")
    assert label is not None and label.isVisible() and "개발 DB" in label.text()
    assert page.active_list.viewport().height() >= page.active_list.item(0).sizeHint().height()
    for button in active_row.findChildren(QPushButton):
        viewport = page.active_list.viewport()
        assert viewport.rect().contains(
            button.rect().translated(button.mapTo(viewport, button.rect().topLeft()))
        )
    assert "개발 DB" in active_row.summary.display_text  # type: ignore[attr-defined]
    assert summaries[-1][0].local_port == 13306  # type: ignore[index,union-attr]
    assert "127.0.0.1:13306" in page.tunnel_state.text()
    assert page.copy_address_button.isEnabled()
    assert page.connection_button.text() == "터널 종료"
    assert page.connection_button.toolTip() == "터널 종료"
    assert (
        page.session_list.itemWidget(page.session_list.item(0)).findChild(QFrame, "status_dot")
        is not None
    )
    assert page.connection_button.accessibleName() == "터널 종료"
    page.copy_address_button.click()
    assert app.clipboard().text() == "Host: 127.0.0.1\nPort: 13306"
    page.copy_address_button.menu().actions()[2].trigger()
    assert app.clipboard().text() == "127.0.0.1:13306"

    page.connection_button.click()
    assert tunnels.stop_calls == ["rds-operation"]
    assert page.active_list.count() == 0
    assert page.active_list.isHidden()
    assert page.connection_button.text() == "연결 시작"
    assert page.connection_button.toolTip() == "연결 시작"
    assert page.connection_button.accessibleName() == "연결 시작"


def test_rds_offline_fixed_relay_is_preserved_until_user_selects_a_replacement() -> None:
    _app()
    from dataclasses import replace

    saved = FakeSavedSessions()
    offline = "i-fedcba98765432100"
    online = "i-0123456789abcdef0"
    saved.item = replace(saved.item, target_mode=TargetMode.FIXED, target_instance_id=offline)
    tunnels = FakeTunnels(saved)
    page = RdsPage(saved, tunnels, FakeEc2(), ImmediateRunner(), lambda *_: None, lambda *_: True)
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.reload_relays()
    assert page.relay.currentData() == offline
    assert "연결 불가" in page.relay.currentText()
    assert not page.connection_button.isEnabled()

    page.local_port.setValue(14306)
    page.save()

    assert saved.saved[-1].target_instance_id == offline
    assert saved.saved[-1].local_port == 14306
    assert not tunnels.start_calls
    page.relay.setCurrentIndex(page.relay.findData(online))
    page.save()
    assert saved.saved[-1].target_instance_id == online


def test_rds_complete_new_session_saves_fixed_relay_request() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)

    page.name.setText("신규 DB")
    page.host.setText("new-db.example.internal")
    page.remote_port.setValue(5432)
    page.local_port.setValue(15432)
    assert page.save_button.isEnabled()
    page.save_button.click()

    assert saved.saved == [
        SaveTunnelSessionRequest(
            1,
            "신규 DB",
            "new-db.example.internal",
            5432,
            15432,
            TargetMode.FIXED,
            "i-0123456789abcdef0",
            session_duration_hours=12,
        )
    ]


def test_rds_active_poll_preserves_unsaved_local_port_and_selection() -> None:
    _app()
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        FakeEc2(),  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.local_port.setValue(15432)

    page._active_loaded([])

    assert page._selected_id == 3
    assert page.session_list.currentRow() == 0
    assert page.local_port.value() == 15432


def test_rds_connection_saves_current_editor_values_before_starting() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.host.setText("edited.example.internal")
    page.local_port.setValue(15432)
    page.session_duration.setCurrentIndex(page.session_duration.findData(8))

    # Changing the port disables connection until the debounced check completes.
    assert not page.connection_button.isEnabled()
    assert QSignalSpy(page._port_timer.timeout).wait(2000)
    assert page.connection_button.isEnabled()
    page.connection_button.click()

    assert saved.saved[-1].host == "edited.example.internal"
    assert saved.saved[-1].local_port == 15432
    assert saved.saved[-1].session_duration_hours == 8
    assert tunnels.active[0].tunnel.session_duration_hours == 8
    assert not page.session_duration.isEnabled()
    assert tunnels.start_calls == [StartTunnelRequest(3, 1, None)]


def test_rds_connection_does_not_start_when_current_values_fail_to_save() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    saved.update = Mock(  # type: ignore[method-assign]
        side_effect=ConfigurationError("tunnel.save_failed", "저장 실패")
    )
    tunnels = FakeTunnels(saved)
    errors: list[ApplicationError] = []
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.error_raised.connect(errors.append)
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.host.setText("edited.example.internal")

    page.connection_button.click()

    assert not tunnels.start_calls
    assert errors[0].message_code == "tunnel.save_failed"


@pytest.mark.parametrize("return_to_original", [False, True])
def test_rds_automatic_save_does_not_start_after_profile_switch(return_to_original: bool) -> None:
    _app()
    saved = FakeSavedSessions()
    original_session = saved.item
    other_session = replace(saved.item, id=4, profile_id=2, name="운영 DB")
    saved.list = lambda profile: [saved.item if profile == 1 else other_session]
    tunnels = FakeTunnels(saved)
    immediate = ImmediateRunner()
    page = RdsPage(saved, tunnels, FakeEc2(), immediate, lambda *_: None, lambda *_: True)
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.host.setText("edited.example.internal")
    delayed = QueuedRunner()
    page._runner = delayed
    page.connection_button.click()
    operation, completed, _failed = delayed.pending.pop()

    page._runner = immediate
    page.set_profile(2)
    if return_to_original:
        page.set_profile(1)
    page.session_list.setCurrentRow(0)
    completed(operation())

    selected = original_session if return_to_original else other_session
    assert saved.saved[-1].profile == 1
    assert saved.saved[-1].host == "edited.example.internal"
    assert page._selected_id == selected.require_id()
    assert page.editor_title.text() == selected.name
    assert page._saved == {selected.require_id(): selected}
    assert page.connection_button.isEnabled()
    assert not tunnels.start_calls


def test_rds_mockup_split_cards_and_actions_are_single_row() -> None:
    app = _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.resize(1080, 720)
    page.show()
    app.processEvents()

    assert page.session_card.width() == 310
    assert page.session_card.objectName() == "session_list_card"
    assert page.editor_card.objectName() == "editor_card"
    assert page.findChildren(QPushButton).count(page.connection_button) == 1
    assert page.save_button.geometry().top() == page.connection_button.geometry().top()
    assert page.delete_button.isHidden()
    assert page.clone_button.isHidden()
    more = page.session_list.findChild(QPushButton, "rds_session_more")
    assert more is not None
    more.click()
    menu = more.findChild(QMenu, "rds_session_menu")
    assert menu is not None
    assert [action.text() for action in menu.actions()] == [
        "터널 이름 변경",
        "세션 복제",
        "세션 삭제",
    ]
    assert all(action.isEnabled() for action in menu.actions())
    menu.close()
    assert page.active_list.isHidden()
    assert not hasattr(page, "target_mode")
    assert page.host.width() == page.name.width()

    page.resize(760, 720)
    app.processEvents()

    assert page.session_card.width() == 230
    assert page.save_button.geometry().top() == page.connection_button.geometry().top()


def test_rds_relay_unavailable_disables_save_with_reason() -> None:
    _app()
    ec2 = FakeEc2()
    ec2.targets = []
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )

    assert not page.save_button.isEnabled()
    assert "불러오기 전" in page.relay_status.text()
    page.set_profile(1)

    assert not page.save_button.isEnabled()
    assert not page.relay.isEnabled()
    assert "연결 가능한 중계 EC2가 없어" in page.relay_status.text()


def test_rds_connection_action_blocks_duplicate_start_while_pending() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    queued = QueuedRunner()
    page._runner = queued  # type: ignore[assignment]

    page.toggle_connection()
    page.toggle_connection()

    assert len(queued.pending) == 1
    assert tunnels.start_calls == []
    assert not page.connection_button.isEnabled()


def test_rds_new_session_confirms_dirty_editor_before_reset() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    confirmations = iter((False, True))
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        discard_confirmation=lambda _parent: next(confirmations),
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.host.setText("edited.example.internal")

    page.new_session()
    assert page._selected_id == 3
    assert page.host.text() == "edited.example.internal"

    page.new_session()
    assert page._selected_id is None
    assert page.editor_title.text() == "새 세션"
    assert page.name.text() == ""
    assert page.host.text() == ""
    assert page.remote_port.value() == 3306
    assert page.local_port.value() == 13306
    assert page.delete_button.isEnabled()
    assert not page.clone_button.isEnabled()
    assert not page.connection_button.isEnabled()


def test_rds_profile_change_refreshes_saved_sessions_and_shutdown_stops_owned_tunnels() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    completed: list[bool] = []

    page.set_profile(1)
    page.set_profile(2)
    page.shutdown(lambda: completed.append(True))

    assert page.session_list.count() == 1
    assert tunnels.stop_all_calls == 1
    assert completed == [True]


def test_rds_shutdown_waits_for_inflight_start_before_stopping_all() -> None:
    from PySide6.QtTest import QTest

    _app()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(saved, tunnels, FakeEc2(), ImmediateRunner(), lambda *_: None, lambda *_: True)
    completed = []
    page._starting = True
    page.shutdown(lambda: completed.append(True))
    assert tunnels.stop_all_calls == 0
    assert not page.isEnabled()
    page._starting = False
    QTest.qWait(100)
    assert tunnels.stop_all_calls == 1
    assert completed == [True]


def test_rds_clone_confirms_new_name_and_never_updates_original() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    notices: list[str] = []
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        lambda _parent, source_name: (f"{source_name} 복사본", True),
    )
    page.notice_raised.connect(notices.append)
    page.set_profile(1)
    page.session_list.setCurrentRow(0)

    page.clone_button.click()

    assert saved.cloned == [(3, "개발 DB 복사본", 1)]
    assert saved.saved == []
    assert page._selected_id is None
    assert notices == ["RDS 터널 세션을 복제했습니다."]


def test_rds_clone_dialog_cancel_has_no_side_effect() -> None:
    _app()
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        lambda _parent, source_name: (f"{source_name} 복사본", False),
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)

    page.clone_button.click()

    assert saved.cloned == []


def test_main_window_close_cleans_gui_tunnels_and_feature_pages_fit_1024x720(monkeypatch) -> None:
    app = _app()
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    ec2 = FakeEc2()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    window = MainWindow(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        ec2,  # type: ignore[arg-type]
        saved,  # type: ignore[arg-type]
        tunnels,  # type: ignore[arg-type]
        connection_lifecycle=Mock(),
        task_runner=ImmediateRunner(),  # type: ignore[arg-type]
        auto_start=False,
    )
    window.resize(1024, 720)
    window.show()
    app.processEvents()

    assert window.ec2_page is not None and window.rds_page is not None
    for page in (window.ec2_page, window.rds_page):
        window.pages.setCurrentWidget(page)
        app.processEvents()
        assert page.width() > 0 and page.height() > 0
        assert window.pages.rect().contains(page.geometry())
        critical = (
            (page.region, page.status, page.filter, page.table)
            if isinstance(page, Ec2Page)
            else (
                page.name,
                page.host,
                page.copy_address_button,
                page.start_button,
                page.stop_button,
            )
        )
        for widget in critical:
            assert widget.width() > 0 and widget.height() > 0
            assert page.rect().contains(widget.mapTo(page, widget.rect().center()))

    window.rds_page.set_profile(1)
    window.rds_page.session_list.setCurrentRow(0)
    window.rds_page.start()
    assert window.findChild(QWidget, "dashboard_active_tunnels") is None
    window.rds_page.stop_operation("rds-operation")
    assert tunnels.stop_calls == ["rds-operation"]

    window.close()
    dialog = window.findChild(QMessageBox, "close_confirmation_dialog")
    assert dialog is not None
    dialog.button(QMessageBox.StandardButton.Cancel).click()
    assert window.isVisible()
    assert tunnels.stop_all_calls == 0

    window.close()
    dialog = window._close_confirmation
    assert dialog is not None
    next(button for button in dialog.buttons() if button.text() == "트레이로 최소화").click()

    assert tunnels.stop_all_calls == 0
    assert window.isHidden()
    assert window._tray is not None
    menu = window._tray.contextMenu()
    assert menu is not None
    next(action for action in menu.actions() if action.text() == "완전 종료").trigger()
    dialog = window._close_confirmation
    assert dialog is not None and dialog.isVisible()
    finished = QSignalSpy(window.shutdown_finished)
    next(button for button in dialog.buttons() if button.text() == "완전 종료").click()
    app.processEvents()

    assert tunnels.stop_all_calls == 1
    assert finished.count() == 1
    assert window.isHidden()


def test_full_exit_continues_after_rds_cleanup_failure() -> None:
    app = _app()
    failure = PluginExecutionError("session.end.failed", "test network failure")
    tunnels = Mock()
    tunnels.stop_all.side_effect = failure
    window = MainWindow(
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        tunnels,
        connection_lifecycle=Mock(),
        task_runner=ImmediateRunner(),
        auto_start=False,
    )
    window.show()
    finished = QSignalSpy(window.shutdown_finished)

    window.request_quit()
    app.processEvents()

    tunnels.stop_all.assert_called_once_with()
    assert finished.count() == 1 and window.isHidden()
    assert window.error_dialog is None


@pytest.mark.parametrize("cleanup_succeeds", [True, False])
def test_update_handoff_requires_successful_connection_cleanup(cleanup_succeeds: bool) -> None:
    app = _app()
    tunnels = Mock()
    tunnels.active_tunnels.return_value = []
    if not cleanup_succeeds:
        tunnels.stop_all.side_effect = PluginExecutionError("session.end.failed", "cleanup failed")
    window = MainWindow(
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        tunnels,
        connection_lifecycle=Mock(),
        task_runner=ImmediateRunner(),
        auto_start=False,
    )
    window.show()
    finished = QSignalSpy(window.shutdown_finished)
    setup = Mock()

    window.request_quit(start_setup=setup)
    app.processEvents()

    tunnels.stop_all.assert_called_once_with()
    if cleanup_succeeds:
        setup.assert_called_once_with()
        assert finished.count() == 1 and window.isHidden()
    else:
        setup.assert_not_called()
        assert finished.count() == 0 and window.isVisible()
        assert window.rds_page is not None and window.rds_page.isEnabled()
    window.deleteLater()


def test_rds_endpoint_catalog_selects_host_and_port_without_expanding_editor() -> None:
    _app()
    saved = FakeSavedSessions()
    endpoints = Mock()
    endpoints.list.return_value = [
        RdsEndpoint(
            "orders-with-a-very-long-production-identifier",
            "orders-with-a-very-long-database-hostname.cluster.internal",
            5432,
            "postgres",
        )
    ]
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        FakeEc2(),  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        endpoints=endpoints,
    )

    page.set_profile(1)

    assert not page.host_catalog.isHidden()
    page.resize(900, 720)
    page.show()
    _app().processEvents()

    assert page.host.text() == "orders-with-a-very-long-database-hostname.cluster.internal"
    assert page.remote_port.value() == 5432
    assert page.host_catalog.width() <= page.editor_card.contentsRect().width()
    assert page.notice.height() >= page.notice.minimumSizeHint().height()
    assert page.notice.width() <= page.editor_card.contentsRect().width()
    endpoints.list.assert_called_once_with(1)


def test_rds_saved_selection_and_catalog_reload_preserve_each_endpoint() -> None:
    from dataclasses import replace

    _app()
    saved = FakeSavedSessions()
    second = replace(saved.item, id=4, name="Second DB", host="second.internal", remote_port=5432)
    missing = replace(saved.item, id=5, name="Unlisted DB", host="unlisted.internal")
    custom_port = replace(saved.item, id=6, name="Custom port", remote_port=3307)
    sessions = Mock(wraps=saved)
    sessions.list.return_value = [saved.item, second, missing, custom_port]
    endpoints = Mock()
    endpoints.list.return_value = [
        RdsEndpoint("first", saved.item.host, 3306, "mysql"),
        RdsEndpoint("second", second.host, 5432, "postgres"),
    ]
    page = RdsPage(
        sessions,
        FakeTunnels(saved),  # type: ignore[arg-type]
        FakeEc2(),  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        endpoints=endpoints,
    )
    page.set_profile(1)

    for row, session, catalog_index in (
        (1, second, 1),
        (0, saved.item, 0),
        (2, missing, -1),
        (3, custom_port, -1),
        (1, second, 1),
    ):
        page.session_list.setCurrentRow(row)
        for reload_catalog in (False, True):
            if reload_catalog:
                page.reload_endpoints()
            assert page.host.text() == session.host
            assert page.remote_port.value() == session.remote_port
            assert page.host_catalog.currentIndex() == catalog_index
            assert page.host.isHidden() == (catalog_index >= 0)
            assert not page._is_editor_dirty()
            request = page._save_request()
            assert request is not None
            assert (request.host, request.remote_port) == (session.host, session.remote_port)

    page.host.setText("edited.internal")
    page.remote_port.setValue(15432)
    page.reload_endpoints()
    assert page.host.text() == "edited.internal"
    assert page.remote_port.value() == 15432
    assert page.host_catalog.currentIndex() == -1
    assert not page.host.isHidden()
    assert page._is_editor_dirty()

    page.new_session(confirm_discard=False)
    assert page.host_catalog.currentIndex() == -1
    assert page.host.text() == ""
    assert not page.host.isHidden()
    page.host_catalog.setCurrentIndex(1)
    assert (page.host.text(), page.remote_port.value()) == (second.host, second.remote_port)
    page.prefill_endpoint(saved.item.host, 3306)
    assert page.host_catalog.currentIndex() == 0
    page.prefill_endpoint(missing.host, 3306)
    assert page.host_catalog.currentIndex() == -1
    assert not page.host.isHidden()


def test_rds_draft_survives_polling_and_save_switches_to_update() -> None:
    _app()
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        FakeEc2(),  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.new_button.click()
    assert page.session_list.count() == 2
    assert saved.saved == []
    page.name.setText("새 DB")
    page.host.setText("new.example.internal")
    page.refresh_active()
    page.reload()
    assert page.session_list.count() == 2
    assert page.name.text() == "새 DB"
    assert page.host.text() == "new.example.internal"
    assert not page.connection_button.isEnabled()
    page.save()
    assert saved.saved[0].tunnel_id is None
    assert page.session_list.count() == 1
    assert page._selected_id == saved.item.id
    page.save()
    assert saved.saved[1].tunnel_id == saved.item.id


def test_rds_deleting_empty_draft_does_not_delete_saved_session() -> None:
    _app()
    saved = FakeSavedSessions()
    page = RdsPage(
        saved,  # type: ignore[arg-type]
        FakeTunnels(saved),  # type: ignore[arg-type]
        FakeEc2(),  # type: ignore[arg-type]
        ImmediateRunner(),  # type: ignore[arg-type]
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.new_button.click()
    page.new_button.click()
    assert page.session_list.count() == 2
    page.delete_button.click()
    assert saved.deleted == []
    assert page.session_list.count() == 1
    assert page._selected_id == saved.item.id


def test_ec2_favorites_selection_and_history_combine_without_cross_profile_state() -> None:
    from dataclasses import replace
    from datetime import datetime

    _app()
    service = FakeEc2()
    timestamp = datetime.now().astimezone().replace(hour=10, minute=24)
    service.targets[0] = replace(service.targets[0], favorite=True, last_connected_at=timestamp)
    page = Ec2Page(service, ImmediateRunner())  # type: ignore[arg-type]
    page.set_profile(1)
    page.table.selectRow(0)
    assert f"마지막 연결 성공 ({timestamp:%Y-%m-%d %H:%M})" in page.session_state.text()
    page.favorites_only.setChecked(True)
    assert page.table.rowCount() == 1
    assert "web-dev" in page.session_state.text()
    page.filter.setText("10.0.0.20")
    assert page.table.rowCount() == 0
    assert "검색 조건에 맞는 인스턴스가 없습니다" in page.session_state.text()
    page.filter.clear()
    page.status.setCurrentIndex(2)
    assert page.table.rowCount() == 0
    page.status.setCurrentIndex(0)
    page.table.selectRow(0)
    service.targets[0] = replace(service.targets[0], favorite=False)
    page.reload()
    assert page.table.rowCount() == 0
    page.favorites_only.setChecked(False)
    page.table.selectRow(0)
    page.set_profile(None)
    assert "AWS 프로필을 선택하세요" in page.session_state.text()
    assert page.inventory_action.text() == "프로필 선택"
    assert page.table.rowCount() == 0


def test_ec2_more_menu_copies_through_policy_and_opens_readonly_tags(monkeypatch) -> None:
    from dataclasses import replace

    from PySide6.QtWidgets import QDialog, QMenu, QTableWidget

    from aws_connect.presentation.gui import ec2_rds

    app = _app()
    copied: list[str] = []
    monkeypatch.setattr(ec2_rds, "copy_temporarily", copied.append)
    service = FakeEc2()
    service.targets[0] = replace(service.targets[0], tags=(("Environment", "test"),))
    page = Ec2Page(service, ImmediateRunner())  # type: ignore[arg-type]
    page.set_profile(1)
    page.show()
    more = page.table.cellWidget(0, 7).findChild(QPushButton, "ec2_more")
    more.click()
    menu = more.findChild(QMenu)
    assert [action.text() for action in menu.actions()] == [
        "인스턴스 ID 복사",
        "Private IP 복사",
        "태그 보기",
    ]
    menu.actions()[0].trigger()
    menu.actions()[1].trigger()
    assert copied == [service.targets[0].instance_id, "10.0.0.10"]
    menu.actions()[2].trigger()
    app.processEvents()
    dialog = page.findChild(QDialog, "ec2_tags_dialog")
    assert dialog.isVisible() and not dialog.isModal()
    table = dialog.findChild(QTableWidget)
    assert table.editTriggers() == QTableWidget.EditTrigger.NoEditTriggers
    assert table.item(0, 0).text() == "Environment"
    assert table.item(0, 1).text() == "test"
    dialog.close()
    page.close()


def test_ec2_stale_inventory_result_is_ignored_after_profile_switch() -> None:
    _app()
    service = FakeEc2()
    runner = QueuedRunner()
    page = Ec2Page(service, runner)  # type: ignore[arg-type]
    page.set_profile(1)
    page.set_profile(2)
    runner.pending[1][1]([service.targets[1]])
    runner.pending[0][1]([service.targets[0]])
    assert page.table.item(0, 1).text() == "worker"


def test_ec2_connection_time_uses_calendar_day_and_blank_history() -> None:
    from datetime import datetime, timedelta

    from aws_connect.presentation.gui.view_models import ec2_connection_time

    now = datetime.now().astimezone().replace(hour=10, minute=24)
    assert ec2_connection_time(None, now=now) == "-"
    assert ec2_connection_time(now, now=now) == now.strftime("%Y-%m-%d %H:%M")
    assert ec2_connection_time(now - timedelta(days=1), now=now) == (
        now - timedelta(days=1)
    ).strftime("%Y-%m-%d %H:%M")
    assert ec2_connection_time(now - timedelta(days=2), now=now) == (
        now - timedelta(days=2)
    ).strftime("%Y-%m-%d %H:%M")


def test_ec2_start_keeps_filtered_row_until_running_and_ssm_ready():
    from dataclasses import replace

    _app()
    service = FakeEc2()
    target = replace(
        service.targets[0], instance_state="stopped", ssm_ping_status="Offline", favorite=True
    )
    service.targets = [target]
    page = Ec2Page(service, ImmediateRunner())
    page.set_profile(1)
    page.status.setCurrentIndex(page.status.findData("stopped"))
    page.filter.setText("web-dev")
    page.favorites_only.setChecked(True)
    page.run_target_action(target)
    assert page._starting_targets[target.instance_id].instance_state == "pending"
    assert page.table.rowCount() == 1
    service.targets = []  # EC2 eventual consistency must not remove the initiated row.
    page._refresh_starting_instances()
    assert page.table.rowCount() == 1
    service.targets = [replace(target, instance_state="running")]
    page._refresh_starting_instances()
    assert page.table.rowCount() == 1 and page._instance_timer.isActive()
    service.targets = [replace(target, instance_state="running", ssm_ping_status="Online")]
    page._refresh_starting_instances()
    assert page.table.rowCount() == 1 and not page._instance_timer.isActive()
    assert page._target_by_id[target.instance_id].ssm_ready
    assert page.status.currentData() == "stopped"
    assert page.filter.text() == "web-dev" and page.favorites_only.isChecked()
    page.set_profile(2)
    assert not page._starting_targets and not page._pending_until
    page.close()


def test_ec2_start_completion_cannot_leak_to_another_profile():
    from dataclasses import replace

    _app()
    service, runner = FakeEc2(), QueuedRunner()
    page = Ec2Page(service, runner)
    page.set_profile(1)
    target = replace(service.targets[0], instance_state="stopped")
    page._run_power_action(target, "start")
    callback = runner.pending[-1][1]
    page.set_profile(2)
    callback(object())
    assert not page._starting_targets and not page._instance_timer.isActive()
    page.close()


def test_rds_duration_default_restore_dirty_expiry_and_reconnect() -> None:
    _app()
    saved = FakeSavedSessions()
    saved.item = replace(saved.item, session_duration_hours=24)
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,
        tunnels,
        FakeEc2(),
        ImmediateRunner(),
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        discard_confirmation=lambda _parent: False,
    )
    page.set_profile(1)
    assert [page.session_duration.itemData(i) for i in range(page.session_duration.count())] == [
        1,
        8,
        12,
        24,
    ]
    assert page.session_duration.currentData() == 12
    page.session_list.setCurrentRow(0)
    assert page.session_duration.currentData() == 24
    assert not page._is_editor_dirty()
    page.session_duration.setCurrentIndex(page.session_duration.findData(1))
    assert page._is_editor_dirty()
    page.new_session()
    assert page._selected_id == 3  # Declined discard of duration edit.
    page.toggle_connection()
    assert tunnels.active[0].tunnel.session_duration_hours == 1
    assert not page.session_duration.isEnabled()
    notices, errors, projections = [], [], []
    page.notice_raised.connect(notices.append)
    page.error_raised.connect(errors.append)
    page.tunnels_changed.connect(projections.append)
    ended = replace(
        tunnels.active[0],
        handle=replace(
            tunnels.active[0].handle,
            state=OperationState.CANCELLED,
            end_reason=SessionEndReason.MAX_DURATION,
        ),
    )
    tunnels.active = [ended]
    page.refresh_active()
    assert page.tunnel_state.text() == "세션 유지 시간 만료로 종료됨"
    assert page.session_duration.isEnabled()
    assert notices == ["개발 DB: 세션 유지 시간 만료로 종료됨"]
    assert errors == []
    assert projections[-1] == []
    assert page.active_list.count() == 0
    tunnels.active = []
    page.refresh_active()
    assert page.tunnel_state.text() == "세션 유지 시간 만료로 종료됨"
    assert len(notices) == 1
    page.toggle_connection()
    assert page._selected_id not in page._expired_tunnels
    assert not page.session_duration.isEnabled()
    page.stop_selected()
    page.new_session(confirm_discard=False)
    assert page.session_duration.currentData() == 12
    page.close()


def test_rds_discards_stale_sessions_endpoints_and_relays_after_profile_switch() -> None:
    _app()
    saved, runner, targets = FakeSavedSessions(), QueuedRunner(), FakeEc2().targets
    sessions, ec2, endpoints = Mock(), Mock(), Mock()
    sessions.list.side_effect = lambda profile: [
        replace(saved.item, profile_id=profile, name="운영 DB" if profile == 2 else "개발 DB")
    ]
    ec2.list_targets.side_effect = lambda profile: [targets[profile - 1]]
    endpoints.list.side_effect = lambda profile: [
        RdsEndpoint(str(profile), f"{profile}.invalid", 5432, "postgres")
    ]
    page = RdsPage(
        sessions,
        FakeTunnels(saved),
        ec2,
        runner,
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
        endpoints=endpoints,
    )
    page.set_profile(1)
    previous = runner.pending.copy()
    runner.pending.clear()
    page.set_profile(2)
    current = runner.pending.copy()
    for operation, loaded, _ in current + previous:
        loaded(operation())

    assert page._saved[saved.item.require_id()].name == "운영 DB"
    assert page.relay.currentData() == targets[1].instance_id
    assert page.host_catalog.itemData(0).host == "2.invalid"


def test_rds_poll_keeps_other_profile_tunnels_expiring_and_serializes_refresh() -> None:
    _app()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,
        tunnels,
        FakeEc2(),
        ImmediateRunner(),
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.toggle_connection()
    page.set_profile(2)
    assert page._poll_timer.isActive()
    assert not page._active
    queued = QueuedRunner()
    page._runner = queued
    page.refresh_active()
    page.refresh_active()
    assert len(queued.pending) == 1
    page._runner = ImmediateRunner()
    page._poll_pending = False
    ended = replace(
        tunnels.active[0],
        handle=replace(
            tunnels.active[0].handle,
            state=OperationState.CANCELLED,
            end_reason=SessionEndReason.MAX_DURATION,
        ),
    )
    tunnels.active = [ended]
    page.refresh_active()
    assert not page._poll_timer.isActive()
    assert saved.item.require_id() in page._expired_tunnels
    page.close()


def test_rds_other_profile_cleanup_failure_still_surfaces() -> None:
    _app()
    saved = FakeSavedSessions()
    tunnels = FakeTunnels(saved)
    page = RdsPage(
        saved,
        tunnels,
        FakeEc2(),
        ImmediateRunner(),
        lambda _parent, _arn: None,
        lambda _parent, _id: True,
    )
    page.set_profile(1)
    page.session_list.setCurrentRow(0)
    page.toggle_connection()
    page.set_profile(2)
    errors = []
    page.error_raised.connect(errors.append)
    failure = ConfigurationError("session.end.failed", "cleanup failed")
    tunnels.active = [
        replace(
            tunnels.active[0],
            error=failure,
            handle=replace(
                tunnels.active[0].handle,
                state=OperationState.FAILED,
            ),
        )
    ]
    page.refresh_active()
    assert errors == [failure]
    assert not page._poll_timer.isActive()
    page.close()
