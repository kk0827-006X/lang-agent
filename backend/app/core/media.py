from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_DIM = 4096
ALLOWED_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}


@dataclass(frozen=True, slots=True)
class StoredMedia:
    rel_path: str
    path: Path
    mime_type: str
    byte_size: int
    width_px: int
    height_px: int
    sha256: str
    exif_stripped: bool = True


def _check_path_component(value: str) -> None:
    if value in {"", ".", ".."} or any(char in value for char in ("/", "\\", "\0")):
        raise ValueError("受管媒体路径包含非法路径段")


# [约束] 受管媒体路径的任何一段都不可通过符号链接跳转。
def resolve_managed_media_path(data_dir: Path, rel_path: str) -> Path:
    root = data_dir.resolve() / "media"
    path = root
    if root.is_symlink():
        raise ValueError("媒体目录不能是符号链接")
    for part in rel_path.split("/"):
        _check_path_component(part)
        path = path / part
        if path.is_symlink():
            raise ValueError("受管媒体路径不能包含符号链接")
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("文件不在受管媒体目录中")
    return resolved


def _clean_image(raw_bytes: bytes) -> tuple[bytes, str, int, int]:
    formats = list(ALLOWED_FORMATS)
    try:
        with Image.open(BytesIO(raw_bytes), formats=formats) as image:
            image_format = image.format
            if image_format not in ALLOWED_FORMATS:
                raise ValueError("图片格式必须是 JPEG、PNG 或 WebP")
            if not (1 <= image.width <= MAX_IMAGE_DIM and 1 <= image.height <= MAX_IMAGE_DIM):
                raise ValueError(f"图片宽高必须各在 1 到 {MAX_IMAGE_DIM} 像素之间")
            image.verify()
        with Image.open(BytesIO(raw_bytes), formats=[image_format]) as image:
            with ImageOps.exif_transpose(image) as oriented:
                transparent = "A" in oriented.getbands() or "transparency" in oriented.info
                mode = "RGBA" if image_format != "JPEG" and transparent else "RGB"
                with oriented.convert(mode) as pixels, Image.new(mode, oriented.size) as clean:
                    clean.paste(pixels)
                    with BytesIO() as buf:
                        clean.save(buf, format=image_format)
                        return buf.getvalue(), image_format, clean.width, clean.height
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("无法解码图片，或图片超过像素限制") from exc


# [导读] 依据实际编码清洗图片，按 EXIF 方向转正后只保存重新编码的像素。
def sanitize_and_store_image(
    raw_bytes: bytes, data_dir: Path, profile_id: str, asset_id: str,
) -> StoredMedia:
    if not 1 <= len(raw_bytes) <= MAX_IMAGE_BYTES:
        raise ValueError("图片不能为空，且不得超过 10 MB")
    _check_path_component(profile_id)
    _check_path_component(asset_id)
    clean_bytes, image_format, width, height = _clean_image(raw_bytes)
    mime_type, extension = ALLOWED_FORMATS[image_format]
    rel_path = f"{profile_id}/{asset_id}{extension}"
    path = resolve_managed_media_path(data_dir, rel_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    temp = NamedTemporaryFile(dir=path.parent, prefix=".media-", delete=False)
    temporary_path = Path(temp.name)
    try:
        with temp:
            temp.write(clean_bytes)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)

    return StoredMedia(
        rel_path=rel_path, path=path, mime_type=mime_type, byte_size=len(clean_bytes),
        width_px=width, height_px=height, sha256=sha256(clean_bytes).hexdigest(),
    )
