"""Command-line interface for agent-ai-ask."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import httpx

from ..core.models import LANGUAGES
from .orchestrator import Orchestrator


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-ai-ask",
        description="Ask a question about a plot through the Qatra API.",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("QATRA_API_URL", "http://localhost:8000"),
        help="Qatra API base URL (default: QATRA_API_URL or localhost:8000)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("QATRA_ACCESS_TOKEN"),
        help="Farmer access token (default: QATRA_ACCESS_TOKEN)",
    )
    parser.add_argument(
        "--plot-id",
        default=os.environ.get("QATRA_PLOT_ID"),
        help="Public plot ID (default: QATRA_PLOT_ID)",
    )
    parser.add_argument(
        "--language",
        choices=LANGUAGES,
        help="Optional answer language",
    )
    parser.add_argument(
        "--interactive",
        "-i",
        action="store_true",
        help="Start interactive multi-turn conversation mode",
    )
    parser.add_argument(
        "--batch",
        "-b",
        nargs="+",
        help="Ask multiple questions in parallel (provide questions as separate arguments)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="Maximum retry attempts with reflection (default: 3)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=5,
        help="Max concurrent requests for batch mode (default: 5)",
    )
    parser.add_argument("question", nargs="*", help="Question text")
    return parser


async def _run_interactive(orchestrator: Orchestrator) -> int:
    print("Interactive mode. Type 'exit' or 'quit' to end. Type 'clear' to reset context.")
    while True:
        try:
            question = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        if question.lower() in ("exit", "quit"):
            break
        if question.lower() == "clear":
            try:
                await orchestrator.clear_context()
            except httpx.HTTPError as exc:
                print(f"Could not clear server context ({type(exc).__name__}).", file=sys.stderr)
            else:
                print("Conversation context cleared.")
            continue

        try:
            result = await orchestrator.ask(question)
            print(result.answer)
            if result.source == "fallback":
                print("Warning: LLM fallback used; local grounded answer shown.", file=sys.stderr)
        except httpx.HTTPStatusError as exc:
            print(f"API error: HTTP {exc.response.status_code}", file=sys.stderr)
        except httpx.HTTPError as exc:
            print(f"Request failed: {type(exc).__name__}", file=sys.stderr)
        except ValueError as exc:
            print(f"Invalid response: {exc}", file=sys.stderr)
    return 0


async def _run_batch(orchestrator: Orchestrator, questions: list[str]) -> int:
    results = await orchestrator.ask_batch(questions)
    for i, (q, r) in enumerate(zip(questions, results), 1):
        print(f"\n--- Question {i}: {q} ---")
        print(r.answer)
        if r.source == "fallback":
            print("Warning: LLM fallback used.", file=sys.stderr)
        elif r.source == "error":
            print(f"Error: {r.note}", file=sys.stderr)
    return int(any(r.source == "error" for r in results))


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)

    if args.max_retries < 1 or args.concurrency < 1:
        parser.error("--max-retries and --concurrency must be positive")
    if sum(bool(mode) for mode in (args.interactive, args.batch, args.question)) > 1:
        parser.error("choose one of a question, --interactive or --batch")
    if not args.token:
        parser.error("provide --token or set QATRA_ACCESS_TOKEN")
    if not args.plot_id:
        parser.error("provide --plot-id or set QATRA_PLOT_ID")

    if args.interactive:
        async def run():
            async with Orchestrator(
                args.api_url,
                args.token,
                args.plot_id,
                args.language,
                max_retries=args.max_retries,
            ) as orch:
                return await _run_interactive(orch)
        return asyncio.run(run())

    if args.batch:
        async def run():
            async with Orchestrator(
                args.api_url,
                args.token,
                args.plot_id,
                args.language,
                max_retries=args.max_retries,
                max_concurrency=args.concurrency,
            ) as orch:
                return await _run_batch(orch, args.batch)
        return asyncio.run(run())

    if not args.question:
        parser.error("provide a question or use --interactive/--batch")

    try:
        from .execution import ask_qatra
        result = ask_qatra(
            args.api_url,
            args.token,
            args.plot_id,
            " ".join(args.question),
            args.language,
        )
    except httpx.HTTPStatusError as exc:
        print(f"Ask Qatra API returned HTTP {exc.response.status_code}.", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"Ask Qatra request failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Invalid Ask Qatra response ({type(exc).__name__}).", file=sys.stderr)
        return 1

    answer = result["answer"]
    print(answer["answer"])
    if answer.get("source") == "fallback":
        print(
            "Warning: the configured LLM did not return a usable response; "
            "the grounded local fallback was used.",
            file=sys.stderr,
        )
    return 0
