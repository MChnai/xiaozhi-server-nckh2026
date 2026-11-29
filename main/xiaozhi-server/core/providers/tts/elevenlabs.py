"""ElevenLabs Text to Speech adapter for Robot Viet v3.

The default model is eleven_v4, with Vietnamese and audio-tag support.
Credentials and the default voice ID live in environment variables.
"""
import os
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from core.providers.tts.base import TTSProviderBase


def error_message(status, payload):
    detail = payload.get("detail", {}) if isinstance(payload, dict) else {}
    code = detail.get("status", "") if isinstance(detail, dict) else ""
    by_code = {
        "quota_exceeded": "Hết hạn mức ElevenLabs; kiểm tra Usage/Subscription.",
        "invalid_api_key": "Khóa ElevenLabs không hợp lệ.",
        "missing_permissions": "Khóa ElevenLabs thiếu quyền; kiểm tra quyền Text to Speech.",
        "voice_not_found": "Voice ID không tồn tại hoặc tài khoản chưa có quyền dùng giọng này.",
        "model_not_found": "Model ElevenLabs không khả dụng với tài khoản.",
        "too_many_concurrent_requests": "Có quá nhiều yêu cầu ElevenLabs đồng thời.",
    }
    by_http = {
        400: "Kiểm tra văn bản, model và các thiết lập giọng.",
        401: "Kiểm tra khóa ElevenLabs và hạn mức tài khoản.",
        402: "Kiểm tra gói dịch vụ và hạn mức ElevenLabs.",
        403: "Tài khoản/khóa chưa có quyền dùng chức năng hoặc giọng này.",
        404: "Kiểm tra Voice ID và model ElevenLabs.",
        422: "Tham số ElevenLabs không hợp lệ.",
        429: "ElevenLabs đang giới hạn yêu cầu; đợi rồi thử lại.",
    }
    # Never include response bodies or credentials in exceptions/logs.
    return f"ElevenLabs HTTP {status}: " + by_code.get(
        code, by_http.get(status, "Dịch vụ giọng nói gặp sự cố; thử lại sau.")
    )


class TTSProvider(TTSProviderBase):
    def __init__(self, config, delete_audio_file):
        settings = dict(config)
        settings.setdefault("tts_timeout", 90)
        super().__init__(settings, delete_audio_file)
        self.audio_file_type = "mp3"
        # Avoid repeating a potentially billed POST automatically.
        self.retry_attempts = 1
        self.api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
        selected_voice = settings.get("private_voice") or settings.get("voice") or "env"
        self.voice = (
            os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
            if selected_voice == "env" else str(selected_voice).strip()
        )
        self.model_id = (
            os.environ.get("ELEVENLABS_MODEL", "").strip()
            or settings.get("model_id") or "eleven_v4"
        )
        if not self.api_key or "*" in self.api_key:
            raise ValueError("Thiếu ELEVENLABS_API_KEY đầy đủ trong .env/container voice.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.voice):
            raise ValueError("Thiếu/sai ELEVENLABS_VOICE_ID; cần Voice ID, không phải tên giọng.")

    def generate_filename(self, extension=".mp3"):
        return super().generate_filename(extension)

    def _clean_segment_text(self, text):
        # Preserve [happy], [sad], [whispers] etc. at sentence boundaries.
        return text.strip()

    async def text_to_speak(self, text, output_file):
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError("Văn bản ElevenLabs phải có từ 1–2000 ký tự.")
        url = "https://api.elevenlabs.io/v1/text-to-speech/" + quote(self.voice, safe="")
        payload = {
            "text": text,
            "model_id": self.model_id,
            "language_code": "vi",
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.tts_timeout, follow_redirects=False
            ) as client:
                response = await client.post(
                    url,
                    params={"output_format": "mp3_44100_128"},
                    headers={"xi-api-key": self.api_key, "Accept": "audio/mpeg"},
                    json=payload,
                )
        except httpx.TimeoutException:
            raise RuntimeError("ElevenLabs hết thời gian chờ; kiểm tra mạng rồi thử lại.") from None
        except httpx.RequestError:
            raise RuntimeError("Không kết nối được ElevenLabs; kiểm tra mạng/DNS/proxy.") from None
        if response.status_code != 200:
            try:
                detail = response.json()
            except ValueError:
                detail = {}
            raise RuntimeError(error_message(response.status_code, detail))
        audio = response.content
        mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if mime not in ("audio/mpeg", "audio/mp3", "application/octet-stream"):
            raise RuntimeError("ElevenLabs không trả về dữ liệu MP3.")
        if not 128 <= len(audio) <= 12_000_000:
            raise RuntimeError("ElevenLabs trả âm thanh rỗng hoặc vượt giới hạn 12 MB.")
        if not (audio.startswith(b"ID3") or (audio[0] == 255 and audio[1] & 224 == 224)):
            raise RuntimeError("Dữ liệu ElevenLabs không có đầu MP3 hợp lệ.")
        if output_file:
            target = Path(output_file)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(audio)
            return None
        return audio
