import { BrainCircuit, FileDown } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export function MemoryView() {
  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-2.5">
          <h1 className="text-2xl font-semibold tracking-tight">记忆面板</h1>
          <Badge variant="secondary">M1.4 即将上线</Badge>
        </div>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          透明查看学习者语种画像、FSRS 词卡掌握分布与单向 Obsidian Markdown 导出状态。
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <BrainCircuit className="h-4 w-4" />
              FSRS 记忆曲线与长期画像
            </CardTitle>
            <CardDescription>
              后端已落地 `fsrs` 调度封装与 `vocab_cards` / `review_logs` 严格表结构。
            </CardDescription>
          </CardHeader>
          <CardContent className="text-sm text-[var(--muted-foreground)]">
            支持手动纠偏兴趣标签与薄弱项，并通过 FTS5 检索英法双语词汇与例句。
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <FileDown className="h-4 w-4" />
              Obsidian 单向导出
            </CardTitle>
            <CardDescription>
              SQLite 保持唯一真相源，导出文件通过临时文件原子写入并按 SHA-256 对账。
            </CardDescription>
          </CardHeader>
          <CardContent className="text-sm text-[var(--muted-foreground)]">
            导出目录位于 `exports/`，可在 Obsidian 中作为只读知识库直接查阅。
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
