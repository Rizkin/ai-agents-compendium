"""Synthetic validator fixtures for the C-13 pipeline tests, and a subprocess entry
that registers them before running the pipeline CLI. Synthetic fixtures only."""

import sys
from typing import Literal

from pydantic import BaseModel, Field

from compendium.pipeline.validate import register


class SynthAnswer(BaseModel):
    answer: Literal["ok"]
    prompt_chars: int = Field(ge=0)


def prompt_chars_positive(output):
    if output.get("prompt_chars", 0) <= 0:
        return "prompt_chars must be positive"
    return None


register("synth", SynthAnswer, [prompt_chars_positive])


def main(argv=None):
    from compendium.pipeline.cli import main as cli_main

    return cli_main(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
