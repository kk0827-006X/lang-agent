-- [导读] 每份画像保存一种语言的学习设置与进度。
CREATE TABLE IF NOT EXISTS user_profiles (
    id TEXT PRIMARY KEY NOT NULL,
    language_key TEXT NOT NULL UNIQUE CHECK (language_key IN ('en', 'fr')),
    locale TEXT NOT NULL DEFAULT 'en-US',
    cefr_level TEXT NOT NULL DEFAULT 'B1' CHECK (cefr_level IN ('A1', 'A2', 'B1', 'B2', 'C1', 'C2')),
    interests_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(interests_json) AND json_type(interests_json) = 'array'),
    weaknesses_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(weaknesses_json) AND json_type(weaknesses_json) = 'array'),
    custom_instructions TEXT NOT NULL DEFAULT '',
    onboarding_completed INTEGER NOT NULL DEFAULT 0 CHECK (onboarding_completed IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL
) STRICT;

-- [导读] 记录 Agent 管理的图片和音频资源。
CREATE TABLE IF NOT EXISTS media_assets (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('image', 'audio')),
    mime_type TEXT NOT NULL,
    byte_size INTEGER NOT NULL CHECK (byte_size > 0),
    width_px INTEGER NULL CHECK (width_px IS NULL OR width_px > 0),
    height_px INTEGER NULL CHECK (height_px IS NULL OR height_px > 0),
    sha256 TEXT NOT NULL,
    rel_path TEXT NOT NULL UNIQUE,
    exif_stripped INTEGER NOT NULL DEFAULT 1 CHECK (exif_stripped IN (0, 1)),
    created_at_us INTEGER NOT NULL,
    deleted_at_us INTEGER NULL,
    UNIQUE (profile_id, id)
) STRICT;

-- [导读] 保存来自各输入源的学习场景。
CREATE TABLE IF NOT EXISTS scenes (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    source_type TEXT NOT NULL CHECK (source_type IN ('photo', 'diary', 'rss', 'video')),
    source_plugin_id TEXT NOT NULL DEFAULT 'web_form',
    feed_id TEXT NOT NULL DEFAULT 'default',
    external_key TEXT NULL,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    media_asset_id TEXT NULL,
    extracted_summary TEXT NOT NULL DEFAULT '',
    scenario_script_json TEXT NULL CHECK (
        scenario_script_json IS NULL OR
        (json_valid(scenario_script_json) AND json_type(scenario_script_json) = 'object')
    ),
    extract_status TEXT NOT NULL DEFAULT 'queued' CHECK (extract_status IN ('queued', 'running', 'ready', 'failed')),
    archived_at_us INTEGER NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, id),
    FOREIGN KEY (profile_id, media_asset_id) REFERENCES media_assets(profile_id, id) ON DELETE RESTRICT
) STRICT;

-- [导读] 词卡保存学习表达及 FSRS 复习状态。
CREATE TABLE IF NOT EXISTS vocab_cards (
    card_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    term TEXT NOT NULL,
    term_key TEXT NOT NULL,
    sense_key TEXT NOT NULL DEFAULT 'default',
    card_type TEXT NOT NULL CHECK (card_type IN ('word', 'phrase', 'collocation', 'pattern')),
    meaning_native TEXT NOT NULL,
    example_sentence TEXT NOT NULL,
    example_translation TEXT NOT NULL DEFAULT '',
    lang_meta_version INTEGER NOT NULL DEFAULT 1 CHECK (lang_meta_version >= 1),
    lang_meta_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(lang_meta_json) AND json_type(lang_meta_json) = 'object'),
    fsrs_codec_version INTEGER NOT NULL DEFAULT 1 CHECK (fsrs_codec_version >= 1),
    fsrs_card_json TEXT NOT NULL CHECK (json_valid(fsrs_card_json) AND json_type(fsrs_card_json) = 'object'),
    fsrs_due_at_us INTEGER NOT NULL,
    last_review_at_us INTEGER NULL,
    mastery_override TEXT NOT NULL DEFAULT 'none' CHECK (mastery_override IN ('none', 'mastered', 'ignored')),
    archived_at_us INTEGER NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, id),
    UNIQUE (profile_id, term_key, sense_key, card_type)
) STRICT;

-- [导读] 同一张词卡可关联多个学习场景。
CREATE TABLE IF NOT EXISTS scene_cards (
    profile_id TEXT NOT NULL,
    scene_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    context_sentence TEXT NOT NULL DEFAULT '',
    created_at_us INTEGER NOT NULL,
    PRIMARY KEY (profile_id, scene_id, card_id),
    FOREIGN KEY (profile_id, scene_id) REFERENCES scenes(profile_id, id) ON DELETE CASCADE,
    FOREIGN KEY (profile_id, card_id) REFERENCES vocab_cards(profile_id, id) ON DELETE CASCADE
) STRICT;

