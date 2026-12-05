import { RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { HealthResponse, PluginsResponse } from "@/lib/api";

interface TodayViewProps {
  health: HealthResponse | null;
  plugins: PluginsResponse | null;
  loading: boolean;
  onRefresh: () => void;
}

export function TodayView({
  health,
  plugins,
  loading,
  onRefresh,
}: TodayViewProps) {
  const tierEntries = health
    ? (Object.entries(health.llm_routes) as Array<
        ["fast" | "vision" | "review", HealthResponse["llm_routes"]["fast"]]
      >)
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">今日任务</h1>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            Phase 1 M1.1 运行底座已就绪，可在下方查看本地数据库、模型路由与插件状态。
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={onRefresh} disabled={loading}>
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          刷新状态
        </Button>
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <Card>
          <CardHeader>
            <CardDescription>SQLite 单一真相源</CardDescription>
            <CardTitle>
              {health ? `SQLite ${health.database.sqlite_version}` : "等待连接"}
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Badge variant={health?.database.journal_mode === "wal" ? "success" : "secondary"}>
              WAL: {health?.database.journal_mode ?? "-"}
            </Badge>
            <Badge variant={health?.database.strict ? "success" : "secondary"}>
              STRICT: {health?.database.strict ? "已校验" : "-"}
            </Badge>
            <Badge variant={health?.database.fts5 ? "success" : "secondary"}>
              FTS5: {health?.database.fts5 ? "已校验" : "-"}
            </Badge>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardDescription>语种包与情景剧本</CardDescription>
            <CardTitle>
              {health ? `${health.packs_count} 个语种包 / ${health.scenarios_count} 个剧本` : "-"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-[var(--muted-foreground)]">
            已通过安全 YAML 解析、严格字段校验与预算语义检查。
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardDescription>受信输入插件槽</CardDescription>
            <CardTitle>
              {plugins ? `${plugins.plugins.length} 个已注册` : "-"}
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {plugins?.plugins.map((plugin) => (
              <Badge key={plugin.plugin_id} variant="secondary">
                {plugin.plugin_id} ({plugin.source_type})
              </Badge>
            ))}
            {plugins && (
              <Badge variant={plugins.frozen ? "success" : "warning"}>
                {plugins.frozen ? "已冻结" : "未冻结"}
              </Badge>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>LiteLLM 分级模型路由</CardTitle>
          <CardDescription>
            按对话、多模态识图与复盘场景区分路由，真实密钥仅保存在服务端环境。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid gap-3 md:grid-cols-3">
            {tierEntries.map(([tier, route]) => (
              <div
                key={tier}
                className="rounded-lg border border-[var(--border)] bg-[var(--muted)]/40 p-3.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold uppercase tracking-wide text-[var(--muted-foreground)]">
                    {tier}
                  </span>
                  <Badge variant={route.configured ? "success" : "warning"}>
                    {route.configured ? "已配置" : "待配置"}
                  </Badge>
                </div>
                <p className="mt-2 truncate text-sm font-medium">
                  {route.model ?? "未指定模型"}
                </p>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  服务商：{route.provider ?? "未指定"} ·{" "}
                  {route.is_ollama ? "本地 Ollama" : "云端接口"}
                </p>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>后续里程碑规划</CardTitle>
          <CardDescription>按 ROADMAP 顺序推进核心学习闭环</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 text-sm text-[var(--muted-foreground)] md:grid-cols-3">
          <div className="rounded-lg border border-[var(--border)] p-3.5">
            <p className="font-medium text-[var(--foreground)]">M1.2（Day 4–6）</p>
            <p className="mt-1">3 分钟冷启动定级、日常传图/笔记提炼地道表达并写入 FSRS。</p>
          </div>
          <div className="rounded-lg border border-[var(--border)] p-3.5">
            <p className="font-medium text-[var(--foreground)]">M1.3（Day 7–11）</p>
            <p className="mt-1">双轨受控口语演练房：流式 STT/TTS、救场提示与 Coach 异步评估。</p>
          </div>
          <div className="rounded-lg border border-[var(--border)] p-3.5">
            <p className="font-medium text-[var(--foreground)]">M1.4（Day 12–14）</p>
            <p className="mt-1">可视化记忆面板、到期词自动串联演练与 Obsidian 单向导出。</p>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
