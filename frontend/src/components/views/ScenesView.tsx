import { ImagePlus, NotebookPen } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export function ScenesView() {
  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-2.5">
          <h1 className="text-2xl font-semibold tracking-tight">生活场景本</h1>
          <Badge variant="secondary">M1.2 即将上线</Badge>
        </div>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          通过受管媒体入库与多模态模型提炼日常图片或随手记中的地道短语与句型。
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ImagePlus className="h-4 w-4" />
              生活截图 / 菜单 / 路牌传图
            </CardTitle>
            <CardDescription>
              后端将校验图片 MIME 与像素上限，自动剥离 EXIF 后存入受管媒体目录。
            </CardDescription>
          </CardHeader>
          <CardContent className="text-sm text-[var(--muted-foreground)]">
            提炼结果支持按英/法语特性标注（法语阴阳性与街头口语对照、英语高频搭配）。
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <NotebookPen className="h-4 w-4" />
              日常经历文字记录
            </CardTitle>
            <CardDescription>
              由 `web_form` 输入插件接入统一入库管道，支持异步提炼并关联 FSRS 词卡。
            </CardDescription>
          </CardHeader>
          <CardContent className="text-sm text-[var(--muted-foreground)]">
            每条场景记录可一键转为对应的受控口语演练剧本。
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
