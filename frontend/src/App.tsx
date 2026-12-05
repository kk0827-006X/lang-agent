import {
  AlertCircle,
  BookOpen,
  Brain,
  CheckSquare,
  MessageCircle,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { MemoryView } from "@/components/views/MemoryView";
import { ScenesView } from "@/components/views/ScenesView";
import { SpeakingView } from "@/components/views/SpeakingView";
import { TodayView } from "@/components/views/TodayView";
import {
  fetchHealth,
  fetchPacks,
  fetchPlugins,
  initLocalSession,
  type HealthResponse,
  type PacksResponse,
  type PluginsResponse,
} from "@/lib/api";
import { cn } from "@/lib/utils";

type NavKey = "today" | "scenes" | "speaking" | "memory";

const NAV_ITEMS: Array<{ key: NavKey; label: string; icon: typeof CheckSquare }> = [
  { key: "today", label: "今日任务", icon: CheckSquare },
  { key: "scenes", label: "生活场景本", icon: BookOpen },
  { key: "speaking", label: "口语演练房", icon: MessageCircle },
  { key: "memory", label: "记忆面板", icon: Brain },
];

export function App() {
  const [activeNav, setActiveNav] = useState<NavKey>("today");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [packsData, setPacksData] = useState<PacksResponse | null>(null);
  const [plugins, setPlugins] = useState<PluginsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadBootstrapData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      await initLocalSession();
      const [healthRes, packsRes, pluginsRes] = await Promise.all([
        fetchHealth(),
        fetchPacks(),
        fetchPlugins(),
      ]);
      setHealth(healthRes);
      setPacksData(packsRes);
      setPlugins(pluginsRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法连接到本地后端服务");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        await initLocalSession();
        const [healthRes, packsRes, pluginsRes] = await Promise.all([
          fetchHealth(),
          fetchPacks(),
          fetchPlugins(),
        ]);
        if (!cancelled) {
          setHealth(healthRes);
          setPacksData(packsRes);
          setPlugins(pluginsRes);
          setError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "无法连接到本地后端服务");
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
  }, []);

  return (
    <div className="flex min-h-screen bg-[var(--background)] text-[var(--foreground)]">
      <aside className="flex w-64 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--muted)]/35 p-4">
        <div className="px-2 py-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-base font-semibold tracking-tight">Lang-Agent</span>
            <Badge variant="secondary">M1.1</Badge>
          </div>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            英语 / 法语自主听说闭环
          </p>
        </div>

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
            <Badge variant={health ? "success" : error ? "warning" : "secondary"}>
              {health ? "已连接" : error ? "未连接" : "连接中"}
            </Badge>
          </div>
        </div>
      </aside>

      <main className="flex-1 overflow-y-auto px-8 py-8">
        <div className="mx-auto max-w-4xl space-y-6">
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

          {activeNav === "today" && (
            <TodayView
              health={health}
              plugins={plugins}
              loading={loading}
              onRefresh={loadBootstrapData}
            />
          )}
          {activeNav === "scenes" && <ScenesView />}
          {activeNav === "speaking" && (
            <SpeakingView packs={packsData?.packs ?? []} />
          )}
          {activeNav === "memory" && <MemoryView />}
        </div>
      </main>
    </div>
  );
}

export default App;
