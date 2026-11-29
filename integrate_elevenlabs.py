"""Tích hợp ElevenLabs vào Robot Việt v3 bằng Python chuẩn.

Đặt tệp này cạnh compose.nckh.yaml.
  python integrate_elevenlabs.py             # chỉ kiểm tra và liệt kê tệp
  python integrate_elevenlabs.py --apply     # sao lưu rồi áp dụng

Script không gọi API, không chạy Docker và không ghi đè giọng của trợ lý.
Các tệp mới và thay đổi từng phần đều nằm trong mã nguồn script để xem trước.
"""
from __future__ import annotations

import argparse
import ast
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

PROVIDER = r'''"""ElevenLabs Text to Speech adapter for Robot Viet v3.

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
'''
MIGRATION = r'''-- Add ElevenLabs without altering old migrations or existing assistants.
INSERT IGNORE INTO ai_model_provider
    (id, model_type, provider_code, name, fields, sort)
VALUES (
    'NCKH_ELEVENLABS', 'TTS', 'elevenlabs', 'ElevenLabs tiếng Việt',
    '[{"key":"model_id","label":"Model mặc định (ưu tiên ELEVENLABS_MODEL)","type":"string"},{"key":"tts_timeout","label":"Thời gian chờ (giây)","type":"number"},{"key":"output_dir","label":"Thư mục tạm","type":"string"}]',
    2
);

INSERT IGNORE INTO ai_model_config
    (id, model_type, model_code, model_name, is_default, is_enabled, config_json, sort, remark)
VALUES (
    'TTS_ELEVENLABS_NCKH', 'TTS', 'elevenlabs', 'ElevenLabs tiếng Việt — biểu cảm',
    0, 1,
    '{"type":"elevenlabs","model_id":"eleven_v4","voice":"env","tts_timeout":90,"output_dir":"tmp/"}',
    2,
    'Đặt ELEVENLABS_API_KEY và ELEVENLABS_VOICE_ID trong .env; dùng hạn mức ElevenLabs riêng. Chọn giọng từ .env trong Vai trò.'
);

INSERT IGNORE INTO ai_tts_voice
    (id, tts_model_id, name, tts_voice, languages, sort)
VALUES (
    'NCKH_VOICE_ELEVENLABS', 'TTS_ELEVENLABS_NCKH',
    'Giọng ElevenLabs (từ .env)', 'env', 'Tiếng Việt', 0
);
'''
CHECKER = r'''"""List models/voices without synthesis; --speak explicitly creates billed audio."""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from project import ROOT, parse_env

for stream in (sys.stdout, sys.stderr):
    if stream is not None and hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def http_tip(status, payload):
    detail = payload.get("detail", {}) if isinstance(payload, dict) else {}
    code = detail.get("status", "") if isinstance(detail, dict) else ""
    tips = {
        "quota_exceeded": "Hết hạn mức ElevenLabs; kiểm tra Usage/Subscription.",
        "invalid_api_key": "Khóa ElevenLabs không hợp lệ.",
        "missing_permissions": "Khóa thiếu quyền; bật Text to Speech, Models/Voices read theo phép thử.",
        "voice_not_found": "Voice ID không tồn tại hoặc tài khoản chưa có quyền dùng giọng.",
        "model_not_found": "Model không khả dụng với tài khoản.",
    }
    fallback = {
        401: "Kiểm tra khóa ElevenLabs và hạn mức tài khoản.",
        402: "Kiểm tra gói dịch vụ/hạn mức ElevenLabs.",
        403: "Khóa/tài khoản chưa có quyền sử dụng chức năng hoặc giọng.",
        404: "Kiểm tra Voice ID và model ElevenLabs.",
        422: "Tham số không hợp lệ.",
        429: "Đang vượt giới hạn yêu cầu; đợi rồi thử lại.",
    }
    return f"HTTP {status}: " + tips.get(code, fallback.get(status, "Dịch vụ gặp sự cố; thử lại sau."))


def main():
    parser = argparse.ArgumentParser(description="Kiểm tra ElevenLabs; không in khóa")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--voices", action="store_true", help="Liệt kê tối đa 100 giọng của tài khoản")
    group.add_argument("--speak", action="store_true", help="Tạo một MP3 thật, dùng hạn mức ElevenLabs")
    parser.add_argument("--text", default="[happy] Xin chào, mình là Robot Việt. Rất vui được trò chuyện cùng bạn!")
    parser.add_argument("--output", default="diagnostics/elevenlabs-test.mp3")
    args = parser.parse_args()
    settings = dict(os.environ)
    try:
        if (ROOT / ".env").is_file():
            settings.update(parse_env(ROOT / ".env"))
        key = settings.get("ELEVENLABS_API_KEY", "").strip()
        if not key or "*" in key:
            raise ValueError("Đặt ELEVENLABS_API_KEY đầy đủ trong .env.")
        model = settings.get("ELEVENLABS_MODEL", "").strip() or "eleven_v4"
        headers = {"xi-api-key": key}
        data = None
        if args.speak:
            voice = settings.get("ELEVENLABS_VOICE_ID", "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", voice):
                raise ValueError("Đặt ELEVENLABS_VOICE_ID; cần ID, không phải tên giọng.")
            if not args.text.strip() or len(args.text) > 2000:
                raise ValueError("Văn bản cần từ 1–2000 ký tự.")
            endpoint = "/v1/text-to-speech/" + quote(voice, safe="") + "?output_format=mp3_44100_128"
            headers.update({"Content-Type": "application/json", "Accept": "audio/mpeg"})
            data = json.dumps({"text": args.text, "model_id": model, "language_code": "vi"}).encode("utf-8")
        elif args.voices:
            endpoint = "/v2/voices?page_size=100"
        else:
            endpoint = "/v1/models"
        request = urllib.request.Request("https://api.elevenlabs.io" + endpoint, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=90) as response:
            raw = response.read(12_000_001)
            mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if len(raw) > 12_000_000:
            raise ValueError("Phản hồi vượt giới hạn 12 MB.")
        if args.speak:
            valid_mp3 = len(raw) >= 128 and (
                raw.startswith(b"ID3") or (raw[0] == 255 and raw[1] & 224 == 224)
            )
            if mime not in ("audio/mpeg", "audio/mp3", "application/octet-stream") or not valid_mp3:
                raise ValueError("API không trả về MP3 hợp lệ.")
            output = Path(args.output)
            if not output.is_absolute():
                output = ROOT / output
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(raw)
            print("[ĐẠT] MP3:", output)
            print("Số byte:", len(raw))
            return 0
        body = json.loads(raw)
        if args.voices:
            for item in body.get("voices", []):
                print(item["voice_id"], "—", item.get("name", ""))
            if not body.get("voices"):
                print("Chưa có giọng; thêm giọng tiếng Việt từ Voice Library vào tài khoản.")
            if body.get("has_more"):
                print("Còn giọng ở trang sau; lấy Voice ID trong trang Voices của tài khoản.")
        else:
            usable = [item["model_id"] for item in body if item.get("can_do_text_to_speech")]
            print("Model TTS:", ", ".join(usable))
            if model not in usable:
                raise ValueError("Model trong ELEVENLABS_MODEL không có trong danh sách TTS khả dụng.")
            print("[ĐẠT] Model đã cấu hình:", model)
        return 0
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read(65536))
        except (ValueError, OSError):
            payload = {}
        print("[LỖI]", http_tip(exc.code, payload))
    except (urllib.error.URLError, TimeoutError):
        print("[LỖI] Không kết nối được ElevenLabs; kiểm tra mạng/DNS/proxy.")
    except ValueError as exc:
        print("[LỖI]", exc)
    except (KeyError, TypeError):
        print("[LỖI] API trả dữ liệu không đúng định dạng mong đợi.")
    except OSError:
        print("[LỖI] Không đọc/ghi được tệp .env hoặc MP3; kiểm tra đường dẫn và quyền.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
'''

