import { Mic, MessageSquareText } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { PackInfo } from "@/lib/api";

interface SpeakingViewProps {
  packs: PackInfo[];
}

export function SpeakingView({ packs }: SpeakingViewProps) {
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-semibold tracking-tight">口语演练房</h1>
            <Badge variant="secondary">M1.3 接入流式语音</Badge>
          </div>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            以下情景剧本均已通过后端三关校验并实时加载自 `packs/` 目录。
          </p>
        </div>
        <Badge variant="secondary">
          <Mic className="mr-1.5 h-3.5 w-3.5" />
          WS 音频流协议待 M1.3 启用
        </Badge>
      </div>

      <div className="space-y-6">
        {packs.map((pack) => (
          <div key={pack.id} className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold">{pack.display_name}</h2>
              <Badge variant="secondary">{pack.locale}</Badge>
              {pack.features.gender_color_coding && (
                <Badge variant="secondary">阴阳性色彩标注</Badge>
              )}
              {pack.features.liaison_hints && (
                <Badge variant="secondary">连诵提示</Badge>
              )}
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              {pack.scenarios.map((scenario) => (
                <Card key={scenario.id}>
                  <CardHeader>
                    <div className="flex items-start justify-between gap-2">
                      <CardTitle className="flex items-center gap-2">
                        <MessageSquareText className="h-4 w-4 text-[var(--muted-foreground)]" />
                        {scenario.title}
                      </CardTitle>
                      <Badge variant="secondary">
                        {scenario.cefr_range[0]}–{scenario.cefr_range[1]}
                      </Badge>
                    </div>
                    <CardDescription>角色：{scenario.persona_role}</CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-wrap gap-2 text-xs">
                    <Badge variant="secondary">{scenario.stage_count} 个阶段</Badge>
                    <Badge variant="secondary">上限 {scenario.max_rounds} 轮</Badge>
                    <Badge variant="secondary">
                      兜底词卡 {scenario.fallback_vocab_count} 条
                    </Badge>
                  </CardContent>
                </Card>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
