-- Add ElevenLabs without altering old migrations or existing assistants.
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
