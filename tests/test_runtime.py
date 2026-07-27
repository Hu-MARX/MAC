from pathlib import Path


def test_process_registration_only_clears_its_own_pid(
        tmp_path, monkeypatch):
    from mac import config, runtime

    pid_path = tmp_path / "mac.pid"
    log_path = tmp_path / "server.log"
    monkeypatch.setattr(config, "PID_PATH", pid_path)
    monkeypatch.setattr(config, "SERVER_LOG_PATH", log_path)
    monkeypatch.setattr(
        config, "SERVER_ERROR_LOG_PATH", tmp_path / "server-error.log")
    monkeypatch.setattr(config, "ensure_dirs",
                        lambda: tmp_path.mkdir(exist_ok=True))

    assert runtime.register_process(1234) == 1234
    assert runtime.read_pid() == 1234
    runtime.clear_process(5678)
    assert pid_path.exists()
    runtime.clear_process(1234)
    assert not pid_path.exists()


def test_runtime_snapshot_bounds_log_tail(tmp_path, monkeypatch):
    from mac import config, runtime

    pid_path = tmp_path / "mac.pid"
    log_path = tmp_path / "server.log"
    log_path.write_text("one\ntwo\nthree\n", encoding="utf-8")
    monkeypatch.setattr(config, "PID_PATH", pid_path)
    monkeypatch.setattr(config, "SERVER_LOG_PATH", log_path)
    monkeypatch.setattr(
        config, "SERVER_ERROR_LOG_PATH", tmp_path / "server-error.log")

    snapshot = runtime.runtime_snapshot(tail=2)

    assert snapshot["pid"] is None
    assert snapshot["running"] is False
    assert snapshot["log"] == "two\nthree"
    assert Path(snapshot["log_path"]) == log_path


def test_windows_invalid_pid_system_error_is_not_running(monkeypatch):
    from mac import runtime

    def invalid_kill(pid, signal):
        raise SystemError("Windows invalid PID")

    monkeypatch.setattr(runtime.os, "kill", invalid_kill)
    assert runtime.process_exists(999999) is False
