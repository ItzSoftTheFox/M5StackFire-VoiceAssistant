"""Mac-only demo of the voice assistant, no M5Stack and no API keys needed.

Pipeline: macOS mic + SFSpeechRecognizer (mac_stt) -> hybrid RAG over school
documents -> local `claude -p` CLI (streamed) -> macOS `say` per sentence.

Usage (from the repository root):
    pc_gateway/.venv/bin/python -B mac_demo/mac_demo.py           # voice mode
    pc_gateway/.venv/bin/python -B mac_demo/mac_demo.py --text    # type questions
Options: --no-rag, --model haiku|sonnet|opus, --voice Zuzana, --locale cs-CZ
"""
import argparse
import asyncio
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from rich.console import Console

DEMO_DIR = Path(__file__).resolve().parent
ROOT = DEMO_DIR.parent
sys.path.insert(0, str(ROOT / "pc_gateway"))

STT_APP = DEMO_DIR / "MacSTT.app"
SYSTEM_PROMPT = """Jsi přátelský hlasový asistent pro školu EDUCAnet Brno.
Odpovídej stručně (nejvýše 3–4 věty) a jasně česky. Tvoje odpověď bude přečtena
nahlas syntezátorem řeči, proto nepoužívej Markdown, odrážky, emoji ani URL.
Pokud ti je poskytnut kontext z dokumentů, použij ho k přesné odpovědi.
Pokud odpověď v kontextu není, odpověz podle svých znalostí, ale upozorni na to."""
HISTORY_TURNS = 3
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
console = Console()


def clean_for_speech(text):
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


_pending_enter = None


def enter_pressed():
    """One shared stdin reader, so an Enter typed during playback is not lost."""
    global _pending_enter
    if _pending_enter is None or _pending_enter.done():
        _pending_enter = asyncio.create_task(asyncio.to_thread(sys.stdin.readline))
    return _pending_enter


async def wait_enter(prompt):
    global _pending_enter
    console.print(prompt, end="")
    line = await enter_pressed()
    _pending_enter = None
    if not line:
        raise EOFError
    return line


async def listen(locale):
    """Run MacSTT.app via `open` (own TCC identity); Enter stops early."""
    with tempfile.TemporaryDirectory() as tmp:
        out, partial, stop = (Path(tmp) / n for n in ("out.txt", "partial.txt", "stop"))
        proc = await asyncio.create_subprocess_exec(
            "open", "-W", "-n", "-g", str(STT_APP), "--args",
            "--out", str(out), "--partial", str(partial), "--stop-file", str(stop),
            "--locale", locale)
        console.print("[bold magenta]🎙  Mluv…[/] [dim](Enter = konec, jinak stačí chvíli mlčet)[/]")
        enter = enter_pressed()
        shown = ""
        while proc.returncode is None:
            if enter.done():
                stop.touch()
            if partial.exists():
                text = partial.read_text().strip()
                if text != shown:
                    shown = text
                    sys.stdout.write(f"\r\033[K… {text}")
                    sys.stdout.flush()
            try:
                await asyncio.wait_for(proc.wait(), 0.1)
            except asyncio.TimeoutError:
                pass
        if shown:
            sys.stdout.write("\r\033[K")
        if enter.done():
            global _pending_enter
            _pending_enter = None  # consumed as "stop recording"
        result = out.read_text().strip() if out.exists() else ""
        if result.startswith("ERROR:"):
            raise RuntimeError(result[6:].strip())
        return result


async def speaker(queue, voice):
    while True:
        sentence = await queue.get()
        if sentence is None:
            return
        text = clean_for_speech(sentence)
        if text:
            proc = await asyncio.create_subprocess_exec("say", "-v", voice, text)
            await proc.wait()


