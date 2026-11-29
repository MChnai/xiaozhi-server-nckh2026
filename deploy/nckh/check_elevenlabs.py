"""List models/voices without synthesis; --speak explicitly creates billed audio."""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from project import ROOT, parse_env, redact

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
        detail = payload.get("detail", {}) if isinstance(payload, dict) else {}
        if isinstance(detail, dict):
            code = detail.get("code") or detail.get("status") or detail.get("type")
            print("Mã ElevenLabs:", code)
            print("Chi tiết:", redact(str(detail.get("message", "")), settings))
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