-- [导读] 保存口语会话的剧本快照和练习进度。
CREATE TABLE IF NOT EXISTS speaking_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    mode TEXT NOT NULL CHECK (mode IN ('scene', 'pack', 'auto_review')),
    scene_id TEXT NULL,
    pack_scenario_id TEXT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'abandoned')),
    end_reason TEXT NULL CHECK (end_reason IS NULL OR end_reason IN ('completed_goals', 'max_rounds', 'user_ended', 'abandoned', 'error')),
    scenario_snapshot_json TEXT NOT NULL CHECK (json_valid(scenario_snapshot_json) AND json_type(scenario_snapshot_json) = 'object'),
    pack_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    stage_idx INTEGER NOT NULL DEFAULT 0 CHECK (stage_idx >= 0),
    stage_epoch INTEGER NOT NULL DEFAULT 1 CHECK (stage_epoch >= 1),
    round_seq INTEGER NOT NULL DEFAULT 0 CHECK (round_seq >= 0),
    round_status TEXT NOT NULL DEFAULT 'idle' CHECK (round_status IN ('idle', 'in_progress', 'interrupted')),
    max_rounds INTEGER NOT NULL DEFAULT 8 CHECK (max_rounds >= 1 AND max_rounds <= 30),
    target_evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(target_evidence_json) AND json_type(target_evidence_json) = 'object'),
    summary_feedback_json TEXT NULL CHECK (
        summary_feedback_json IS NULL OR
        (json_valid(summary_feedback_json) AND json_type(summary_feedback_json) = 'object')
    ),
    audio_asset_id TEXT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    started_at_us INTEGER NOT NULL,
    ended_at_us INTEGER NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, id),
    CHECK (
        (mode = 'scene' AND scene_id IS NOT NULL AND pack_scenario_id IS NULL) OR
        (mode = 'pack' AND pack_scenario_id IS NOT NULL AND scene_id IS NULL) OR
        (mode = 'auto_review' AND scene_id IS NULL AND pack_scenario_id IS NULL)
    ),
    FOREIGN KEY (profile_id, scene_id) REFERENCES scenes(profile_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (profile_id, audio_asset_id) REFERENCES media_assets(profile_id, id) ON DELETE RESTRICT
) STRICT;

-- [导读] 记录每一轮的对话内容和教练反馈。
CREATE TABLE IF NOT EXISTS speaking_turns (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL REFERENCES speaking_sessions(id) ON DELETE CASCADE,
    round_seq INTEGER NOT NULL CHECK (round_seq >= 1),
    attempt_id INTEGER NOT NULL DEFAULT 1 CHECK (attempt_id >= 1),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    stage_id TEXT NOT NULL,
    stage_epoch INTEGER NOT NULL CHECK (stage_epoch >= 1),
    transcript_text TEXT NOT NULL,
    audio_asset_id TEXT NULL REFERENCES media_assets(id) ON DELETE RESTRICT,
    hints_json TEXT NULL CHECK (hints_json IS NULL OR (json_valid(hints_json) AND json_type(hints_json) = 'array')),
    coach_status TEXT NOT NULL DEFAULT 'none' CHECK (coach_status IN ('none', 'pending', 'done', 'timed_out', 'late')),
    coach_eval_json TEXT NULL CHECK (
        coach_eval_json IS NULL OR
        (json_valid(coach_eval_json) AND json_type(coach_eval_json) = 'object')
    ),
    first_audio_latency_ms INTEGER NULL CHECK (first_audio_latency_ms IS NULL OR first_audio_latency_ms >= 0),
    created_at_us INTEGER NOT NULL,
    UNIQUE (session_id, round_seq, attempt_id, role)
) STRICT;

-- [导读] 记录手动复习和闪卡复习时的 FSRS 评分。
CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK (rating IN (1, 2, 3, 4)),
    source TEXT NOT NULL CHECK (source IN ('flashcard', 'manual')),
    fsrs_codec_version INTEGER NOT NULL DEFAULT 1 CHECK (fsrs_codec_version >= 1),
    fsrs_log_json TEXT NOT NULL CHECK (json_valid(fsrs_log_json) AND json_type(fsrs_log_json) = 'object'),
    idempotency_key TEXT NOT NULL,
    reviewed_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, idempotency_key),
    FOREIGN KEY (profile_id, card_id) REFERENCES vocab_cards(profile_id, id) ON DELETE CASCADE
) STRICT;

-- [导读] 保存学习中发现的错误及对应修正。
CREATE TABLE IF NOT EXISTS error_logs (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    source_type TEXT NOT NULL CHECK (source_type IN ('speaking', 'note_review', 'exam')),
    turn_id TEXT NULL REFERENCES speaking_turns(id) ON DELETE SET NULL,
    scene_id TEXT NULL,
    category TEXT NOT NULL CHECK (category IN ('grammar', 'vocab_choice', 'collocation', 'gender_agreement', 'register', 'code_switch')),
    original_text TEXT NOT NULL,
    corrected_text TEXT NOT NULL,
    explanation TEXT NOT NULL,
    severity INTEGER NOT NULL DEFAULT 2 CHECK (severity IN (1, 2, 3)),
    resolved INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    FOREIGN KEY (profile_id, scene_id) REFERENCES scenes(profile_id, id) ON DELETE RESTRICT
) STRICT;

