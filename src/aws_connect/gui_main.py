"""aws-ssm-kit graphical entry point."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from hashlib import sha256
from os.path import normcase

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from aws_connect import APPLICATION_NAME
from aws_connect.bootstrap import (
    build_app_update_service,
    build_application_services,
    user_data_directory,
)
from aws_connect.presentation.gui.icons import gui_icon
from aws_connect.presentation.gui.typography import configure_gui_typography
from aws_connect.presentation.gui.window import MainWindow


class GuiInstanceError(RuntimeError):
    """The GUI could not acquire or activate its running instance."""


@contextmanager
def _single_instance() -> Iterator[QLocalServer | None]:
    try:
        data_directory = user_data_directory().resolve()
        data_directory.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError) as error:
        raise GuiInstanceError(
            "프로그램 실행 상태를 확인할 데이터 폴더를 열 수 없습니다."
        ) from error

    lock = QLockFile(str(data_directory / "gui.lock"))
    lock.setStaleLockTime(0)
    user_key = sha256(normcase(str(data_directory)).encode()).hexdigest()[:24]
    server_name = f"aws-connect-gui-{user_key}"
    # Windows allows multiple listeners on the same named pipe. Hold a separate lock.
    if not lock.tryLock(500):
        if lock.error() != QLockFile.LockError.LockFailedError:
            raise GuiInstanceError("프로그램 실행 상태를 확인할 수 없습니다.")
        client = QLocalSocket()
        client.connectToServer(server_name)
        if not client.waitForConnected(500):
            raise GuiInstanceError("이미 실행 중인 프로그램의 창을 열 수 없습니다.")
        client.disconnectFromServer()
        yield None
        return

    server = QLocalServer()
    try:
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        QLocalServer.removeServer(server_name)
        if not server.listen(server_name):
            raise GuiInstanceError("프로그램을 한 번만 실행하기 위한 연결을 열 수 없습니다.")
        yield server
    finally:
        server.close()
        lock.unlock()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the GUI shell backed by the shared Application Services."""

    app = QApplication(list(argv) if argv is not None else [])
    app.setApplicationName(APPLICATION_NAME)
    app.setApplicationDisplayName(APPLICATION_NAME)
    app.setWindowIcon(gui_icon("logo.ico"))
    try:
        with _single_instance() as server:
            return 0 if server is None else _run_gui(app, server)
    except GuiInstanceError as error:
        QMessageBox.critical(None, APPLICATION_NAME, str(error))
        return 1


def _run_gui(app: QApplication, server: QLocalServer) -> int:
    app.setQuitOnLastWindowClosed(False)
    configure_gui_typography(app)
    services = build_application_services()
    connection_lifecycle = services.connection_lifecycle
    if connection_lifecycle is None:
        raise RuntimeError("Profile connection lifecycle service is not configured")
    window = MainWindow(
        services.profiles,
        services.authentication,
        services.operations,
        services.ec2,
        services.tunnel_sessions,
        services.rds_tunnels,
        services.secrets,
        services.s3_locations,
        services.s3,
        services.settings,
        services.activity_logs,
        services.diagnostic_logs,
        services.rds_endpoints,
        authenticated_operations=services.authenticated_operations,
        dashboard=services.dashboard,
        s3_drives=services.s3_drives,
        winfsp_runtime=services.winfsp_runtime,
        connection_lifecycle=connection_lifecycle,
        app_updates=build_app_update_service(),
    )

    def activate_existing_window() -> None:
        connection = server.nextPendingConnection()
        if connection is not None:
            connection.disconnectFromServer()
            connection.deleteLater()
            window.show_main_window()

    server.newConnection.connect(activate_existing_window)
    window.shutdown_finished.connect(app.quit)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
