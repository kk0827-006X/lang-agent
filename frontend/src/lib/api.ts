// [导读] 前端与本地 FastAPI 后端通信的统一请求封装，自动携带同源会话 Cookie

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export type LanguageKey = "en" | "fr";
export type CefrLevel = "A1" | "A2" | "B1" | "B2" | "C1" | "C2";
export type CardType = "word" | "phrase" | "collocation" | "pattern";
export type UiState = "New" | "Learning" | "Review";
export type ReviewRating = 1 | 2 | 3 | 4;

export interface LlmRouteStatus {
  provider: string | null;
  model: string | null;
  is_ollama: boolean;
  configured: boolean;
}

export interface HealthResponse {
  status: string;
  database: {
    sqlite_version: string;
    strict: boolean;
    fts5: boolean;
    journal_mode: string;
    db_path: string;
  };
  packs_count: number;
  scenarios_count: number;
  plugins_count: number;
  llm_routes: Record<"fast" | "vision" | "review", LlmRouteStatus>;
}

export interface ScenarioSummary {
  id: string;
  title: string;
  cefr_range: [string, string];
  max_rounds: number;
  stage_count: number;
  fallback_vocab_count: number;
  persona_role: string;
}

export interface PackInfo {
  id: string;
  language_key: LanguageKey;
  locale: string;
  display_name: string;
  pack_hash: string;
  features: {
    gender_color_coding: boolean;
    register_contrast: string[];
    liaison_hints: boolean;
    allowed_card_types: string[];
  };
  default_coach_focus: string[];
  scenarios: ScenarioSummary[];
}

export interface PacksResponse {
  packs: PackInfo[];
  disabled_packs: Array<{ dir_name: string; error: string }>;
}

export interface PluginInfo {
  plugin_id: string;
  protocol_version: string;
  source_type: string;
}

export interface PluginsResponse {
  frozen: boolean;
  plugins: PluginInfo[];
}

export interface UserProfile {
  id: string;
  language_key: LanguageKey;
  locale: string;
  cefr_level: CefrLevel;
  interests: string[];
  weaknesses: string[];
  custom_instructions: string;
  onboarding_completed: boolean;
  last_evaluation: OnboardingEvaluation | null;
  version: number;
  created_at_us: number;
  updated_at_us: number;
}

export interface RadarScores {
  listening: number;
  speaking: number;
  vocabulary: number;
  grammar: number;
  pragmatics: number;
}

export interface OnboardingEvaluation {
  cefr_level: CefrLevel;
  radar: RadarScores;
  weaknesses: string[];
  summary: string;
  recommended_focus: string;
}

export interface OnboardingEvaluateResponse {
  profile: UserProfile;
  evaluation: OnboardingEvaluation;
}

export interface FrenchLangMeta {
  part_of_speech?: string;
  gender?: "m" | "f" | "none";
  register_contrast?: Record<string, string> | null;
  verb_group_or_hint?: string | null;
}

export interface EnglishLangMeta {
  part_of_speech?: string;
  ipa_us?: string | null;
  ipa_uk?: string | null;
  collocations?: string[];
  variety_contrast?: Record<string, string> | null;
}

export interface VocabCard {
  card_pk: number;
  id: string;
  profile_id: string;
  term: string;
  term_key: string;
  sense_key: string;
  card_type: CardType;
  meaning_native: string;
  example_sentence: string;
  example_translation: string;
  context_sentence?: string;
  lang_meta: FrenchLangMeta & EnglishLangMeta;
  ui_state: UiState;
  fsrs_due_at_us: number;
  last_review_at_us: number | null;
  mastery_override: "none" | "mastered" | "ignored";
  archived: boolean;
  version: number;
  created_at_us: number;
  updated_at_us: number;
}

export interface VocabListResponse {
  items: VocabCard[];
  next_cursor: number | null;
}

export interface VocabReviewResponse {
  card: VocabCard;
  review_log_id: string;
}

export interface SceneItem {
  id: string;
  profile_id: string;
  source_type: "photo" | "diary" | "rss" | "video";
  source_plugin_id: string;
  title: string;
  raw_text: string;
  media_asset_id: string | null;
  extracted_summary: string;
  scenario_script: Record<string, unknown> | null;
  extract_status: "queued" | "running" | "ready" | "failed";
  archived: boolean;
  version: number;
  created_at_us: number;
  updated_at_us: number;
}

export interface SceneDetail extends SceneItem {
  cards: VocabCard[];
}

