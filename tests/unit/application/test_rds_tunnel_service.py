from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call

import pytest

from aws_connect.application.authenticated_operation import AuthenticatedOperationCoordinator
from aws_connect.application.operations import (
    CancellationToken,
    MfaChallenge,
    OperationCancelled,
    OperationContext,
    OperationResult,
    OperationState,
)
from aws_connect.application.ports import PendingRdsCleanup, PluginDiagnostic, StartedSsmSession
from aws_connect.application.rds_tunnel_operation import RdsTunnelOperationCoordinator
from aws_connect.application.rds_tunnel_service import (
    PORT_FORWARD_DOCUMENT,
    RdsTunnelService,
    SaveTunnelSessionRequest,
    StartTunnelRequest,
    TunnelConnectionResult,
    TunnelSessionService,
    _ManagedTunnel,
)
from aws_connect.application.ssm_session import (
    ManagedSsmSession,
    ManagedSsmSessionRunner,
    SessionEndReason,
    SsmRunResult,
)
from aws_connect.domain.aws_profile import AwsProfile, PlainCredentials
from aws_connect.domain.errors import (
    ConfigurationError,
    CredentialValidationError,
    PluginExecutionError,
    PortAlreadyInUseError,
    TargetNotConnectedError,
)
from aws_connect.domain.tunnel_session import TargetMode, TunnelSession


def profile() -> AwsProfile:
    return AwsProfile(
        7,
        "dev",
        "ap-northeast-2",
        "123456789012",
        "developer",
        "arn:aws:iam::123456789012:mfa/developer",
        b"a",
        b"b",
    )


def tunnel(mode: TargetMode = TargetMode.FIXED) -> TunnelSession:
    return TunnelSession(
        4,
        7,
        "dev-db",
        "db.example.internal",
        3306,
        13306,
        mode,
        "i-0123456789abcdef0" if mode is TargetMode.FIXED else None,
    )


def pending(session_id: str) -> PendingRdsCleanup:
    owner = profile()
    return PendingRdsCleanup(
        owner.require_id(), owner.account_id, owner.user_id, owner.region, session_id
    )


def build_tunnel_service(*, port_available: bool = True, mode=TargetMode.FIXED):
    profiles = Mock()
    profiles.resolve.return_value = profile()
    sessions = Mock()
    credentials = PlainCredentials("ACCESSKEYTEST0001", "test-secret-value-long", "token")
    sessions.require_credentials.return_value = credentials
    saved = Mock()
    saved.show.return_value = tunnel(mode)
    store = Mock()
    managed = Mock()
    managed.list_online.return_value = [
        Mock(instance_id="i-0123456789abcdef0", ping_status="Online")
    ]
    runner = Mock()
    runner.run.return_value = SsmRunResult("session-test", 0)
    ports = Mock()
    ports.is_available.return_value = port_available
    clock = Mock()
    clock.now.return_value = datetime(2026, 9, 10, tzinfo=UTC)
    service = RdsTunnelService(profiles, sessions, saved, store, managed, runner, ports, clock)
    return service, sessions, store, managed, runner


def test_session_service_crud_resolves_profile_and_preserves_domain() -> None:
    profiles = Mock()
    profiles.resolve.return_value = profile()
    store = Mock()
    service = TunnelSessionService(profiles, store)
    request = SaveTunnelSessionRequest(
        "dev", "db", "db.example.internal", 5432, 15432, TargetMode.SELECT
    )
    store.create_tunnel.side_effect = lambda value: value

    created = service.create(request)

    assert created.profile_id == 7 and created.target_mode is TargetMode.SELECT
    store.list_tunnels.return_value = [created]
    assert service.list("dev") == [created]


def test_duration_create_update_omit_rename_and_clone() -> None:
    profiles, store = Mock(), Mock()
    profiles.resolve.return_value = profile()
    service = TunnelSessionService(profiles, store)
    store.create_tunnel.side_effect = lambda value: replace(value, id=4)
    store.update_tunnel.side_effect = lambda value: value
    request = SaveTunnelSessionRequest("dev", "db", "db.internal", 5432, 15432, TargetMode.SELECT)
    assert service.create(request).session_duration_hours == 12
    source = service.create(replace(request, session_duration_hours=8))
    store.get_tunnel.return_value = source
    assert service.update(replace(request, tunnel_id=4)).session_duration_hours == 8
    assert (
        service.update(
            replace(request, tunnel_id=4, session_duration_hours=24)
        ).session_duration_hours
        == 24
    )
    assert service.rename(4, "renamed", "dev").session_duration_hours == 8
    assert service.clone(4, "copy", "dev").session_duration_hours == 8


