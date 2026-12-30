"""仅在视觉定位时加载 CPU 识别引擎，界面和浏览器线程不参与推理。"""

import asyncio
import base64
import logging
import re
from functools import cache
from pathlib import Path
from threading import Lock


# RapidOCR 3.10.1 的 default_models.yaml，安装包和按需加载共用同一份校验值。
_MODELS = {
    "det": ("PP-OCRv6_det_tiny.onnx", "f42c0fbd294d95eac1a550e131b277dac97462c8025fa4b6c3cec1b7894bd3d5"),
    "rec": ("PP-OCRv6_rec_small.onnx", "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"),
}
_BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6"
_VIEW = "[location.href, performance.timeOrigin, scrollX, scrollY, innerWidth, innerHeight]"
_LOCK = Lock()


def prepare_models():
    import rapidocr
    from rapidocr.utils.download_file import DownloadFile, DownloadFileInput

    directory = Path(rapidocr.__file__).parent / "models"
    paths = {}
    for kind, (name, digest) in _MODELS.items():
        path = directory / name
        if not path.exists():
            DownloadFile.run(DownloadFileInput(
                file_url=f"{_BASE}/{kind}/{name}", save_path=path, sha256=digest,
                logger=logging.getLogger(__name__), verbose=False,
            ))
        if not DownloadFile.check_file_sha256(path, digest):
            raise ValueError(f"视觉定位模型校验失败：{name}")
        paths[kind] = str(path)
    return paths


@cache
def _engine():
    import cv2
    from rapidocr import ModelType, RapidOCR

    cv2.setNumThreads(1)
    models = prepare_models()
    return RapidOCR(params={
        "Global.use_cls": False, "Global.return_word_box": True, "Global.log_level": "warning",
        "Det.model_type": ModelType.TINY, "Det.model_path": models["det"],
        "Rec.model_type": ModelType.SMALL, "Rec.model_path": models["rec"], "Rec.rec_batch_num": 6,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    })


def _matches(lines, text):
    text = " ".join(text.split())
    if not text:
        raise ValueError("请填写目标文字")
    # 拉丁字母和数字按完整单词匹配，中文可匹配连续的几个字。
    left = r"(?<!\w)" if text[0].isascii() and text[0].isalnum() else ""
    right = r"(?!\w)" if text[-1].isascii() and text[-1].isalnum() else ""
    pattern = re.compile(left + "(?=(" + re.escape(text) + ")" + right + ")", re.I | re.ASCII)
    matches = []
    for i, raw in enumerate(lines):
        line = " ".join(raw.split())
        for match in pattern.finditer(line):
            matches.append((i, line, *match.span(1)))
    return matches


class VisualMatchError(ValueError):
    """画面中没有唯一且可靠的文字落点。"""


def _match(lines, words, text):
    matches = _matches(lines, text)
    if not matches:
        raise VisualMatchError(f"当前画面未找到「{text}」")
    if len(matches) > 1:
        raise VisualMatchError(f"「{text}」出现多次，请填写更完整的文字")
    i, line, start, end = matches[0]
    # 词框不含空格。中文和中英混排行返回单字框，纯英文行返回单词框。
    line_words = words[i] if i < len(words) else []
    if "".join(token for token, _, _ in line_words) != line.replace(" ", ""):
        raise VisualMatchError(f"无法确认「{text}」的位置")
    start = len(line[:start].replace(" ", ""))
    end = len(line[:end].replace(" ", ""))
    pos = 0
    points = []
    for token, score, box in line_words:
        stop = pos + len(token)
        if start < stop and pos < end:
            if not score >= 0.8 or box is None or pos < start or stop > end:
                raise VisualMatchError(f"无法准确定位「{text}」")
            points.extend(box)
        pos = stop
    xs, ys = zip(*points)
    return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))


def _decode(data):
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("无法读取网页截图")
    return image


def _scan(data):
    # 流程停止时，后台推理可能还未结束，下一次识别不可并发使用同一引擎。
    with _LOCK:
        engine = _engine()
        image = _decode(data)
        result = engine(image)
        return image, result


def _recognize(data, texts):
    image, result = _scan(data)
    boxes = [_match(result.txts or (), result.word_results or (), text) for text in texts]
    return image, boxes


async def _capture(session):
    result = await session.send("Page.captureScreenshot", {
        "format": "png", "optimizeForSpeed": True, "captureBeyondViewport": False,
    })
    return result["data"]


async def screen_lines(page):
    session = await page.context.new_cdp_session(page)
    try:
        data = await _capture(session)
    finally:
        await session.detach()
    _, result = await asyncio.to_thread(_scan, data)
    return result.txts or ()


async def picked_text(page, point):
    """按实际点击位置识别当前画面最近的一行文字。"""
    view = await page.evaluate("[innerWidth, innerHeight]")
    session = await page.context.new_cdp_session(page)
    try:
        data = await _capture(session)
    finally:
        await session.detach()
    image, result = await asyncio.to_thread(_scan, data)
    sx, sy = image.shape[1] / view[0], image.shape[0] / view[1]
    x, y = point[0] * sx, point[1] * sy
    matches = []
    for index, (line, words) in enumerate(zip(result.txts or (), result.word_results or ())):
        boxes = [point for _, score, box in words if score >= 0.5 and box is not None for point in box]
        if not boxes:
            continue
        left, right = min(p[0] for p in boxes), max(p[0] for p in boxes)
        top, bottom = min(p[1] for p in boxes), max(p[1] for p in boxes)
        dx, dy = max(left - x, 0, x - right), max(top - y, 0, y - bottom)
        matches.append((dx * dx + dy * dy, index, line))
    if not matches:
        raise VisualMatchError("当前画面没有识别到文字")
    matches.sort()
    if matches[0][0] > (24 * max(sx, sy)) ** 2:
        raise VisualMatchError("点击位置附近没有识别到文字")
    if len(matches) > 1 and matches[0][0] == matches[1][0]:
        raise VisualMatchError("点击位置对应多行文字，请靠近目标文字")
    return " ".join(matches[0][2].split())


async def screen_count(page, text):
    return len(_matches(await screen_lines(page), text))


async def matching_lines(page, text):
    lines = await screen_lines(page)
    indices = dict.fromkeys(i for i, *_ in _matches(lines, text))
    return [lines[i] for i in indices]


def _verify(image, boxes, data, width, height):
    import numpy as np

    current = _decode(data)
    h, w = image.shape[:2]
    points = []
    for x0, y0, x1, y1 in boxes:
        if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
            raise ValueError("目标文字超出当前画面")
        if current.shape != image.shape or not np.array_equal(image[y0:y1, x0:x1], current[y0:y1, x0:x1]):
            raise ValueError("定位期间目标文字区域发生变化")
        points.append(((x0 + x1) * width / (2 * w), (y0 + y1) * height / (2 * h)))
    return points


async def visual_points(page, texts: list[str]) -> list[tuple[float, float]]:
    session = await page.context.new_cdp_session(page)

    try:
        view = await page.evaluate(_VIEW)
        image, boxes = await asyncio.to_thread(_recognize, await _capture(session), texts)
        # 再取一帧仅比对目标区域，拖拽的起点、终点共用一次 OCR。
        data = await _capture(session)
        if await page.evaluate(_VIEW) != view:
            raise ValueError("定位期间网页已切换或滚动")
        return await asyncio.to_thread(_verify, image, boxes, data, *view[-2:])
    finally:
        await session.detach()


if __name__ == "__main__":
    prepare_models()
