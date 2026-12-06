from base64 import b64encode
from typing import Any, Literal

from anyio import CancelScope, get_cancelled_exc_class
from anyio.abc import TaskGroup
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.core.llm import LlmClient, ModelTier
from app.core.media import resolve_managed_media_path
from app.core.memory import utc_now_us
from app.core.plugin_loader import PackRegistry
from app.core.prompts import render_prompt
from app.db.engine import immediate_transaction, open_sqlite_connection
from app.services.extraction import parse_scene_extraction_json, persist_scene_extraction


class SceneExtractionError(ValueError):
    pass


# [导读] 从 SQLite 领取场景任务，在事务外调用模型，并记录可轮询的结果。
class JobRunner:
    def __init__(
        self, settings: Settings, llm_client: LlmClient, packs: PackRegistry, tasks: TaskGroup,
    ) -> None:
        self.settings = settings
        self.llm_client = llm_client
        self.packs = packs
        self.tasks = tasks
        self._scheduled: set[str] = set()

    async def resume_queued(self) -> None:
        for job_id in await run_in_threadpool(self._recover_queued_job_ids):
            self.enqueue_scene_extract(job_id)

    def enqueue_scene_extract(self, job_id: str) -> None:
        if job_id not in self._scheduled:
            self.tasks.start_soon(self._run_scene_extract, job_id)
            self._scheduled.add(job_id)

    async def _run_scene_extract(self, job_id: str) -> None:
        claimed = False
        try:
            claimed = await run_in_threadpool(self._claim, job_id)
            if not claimed:
                return
            scene, tier, messages = await run_in_threadpool(self._prepare_request, job_id)
            if not self.llm_client.resolve_route(tier).configured:
                raise SceneExtractionError(f"未配置 {tier} 模型或其凭证")
            try:
                completion = await self.llm_client.complete(tier, messages)
            except Exception as exc:
                # [约束] 供应商错误正文可能包含请求或凭证，只公开错误类型。
                raise SceneExtractionError(f"{tier} 模型调用失败（{type(exc).__name__}）") from None
            content = completion.choices[0].message.content if completion.choices else None
            if not isinstance(content, str):
                raise SceneExtractionError("场景提炼模型未返回文本结果")
            try:
                output = parse_scene_extraction_json(content, scene["language_key"])
            except ValueError:
                raise SceneExtractionError("场景提炼模型返回的 JSON 不符合当前语种的结构") from None
            await run_in_threadpool(
                persist_scene_extraction, self.settings.db_path, scene["id"], scene["profile_id"],
                output, job_id=job_id,
            )
        except get_cancelled_exc_class():
            if claimed:
                with CancelScope(shield=True):
                    await run_in_threadpool(self._finish_incomplete, job_id, "queued", None)
            raise
        except Exception as exc:
            message = str(exc) if isinstance(exc, SceneExtractionError) else f"场景提炼失败（{type(exc).__name__}）"
            with CancelScope(shield=True):
                await run_in_threadpool(
                    self._finish_incomplete, job_id, "failed", message, expected="running" if claimed else "queued",
                )
        finally:
            self._scheduled.discard(job_id)

    # [导读] 重启后回收中断的场景任务，保留已用完的尝试次数。
    def _recover_queued_job_ids(self) -> list[str]:
        with open_sqlite_connection(self.settings.db_path) as conn, immediate_transaction(conn):
            now_us = utc_now_us()
            recovered = conn.execute(
                """
                UPDATE jobs
                SET status = CASE WHEN attempts < max_attempts THEN 'queued' ELSE 'failed' END,
                    error_message = CASE WHEN attempts < max_attempts THEN NULL ELSE ? END,
                    updated_at_us = ?
                WHERE job_type = 'scene_extract' AND status = 'running'
                RETURNING profile_id, json_extract(payload_json, '$.scene_id') AS scene_id, status
                """,
                ("场景提炼在服务中断时已用完尝试次数", now_us),
            ).fetchall()
            conn.executemany(
                """
                UPDATE scenes SET extract_status = ?, version = version + 1, updated_at_us = ?
                WHERE id = ? AND profile_id = ?
                """,
                [(row["status"], now_us, row["scene_id"], row["profile_id"]) for row in recovered],
            )
            return [
                row["id"]
                for row in conn.execute(
                    """
                    SELECT id FROM jobs WHERE job_type = 'scene_extract' AND status = 'queued'
                    ORDER BY created_at_us, id
                    """
                )
            ]

    def _claim(self, job_id: str) -> bool:
        return self._change_state(job_id, "queued", "running", None)

    def _finish_incomplete(
        self,
        job_id: str,
        status: Literal["queued", "failed"],
        message: str | None,
        *,
        expected: Literal["queued", "running"] = "running",
    ) -> None:
        self._change_state(job_id, expected, status, message)

    def _change_state(
        self,
        job_id: str,
        expected: Literal["queued", "running"],
        status: Literal["queued", "running", "failed"],
        message: str | None,
    ) -> bool:
        with open_sqlite_connection(self.settings.db_path) as conn, immediate_transaction(conn):
            now_us = utc_now_us()
            row = conn.execute(
                """
                UPDATE jobs SET status = :status, error_message = :message,
                    attempts = attempts + (:status = 'running'), updated_at_us = :now_us
                WHERE id = :id AND job_type = 'scene_extract' AND status = :expected
                RETURNING profile_id, json_extract(payload_json, '$.scene_id') AS scene_id
                """,
                {"status": status, "message": message, "now_us": now_us, "id": job_id, "expected": expected},
            ).fetchone()
            if row is not None:
                conn.execute(
                    """
                    UPDATE scenes SET extract_status = ?, version = version + 1, updated_at_us = ?
                    WHERE id = ? AND profile_id = ?
                    """,
                    (status, now_us, row["scene_id"], row["profile_id"]),
                )
            return row is not None

    def _prepare_request(self, job_id: str) -> tuple[dict[str, Any], ModelTier, list[dict[str, Any]]]:
        with open_sqlite_connection(self.settings.db_path) as conn:
            row = conn.execute(
                """
                SELECT s.id, s.profile_id, s.source_type, s.title, s.raw_text,
                    p.language_key, p.cefr_level, m.rel_path, m.mime_type
                FROM jobs j
                JOIN scenes s ON s.profile_id = j.profile_id AND s.id = json_extract(j.payload_json, '$.scene_id')
                JOIN user_profiles p ON p.id = s.profile_id
                LEFT JOIN media_assets m ON m.id = s.media_asset_id AND m.profile_id = s.profile_id
                    AND m.deleted_at_us IS NULL
                WHERE j.id = ? AND j.status = 'running'
                """,
                (job_id,),
            ).fetchone()
        if row is None:
            raise SceneExtractionError("提炼任务关联的场景不存在")
        scene = dict(row)
        pack = self.packs.packs[f'lang-{scene["language_key"]}']
        prompt = render_prompt(self.settings.prompts_dir, "scene_extract.j2", {
            **scene, "pack_features": pack.manifest.features.model_dump(mode="json"),
        })

        messages: list[dict[str, Any]] = [{"role": "system", "content": prompt}]
        instruction = "请按要求提炼这个学习场景。"
        if scene["source_type"] == "diary":
            messages.append({"role": "user", "content": instruction})
            return scene, "fast", messages
        if scene["source_type"] != "photo":
            raise SceneExtractionError("场景来源不支持提炼")
        if scene["rel_path"] is None:
            raise SceneExtractionError("照片场景缺少受管图片")
        path = resolve_managed_media_path(self.settings.data_dir, scene["rel_path"])
        image_base64 = b64encode(path.read_bytes()).decode("ascii")
        url = f'data:{scene["mime_type"]};base64,{image_base64}'
        messages.append({"role": "user", "content": [
            {"type": "text", "text": instruction}, {"type": "image_url", "image_url": {"url": url}},
        ]})
        return scene, "vision", messages