def duration_service() -> tuple[RdsTunnelService, Mock, Mock]:
    service, _sessions, _store, gateway, _runner = build_tunnel_service()
    gateway.start_session.return_value = StartedSsmSession(
        "ssm-test", "wss://test.invalid", "token"
    )
    plugin = Mock()
    plugin.diagnose.return_value = PluginDiagnostic(
        Path("plugin.exe"), True, "1.2.707.0", True, True
    )
    process = plugin.launch.return_value
    process.pid = 9001
    process.poll.return_value = None
    process.wait.return_value = -15
    service._managed_runner = ManagedSsmSessionRunner(gateway, plugin)
    service._activity_logs = Mock()
    service._saved.show.return_value = replace(tunnel(), session_duration_hours=1)
    return service, gateway, process


@pytest.mark.parametrize("failure_stage", ["journal", "touch", "reload", "success_log"])
def test_managed_start_rolls_back_after_post_launch_failure(failure_stage: str) -> None:
    service, gateway, process = duration_service()
    journal = Mock()
    service._pending_cleanup = journal
    failure = ConfigurationError("rds.test.persistence", "test write failure")
    if failure_stage == "journal":
        journal.remember_rds_cleanup.side_effect = failure
    elif failure_stage == "touch":
        service._store.touch_tunnel.side_effect = failure
    elif failure_stage == "reload":
        service._saved.show.side_effect = [tunnel(), failure]
    else:

        def record(**fields: object) -> None:
            if fields["message_code"] == "rds.start.completed":
                raise failure

        service._activity_logs.record.side_effect = record

    with pytest.raises(ConfigurationError) as error:
        service.start_managed(StartTunnelRequest(4, 7))

    assert error.value is failure
    process.terminate.assert_called_once()
    process.wait.assert_called_once_with(timeout=5)
    gateway.end_session.assert_called_once()
    journal.remember_rds_cleanup.assert_called_once_with(pending("ssm-test"))
    if failure_stage == "journal":
        journal.clear_rds_cleanup.assert_not_called()
    else:
        journal.clear_rds_cleanup.assert_called_once_with(pending("ssm-test"))
    assert service.active_tunnels() == []


def test_managed_start_rolls_back_locally_and_retains_unconfirmed_remote_cleanup() -> None:
    service, gateway, process = duration_service()
    journal = Mock()
    service._pending_cleanup = journal
    failure = ConfigurationError("rds.test.persistence", "test write failure")
    service._store.touch_tunnel.side_effect = failure
    gateway.end_session.side_effect = PluginExecutionError(
        "aws.end_session.failed", "termination could not be confirmed"
    )

    with pytest.raises(PluginExecutionError, match="rds.tunnel.start.cleanup_failed") as error:
        service.start_managed(StartTunnelRequest(4, 7))

    assert error.value.__cause__ is failure
    process.terminate.assert_called_once()
    process.wait.assert_called_once_with(timeout=5)
    gateway.end_session.assert_called_once()
    journal.remember_rds_cleanup.assert_called_once_with(pending("ssm-test"))
    journal.clear_rds_cleanup.assert_not_called()
    assert service.active_tunnels() == []


