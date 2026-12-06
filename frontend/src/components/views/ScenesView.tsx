import {
  Archive,
  ImagePlus,
  Loader2,
  NotebookPen,
  Search,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type SubmitEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  createScene,
  fetchJob,
  fetchSceneDetail,
  fetchScenes,
  fetchVocab,
  mediaAssetUrl,
  newIdempotencyKey,
  patchScene,
  reviewVocabCard,
  type LanguageKey,
  type ReviewRating,
  type SceneDetail,
  type SceneItem,
  type UserProfile,
  type VocabCard,
} from "@/lib/api";

interface ScenesViewProps {
  profile: UserProfile | null;
}

const RATING_BUTTONS: Array<{ rating: ReviewRating; label: string }> = [
  { rating: 1, label: "1 重来" },
  { rating: 2, label: "2 困难" },
  { rating: 3, label: "3 良好" },
  { rating: 4, label: "4 简单" },
];

function extractStatusBadge(status: SceneItem["extract_status"]) {
  if (status === "ready") {
    return <Badge variant="success">已提炼</Badge>;
  }
  if (status === "failed") {
    return <Badge variant="warning">提炼失败</Badge>;
  }
  return <Badge variant="secondary">{status === "running" ? "提炼中" : "排队中"}</Badge>;
}

