import asyncio
import json
import subprocess
import sys
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

KEY_OPTIONS = ("source", "entry", "clear", "char_ms", "key_ms", "pause_every", "pause_ms", "seed")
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
    fields = {"action", "key_ms", "seed"}
    if inputs["action"] == "按键":
        return fields | {"key"}
    fields.update({"source", "entry", "clear"})
    if inputs["source"] == "脚本输出":
        fields.add("script")
    else:
        fields.add("text")
    if inputs["entry"] == "逐字符":
        fields.update({"char_ms", "pause_every", "pause_ms"})
    return fields


def required(value):
    if not value:
        raise ValueError("请填写内容或选择脚本")
    return value


async def key_action(run, action, seed, key_ms, **params):
    keyboard = run.page.keyboard
    rng = Random(f"{seed}:{run.current.id}")

    async def press(key):
        keys = key.split("+") if len(key) > 1 else [key]
        held = []
        try:
            for part in keys:
                k = {"Ctrl": "Control", "Win": "Meta"}.get(part, part)
                await keyboard.down(k)
                held.append(k)
            await run.delay(rng.randint(*key_ms))
        finally:
            for k in reversed(held):
                await keyboard.up(k)

    if action == "按键":
        await press(params["key"])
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
    if not await run.page.evaluate("""() => {
        let el = document.activeElement;
        while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
        return !!el && (el.isContentEditable || (el.matches('input,textarea') && !el.disabled && !el.readOnly))
    }"""):
        raise ValueError("请先点击输入框")
    if params["clear"] == "是":
        await keyboard.press("Control+a")
        await keyboard.press("Backspace")
    if params["entry"] == "一次性":
        await keyboard.insert_text(text)
    else:
        for index, char in enumerate(text):
            if index:
                await run.delay(rng.randint(*params["char_ms"]))
                every = params["pause_every"]
                if every and index % every == 0:
                    await run.delay(rng.randint(*params["pause_ms"]))
            if char.isascii() and char.isprintable():
                await press(char)
            else:
                await keyboard.insert_text(char)
                await run.delay(rng.randint(*key_ms))
    return text