ENV_DEFAULTS = {
    "ELEVENLABS_API_KEY": "",
    "ELEVENLABS_VOICE_ID": "",
    "ELEVENLABS_MODEL": "eleven_v4",
}
MIGRATION_DIR = "main/manager-api/src/main/resources/db/changelog/"
MIGRATION_ID = "nckh-elevenlabs-20261111"


@dataclass
class Change:
    relative: str
    before: bytes | None
    after: bytes


def read_text(path):
    return path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")


def append_env(text):
    additions = []
    for key, default in ENV_DEFAULTS.items():
        matches = re.findall(r"(?m)^\s*" + re.escape(key) + r"\s*=", text)
        if len(matches) > 1:
            raise ValueError("Tham số bị trùng trong tệp môi trường: " + key)
        if not matches:
            additions.append(key + "=" + default)
    if not additions:
        return text
    return text.rstrip() + "\n\n# ElevenLabs TTS; dùng tài khoản/hạn mức riêng với DeepSeek.\n" + "\n".join(additions) + "\n"


def build_plan(root):
    root = root.resolve()
    candidates = {}

    def path_for(relative):
        path = root / relative
        if not path.resolve().is_relative_to(root):
            raise ValueError("Đường dẫn ra ngoài thư mục dự án: " + relative)
        return path

    def required(relative):
        path = path_for(relative)
        if not path.is_file():
            raise ValueError("Thiếu tệp v3: " + relative + "; chạy script tại thư mục chứa compose.nckh.yaml.")
        return read_text(path)

    def add_file(relative, content):
        path = path_for(relative)
        if path.exists() and read_text(path) != content:
            raise ValueError("Tệp đã có nội dung khác; cần đối chiếu thủ công: " + relative)
        candidates[relative] = content

    # Add the adapter, a new migration and a host-side checker.
    add_file("main/xiaozhi-server/core/providers/tts/elevenlabs.py", PROVIDER)
    add_file(MIGRATION_DIR + MIGRATION_ID + ".sql", MIGRATION)
    add_file("deploy/nckh/check_elevenlabs.py", CHECKER)

    # Keep audio tags through streaming sentence cleanup. Other providers keep
    # the inherited punctuation/emoji cleanup behavior.
    relative = "main/xiaozhi-server/core/providers/tts/base.py"
    text = required(relative)
    marker = "# NCKH_ELEVENLABS_SEGMENTS_V1"
    old_call = "textUtils.get_string_no_punctuation_or_emoji("
    if marker not in text:
        if "def _clean_segment_text(" in text or text.count(old_call) != 2:
            raise ValueError("TTS base khác bản v3 đã kiểm tra; chưa sửa tệp nào. Đối chiếu _get_segment_text và _process_remaining_text_stream.")
        text = text.replace(old_call, "self._clean_segment_text(")
        anchor = "    def _get_segment_text(self) -> Optional[str]:"
        if text.count(anchor) != 1:
            raise ValueError("Không tìm được vị trí thêm bộ giữ audio tags trong TTS base.")
        hook = (
            "    " + marker + "\n"
            "    def _clean_segment_text(self, text):\n"
            "        return textUtils.get_string_no_punctuation_or_emoji(text)\n\n"
        )
        text = text.replace(anchor, hook + anchor, 1)
    candidates[relative] = text

    # Preserve prior UTF-8 fixes in process_env; extend only the key lists.
    relative = "deploy/nckh/project.py"
    text = required(relative)
    marker = "# NCKH_ELEVENLABS_ENV_V1"
    if marker not in text:
        tree = ast.parse(text)
        assignments = [node for node in tree.body if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SECRET_NAMES" for t in node.targets)]
        if len(assignments) != 1:
            raise ValueError("Không tìm được SECRET_NAMES trong deploy/nckh/project.py.")
        lines = text.splitlines(keepends=True)
        insert_at = assignments[0].end_lineno
        addition = (
            "\n" + marker + "\n"
            "ENV_NAMES.update({\"ELEVENLABS_API_KEY\", \"ELEVENLABS_VOICE_ID\", \"ELEVENLABS_MODEL\"})\n"
            "SECRET_NAMES = tuple(dict.fromkeys((*SECRET_NAMES, \"ELEVENLABS_API_KEY\")))\n"
        )
        text = "".join(lines[:insert_at]) + addition + "".join(lines[insert_at:])
    candidates[relative] = text

    # Add only the voice service's environment keys, retaining other settings.
    relative = "compose.nckh.yaml"
    text = required(relative)
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if re.fullmatch(r"  voice:\s*", line)]
    if len(starts) != 1:
        raise ValueError("Không tìm được service voice trong compose.nckh.yaml.")
    start = starts[0]
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^  [^ #\s][^:]*:", lines[i])), len(lines))
    env_start = next((i for i in range(start + 1, end) if re.fullmatch(r"    environment:\s*", lines[i])), None)
    if env_start is None:
        raise ValueError("Service voice chưa có environment dạng mapping.")
    env_end = next((i for i in range(env_start + 1, end) if lines[i].strip() and len(lines[i]) - len(lines[i].lstrip()) <= 4), end)
    env_lines = lines[env_start + 1:env_end]
    for key, default in ENV_DEFAULTS.items():
        value = "${" + key + (":-" + default if default else ":-") + "}"
        replacement = "      " + key + ": " + value + "\n"
        positions = [i for i, line in enumerate(env_lines) if re.match(r"^      " + re.escape(key) + r"\s*:", line)]
        if len(positions) > 1:
            raise ValueError("Biến ElevenLabs bị trùng trong service voice: " + key)
        if positions:
            env_lines[positions[0]] = replacement
        else:
            env_lines.append(replacement)
    candidates[relative] = "".join(lines[:env_start + 1] + env_lines + lines[env_end:])

    # Add a new Liquibase changeset. Do not edit executed SQL migrations.
    relative = MIGRATION_DIR + "db.changelog-nckh.yaml"
    text = required(relative)
    if MIGRATION_ID not in text:
        text = text.rstrip() + "\n" + (
            "  - changeSet:\n"
            "      id: " + MIGRATION_ID + "\n"
            "      author: nckh\n"
            "      changes:\n"
            "        - sqlFile:\n"
            "            encoding: UTF-8\n"
            "            path: " + MIGRATION_ID + ".sql\n"
            "            relativeToChangelogFile: true\n"
        )
    candidates[relative] = text

    relative = "deploy/nckh/.env.example"
    candidates[relative] = append_env(required(relative))
    if path_for(".env").is_file():
        candidates[".env"] = append_env(required(".env"))

    changes = []
    for relative, text in candidates.items():
        path = path_for(relative)
        before = path.read_bytes() if path.is_file() else None
        if relative.endswith(".py"):
            compile(text, relative, "exec")
        if before and b"\r\n" in before:
            text = text.replace("\n", "\r\n")
        after = text.encode("utf-8")
        if before and before.startswith(b"\xef\xbb\xbf"):
            after = b"\xef\xbb\xbf" + after
        if before != after:
            changes.append(Change(relative, before, after))
    return changes


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".elevenlabs-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def apply_plan(root, changes):
    if not changes:
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = root / "diagnostics" / ("elevenlabs-update-" + stamp)
    for change in changes:
        if change.before is not None and change.relative != ".env":
            saved = backup / change.relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_bytes(change.before)
    backup.mkdir(parents=True, exist_ok=True)
    (backup / "manifest.json").write_text(json.dumps({
        "modified": [c.relative for c in changes if c.before is not None and c.relative != ".env"],
        "env_only_adds_empty_names": any(c.relative == ".env" for c in changes),
        "created": [c.relative for c in changes if c.before is None],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    written = []
    try:
        for change in changes:
            # Detect edits made after the plan was prepared.
            target = root / change.relative
            current = target.read_bytes() if target.is_file() else None
            if current != change.before:
                raise ValueError("Tệp vừa thay đổi; chạy lại kiểm tra: " + change.relative)
            write_atomic(target, change.after)
            written.append(change)
    except (OSError, ValueError):
        for change in reversed(written):
            target = root / change.relative
            if change.before is None:
                target.unlink(missing_ok=True)
            else:
                write_atomic(target, change.before)
        raise
    return backup


def main():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Tích hợp ElevenLabs vào Robot Việt v3; mặc định chỉ kiểm tra")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Thư mục chứa compose.nckh.yaml")
    parser.add_argument("--apply", action="store_true", help="Sao lưu và áp dụng các thay đổi đã kiểm tra")
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        changes = build_plan(root)
        if not changes:
            print("[ĐẠT] Mã nguồn đã có bản tích hợp ElevenLabs này.")
            return 0
        for change in changes:
            print("[THÊM]" if change.before is None else "[SỬA]", change.relative)
        if not args.apply:
            print("[KIỂM TRA ĐẠT] Chạy lại với --apply để sao lưu và áp dụng.")
            return 0
        backup = apply_plan(root, changes)
        print("[ĐẠT] Đã cập nhật mã nguồn. Sao lưu các tệp mã nguồn:", backup)
        print("Điền ELEVENLABS_API_KEY và ELEVENLABS_VOICE_ID trong .env, rồi làm theo HUONG_DAN_ELEVENLABS.md.")
        return 0
    except (OSError, ValueError, SyntaxError) as exc:
        print("[DỪNG]", str(exc).splitlines()[0])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
