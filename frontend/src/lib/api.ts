// [导读] 前端与本地 FastAPI 后端通信的统一请求封装，自动携带同源会话 Cookie

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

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
  language_key: "en" | "fr";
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