export interface SceneCreateReceipt {
  scene_id: string;
  job_id: string;
  status: string;
  media_asset_id: string | null;
}

export interface JobStatusResponse {
  id: string;
  profile_id: string;
  job_type: string;
  status: "queued" | "running" | "succeeded" | "failed";
  result: Record<string, unknown> | null;
  error_message: string | null;
  attempts: number;
  created_at_us: number;
  updated_at_us: number;
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export function mediaAssetUrl(assetId: string): string {
  return `/api/v1/media/${encodeURIComponent(assetId)}`;
}

// [约束] 统一开启 credentials: "include" 并对非 2xx 响应直接抛错，不做静默伪数据兜底
async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    credentials: "include",
    ...init,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new ApiError(
      response.status,
      `HTTP ${response.status}: ${detail || response.statusText}`,
    );
  }
  return (await response.json()) as T;
}

export function initLocalSession(
  bootstrapToken: string,
): Promise<{ authenticated: boolean }> {
  return requestJson<{ authenticated: boolean }>("/api/v1/auth/session", {
    method: "POST",
    headers: {
      "X-Local-Bootstrap-Token": bootstrapToken,
    },
  });
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/v1/health");
}

export function fetchPacks(): Promise<PacksResponse> {
  return requestJson<PacksResponse>("/api/v1/packs");
}

export function fetchPlugins(): Promise<PluginsResponse> {
  return requestJson<PluginsResponse>("/api/v1/plugins");
}

export function fetchProfiles(): Promise<UserProfile[]> {
  return requestJson<UserProfile[]>("/api/v1/profiles");
}

export function evaluateOnboarding(
  profileId: string,
  payload: {
    interests: string[];
    self_level: CefrLevel | null;
    answers: Array<{
      question: string;
      answer: string;
      kind: "listening" | "expression";
    }>;
    custom_instructions: string;
  },
  idempotencyKey: string,
): Promise<OnboardingEvaluateResponse> {
  return requestJson<OnboardingEvaluateResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/onboarding/evaluate`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey,
      },
      body: JSON.stringify(payload),
    },
  );
}

export function createScene(
  formData: FormData,
  idempotencyKey: string,
): Promise<SceneCreateReceipt> {
  return requestJson<SceneCreateReceipt>("/api/v1/scenes", {
    method: "POST",
    headers: {
      "Idempotency-Key": idempotencyKey,
    },
    body: formData,
  });
}

export function fetchJob(jobId: string): Promise<JobStatusResponse> {
  return requestJson<JobStatusResponse>(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
}

export function fetchScenes(
  profileId: string,
  includeArchived = false,
): Promise<SceneItem[]> {
  const qs = new URLSearchParams({
    profile_id: profileId,
    include_archived: String(includeArchived),
  });
  return requestJson<SceneItem[]>(`/api/v1/scenes?${qs.toString()}`);
}

export function fetchSceneDetail(sceneId: string): Promise<SceneDetail> {
  return requestJson<SceneDetail>(`/api/v1/scenes/${encodeURIComponent(sceneId)}`);
}

export function patchScene(
  sceneId: string,
  version: number,
  body: { title?: string; archived?: boolean },
): Promise<SceneItem> {
  return requestJson<SceneItem>(`/api/v1/scenes/${encodeURIComponent(sceneId)}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      "If-Match": `"${version}"`,
    },
    body: JSON.stringify(body),
  });
}

export function fetchVocab(params: {
  profileId: string;
  q?: string;
  dueOnly?: boolean;
  limit?: number;
  cursor?: number | null;
}): Promise<VocabListResponse> {
  const qs = new URLSearchParams({
    profile_id: params.profileId,
    due_only: String(Boolean(params.dueOnly)),
    limit: String(params.limit ?? 50),
  });
  if (params.q && params.q.trim()) {
    qs.set("q", params.q.trim());
  }
  if (params.cursor !== undefined && params.cursor !== null) {
    qs.set("cursor", String(params.cursor));
  }
  return requestJson<VocabListResponse>(`/api/v1/vocab?${qs.toString()}`);
}

export function reviewVocabCard(
  cardId: string,
  version: number,
  rating: ReviewRating,
  idempotencyKey: string,
): Promise<VocabReviewResponse> {
  return requestJson<VocabReviewResponse>(
    `/api/v1/vocab/${encodeURIComponent(cardId)}/review`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "If-Match": `"${version}"`,
        "Idempotency-Key": idempotencyKey,
      },
      body: JSON.stringify({ rating, source: "flashcard" }),
    },
  );
}
