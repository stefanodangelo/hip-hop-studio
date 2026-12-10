import pytest

from hiphop_studio.config import Settings, parse_dotenv
from hiphop_studio.jobs import JobSpec, JobType, bar_seconds


def test_bar_seconds():
    assert bar_seconds(120) == pytest.approx(2.0)
    assert bar_seconds(140) == pytest.approx(240 / 140)


def test_dotenv_and_env_override(tmp_path):
    f = tmp_path / ".env"
    f.write_text('# c\nHHS_COMFY_PORT=9000\nHHS_ACESTEP_COMMAND="cmd /c start_api_server.bat"\n')
    s = Settings.from_env({}, dotenv=f)
    assert s.comfy_port == 9000
    assert s.acestep_command == ("cmd", "/c", "start_api_server.bat")
    assert Settings.from_env({"HHS_COMFY_PORT": "9100"}, dotenv=f).comfy_port == 9100
    assert parse_dotenv("A=1\nB = 'x y'") == {"A": "1", "B": "x y"}


def test_defaults_without_env(tmp_path):
    s = Settings.from_env({}, dotenv=tmp_path / "missing.env")
    assert s.comfy_url == "http://127.0.0.1:8188"
    assert s.acestep_url == "http://127.0.0.1:8001"


SRC = __file__  # any existing file works as a source for validation


@pytest.mark.parametrize(
    "kwargs,msg",
    [
        ({"type": JobType.LEGO, "track": "drums", "source_audio": SRC}, "base"),
        ({"type": JobType.REPAINT}, "source_audio"),
        ({"type": JobType.GENERATE, "duration_s": 5}, "duration"),
        ({"type": JobType.REPAINT, "source_audio": SRC, "start_s": 5, "end_s": 2}, "start"),
        ({"type": JobType.LEGO, "model": "base", "source_audio": SRC}, "track"),
        ({"type": JobType.COMPLETE, "model": "base", "source_audio": SRC}, "at least one track"),
        ({"type": JobType.COVER, "source_audio": SRC, "strength": 2}, "strength"),
    ],
)
def test_validation(kwargs, msg):
    with pytest.raises(ValueError, match=msg):
        JobSpec(**kwargs).validate()


def test_valid_specs():
    JobSpec(JobType.GENERATE, duration_s=30).validate()
    JobSpec(JobType.REPAINT, source_audio=SRC, start_s=4, end_s=-1).validate()
