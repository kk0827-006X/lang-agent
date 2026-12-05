from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from fsrs import Card, Rating, Scheduler, State

FSRS_CODEC_VERSION = 1


@dataclass(frozen=True, slots=True)
class FsrsReviewOutcome:
    fsrs_card_json: str
    fsrs_due_at_us: int
    fsrs_log_json: str
    reviewed_at_us: int
    fsrs_codec_version: int = FSRS_CODEC_VERSION


def datetime_to_us(dt: datetime) -> int:
    aware = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return int(round(aware.timestamp() * 1_000_000))


def us_to_datetime(ts_us: int) -> datetime:
    return datetime.fromtimestamp(ts_us / 1_000_000, tz=UTC)


def utc_now_us() -> int:
    return datetime_to_us(datetime.now(UTC))


# [导读] 为新建词卡生成初始 FSRS 记忆状态，并同步投影下次复习时间
def create_initial_card_state(
    card_pk: int,
    now: datetime | None = None,
) -> tuple[str, int]:
    if card_pk < 1:
        raise ValueError(f"card_pk 必须为正整数，当前为: {card_pk}")
    due_dt = (
        (now.astimezone(UTC) if now.tzinfo is not None else now.replace(tzinfo=UTC))
        if now is not None
        else datetime.now(UTC)
    )
    card = Card(card_id=card_pk, due=due_dt)
    return card.to_json(), datetime_to_us(card.due)


# [导读] FSRS 复习调度核心：根据用户评分（1-4）计算下次复习间隔与记忆状态快照
def schedule_card_review(
    fsrs_card_json: str,
    rating_value: int,
    reviewed_at: datetime | None = None,
) -> FsrsReviewOutcome:
    if rating_value not in (1, 2, 3, 4):
        raise ValueError(f"FSRS rating 必须在 1..4 之间，当前为: {rating_value}")

    card = Card.from_json(fsrs_card_json)
    rating = Rating(rating_value)
    review_dt = (
        (
            reviewed_at.astimezone(UTC)
            if reviewed_at.tzinfo is not None
            else reviewed_at.replace(tzinfo=UTC)
        )
        if reviewed_at is not None
        else datetime.now(UTC)
    )

    scheduler = Scheduler()
    updated_card, review_log = scheduler.review_card(
        card,
        rating,
        review_datetime=review_dt,
    )
    return FsrsReviewOutcome(
        fsrs_card_json=updated_card.to_json(),
        fsrs_due_at_us=datetime_to_us(updated_card.due),
        fsrs_log_json=review_log.to_json(),
        reviewed_at_us=datetime_to_us(review_log.review_datetime),
        fsrs_codec_version=FSRS_CODEC_VERSION,
    )


# [约束] py-fsrs 新卡默认就是 Learning，前端展示的 New 状态必须由未复习过派生
def derive_ui_state(
    fsrs_card_json: str,
    last_review_at_us: int | None,
) -> Literal["New", "Learning", "Review"]:
    if last_review_at_us is None:
        return "New"
    card = Card.from_json(fsrs_card_json)
    if card.state == State.Review:
        return "Review"
    return "Learning"
