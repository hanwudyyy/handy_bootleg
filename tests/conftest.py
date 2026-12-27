import pytest

from bootleg import desktop, lang, player, settings


@pytest.fixture(autouse=True)
def own_settings(tmp_path_factory, monkeypatch):
    """测试不读写用户自己的设置；默认把工程放在素材旁边。"""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    settings.set_folder("")


@pytest.fixture(autouse=True)
def chinese(monkeypatch):
    """测试核对的是中文；换过语言的测试不影响后面的。"""
    monkeypatch.setenv("BOOTLEG_LANG", "zh")
    lang.use("zh")


@pytest.fixture(autouse=True)
def desktop_calls(monkeypatch):
    """测试时不真的弹通知、开访达，只记下来。"""
    calls = []
    monkeypatch.setattr(desktop, "_open", calls.append)
    monkeypatch.setattr(desktop, "MAC", True)
    monkeypatch.setattr(desktop, "dark", lambda: True)
    return calls


@pytest.fixture(autouse=True)
def quiet_window(monkeypatch):
    """播放窗口照常打开，但画面和声音不送到屏幕和扬声器。"""
    monkeypatch.setattr(player, "OPTIONS", [*player.OPTIONS, "--vo=null", "--ao=null", "--force-window=no"])
