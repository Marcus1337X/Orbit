import asyncio
import json
import math
import subprocess
import sys
import unicodedata
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

RUNNER = """
import json, sys
from pathlib import Path
scope = {"__name__": "orbit_script"}
exec(compile(sys.stdin.read(), "<脚本>", "exec"), scope)
result = scope["main"]()
Path(sys.argv[1]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
"""


async def run_script(code, log):
    with TemporaryDirectory(prefix="orbit-script-") as temp:
        output = Path(temp) / "result.json"
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-X", "utf8", "-u", "-c", RUNNER, str(output),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            process.stdin.write(code.encode("utf-8"))
            process.stdin.close()
            async for line in process.stdout:
                log(line.decode("utf-8", "replace").rstrip("\r\n"))
            if await process.wait() or not output.exists():
                raise ValueError("脚本执行失败，请查看日志")
            return json.loads(output.read_text(encoding="utf-8"))
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


def key_fields(inputs):
    if inputs["action"] == "按键":
        return {"action", "key"}
    return {"action", "source", "clear", "script" if inputs["source"] == "脚本输出" else "text"}


def required(value):
    if not value:
        raise ValueError("请填写内容或选择脚本")
    return value


_MODIFIERS = {"Ctrl": "Control", "Control": "Control", "Alt": "Alt", "Shift": "Shift",
              "Meta": "Meta", "Win": "Meta"}
_NAMED = {
    "Enter", "Escape", "Tab", "Space", "Backspace", "Delete", "Insert", "Home", "End",
    "PageUp", "PageDown", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "CapsLock",
    "NumLock", "ScrollLock", "PrintScreen", "Pause", "ContextMenu",
    "NumpadAdd", "NumpadSubtract", "NumpadDivide", "NumpadMultiply", "NumpadDecimal", "NumpadEnter",
    *(f"F{i}" for i in range(1, 25)), *(f"Numpad{i}" for i in range(10)),
}


def _keys(value):
    # 加号本身可作为主键，例如 Ctrl++。
    if value == "+":
        return ["+"]
    parts = value[:-2].split("+") + ["+"] if value.endswith("++") else value.split("+")
    mods = [part.strip() for part in parts[:-1]]
    key = parts[-1].strip()
    if not key or any(mod not in _MODIFIERS for mod in mods):
        raise ValueError("请指定一个主键，组合键示例为 Ctrl+Shift+A")
    keys = [_MODIFIERS[mod] for mod in mods]
    if key in _MODIFIERS:
        if mods:
            raise ValueError("组合键缺少主键")
        key = _MODIFIERS[key]
    elif key not in _NAMED and not (len(key) == 1 and key.isascii() and key.isprintable()):
        raise ValueError("按键名称无效")
    if len(set(keys)) != len(keys):
        raise ValueError("修饰键不能重复")
    return keys + [key.lower() if mods and len(key) == 1 else key]


def validate_key(value):
    _keys(value)
    return value


def _sample(rng, median, spread, low, high):
    while True:
        ms = rng.lognormvariate(math.log(median), spread)
        if low <= ms <= high:
            return ms


@asynccontextmanager
async def _held(keyboard):
    # 先登记再发送，确保在等待浏览器确认按下时被取消也会尝试释放。
    held = {}
    try:
        yield held
    finally:
        async with AsyncExitStack() as cleanup:
            for key in held:
                cleanup.push_async_callback(keyboard.up, key)


async def _press(run, key, rng):
    keyboard = run.page.keyboard
    async with _held(keyboard) as held:
        for part in _keys(key):
            if held:
                await run.delay(_sample(rng, 40, .35, 15, 115))
            held[part] = None
            await keyboard.down(part)
        await run.delay(_sample(rng, 80, .32, 35, 210))
        for part in reversed(list(held)):
            await keyboard.up(part)
            del held[part]
            if held:
                await run.delay(_sample(rng, 35, .35, 12, 100))