def test_expiry_boundary_reconnect_and_once_only_cleanup() -> None:
    service, gateway, process = duration_service()
    started_at = service._clock.now.return_value
    first = service.start_managed(StartTunnelRequest(4, 7))
    service._clock.now.return_value = started_at + timedelta(hours=1, microseconds=-1)
    assert service.active_tunnels()[0].handle.state is OperationState.RUNNING
    service._clock.now.return_value = started_at + timedelta(hours=1)
    ended = service.active_tunnels()[0]
    assert ended.handle.end_reason is SessionEndReason.MAX_DURATION
    assert ended.error is None
    assert service.active_tunnels() == []
    assert service.stop_all() == []
    process.terminate.assert_called_once()
    gateway.end_session.assert_called_once()
    stops = [
        entry.kwargs
        for entry in service._activity_logs.record.call_args_list
        if entry.kwargs.get("message_code") == "rds.stop.completed"
    ]
    assert len(stops) == 1
    assert '"reason": "max_duration"' in stops[0]["metadata_json"]
    second = service.start_managed(StartTunnelRequest(4, 7))
    assert second.handle.operation_id != first.handle.operation_id
    assert service.active_tunnels()[0].handle.state is OperationState.RUNNING
    service._clock.now.return_value = started_at + timedelta(days=1)
    assert service.active_tunnels()[0].handle.end_reason is SessionEndReason.MAX_DURATION
    assert gateway.end_session.call_count == 2


@pytest.mark.parametrize("boundary", ["terminate", "end"])
def test_expiration_retains_typed_cleanup_failure(boundary: str) -> None:
    service, gateway, process = duration_service()
    service.start_managed(StartTunnelRequest(4, 7))
    service._clock.now.return_value += timedelta(hours=1)
    if boundary == "terminate":
        process.terminate.side_effect = OSError("failure")
    else:
        gateway.end_session.side_effect = OSError("failure")
    ended = service.active_tunnels()[0]
    assert ended.handle.state is OperationState.FAILED
    assert ended.error.message_code == (
        "plugin.stop.failed" if boundary == "terminate" else "session.end.failed"
    )
    assert service.active_tunnels() == []
    gateway.end_session.assert_called_once()


@pytest.mark.parametrize("winner", ["expiry", "manual", "shutdown"])
def test_expiry_manual_shutdown_race_has_one_cleanup_owner(winner: str) -> None:
    service, gateway, process = duration_service()
    started = service.start_managed(StartTunnelRequest(4, 7))
    operation_id = started.handle.operation_id
    service._clock.now.return_value += timedelta(hours=1)
    entered, release = Event(), Event()

    def terminate() -> None:
        entered.set()
        assert release.wait(5)

    process.terminate.side_effect = terminate
    actions = {
        "expiry": service.active_tunnels,
        "manual": lambda: service.stop(operation_id),
        "shutdown": service.stop_all,
    }
    with ThreadPoolExecutor(max_workers=3) as executor:
        first = executor.submit(actions[winner])
        assert entered.wait(5)
        others = [executor.submit(action) for name, action in actions.items() if name != winner]
        release.set()
        first.result(timeout=5)
        for future in others:
            try:
                future.result(timeout=5)
            except ConfigurationError as error:
                # Explicit stop after another owner completed has no active operation.
                assert error.message_code == "rds.tunnel.operation.not_found"
    process.terminate.assert_called_once()
    gateway.end_session.assert_called_once()
    assert service._managed == {}


def test_foreground_duration_reason_and_history_use_configured_value() -> None:
    service, _sessions, _store, _gateway, runner = build_tunnel_service()
    service._activity_logs = Mock()
    service._saved.show.return_value = replace(tunnel(), session_duration_hours=8)
    runner.run.return_value = SsmRunResult("ssm-test", 0, SessionEndReason.MAX_DURATION)
    result = service.start(StartTunnelRequest(4, 7))
    assert runner.run.call_args.kwargs["timeout_seconds"] == 8 * 3600
    assert result.handle.end_reason is SessionEndReason.MAX_DURATION
    assert result.handle.state is OperationState.SUCCEEDED
    records = service._activity_logs.record.call_args_list
    assert any(item.kwargs.get("metadata_json") == '{"reason": "max_duration"}' for item in records)