-- [导读] 记录后台场景提炼和 Obsidian 导出的任务进度。
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    job_type TEXT NOT NULL CHECK (job_type IN ('scene_extract', 'obsidian_export')),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    result_json TEXT NULL CHECK (result_json IS NULL OR (json_valid(result_json) AND json_type(result_json) = 'object')),
    error_message TEXT NULL,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    idempotency_key TEXT NOT NULL,
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, job_type, idempotency_key)
) STRICT;

-- [导读] 保存写接口的响应，供重复请求取回。
CREATE TABLE IF NOT EXISTS idempotency_keys (
    scope TEXT NOT NULL,
    idem_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL CHECK (json_valid(response_json)),
    created_at_us INTEGER NOT NULL,
    expires_at_us INTEGER NOT NULL,
    PRIMARY KEY (scope, idem_key)
) STRICT;

-- [导读] 记录 Obsidian 单向导出的版本和内容哈希。
CREATE TABLE IF NOT EXISTS export_records (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('scene', 'session', 'vocab_digest')),
    entity_id TEXT NOT NULL,
    content_version INTEGER NOT NULL CHECK (content_version >= 1),
    content_sha256 TEXT NOT NULL,
    rel_file_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'published', 'failed')),
    exported_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, entity_type, entity_id, content_version)
) STRICT;

-- [约束] 全文索引绑定 card_pk，整理数据库后仍保持词卡与索引对应。
CREATE VIRTUAL TABLE IF NOT EXISTS vocab_cards_fts USING fts5(
    term,
    meaning_native,
    example_sentence,
    content='vocab_cards',
    content_rowid='card_pk',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS vocab_cards_immutable_pk BEFORE UPDATE OF card_pk ON vocab_cards BEGIN
    SELECT RAISE(ABORT, 'vocab_cards.card_pk is immutable');
END;

-- [约束] SQLite 也允许用 rowid、_rowid_ 或 oid 更新整型主键，必须一并拦截。
CREATE TRIGGER IF NOT EXISTS vocab_cards_immutable_rowid BEFORE UPDATE OF rowid, _rowid_, oid ON vocab_cards BEGIN
    SELECT RAISE(ABORT, 'vocab_cards.card_pk is immutable');
END;

CREATE TRIGGER IF NOT EXISTS vocab_cards_ai AFTER INSERT ON vocab_cards BEGIN
    INSERT INTO vocab_cards_fts(rowid, term, meaning_native, example_sentence)
    VALUES (new.card_pk, new.term, new.meaning_native, new.example_sentence);
END;

CREATE TRIGGER IF NOT EXISTS vocab_cards_ad AFTER DELETE ON vocab_cards BEGIN
    INSERT INTO vocab_cards_fts(vocab_cards_fts, rowid, term, meaning_native, example_sentence)
    VALUES ('delete', old.card_pk, old.term, old.meaning_native, old.example_sentence);
END;

CREATE TRIGGER IF NOT EXISTS vocab_cards_au AFTER UPDATE OF term, meaning_native, example_sentence ON vocab_cards
WHEN old.term IS NOT new.term
  OR old.meaning_native IS NOT new.meaning_native
  OR old.example_sentence IS NOT new.example_sentence
BEGIN
    INSERT INTO vocab_cards_fts(vocab_cards_fts, rowid, term, meaning_native, example_sentence)
    VALUES ('delete', old.card_pk, old.term, old.meaning_native, old.example_sentence);
    INSERT INTO vocab_cards_fts(rowid, term, meaning_native, example_sentence)
    VALUES (new.card_pk, new.term, new.meaning_native, new.example_sentence);
END;

CREATE UNIQUE INDEX IF NOT EXISTS idx_scenes_external_dedup
    ON scenes(profile_id, source_plugin_id, feed_id, external_key)
    WHERE external_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_scenes_list
    ON scenes(profile_id, created_at_us DESC, id)
    WHERE archived_at_us IS NULL;

CREATE INDEX IF NOT EXISTS idx_vocab_due_queue
    ON vocab_cards(profile_id, fsrs_due_at_us, card_pk)
    WHERE mastery_override = 'none' AND archived_at_us IS NULL;

CREATE INDEX IF NOT EXISTS idx_speaking_sessions_active
    ON speaking_sessions(profile_id, status, started_at_us DESC);

CREATE INDEX IF NOT EXISTS idx_error_logs_unresolved
    ON error_logs(profile_id, resolved, created_at_us DESC);

CREATE INDEX IF NOT EXISTS idx_review_logs_card
    ON review_logs(card_id, reviewed_at_us DESC);
