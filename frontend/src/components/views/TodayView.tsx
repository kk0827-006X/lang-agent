import { ArrowRight, RefreshCw, Sparkles, Volume2 } from "lucide-react";
import { useRef, useState, type SubmitEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { RadarChart } from "@/components/views/RadarChart";
import {
  evaluateOnboarding,
  newIdempotencyKey,
  type CefrLevel,
  type HealthResponse,
  type OnboardingEvaluation,
  type PluginsResponse,
  type UserProfile,
} from "@/lib/api";

interface TodayViewProps {
  health: HealthResponse | null;
  plugins: PluginsResponse | null;
  profile: UserProfile | null;
  lastEvaluation: OnboardingEvaluation | null;
  loading: boolean;
  onRefresh: () => void;
  onProfileUpdated: (
    updated: UserProfile,
    evaluation?: OnboardingEvaluation,
  ) => void;
  onGoScenes: () => void;
}

const INTEREST_OPTIONS: Record<"en" | "fr", string[]> = {
  en: ["日常点餐与咖啡", "旅行出行", "职场闲聊", "科技科普", "美剧电影"],
  fr: ["巴黎逛街与穿搭", "社区面包房与美食", "旅行问路", "日常租房就医", "法国影视文化"],
};

const LISTENING_TASK: Record<
  "en" | "fr",
  { speechLocale: string; audioText: string; question: string }
> = {
  en: {
    speechLocale: "en-US",
    audioText:
      "Excuse me, could I get an iced oat latte with less ice, and could you warm up that almond croissant for me?",
    question:
      "请点击播放语音（或展开参考原文），用中文或英文写出对方点了什么饮品和点心，以及两项具体要求。",
  },
  fr: {
    speechLocale: "fr-FR",
    audioText:
      "Bonjour, je voudrais une baguette bien cuite et deux croissants au beurre, s'il vous plaît. C'est pour emporter.",
    question:
      "请点击播放语音（或展开参考原文），用中文或法语写出对方买了什么、对法棍的烤制要求以及是堂食还是打包。",
  },
};

const EXPRESSION_PROMPTS: Record<"en" | "fr", string[]> = {
  en: [
    "用 1–2 句英文描述你今天做了什么或这周末有什么计划。",
    "如果没听清对方的话想礼貌请对方再说一遍，你会怎么用英文表达？",
  ],
  fr: [
    "用 1–2 句法语介绍自己或说说今天的心情。",
    "试穿衣服觉得稍微有点紧想换大一码，你会怎么用法语跟店员说？",
  ],
};

const CEFR_LEVELS: CefrLevel[] = ["A1", "A2", "B1", "B2", "C1", "C2"];

export function TodayView({
  health,
  plugins,
  profile,
  lastEvaluation,
  loading,
  onRefresh,
  onProfileUpdated,
  onGoScenes,
}: TodayViewProps) {
  const langKey = profile?.language_key ?? "en";
  const [wizardOpen, setWizardOpen] = useState(
    () => !(profile?.onboarding_completed ?? false),
  );
  const [step, setStep] = useState<1 | 2>(1);
  const [selectedInterests, setSelectedInterests] = useState<string[]>(() =>
    profile && profile.interests.length > 0
      ? profile.interests
      : [INTEREST_OPTIONS[langKey][0]],
  );
  const [selfLevel, setSelfLevel] = useState<CefrLevel>(
    () => profile?.cefr_level ?? "B1",
  );
  const [customGoal, setCustomGoal] = useState(
    () => profile?.custom_instructions ?? "",
  );
  const [listeningAnswer, setListeningAnswer] = useState("");
  const [showListeningText, setShowListeningText] = useState(false);
  const [speechNotice, setSpeechNotice] = useState<string | null>(null);
  const [answers, setAnswers] = useState<string[]>(["", ""]);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const idemRef = useRef<{ signature: string; key: string } | null>(null);

  const toggleInterest = (tag: string) => {
    setSelectedInterests((prev) =>
      prev.includes(tag) ? prev.filter((item) => item !== tag) : [...prev, tag],
    );
  };

  const playListeningAudio = () => {
    const task = LISTENING_TASK[langKey];
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      setSpeechNotice("当前浏览器不支持语音合成，请点击「展开参考原文」作答。");
      setShowListeningText(true);
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(task.audioText);
      utterance.lang = task.speechLocale;
      utterance.rate = 0.95;
      window.speechSynthesis.speak(utterance);
      setSpeechNotice(null);
    } catch {
      setSpeechNotice("语音播放不可用，已展开参考原文。");
      setShowListeningText(true);
    }
  };

  const handleSubmitOnboarding = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!profile) {
      return;
    }
    const trimmedListening = listeningAnswer.trim();
    if (!trimmedListening) {
      setSubmitError("请先完成第 1 题听力理解作答。");
      return;
    }

    const expressionQuestions = EXPRESSION_PROMPTS[profile.language_key];
    const expressionItems = expressionQuestions
      .map((question, idx) => ({
        question,
        answer: answers[idx].trim(),
        kind: "expression" as const,
      }))
      .filter((item) => item.answer.length > 0);

    if (expressionItems.length === 0) {
      setSubmitError("请至少填写一道表达作答，方便模型评估你的输出水平。");
      return;
    }

    const payload = {
      interests:
        selectedInterests.length > 0
          ? selectedInterests
          : [INTEREST_OPTIONS[profile.language_key][0]],
      self_level: selfLevel,
      answers: [
        {
          question: `${LISTENING_TASK[profile.language_key].question} [音频原文: ${LISTENING_TASK[profile.language_key].audioText}]`,
          answer: trimmedListening,
          kind: "listening" as const,
        },
        ...expressionItems,
      ],
      custom_instructions: customGoal.trim(),
    };

    const signature = JSON.stringify({ profileId: profile.id, payload });
    if (idemRef.current?.signature !== signature) {
      idemRef.current = { signature, key: newIdempotencyKey() };
    }

    setSubmitting(true);
    setSubmitError(null);
    try {
      const result = await evaluateOnboarding(
        profile.id,
        payload,
        idemRef.current.key,
      );
      idemRef.current = null;
      onProfileUpdated(result.profile, result.evaluation);
      setWizardOpen(false);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "冷启动定级失败");
    } finally {
      setSubmitting(false);
    }
  };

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
            当前语种：{langKey === "en" ? "英语 (English)" : "法语 (Français)"} ·
            完成定级后即可在「生活场景本」中记录日常并提炼地道词卡。
          </p>
        </div>
        <div className="flex items-center gap-2">
          {profile?.onboarding_completed && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setWizardOpen((open) => !open);
                setStep(1);
              }}
            >
              {wizardOpen ? "收起定级" : "重新定级"}
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={onRefresh} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新状态
          </Button>
        </div>
      </div>

      {profile && wizardOpen && (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2">
                <Sparkles className="h-4 w-4" />
                3 分钟冷启动定级（{langKey === "en" ? "英语" : "法语"}）
              </CardTitle>
              <Badge variant="secondary">步骤 {step} / 2</Badge>
            </div>
            <CardDescription>
              包含听力理解与简短表达两类作答；提交后兴趣标签与作答文本将发送至服务端配置的{" "}
              <code className="rounded bg-[var(--muted)] px-1 py-0.5 text-xs">review</code>{" "}
              模型生成 CEFR 等级与五维雷达图。
            </CardDescription>
          </CardHeader>
          <CardContent>
            {step === 1 ? (
              <div className="space-y-4">
                <div>
                  <p className="mb-2 text-sm font-medium">1. 感兴趣的日常主题</p>
                  <div className="flex flex-wrap gap-2">
                    {INTEREST_OPTIONS[langKey].map((tag) => {
                      const active = selectedInterests.includes(tag);
                      return (
                        <button
                          key={tag}
                          type="button"
                          onClick={() => toggleInterest(tag)}
                          className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                            active
                              ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                              : "border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] hover:bg-[var(--accent)]"
                          }`}
                        >
                          {tag}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <p className="mb-2 text-sm font-medium">2. 自估当前水平（CEFR）</p>
                  <div className="flex flex-wrap gap-2">
                    {CEFR_LEVELS.map((level) => (
                      <button
                        key={level}
                        type="button"
                        onClick={() => setSelfLevel(level)}
                        className={`rounded-md border px-3 py-1 text-xs font-medium cursor-pointer ${
                          selfLevel === level
                            ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                            : "border-[var(--border)] bg-[var(--card)] hover:bg-[var(--accent)]"
                        }`}
                      >
                        {level}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <label className="mb-1.5 block text-sm font-medium">
                    3. 个人学习偏好（可选）
                  </label>
                  <input
                    type="text"
                    value={customGoal}
                    onChange={(event) => setCustomGoal(event.target.value)}
                    placeholder="例如：希望优先练习点餐、闲聊和常用口语缩略表达"
                    className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 text-sm outline-none focus:ring-2 focus:ring-stone-400"
                  />
                </div>

                <div className="flex justify-end">
                  <Button size="sm" onClick={() => setStep(2)}>
                    下一步：听力与表达测验
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            ) : (
              <form className="space-y-4" onSubmit={handleSubmitOnboarding}>
                <div className="space-y-2 rounded-lg border border-[var(--border)] bg-[var(--muted)]/35 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-medium">
                      1. 听力理解：{LISTENING_TASK[langKey].question}
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={playListeningAudio}
                      >
                        <Volume2 className="h-3.5 w-3.5" />
                        播放语音
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => setShowListeningText((prev) => !prev)}
                      >
                        {showListeningText ? "隐藏原文" : "展开参考原文"}
                      </Button>
                    </div>
                  </div>
                  {speechNotice && (
                    <p className="text-xs text-amber-700">{speechNotice}</p>
                  )}
                  {showListeningText && (
                    <p className="rounded-md bg-[var(--card)] px-3 py-2 text-xs text-[var(--muted-foreground)]">
                      {LISTENING_TASK[langKey].audioText}
                    </p>
                  )}
                  <textarea
                    rows={2}
                    value={listeningAnswer}
                    onChange={(event) => setListeningAnswer(event.target.value)}
                    placeholder="写出你听到的关键信息..."
                    className="w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-stone-400"
                  />
                </div>

                {EXPRESSION_PROMPTS[langKey].map((question, idx) => (
                  <div key={question} className="space-y-1.5">
                    <label className="block text-sm font-medium">
                      {idx + 2}. 表达作答：{question}
                    </label>
                    <textarea
                      rows={2}
                      value={answers[idx]}
                      onChange={(event) => {
                        const value = event.target.value;
                        setAnswers((prev) =>
                          prev.map((item, i) => (i === idx ? value : item)),
                        );
                      }}
                      placeholder="用目标语言作答，不确定时可中/外混写"
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-stone-400"
                    />
                  </div>
                ))}

                {submitError && (
                  <p className="text-xs text-amber-700">{submitError}</p>
                )}

                <div className="flex items-center justify-between gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => setStep(1)}
                    disabled={submitting}
                  >
                    返回上一步
                  </Button>
                  <Button type="submit" size="sm" disabled={submitting}>
                    {submitting ? "正在评测定级..." : "提交并生成能力画像"}
                  </Button>
                </div>
              </form>
            )}
          </CardContent>
        </Card>
      )}

      {profile && profile.onboarding_completed && (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle>
                  当前学习画像 · {langKey === "en" ? "英语 EN" : "法语 FR"}
                </CardTitle>
                <CardDescription>
                  CEFR 等级 {profile.cefr_level} · 画像版本 v{profile.version}
                </CardDescription>
              </div>
              <Button size="sm" onClick={onGoScenes}>
                去记录今日生活场景
                <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-6">
            {lastEvaluation && <RadarChart scores={lastEvaluation.radar} />}
            <div className="min-w-60 flex-1 space-y-3 text-sm">
              {lastEvaluation && (
                <div className="rounded-lg border border-[var(--border)] bg-[var(--muted)]/40 p-3">
                  <p className="font-medium">{lastEvaluation.summary}</p>
                  <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                    建议重点：{lastEvaluation.recommended_focus}
                  </p>
                </div>
              )}
              <div>
                <p className="text-xs font-medium text-[var(--muted-foreground)]">
                  兴趣标签
                </p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {profile.interests.map((tag) => (
                    <Badge key={tag} variant="secondary">
                      {tag}
                    </Badge>
                  ))}
                </div>
              </div>
              <div>
                <p className="text-xs font-medium text-[var(--muted-foreground)]">
                  初始薄弱项
                </p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {profile.weaknesses.length > 0 ? (
                    profile.weaknesses.map((weak) => (
                      <Badge key={weak} variant="warning">
                        {weak}
                      </Badge>
                    ))
                  ) : (
                    <span className="text-xs text-[var(--muted-foreground)]">
                      暂无记录
                    </span>
                  )}
                </div>
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      <div className="grid gap-4 md:grid-cols-3">
        <Card>
          <CardHeader>
            <CardDescription>SQLite 单一真相源</CardDescription>
            <CardTitle>
              {health ? `SQLite ${health.database.sqlite_version}` : "等待连接"}
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Badge
              variant={health?.database.journal_mode === "wal" ? "success" : "secondary"}
            >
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
              {health
                ? `${health.packs_count} 个语种包 / ${health.scenarios_count} 个剧本`
                : "-"}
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
    </div>
  );
}