def test_session_clone_reuses_create_with_independent_identity_and_usage_history() -> None:
    profiles = Mock()
    profiles.resolve.return_value = profile()
    store = Mock()
    service = TunnelSessionService(profiles, store)
    created_at = datetime(2026, 9, 9, tzinfo=UTC)
    source = replace(
        tunnel(),
        created_at=created_at,
        updated_at=created_at + timedelta(minutes=1),
        last_used_at=created_at + timedelta(minutes=2),
    )
    store.get_tunnel.return_value = source
    clone_time = created_at + timedelta(days=1)
    store.create_tunnel.side_effect = lambda value: replace(
        value, id=9, created_at=clone_time, updated_at=clone_time
    )

    cloned = service.clone(source.require_id(), "dev-db-copy", "dev")

    candidate = store.create_tunnel.call_args.args[0]
    assert candidate.id is None
    assert candidate.name == "dev-db-copy"
    assert candidate.profile_id == source.profile_id
    assert candidate.host == source.host
    assert candidate.remote_port == source.remote_port
    assert candidate.local_port == source.local_port
    assert candidate.target_mode is source.target_mode
    assert candidate.target_instance_id == source.target_instance_id
    assert candidate.created_at is None and candidate.updated_at is None
    assert candidate.last_used_at is None
    assert cloned.id == 9 and cloned.id != source.id
    assert cloned.last_used_at is None
    assert source.last_used_at == created_at + timedelta(minutes=2)


def test_port_collision_prevents_credentials_aws_and_plugin() -> None:
    service, sessions, store, managed, runner = build_tunnel_service(port_available=False)
    with pytest.raises(PortAlreadyInUseError, match="rds.tunnel.local_port_in_use"):
        service.start(StartTunnelRequest("dev-db", "dev"))
    sessions.require_credentials.assert_not_called()
    managed.list_online.assert_not_called()
    runner.run.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "selected", "target"),
    [
        (TargetMode.FIXED, None, "i-0123456789abcdef0"),
        (TargetMode.SELECT, "i-0123456789abcdef0", "i-0123456789abcdef0"),
    ],
)
def test_fixed_and_selected_target_start_native_parameters(mode, selected, target) -> None:
    service, sessions, store, managed, runner = build_tunnel_service(mode=mode)
    result = service.start(StartTunnelRequest("dev-db", "dev", selected))

    parameters = {
        "host": ["db.example.internal"],
        "portNumber": ["3306"],
        "localPortNumber": ["13306"],
    }
    runner.run.assert_called_once_with(
        sessions.require_credentials.return_value,
        "ap-northeast-2",
        target,
        document_name=PORT_FORWARD_DOCUMENT,
        parameters=parameters,
        context=runner.run.call_args.kwargs["context"],
        timeout_seconds=43200,
    )
    assert result.handle.state is OperationState.SUCCEEDED
    assert result.target_instance_id == target
    store.touch_tunnel.assert_called_once()


def test_offline_relay_is_rejected_before_start_session() -> None:
    service, sessions, store, managed, runner = build_tunnel_service()
    managed.list_online.return_value = []
    with pytest.raises(TargetNotConnectedError, match="rds.tunnel.target_not_online"):
        service.start(StartTunnelRequest("dev-db", "dev"))
    runner.run.assert_not_called()
    store.touch_tunnel.assert_not_called()


def test_mfa_resume_executes_original_tunnel_once_and_cannot_repeat() -> None:
    tunnel_service = Mock()
    tunnel_service.start.side_effect = [
        CredentialValidationError("auth.mfa_required", "test"),
        Mock(),
    ]
    refreshes = Mock()
    now = datetime(2026, 9, 10, tzinfo=UTC)
    refreshes.start_refresh.return_value = OperationResult(
        "op-1",
        OperationState.MFA_REQUIRED,
        challenge=MfaChallenge("op-1", 1, "arn:aws:iam::123456789012:mfa/developer", now),
    )
    refreshes.resume.return_value = OperationResult("op-1", OperationState.SUCCEEDED, value=Mock())
    clock = Mock()
    clock.now.return_value = now - timedelta(minutes=1)
    auth = AuthenticatedOperationCoordinator(refreshes, clock)
    coordinator = RdsTunnelOperationCoordinator(tunnel_service, auth)
    request = StartTunnelRequest("dev-db", "dev")

    started = coordinator.start(request)
    resumed = coordinator.resume(started.operation_id, "123456")
    repeated = coordinator.resume(started.operation_id, "123456")

    assert started.state is OperationState.MFA_REQUIRED
    assert resumed.state is OperationState.SUCCEEDED
    assert repeated.state is OperationState.FAILED
    assert tunnel_service.start.call_count == 2


