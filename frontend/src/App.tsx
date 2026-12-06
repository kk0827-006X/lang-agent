import {
  AlertCircle,
  BookOpen,
  Brain,
  CheckSquare,
  KeyRound,
  MessageCircle,
} from "lucide-react";
import { useCallback, useEffect, useState, type SubmitEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { MemoryView } from "@/components/views/MemoryView";
import { ScenesView } from "@/components/views/ScenesView";
import { SpeakingView } from "@/components/views/SpeakingView";
import { TodayView } from "@/components/views/TodayView";
import {
  ApiError,
  fetchHealth,
  fetchPacks,
  fetchPlugins,
  fetchProfiles,
  initLocalSession,
  type HealthResponse,
  type OnboardingEvaluation,
  type PacksResponse,
  type PluginsResponse,
  type UserProfile,
} from "@/lib/api";
import { cn } from "@/lib/utils";

type NavKey = "today" | "scenes" | "speaking" | "memory";

const NAV_ITEMS: Array<{ key: NavKey; label: string; icon: typeof CheckSquare }> = [
  { key: "today", label: "今日任务", icon: CheckSquare },
  { key: "scenes", label: "生活场景本", icon: BookOpen },
  { key: "speaking", label: "口语演练房", icon: MessageCircle },
  { key: "memory", label: "记忆面板", icon: Brain },
];

async function fetchBootstrapPayload() {
  const healthRes = await fetchHealth();
  const [packsRes, pluginsRes, profilesRes] = await Promise.all([
    fetchPacks(),
    fetchPlugins(),
    fetchProfiles(),
  ]);
  return { healthRes, packsRes, pluginsRes, profilesRes };
}

export function App() {
  const [activeNav, setActiveNav] = useState<NavKey>("today");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [packsData, setPacksData] = useState<PacksResponse | null>(null);
  const [plugins, setPlugins] = useState<PluginsResponse | null>(null);
  const [profiles, setProfiles] = useState<UserProfile[]>([]);
  const [activeProfileId, setActiveProfileId] = useState<string>("profile_en");
  const [evaluations, setEvaluations] = useState<
    Record<string, OnboardingEvaluation>
  >({});
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);
  const [bootstrapToken, setBootstrapToken] = useState("");
  const [unlocking, setUnlocking] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const applyBootstrap = useCallback(
    (payload: Awaited<ReturnType<typeof fetchBootstrapPayload>>) => {
      setHealth(payload.healthRes);
      setPacksData(payload.packsRes);
      setPlugins(payload.pluginsRes);
      setProfiles(payload.profilesRes);
      setActiveProfileId((prev) =>
        payload.profilesRes.some((item) => item.id === prev)
          ? prev
          : (payload.profilesRes[0]?.id ?? prev),
      );
      setAuthRequired(false);
    },
    [],
  );

  const loadBootstrapData = useCallback(async () => {
    setLoading(true);
    setError(null);
    setAuthError(null);
    try {
      const payload = await fetchBootstrapPayload();
      applyBootstrap(payload);
    } catch (err) {
      setHealth(null);
      setPacksData(null);
      setPlugins(null);
      setProfiles([]);
      if (err instanceof ApiError && err.status === 401) {
        setAuthRequired(true);
      } else {
        setAuthRequired(false);
        setError(err instanceof Error ? err.message : "无法连接到本地后端服务");
      }
    } finally {
      setLoading(false);
    }
  }, [applyBootstrap]);

  const handleUnlock = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = bootstrapToken.trim();
    if (!trimmed) {
      setAuthError("请输入本地启动凭证");
      return;
    }
    setUnlocking(true);
    setAuthError(null);
    try {
      await initLocalSession(trimmed);
      setBootstrapToken("");
      await loadBootstrapData();
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "本地会话认证失败");
    } finally {
      setUnlocking(false);
    }
  };

  const handleProfileUpdated = useCallback(
    (updatedProfile: UserProfile, evaluation?: OnboardingEvaluation) => {
      setProfiles((prev) =>
        prev.map((item) => (item.id === updatedProfile.id ? updatedProfile : item)),
      );
      if (evaluation) {
        setEvaluations((prev) => ({
          ...prev,
          [updatedProfile.id]: evaluation,
        }));
      }
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const payload = await fetchBootstrapPayload();
        if (!cancelled) {
          applyBootstrap(payload);
          setError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setHealth(null);
          setPacksData(null);
          setPlugins(null);
          setProfiles([]);
          if (err instanceof ApiError && err.status === 401) {
            setAuthRequired(true);
          } else {
            setAuthRequired(false);
            setError(err instanceof Error ? err.message : "无法连接到本地后端服务");
          }
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applyBootstrap]);

  const activeProfile =
    profiles.find((item) => item.id === activeProfileId) ?? profiles[0] ?? null;

  return (
    <div className="flex min-h-screen bg-[var(--background)] text-[var(--foreground)]">
      <aside className="flex w-64 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--muted)]/35 p-4">
        <div className="px-2 py-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-base font-semibold tracking-tight">Lang-Agent</span>
            <Badge variant="secondary">M1.2</Badge>
          </div>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            英语 / 法语自主听说闭环
          </p>
        </div>

        {profiles.length > 0 && (
          <div className="mt-3 px-1">
            <div className="grid grid-cols-2 gap-1 rounded-lg border border-[var(--border)] bg-[var(--background)] p-1">
              {profiles.map((profile) => {
                const selected = profile.id === activeProfile?.id;
                return (
                  <button
                    key={profile.id}
                    type="button"
                    onClick={() => setActiveProfileId(profile.id)}
                    className={cn(
                      "rounded-md px-2 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                      selected
                        ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                        : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]",
                    )}
                  >
                    {profile.language_key === "en" ? "英语 EN" : "法语 FR"} ·{" "}
                    {profile.cefr_level}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <Separator className="my-4" />

        <nav className="space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeNav === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setActiveNav(item.key)}
                className={cn(
                  "flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm transition-colors cursor-pointer",
                  active
                    ? "bg-[var(--card)] font-medium text-[var(--foreground)] shadow-xs border border-[var(--border)]"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--accent)] hover:text-[var(--foreground)]",
                )}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="mt-auto pt-4">
          <Separator className="mb-3" />
          <div className="flex items-center justify-between px-2 text-xs text-[var(--muted-foreground)]">
            <span>本地后端</span>
            <Badge
              variant={
                health ? "success" : authRequired || error ? "warning" : "secondary"
              }
            >
              {health ? "已连接" : authRequired ? "待解锁" : error ? "未连接" : "连接中"}
            </Badge>
          </div>
        </div>
      </aside>

      <main className="flex-1 overflow-y-auto px-8 py-8">
        <div className="mx-auto max-w-5xl space-y-6">
          {error && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>后端连接失败：{error}</span>
              </div>
              <Button size="sm" variant="outline" onClick={loadBootstrapData}>
                重试连接
              </Button>
            </div>
          )}

          {authRequired ? (
            <Card className="mx-auto mt-8 max-w-lg">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <KeyRound className="h-4 w-4" />
                  解锁本地会话
                </CardTitle>
                <CardDescription>
                  后端已开启本地凭证校验。请粘贴{" "}
                  <code className="rounded bg-[var(--muted)] px-1 py-0.5 text-xs">
                    data/.local_auth_token
                  </code>{" "}
                  或{" "}
                  <code className="rounded bg-[var(--muted)] px-1 py-0.5 text-xs">
                    LOCAL_AUTH_TOKEN
                  </code>{" "}
                  中的令牌建立同源会话。
                </CardDescription>
              </CardHeader>
              <CardContent>
                <form className="space-y-3" onSubmit={handleUnlock}>
                  <input
                    type="password"
                    value={bootstrapToken}
                    onChange={(event) => setBootstrapToken(event.target.value)}
                    placeholder="粘贴本地启动凭证"
                    autoComplete="off"
                    className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 text-sm outline-none focus:ring-2 focus:ring-stone-400"
                  />
                  {authError && (
                    <p className="text-xs text-amber-700">{authError}</p>
                  )}
                  <div className="flex items-center gap-2">
                    <Button type="submit" size="sm" disabled={unlocking}>
                      {unlocking ? "验证中..." : "建立本地会话"}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={loadBootstrapData}
                      disabled={loading}
                    >
                      重新检查
                    </Button>
                  </div>
                </form>
              </CardContent>
            </Card>
          ) : (
            <>
              {activeNav === "today" && (
                <TodayView
                  key={activeProfile?.id ?? "none"}
                  health={health}
                  plugins={plugins}
                  profile={activeProfile}
                  lastEvaluation={
                    activeProfile
                      ? (evaluations[activeProfile.id] ??
                        activeProfile.last_evaluation)
                      : null
                  }
                  loading={loading}
                  onRefresh={loadBootstrapData}
                  onProfileUpdated={handleProfileUpdated}
                  onGoScenes={() => setActiveNav("scenes")}
                />
              )}
              {activeNav === "scenes" && (
                <ScenesView
                  key={activeProfile?.id ?? "none"}
                  profile={activeProfile}
                />
              )}
              {activeNav === "speaking" && (
                <SpeakingView packs={packsData?.packs ?? []} />
              )}
              {activeNav === "memory" && <MemoryView />}
            </>
          )}
        </div>
      </main>
    </div>
  );
}

export default App;
