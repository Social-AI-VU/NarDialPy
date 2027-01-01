import shutil
import subprocess

import pytest

from nardial.conversation_state import ConversationState
from nardial.private_folder import keep_out_of_git
from nardial.providers.tts.cacher import TTSCacher


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def files_that_git_adds(folder):
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "add", "--all"], cwd=folder, check=True)
    result = subprocess.run(["git", "ls-files"], cwd=folder, check=True, capture_output=True, text=True)
    return result.stdout.splitlines()


@needs_git
def test_git_never_sees_participant_files(tmp_path):
    state = ConversationState(base_dir=str(tmp_path), participant_id="p1")
    state.start_session()
    state.save_participant_transcript("p1")
    assert (tmp_path / "participants" / "p1.json").exists()
    assert files_that_git_adds(tmp_path) == []


@needs_git
@pytest.mark.parametrize("folder", ["tts_cache", "."])
def test_git_ignores_cached_speech_but_not_the_other_files(tmp_path, folder):
    cacher = TTSCacher(str(tmp_path / folder))
    key = cacher.make_tts_key({"text": "Nice to meet you, Sam!"})
    cacher.save_audio_file(key, b"\0\0", 16000)
    (tmp_path / folder / "music.wav").write_bytes(b"")
    (tmp_path / "app.py").write_text("")

    added = {name.rsplit("/", 1)[-1] for name in files_that_git_adds(tmp_path)}
    assert (tmp_path / folder / key[:2] / f"{key}.wav").exists()
    assert added == {"music.wav", "app.py"}


def test_keeps_an_existing_gitignore(tmp_path):
    (tmp_path / ".gitignore").write_text("my own rules")
    keep_out_of_git(tmp_path)
    assert (tmp_path / ".gitignore").read_text() == "my own rules"


def test_nothing_is_written_without_persist_state(tmp_path):
    ConversationState(base_dir=str(tmp_path), participant_id="p1", persist_state=False)
    assert list(tmp_path.iterdir()) == []