function VocabCardItem({
  card,
  languageKey,
  reviewingId,
  onReview,
}: {
  card: VocabCard;
  languageKey: LanguageKey;
  reviewingId: string | null;
  onReview: (card: VocabCard, rating: ReviewRating) => void;
}) {
  const gender = card.lang_meta.gender;
  const genderColorClass =
    languageKey === "fr" && gender === "m"
      ? "border-sky-200 bg-sky-50 text-sky-700"
      : languageKey === "fr" && gender === "f"
        ? "border-rose-200 bg-rose-50 text-rose-700"
        : "";

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-base font-semibold">{card.term}</span>
          <Badge variant="secondary">{card.card_type}</Badge>
          {languageKey === "fr" && gender && gender !== "none" && (
            <span
              className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${genderColorClass}`}
            >
              {gender === "m" ? "阳性 (m.)" : "阴性 (f.)"}
            </span>
          )}
          {card.lang_meta.part_of_speech && (
            <Badge variant="secondary">{card.lang_meta.part_of_speech}</Badge>
          )}
        </div>
        <Badge
          variant={
            card.ui_state === "Review"
              ? "success"
              : card.ui_state === "New"
                ? "secondary"
                : "warning"
          }
        >
          {card.ui_state}
        </Badge>
      </div>

      <p className="text-sm font-medium text-[var(--foreground)]">
        {card.meaning_native}
      </p>
      <p className="text-sm text-[var(--muted-foreground)]">
        {card.example_sentence}
      </p>
      {card.example_translation && (
        <p className="text-xs text-[var(--muted-foreground)]">
          {card.example_translation}
        </p>
      )}
      {card.context_sentence && (
        <p className="rounded-md bg-[var(--muted)]/50 px-2.5 py-1.5 text-xs text-[var(--muted-foreground)]">
          场景原句：{card.context_sentence}
        </p>
      )}

      {languageKey === "fr" && card.lang_meta.register_contrast && (
        <div className="flex flex-wrap gap-2 text-xs">
          {Object.entries(card.lang_meta.register_contrast).map(([reg, expr]) => (
            <span
              key={reg}
              className="rounded-md border border-[var(--border)] bg-[var(--muted)]/35 px-2 py-1"
            >
              {reg === "formal" ? "书面语" : reg === "street" ? "街头口语" : reg}：{expr}
            </span>
          ))}
        </div>
      )}

      {languageKey === "fr" && card.lang_meta.verb_group_or_hint && (
        <p className="text-xs text-[var(--muted-foreground)]">
          变位/语法提示：{card.lang_meta.verb_group_or_hint}
        </p>
      )}

      {languageKey === "en" && (card.lang_meta.ipa_us || card.lang_meta.ipa_uk) && (
        <p className="text-xs text-[var(--muted-foreground)]">
          {card.lang_meta.ipa_us ? `US ${card.lang_meta.ipa_us}` : ""}
          {card.lang_meta.ipa_us && card.lang_meta.ipa_uk ? " · " : ""}
          {card.lang_meta.ipa_uk ? `UK ${card.lang_meta.ipa_uk}` : ""}
        </p>
      )}

      {languageKey === "en" && card.lang_meta.variety_contrast && (
        <div className="flex flex-wrap gap-2 text-xs">
          {Object.entries(card.lang_meta.variety_contrast).map(([region, expr]) => (
            <span
              key={region}
              className="rounded-md border border-[var(--border)] bg-[var(--muted)]/35 px-2 py-1"
            >
              {region === "us" ? "美式 US" : region === "uk" ? "英式 UK" : region}：{expr}
            </span>
          ))}
        </div>
      )}

      {languageKey === "en" &&
        card.lang_meta.collocations &&
        card.lang_meta.collocations.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {card.lang_meta.collocations.map((col) => (
              <Badge key={col} variant="secondary">
                {col}
              </Badge>
            ))}
          </div>
        )}

      <div className="flex flex-wrap items-center gap-1.5 pt-1">
        <span className="mr-1 text-xs text-[var(--muted-foreground)]">FSRS 复习：</span>
        {RATING_BUTTONS.map((btn) => (
          <Button
            key={btn.rating}
            size="sm"
            variant="outline"
            disabled={reviewingId === card.id}
            onClick={() => onReview(card, btn.rating)}
          >
            {btn.label}
          </Button>
        ))}
      </div>
    </div>
  );
}

export function ScenesView({ profile }: ScenesViewProps) {
  const [sourceType, setSourceType] = useState<"diary" | "photo">("diary");
  const [title, setTitle] = useState("");
  const [rawText, setRawText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [jobMessage, setJobMessage] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const [scenes, setScenes] = useState<SceneItem[]>([]);
  const [selectedScene, setSelectedScene] = useState<SceneDetail | null>(null);
  const [vocabQuery, setVocabQuery] = useState("");
  const [dueOnly, setDueOnly] = useState(false);
  const [vocabItems, setVocabItems] = useState<VocabCard[]>([]);
  const [vocabNextCursor, setVocabNextCursor] = useState<number | null>(null);
  const [loadingMoreVocab, setLoadingMoreVocab] = useState(false);
  const [reviewingId, setReviewingId] = useState<string | null>(null);
  const [vocabError, setVocabError] = useState<string | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const sceneIdemRef = useRef<{ signature: string; key: string } | null>(null);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => clearPollTimer, [clearPollTimer]);

  useEffect(() => {
    if (!previewUrl) {
      return;
    }
    return () => {
      URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const handleSelectFile = (nextFile: File | null) => {
    setFile(nextFile);
    setPreviewUrl(nextFile ? URL.createObjectURL(nextFile) : null);
  };

  const handleSwitchSourceType = (nextType: "diary" | "photo") => {
    setSourceType(nextType);
    if (nextType === "diary") {
      handleSelectFile(null);
    }
    setSubmitError(null);
  };

  const refreshScenesAndVocab = useCallback(
    async (profileId: string, q: string, onlyDue: boolean) => {
      const [sceneList, vocabList] = await Promise.all([
        fetchScenes(profileId),
        fetchVocab({ profileId, q, dueOnly: onlyDue }),
      ]);
      setScenes(sceneList);
      setVocabItems(vocabList.items);
      setVocabNextCursor(vocabList.next_cursor);
      return sceneList;
    },
    [],
  );

  useEffect(() => {
    if (!profile) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const [sceneList, vocabList] = await Promise.all([
          fetchScenes(profile.id),
          fetchVocab({ profileId: profile.id, q: vocabQuery, dueOnly }),
        ]);
        if (!cancelled) {
          setScenes(sceneList);
          setVocabItems(vocabList.items);
          setVocabNextCursor(vocabList.next_cursor);
          setVocabError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setVocabError(err instanceof Error ? err.message : "加载场景与词库失败");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [profile, vocabQuery, dueOnly]);

  const openSceneDetail = async (sceneId: string) => {
    try {
      const detail = await fetchSceneDetail(sceneId);
      setSelectedScene(detail);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "加载场景详情失败");
    }
  };

  const pollJobUntilDone = useCallback(
    (jobId: string, sceneId: string, profileId: string) => {
      clearPollTimer();
      let transientErrors = 0;
      const step = async () => {
        try {
          const job = await fetchJob(jobId);
          transientErrors = 0;
          if (job.status === "succeeded") {
            setJobMessage("提炼完成，新词卡已加入 FSRS 复习队列。");
            await refreshScenesAndVocab(profileId, vocabQuery, dueOnly);
            const detail = await fetchSceneDetail(sceneId);
            setSelectedScene(detail);
            return;
          }
          if (job.status === "failed") {
            setSubmitError(job.error_message ?? "场景提炼失败");
            setJobMessage(null);
            await refreshScenesAndVocab(profileId, vocabQuery, dueOnly);
            return;
          }
          setJobMessage(`后台提炼状态：${job.status}（第 ${job.attempts} 次尝试）`);
          pollTimerRef.current = window.setTimeout(() => void step(), 1500);
        } catch (err) {
          transientErrors += 1;
          if (transientErrors < 5) {
            setJobMessage(`查询进度重试中（${transientErrors}/5）...`);
            pollTimerRef.current = window.setTimeout(
              () => void step(),
              1500 * transientErrors,
            );
            return;
          }
          setJobMessage(null);
          setSubmitError(err instanceof Error ? err.message : "查询任务状态失败");
        }
      };
      pollTimerRef.current = window.setTimeout(() => void step(), 800);
    },
    [clearPollTimer, refreshScenesAndVocab, vocabQuery, dueOnly],
  );

  const handleCreateScene = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!profile) {
      return;
    }
    const trimmedTitle = title.trim();
    const trimmedText = rawText.trim();
    if (!trimmedTitle) {
      setSubmitError("请填写场景标题");
      return;
    }
    if (sourceType === "photo" && !file) {
      setSubmitError("照片模式请先选择一张图片");
      return;
    }
    if (sourceType === "diary" && !trimmedText) {
      setSubmitError("日记模式请填写一段生活记录");
      return;
    }

    const signature = JSON.stringify({
      profileId: profile.id,
      sourceType,
      title: trimmedTitle,
      rawText: trimmedText,
      fileMeta:
        sourceType === "photo" && file
          ? `${file.name}:${file.size}:${file.lastModified}`
          : null,
    });
    if (sceneIdemRef.current?.signature !== signature) {
      sceneIdemRef.current = { signature, key: newIdempotencyKey() };
    }

    setSubmitting(true);
    setSubmitError(null);
    setJobMessage("正在提交并入队提炼...");
    try {
      const formData = new FormData();
      formData.set("profile_id", profile.id);
      formData.set("source_type", sourceType);
      formData.set("title", trimmedTitle);
      formData.set("raw_text", trimmedText);
      if (sourceType === "photo" && file) {
        formData.set("file", file);
      }
      const receipt = await createScene(formData, sceneIdemRef.current.key);
      sceneIdemRef.current = null;
      setTitle("");
      setRawText("");
      handleSelectFile(null);
      await refreshScenesAndVocab(profile.id, vocabQuery, dueOnly);
      pollJobUntilDone(receipt.job_id, receipt.scene_id, profile.id);
    } catch (err) {
      setJobMessage(null);
      setSubmitError(err instanceof Error ? err.message : "提交场景失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleArchiveScene = async (scene: SceneDetail) => {
    if (!profile) {
      return;
    }
    try {
      await patchScene(scene.id, scene.version, { archived: true });
      setSelectedScene(null);
      await refreshScenesAndVocab(profile.id, vocabQuery, dueOnly);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "归档场景失败");
    }
  };

  const handleLoadMoreVocab = async () => {
    if (!profile || vocabNextCursor === null) {
      return;
    }
    setLoadingMoreVocab(true);
    setVocabError(null);
    try {
      const more = await fetchVocab({
        profileId: profile.id,
        q: vocabQuery,
        dueOnly,
        cursor: vocabNextCursor,
      });
      setVocabItems((prev) => [...prev, ...more.items]);
      setVocabNextCursor(more.next_cursor);
    } catch (err) {
      setVocabError(err instanceof Error ? err.message : "加载更多词卡失败");
    } finally {
      setLoadingMoreVocab(false);
    }
  };

  const handleReviewCard = async (card: VocabCard, rating: ReviewRating) => {
    if (!profile) {
      return;
    }
    setReviewingId(card.id);
    setVocabError(null);
    try {
      const res = await reviewVocabCard(
        card.id,
        card.version,
        rating,
        newIdempotencyKey(),
      );
      if (dueOnly) {
        const refreshed = await fetchVocab({
          profileId: profile.id,
          q: vocabQuery,
          dueOnly: true,
        });
        setVocabItems(refreshed.items);
        setVocabNextCursor(refreshed.next_cursor);
      } else {
        setVocabItems((prev) =>
          prev.map((item) => (item.id === card.id ? res.card : item)),
        );
      }
      setSelectedScene((prev) =>
        prev
          ? {
              ...prev,
              cards: prev.cards.map((item) =>
                item.id === card.id
                  ? { ...res.card, context_sentence: item.context_sentence }
                  : item,
              ),
            }
          : null,
      );
    } catch (err) {
      setVocabError(err instanceof Error ? err.message : "提交复习评分失败");
    } finally {
      setReviewingId(null);
    }
  };

  if (!profile) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>生活场景本</CardTitle>
          <CardDescription>等待加载学习者画像...</CardDescription>
        </CardHeader>
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">生活场景本</h1>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            上传生活图片或记录日常经历，自动提炼带{" "}
            {profile.language_key === "fr" ? "法语阴阳性与口语对照" : "英语音标与高频搭配"}
            的 FSRS 词卡。
          </p>
        </div>
        <Badge variant="secondary">
          {profile.language_key === "en" ? "英语 EN" : "法语 FR"} · {profile.cefr_level}
        </Badge>
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle>记录新场景</CardTitle>
            <div className="flex gap-1.5">
              <Button
                type="button"
                size="sm"
                variant={sourceType === "diary" ? "default" : "outline"}
                onClick={() => handleSwitchSourceType("diary")}
              >
                <NotebookPen className="h-3.5 w-3.5" />
                文字经历
              </Button>
              <Button
                type="button"
                size="sm"
                variant={sourceType === "photo" ? "default" : "outline"}
                onClick={() => handleSwitchSourceType("photo")}
              >
                <ImagePlus className="h-3.5 w-3.5" />
                生活传图
              </Button>
            </div>
          </div>
          <CardDescription>
            {sourceType === "photo"
              ? "提交后，标题、补充文本及剥离 EXIF 后的图片将发送至服务端配置的 vision 模型进行识别与词卡提炼。"
              : "提交后，场景标题与正文内容将发送至服务端配置的 fast 模型进行地道表达提炼。"}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="space-y-3" onSubmit={handleCreateScene}>
            <input
              type="text"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="场景标题，例如：周日买咖啡与牛角包"
              className="h-9 w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 text-sm outline-none focus:ring-2 focus:ring-stone-400"
            />
            <textarea
              rows={3}
              value={rawText}
              onChange={(event) => setRawText(event.target.value)}
              placeholder={
                sourceType === "photo"
                  ? "补充说明图片背景或你想学哪方面的表达（可选）"
                  : "写几句今天遇到的生活场景或对话内容..."
              }
              className="w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-stone-400"
            />

            {sourceType === "photo" && (
              <div className="space-y-2">
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(event) =>
                    handleSelectFile(event.target.files?.[0] ?? null)
                  }
                  className="block text-xs text-[var(--muted-foreground)]"
                />
                {previewUrl && (
                  <img
                    src={previewUrl}
                    alt="待上传场景预览"
                    className="max-h-48 rounded-lg border border-[var(--border)] object-contain"
                  />
                )}
              </div>
            )}

            {jobMessage && (
              <p className="flex items-center gap-1.5 text-xs text-stone-700">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {jobMessage}
              </p>
            )}
            {submitError && <p className="text-xs text-amber-700">{submitError}</p>}

            <Button type="submit" size="sm" disabled={submitting}>
              {submitting ? "提交中..." : "提交并异步提炼"}
            </Button>
          </form>
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-3 lg:col-span-2">
          <h2 className="text-base font-semibold">最近场景（{scenes.length}）</h2>
          {scenes.length === 0 ? (
            <Card>
              <CardContent className="pt-5 text-sm text-[var(--muted-foreground)]">
                还没有场景记录，可在上方新增一条文字或图片场景。
              </CardContent>
            </Card>
          ) : (
            scenes.map((scene) => (
              <button
                key={scene.id}
                type="button"
                onClick={() => void openSceneDetail(scene.id)}
                className={`w-full rounded-xl border p-3.5 text-left transition-colors cursor-pointer ${
                  selectedScene?.id === scene.id
                    ? "border-[var(--primary)] bg-[var(--card)]"
                    : "border-[var(--border)] bg-[var(--card)] hover:bg-[var(--accent)]/50"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium">{scene.title}</span>
                  {extractStatusBadge(scene.extract_status)}
                </div>
                <p className="mt-1 line-clamp-2 text-xs text-[var(--muted-foreground)]">
                  {scene.extracted_summary || scene.raw_text || "图片场景"}
                </p>
              </button>
            ))
          )}
        </div>

        <div className="space-y-3 lg:col-span-3">
          <h2 className="text-base font-semibold">场景详情与提炼词卡</h2>
          {selectedScene ? (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <CardTitle>{selectedScene.title}</CardTitle>
                    <CardDescription>
                      来源：{selectedScene.source_type} · 版本 v{selectedScene.version}
                    </CardDescription>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => void handleArchiveScene(selectedScene)}
                  >
                    <Archive className="h-3.5 w-3.5" />
                    归档
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                {selectedScene.media_asset_id && (
                  <img
                    src={mediaAssetUrl(selectedScene.media_asset_id)}
                    alt={selectedScene.title}
                    className="max-h-56 rounded-lg border border-[var(--border)] object-contain"
                  />
                )}
                {selectedScene.extracted_summary && (
                  <p className="rounded-lg bg-[var(--muted)]/50 p-3 text-sm">
                    {selectedScene.extracted_summary}
                  </p>
                )}
                <div className="space-y-3">
                  {selectedScene.cards.length === 0 ? (
                    <p className="text-sm text-[var(--muted-foreground)]">
                      当前场景暂无关联词卡（若提炼仍在排队可稍后点击刷新）。
                    </p>
                  ) : (
                    selectedScene.cards.map((card) => (
                      <VocabCardItem
                        key={card.id}
                        card={card}
                        languageKey={profile.language_key}
                        reviewingId={reviewingId}
                        onReview={handleReviewCard}
                      />
                    ))
                  )}
                </div>
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent className="pt-5 text-sm text-[var(--muted-foreground)]">
                点击左侧任意场景，查看脱敏图片、提炼摘要与关联词卡。
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle>词库检索与 FSRS 队列（{vocabItems.length}）</CardTitle>
              <CardDescription>
                支持法语去重音检索（如搜 `arret` 命中 `arrêt`）与中文释义检索。
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[var(--muted-foreground)]" />
                <input
                  type="text"
                  value={vocabQuery}
                  onChange={(event) => setVocabQuery(event.target.value)}
                  placeholder="搜索词条、例句或中文释义"
                  className="h-8 rounded-lg border border-[var(--border)] bg-[var(--card)] pl-8 pr-3 text-xs outline-none focus:ring-2 focus:ring-stone-400"
                />
              </div>
              <Button
                size="sm"
                variant={dueOnly ? "default" : "outline"}
                onClick={() => setDueOnly((prev) => !prev)}
              >
                {dueOnly ? "仅看今日到期" : "全部词卡"}
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {vocabError && <p className="text-xs text-amber-700">{vocabError}</p>}
          {vocabItems.length === 0 ? (
            <p className="text-sm text-[var(--muted-foreground)]">
              当前筛选条件下暂无词卡。
            </p>
          ) : (
            <>
              <div className="grid gap-3 md:grid-cols-2">
                {vocabItems.map((card) => (
                  <VocabCardItem
                    key={card.id}
                    card={card}
                    languageKey={profile.language_key}
                    reviewingId={reviewingId}
                    onReview={handleReviewCard}
                  />
                ))}
              </div>
              {vocabNextCursor !== null && (
                <div className="flex justify-center pt-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={loadingMoreVocab}
                    onClick={() => void handleLoadMoreVocab()}
                  >
                    {loadingMoreVocab ? "加载中..." : "加载更多词卡"}
                  </Button>
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
