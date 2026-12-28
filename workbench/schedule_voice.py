"""Transcribe a short schedule recording with the locally cached Mandarin model."""

from functools import lru_cache
from importlib.util import find_spec
from io import BytesIO
from itertools import chain
from pathlib import Path
from threading import Lock

from .fields import Stop


MAX_AUDIO_BYTES = 5 * 1024 * 1024
MAX_AUDIO_SECONDS = 45
SAMPLE_RATE = 16_000
MODEL_REPO = "Systran/faster-whisper-small"
AUDIO_FORMATS = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/wav": "wav",
}
MODEL_UNAVAILABLE = "本机语音模型不可用，请先打字输入。"
_transcribe_lock = Lock()


def _local_model_path() -> Path | None:
    if find_spec("faster_whisper") is None:
        return None
    try:
        from huggingface_hub import snapshot_download
        from huggingface_hub.errors import LocalEntryNotFoundError
    except ImportError:
        return None

    try:
        path = Path(snapshot_download(MODEL_REPO, local_files_only=True))
        # Faster Whisper would fetch a default tokenizer if this copy lacks one.
        required = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
        return path if all((path / filename).is_file() for filename in required) else None
    except (LocalEntryNotFoundError, OSError):
        return None


def voice_available() -> bool:
    return _local_model_path() is not None


def _decode_audio(audio, audio_format):
    try:
        import av
        import numpy as np
    except (ImportError, OSError):
        raise Stop(MODEL_UNAVAILABLE) from None

    samples = []
    count = 0
    resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    try:
        with av.open(BytesIO(audio), mode="r", format=audio_format) as container:
            if not container.streams.audio:
                raise Stop("录音没有音轨，请重新录制。")
            for frame in chain(container.decode(audio=0), (None,)):
                if frame is not None:
                    frame.pts = None
                for converted in resampler.resample(frame):
                    count += converted.samples
                    if count > MAX_AUDIO_SECONDS * SAMPLE_RATE:
                        raise Stop("单次录音限 45 秒，请缩短后再试。")
                    samples.append(converted.to_ndarray().ravel())
    except (av.FFmpegError, ValueError, OSError):
        raise Stop("无法读取录音，请重新录制或打字输入。") from None
    if not samples:
        raise Stop("录音为空，请重新录制。")
    return np.concatenate(samples)


@lru_cache(maxsize=1)
def _load_model(path):
    from faster_whisper import WhisperModel

    return WhisperModel(str(path), device="cpu", compute_type="int8", local_files_only=True)


def transcribe_audio(audio: bytes, content_type: str) -> str:
    if not audio:
        raise Stop("录音为空，请重新录制。")
    if len(audio) > MAX_AUDIO_BYTES:
        raise Stop("录音超过 5 MB，请缩短后再试。")
    audio_format = AUDIO_FORMATS.get(content_type.split(";", 1)[0].strip().lower())
    if not audio_format:
        raise Stop("录音格式无法识别，请重新录制或打字输入。")
    if not _transcribe_lock.acquire(blocking=False):
        raise Stop("上段录音仍在转写，请稍等或打字输入。")
    try:
        samples = _decode_audio(audio, audio_format)
        path = _local_model_path()
        if path is None:
            raise Stop(MODEL_UNAVAILABLE)
        try:
            model = _load_model(path)
            segments, _ = model.transcribe(
                samples, language="zh", beam_size=3, condition_on_previous_text=False, vad_filter=True,
            )
            text = "".join(segment.text for segment in segments).strip()
        except (ImportError, OSError, ValueError, RuntimeError):
            raise Stop("本机语音转写失败，请重新录制或打字输入。") from None
        if not text:
            raise Stop("没有识别到语音，请靠近麦克风重试或打字输入。")
        return text
    finally:
        _transcribe_lock.release()