@pytest.mark.parametrize("managed", [False, True])
def test_foreground_and_managed_coordinator_results_are_never_nested(managed: bool) -> None:
    tunnel_service = Mock()
    expected = Mock(spec=TunnelConnectionResult)
    tunnel_service.start.return_value = expected
    tunnel_service.start_managed.return_value = expected
    authentication = Mock()

    def start_long(_selector, action, context):
        return OperationResult(
            context.operation_id,
            OperationState.SUCCEEDED,
            value=action(context),
        )

    authentication.start_long.side_effect = start_long
    coordinator = RdsTunnelOperationCoordinator(tunnel_service, authentication)
    request = StartTunnelRequest("dev-db", "dev")

    result = coordinator.start_managed_operation(request) if managed else coordinator.start(request)

    assert result.value is expected
    assert not isinstance(result.value, OperationResult)
    called = tunnel_service.start_managed if managed else tunnel_service.start
    assert called.call_args.kwargs["context"].operation_id == result.operation_id


def test_gui_managed_tunnel_reports_running_and_stops_owned_process() -> None:
    profiles = Mock()
    profiles.resolve.return_value = profile()
    sessions = Mock()
    credentials = PlainCredentials("ACCESSKEYTEST0001", "test-secret-value-long", "token")
    sessions.require_credentials.return_value = credentials
    saved = Mock()
    saved.show.return_value = tunnel()
    store = Mock()
    managed_instances = Mock()
    managed_instances.list_online.return_value = [
        Mock(instance_id="i-0123456789abcdef0", ping_status="Online")
    ]
    foreground = Mock()
    managed = Mock()
    managed.start.return_value = ManagedSsmSession(
        "operation-rds", 8100, "session-rds", OperationState.RUNNING
    )
    managed.status.return_value = managed.start.return_value
    managed.stop.return_value = ManagedSsmSession(
        "operation-rds", 8100, "session-rds", OperationState.CANCELLED, 0
    )
    ports = Mock()
    ports.is_available.return_value = True
    clock = Mock()
    clock.now.return_value = datetime(2026, 9, 10, tzinfo=UTC)
    service = RdsTunnelService(
        profiles,
        sessions,
        saved,
        store,
        managed_instances,
        foreground,
        ports,
        clock,
        managed,
    )

    started = service.start_managed(StartTunnelRequest("dev-db", "dev"))
    active = service.active_tunnels()
    stopped = service.stop_all()

    assert started.handle.state is OperationState.RUNNING
    assert started.handle.operation_id == "operation-rds"
    assert started.handle.process_id == 8100
    assert active[0].handle.state is OperationState.RUNNING
    assert stopped[0].state is OperationState.CANCELLED
    managed.stop.assert_called_once_with("operation-rds")
    store.touch_tunnel.assert_called_once()


def test_stop_all_attempts_every_gui_owned_tunnel_before_reporting_failure() -> None:
    service, _sessions, _store, _managed_instances, _runner = build_tunnel_service()
    service._managed_runner = Mock()
    service._managed = {
        "operation-one": _ManagedTunnel(
            tunnel(),
            "i-0123456789abcdef0",
            1,
            pending("ssm-one"),
            datetime(2026, 9, 11, tzinfo=UTC),
        ),
        "operation-two": _ManagedTunnel(
            tunnel(),
            "i-0123456789abcdef0",
            2,
            pending("ssm-two"),
            datetime(2026, 9, 11, tzinfo=UTC),
        ),
    }
    failure = PluginExecutionError("plugin.stop.failed", "test cleanup failure")
    service.stop = Mock(  # type: ignore[method-assign]
        side_effect=[
            failure,
            Mock(),
        ]
    )

    with pytest.raises(PluginExecutionError) as raised:
        service.stop_all()

    assert raised.value is failure
    assert service.stop.call_args_list == [  # type: ignore[attr-defined]
        call("operation-one", verify_port=True),
        call("operation-two", verify_port=True),
    ]