# 浏览器在同一 JS 上下文中切分字素并保存光标和选区；不把已有内容带回 Python。
_EDIT = r"""([text, clear]) => {
    function active() {
        let el = document.activeElement;
        while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
        return el;
    }
    const el = active(), rich = el?.isContentEditable;
    const editable = () => el && active() === el && !el.matches(':disabled,[readonly]') &&
        (rich ? el.isContentEditable : el.matches('textarea,input'));
    if (!editable() || (!rich && el.tagName === 'INPUT' &&
        !['text','password','search','url','tel','email','number'].includes(el.type)))
        throw Error('请先选中可编辑的输入框');
    if (el.tagName === 'INPUT' && /[\r\n]/.test(text))
        throw Error('单行输入框不支持换行');
    const read = () => rich ? el.innerText : el.value;
    const original = read();
    let expected = text;
    if (!clear && original.length) {
        let start = el.selectionStart, end = el.selectionEnd;
        if (rich) {
            const selection = el.getRootNode().getSelection?.() || window.getSelection();
            if (!selection.rangeCount || !el.contains(selection.anchorNode) ||
                !el.contains(selection.focusNode)) throw Error('无法确定文字选区');
            const range = selection.getRangeAt(0), prefix = range.cloneRange();
            prefix.selectNodeContents(el);
            prefix.setEnd(range.startContainer, range.startOffset);
            start = prefix.toString().length;
            end = start + range.toString().length;
            if (el.textContent !== original) throw Error('无法核对富文本选区，请先清空原文');
        }
        if (start == null || end == null) throw Error('无法确定插入位置，请先清空原文');
        expected = original.slice(0, start) + text + original.slice(end);
    }
    const segmenter = new Intl.Segmenter(undefined, {granularity: 'grapheme'});
    return {
        clusters: Array.from(segmenter.segment(text), item => item.segment),
        editable,
        cleared: () => read() === '',
        verified: () => read() === expected,
    };
}"""


def _timeline(clusters, rng):
    # 每个字素使用独立的按下间隔和持续时间。局部节奏按均值回归过程平滑变化。
    base = rng.uniform(115, 180)
    tempo = 0.0
    start = 0.0
    events = []
    for i, char in enumerate(clusters):
        following = clusters[i + 1] if i + 1 < len(clusters) else ""
        category = unicodedata.category(char[0])[0]
        tempo = min(.42, max(-.42, .89 * tempo + rng.gauss(0, .075)))
        factor = .82 if char == following else 1.18 if category in ("S", "P") else 1
        interval = _sample(rng, base * math.exp(tempo) * factor, .29, 52, 430)
        if char in ("\n", "\r", "\r\n"):
            interval += rng.uniform(320, 940) if following.startswith(("\n", "\r")) else rng.uniform(170, 470)
        elif category == "P" or char.isspace():
            interval += rng.uniform(45, 210) if category == "P" else rng.uniform(10, 75)
        elif rng.random() < min(.06, i / 2000):
            interval += rng.uniform(120, 340) if rng.random() < .8 else rng.uniform(410, 950)
        if len(char) == 1 and char.isascii() and char.isprintable():
            hold = _sample(rng, 82, .34, 30, 185)
            # 仅允许不同字母的物理按键重叠，避免同键重复按下。
            overlap = char.isalpha() and following.isascii() and following.isalpha() and char.lower() != following.lower()
            events.append((start, "down", char))
            events.append((start + min(hold, interval + (25 if overlap else -5)), "up", char))
        else:
            events.append((start, "insert", char))
        start += interval
    return sorted(events)


async def _type(run, text, clear, rng):
    keyboard = run.page.keyboard
    field = await run.page.evaluate_handle(_EDIT, [text, clear])
    try:
        clusters = await field.evaluate("f => f.clusters")
        if "".join(clusters) != text:
            raise ValueError("浏览器无法完整接收指定文本")
        events = _timeline(clusters, rng)
        if events and not run.current.timeout and not run.flow.timeout:
            run.deadline.reschedule(run.deadline.when() + events[-1][0] / 1000)
        if clear:
            await _press(run, "Ctrl+a", rng)
            if not await field.evaluate("f => f.editable()"):
                raise ValueError("输入焦点已改变")
            await _press(run, "Backspace", rng)
            if not await field.evaluate("f => f.editable() && f.cleared()"):
                raise ValueError("未能清空原文")
        previous = 0
        async with _held(keyboard) as held:
            for at, action, char in events:
                await run.delay(at - previous)
                previous = at
                if action == "up":
                    await keyboard.up(char)
                    del held[char]
                    continue
                if not await field.evaluate("f => f.editable()"):
                    raise ValueError("输入焦点已改变")
                if action == "down":
                    held[char] = None
                    await keyboard.down(char)
                else:
                    await keyboard.insert_text(char)
        if not await field.evaluate("f => f.verified()"):
            raise ValueError("输入结果与原文不一致，请检查输入框的字符及长度限制")
    finally:
        await field.dispose()


async def key_action(run, action, **params):
    rng = Random()
    if action == "按键":
        await _press(run, params["key"], rng)
        return params["key"]
    if params["source"] == "脚本输出":
        code = run.scripts.get(params["script"])
        if code is None:
            raise ValueError("脚本不存在")
        value = await run_script(code, run.debug)
        if value is None:
            raise ValueError("main() 没有返回值")
        text = str(value)
    else:
        text = params["text"]
    await _type(run, text, params["clear"] == "是", rng)
    return text
