"""One LLM call used by every demo.

Uses the Anthropic API when ANTHROPIC_API_KEY is set (how clients run it),
otherwise falls back to the local `claude` CLI (how the demos were generated).
"""
import os
import subprocess

MODEL = "claude-sonnet-5-5"


def ask(prompt: str, system: str = "") -> str:
    if os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic

        msg = anthropic.Anthropic().messages.create(
            model=MODEL,
            max_tokens=4000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return msg.content[0].text
    full = f"{system}\n\n{prompt}" if system else prompt
    out = subprocess.run(
        ["claude", "-p", "--model", "sonnet", full],
        capture_output=True, text=True, timeout=600,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "claude CLI failed")
    return out.stdout.strip()