def test_unconfirmed_rds_cleanup_is_retried_with_original_profile_and_region() -> None:
    service, sessions, _store, gateway, _runner = build_tunnel_service()
    cleanup = Mock()
    cleanup.list_pending_rds_cleanup.return_value = [pending("ssm-rds")]
    sessions.credentials.return_value = sessions.require_credentials.return_value
    service._pending_cleanup = cleanup
    service._managed_runner = Mock()
    entry = pending("ssm-rds")
    service._managed = {
        "operation-rds": _ManagedTunnel(
            tunnel(), "i-0123456789abcdef0", 5, entry, datetime(2026, 9, 11, tzinfo=UTC)
        )
    }
    service._managed_runner.stop.return_value = ManagedSsmSession(
        "operation-rds",
        5,
        "ssm-rds",
        OperationState.FAILED,
        0,
        PluginExecutionError("session.end.failed", "timeout"),
    )
    service.recover_pending_cleanup()
    gateway.end_session.assert_not_called()
    with pytest.raises(PluginExecutionError, match="session.end.failed"):
        service.stop_all()
    cleanup.clear_rds_cleanup.assert_not_called()

    service.recover_pending_cleanup()

    gateway.end_session.assert_called_once_with(
        sessions.credentials.return_value, entry.region, entry.session_id
    )
    cleanup.clear_rds_cleanup.assert_called_once_with(entry)


def test_terminal_tunnel_failure_is_returned_once_then_metadata_is_released() -> None:
    service, _sessions, _store, _managed_instances, _runner = build_tunnel_service()
    failure = PluginExecutionError("plugin.exit.nonzero", "exit 8")
    service._managed_runner = Mock()
    service._managed_runner.status.return_value = ManagedSsmSession(
        "operation-rds", 5, "ssm-rds", OperationState.FAILED, 8, failure
    )
    service._managed = {
        "operation-rds": _ManagedTunnel(
            tunnel(),
            "i-0123456789abcdef0",
            5,
            pending("ssm-rds"),
            datetime(2026, 9, 11, tzinfo=UTC),
        )
    }

    terminal = service.active_tunnels(7)

    assert terminal[0].handle.state is OperationState.FAILED
    assert terminal[0].error is failure
    assert service.active_tunnels(7) == []


def test_tunnel_status_exception_becomes_one_terminal_result_and_releases_metadata() -> None:
    service, _sessions, _store, _managed_instances, _runner = build_tunnel_service()
    failure = PluginExecutionError("plugin.status.failed", "test")
    service._managed_runner = Mock()
    service._managed_runner.status.side_effect = failure
    service._managed = {
        "operation-rds": _ManagedTunnel(
            tunnel(),
            "i-0123456789abcdef0",
            5,
            pending("ssm-rds"),
            datetime(2026, 9, 11, tzinfo=UTC),
        )
    }

    terminal = service.active_tunnels(7)

    assert terminal[0].error is failure
    assert terminal[0].handle.state is OperationState.FAILED
    assert service.active_tunnels(7) == []


def test_cancelled_managed_start_stops_before_port_credentials_or_aws_checks() -> None:
    service, sessions, _store, managed_instances, _runner = build_tunnel_service()
    service._managed_runner = Mock()
    cancellation = CancellationToken()
    cancellation.cancel()

    with pytest.raises(OperationCancelled):
        service.start_managed(
            StartTunnelRequest("dev-db", "dev"),
            context=OperationContext(cancellation=cancellation),
        )

    service._ports.is_available.assert_not_called()
    sessions.require_credentials.assert_not_called()
    managed_instances.list_online.assert_not_called()
    service._managed_runner.start.assert_not_called()


def test_managed_tunnel_handle_and_progress_share_one_operation_context() -> None:
    service, _sessions, _store, _managed_instances, _runner = build_tunnel_service()
    managed_runner = Mock()
    events = []
    context = OperationContext(operation_id="rds-shared-operation", progress=events.append)

    def start(*_args, **kwargs):
        current = kwargs["context"]
        return ManagedSsmSession(current.operation_id, 8100, "session-rds", OperationState.RUNNING)

    managed_runner.start.side_effect = start
    service._managed_runner = managed_runner

    result = service.start_managed(StartTunnelRequest("dev-db", "dev"), context=context)

    assert result.handle.operation_id == context.operation_id
    assert result.handle.state is OperationState.RUNNING
    assert managed_runner.start.call_args.kwargs["context"] is context
    assert [(event.operation_id, event.phase) for event in events] == [
        (context.operation_id, "target-validation")
    ]