async def ask_claude(prompt, model, on_sentence):
    """Stream a reply from the local Claude CLI; call on_sentence per sentence."""
    cmd = [
        "claude", "-p", prompt, "--model", model,
        "--system-prompt", SYSTEM_PROMPT,
        "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
        "--setting-sources", "", "--no-session-persistence",
        "--output-format", "stream-json", "--verbose", "--include-partial-messages",
    ]
    # Neutral cwd so no project CLAUDE.md / settings leak into the demo.
    with tempfile.TemporaryDirectory() as cwd:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=1 << 22)
        buffer, full = "", ""
        async for raw in proc.stdout:
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "stream_event":
                delta = event["event"].get("delta", {})
                if delta.get("type") == "text_delta":
                    token = delta["text"]
                    full += token
                    buffer += token
                    console.print(token, end="", style="bold green", markup=False, highlight=False)
                    parts = SENTENCE_END.split(buffer)
                    for sentence in parts[:-1]:
                        on_sentence(sentence)
                    buffer = parts[-1]
            elif event.get("type") == "result" and event.get("is_error"):
                raise RuntimeError(f"claude CLI error: {event.get('result')}")
        await proc.wait()
        if proc.returncode != 0 and not full:
            err = (await proc.stderr.read()).decode().strip()
            raise RuntimeError(f"claude CLI exited {proc.returncode}: {err}")
        if buffer.strip():
            on_sentence(buffer)
        console.print()
        return full


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--text", action="store_true", help="type questions instead of speaking")
    parser.add_argument("--no-rag", action="store_true", help="skip document retrieval")
    parser.add_argument("--model", default="haiku", help="Claude model alias (default: haiku)")
    parser.add_argument("--voice", default="Zuzana", help="macOS voice (say -v '?')")
    parser.add_argument("--locale", default="cs-CZ", help="speech recognition locale")
    args = parser.parse_args()

    if not shutil.which("claude"):
        sys.exit("claude CLI not found on PATH.")
    if not args.text and not STT_APP.exists():
        sys.exit(f"Missing {STT_APP}; run mac_demo/build.sh first.")

    retriever = None
    if not args.no_rag:
        with console.status("Načítám znalostní bázi (první start indexuje dokumenty, může trvat pár minut)…"):
            from rag_engine import initialize_rag
            retriever = await asyncio.to_thread(initialize_rag)

    console.rule("[bold]EDUCAnet hlasový asistent — Mac demo")
    console.print(f"STT: macOS ({args.locale}) · LLM: claude -p --model {args.model} · TTS: say -v {args.voice}")
    console.print("[dim]Ctrl+C = konec." + ("" if args.text else " Enter = začít mluvit.") + "[/]\n")

    history = []
    while True:
        if args.text:
            question = (await asyncio.to_thread(input, "Ty: ")).strip()
        else:
            await wait_enter("⏎ Stiskni Enter a mluv… ")
            try:
                question = await listen(args.locale)
            except RuntimeError as exc:
                console.print(f"[bold red]STT:[/] {exc}")
                continue
            console.print(f"[bold cyan]Ty:[/] {question}" if question else "[yellow]Nic jsem neslyšel.[/]")
        if not question:
            continue

        context, sources = "", []
        if retriever is not None:
            docs = await retriever.ainvoke(question)
            context = "\n\n".join(doc.page_content for doc in docs)
            sources = sorted({Path(d.metadata["source"]).name for d in docs if d.metadata.get("source")})
        recent = "\n".join(f"Uživatel: {q}\nAsistent: {a}" for q, a in history[-HISTORY_TURNS:])
        prompt = (
            (f"Předchozí konverzace:\n{recent}\n\n" if recent else "")
            + (f"Kontext z dokumentů školy:\n{context}\n\n" if context else "")
            + f"Otázka uživatele: {question}"
        )

        queue = asyncio.Queue()
        speak_task = asyncio.create_task(speaker(queue, args.voice))
        console.print("[bold green]AI:[/] ", end="")
        try:
            answer = await ask_claude(prompt, args.model, queue.put_nowait)
        except Exception as exc:
            console.print(f"\n[bold red]Chyba:[/] {exc}")
            answer = ""
        queue.put_nowait(None)
        await speak_task
        if sources:
            console.print(f"[dim]Zdroje: {', '.join(sources)}[/]")
        console.print()
        if answer:
            history.append((question, answer))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        console.print("\nNashle!")
