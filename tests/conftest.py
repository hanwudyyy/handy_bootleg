import pytest

from bootleg import desktop, settings


@pytest.fixture(autouse=True)
def own_settings(tmp_path_factory, monkeypatch):
    """测试不读写用户自己的设置；默认把工程放在素材旁边。"""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    settings.set_folder("")


@pytest.fixture(autouse=True)
def desktop_calls(monkeypatch):
    """测试时不真的弹通知、开访达，只记下来。"""
    calls = []
    monkeypatch.setattr(desktop, "_open", calls.append)
    monkeypatch.setattr(desktop, "MAC", True)
    monkeypatch.setattr(desktop, "dark", lambda: True)
    return calls
