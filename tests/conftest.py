import pytest

from bootleg import settings


@pytest.fixture(autouse=True)
def own_settings(tmp_path_factory, monkeypatch):
    """测试不读写用户自己的设置；默认把工程放在素材旁边。"""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    settings.set_folder("")
