"""LLM-based extraction.

Sends each converted paper to a language model through LiteLLM and asks for
the populations as structured data. The instruction, the answer form and the
vocabulary are rendered from the catalogue definition (``panda_db.catalog``),
so a new catalogue needs no change here. The model may answer with a tool
call or with a plain JSON object; both are read. Without a model or a
gateway the step is skipped, not failed, so the pipeline still works with
rule mentions only.

Configuration (env vars):
    PAPER_EXTRACTION_MODEL        model to use (default: CHAT_MODEL); without one the step is skipped
    PAPER_EXTRACTION_BASE_URL     LiteLLM gateway URL (default: LITELLM_BASE_URL)
    PAPER_EXTRACTION_API_KEY      API key (default: LITELLM_API_KEY)
    PAPER_EXTRACTION_MAX_TOKENS   cap on the answer length (default 10000)
    PAPER_EXTRACTION_JSON_SCHEMA  1 = ask for the answer as JSON constrained to the schema instead of a tool call

For an Ollama model (``ollama/...`` or ``ollama_chat/...``) the context length
is passed with every request, sized to the paper; Ollama would otherwise cut
the paper to its default 4k tokens without a word.

Usage:
    uv run python -m panda_db.llm_extract [--force]
    uv run python -m panda_db.llm_extract --prompt     # print the rendered instruction, no model call
"""

import json
import os
import sys

import litellm

from panda_db import docling_io
from panda_db.config import ProductLine, selected_lines
from panda_db.catalog import Catalog
from panda_db.extract import resolve_population

litellm.suppress_debug_info = True

_MODEL = os.environ.get("PAPER_EXTRACTION_MODEL") or os.environ.get("CHAT_MODEL")
_BASE_URL = os.environ.get("PAPER_EXTRACTION_BASE_URL") or os.environ.get("LITELLM_BASE_URL")
_API_KEY = os.environ.get("PAPER_EXTRACTION_API_KEY") or os.environ.get("LITELLM_API_KEY")
_MAX_TOKENS = int(os.environ.get("PAPER_EXTRACTION_MAX_TOKENS") or 10000)
_JSON_SCHEMA = os.environ.get("PAPER_EXTRACTION_JSON_SCHEMA", "").lower() in ("1", "true", "yes")

_TOOL_NAME = "record_populations"


def _schema(catalog: Catalog) -> dict:
    """One entry of the answer: page, quote, and one ``<name>_raw`` field per primary attribute."""
    properties = {
        "page": {"type": "integer", "description": f"Page number where this {catalog.mention_noun} is mentioned"},
        "quote": {"type": "string", "description": "Exact sentence(s) mentioning the product, verbatim from the paper"},
    }
    for attr in catalog.primary:
        properties[f"{attr.name}_raw"] = {
            "type": ["string", "null"],
            "description": attr.description or f"{attr.name.replace('_', ' ')} as written",
        }
    return {"type": "object", "properties": properties, "required": ["page", "quote"]}


def _tool(catalog: Catalog) -> dict:
    vendor = " or ".join(catalog.vendor_words)
    return {
        "type": "function",
        "function": {
            "name": _TOOL_NAME,
            "description": (
                f"Record ALL {vendor} {catalog.name} {catalog.mention_noun}s found in the paper as a list. "
                "Call this exactly once. Use an empty list if none are mentioned."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "populations": {
                        "type": "array",
                        "description": f"One entry per distinct {catalog.mention_noun} or product number",
                        "items": _schema(catalog),
                    }
                },
                "required": ["populations"],
            },
        },
    }


def _prompt(catalog: Catalog, json_mode: bool = False) -> str:
    """The instruction, rendered from the definition and the catalogue's vocabulary.
    In JSON mode no tool is offered, so the answer is asked for as a JSON object."""
    vendor = " or ".join(catalog.vendor_words)
    number = next((a for a in catalog.primary if a.kind == "product_number"), None)
    answer = "Reply with" if json_mode else f"Call {_TOOL_NAME} exactly once with"
    noun = catalog.mention_noun
    lines = [f"You are extracting {vendor} {catalog.name} product mentions from a scientific paper.", ""]
    if catalog.description:
        lines += [catalog.description, ""]
    lines += [
        f"{answer} a list of ALL distinct {noun}s found in the paper. "
        f"Each entry in the list is one {noun}" + (" or one product number:" if number else ":"),
    ]
    if number:
        lines.append(f"- If a sentence lists several product numbers, add a SEPARATE entry for each number: "
                     f"same quote, different {number.name}_raw")
    lines += [
        f"- If the same {noun} appears on several pages, include it only once",
        f"- Only include {noun}s made by {vendor} (ignore other brands)",
        f"- If none are mentioned, {answer.lower()} an empty list",
    ]
    if any(a.kind == "diameter" for a in catalog.primary):
        lines.append(
            "- The quote is verbatim, but the attribute fields carry clean values: write the "
            "unit of a diameter as \"µm\" or \"nm\" (\"9 µm\", \"100-150 nm\"), even where the "
            "converted text shows \"µ m\" or \"l m\" for micrometres, and add the unit when "
            "the text gives a bare number whose unit is clear from context"
        )
    lines += ["", "Fields per entry:"]
    lines += [f"  {a.name}_raw: {a.description or a.name.replace('_', ' ') + ' as written'}" for a in catalog.primary]
    lines += ["", f"Known {catalog.name} catalogue vocabulary:"]
    for attr in catalog.primary:
        if attr.kind in ("text", "diameter"):
            lines.append(f"  {attr.name}: {', '.join(catalog.values(attr.name))}")
    if number:
        lines.append(f"  {number.name} format: {catalog.id_length}-digit number, e.g. {catalog.values(number.name)[0]}, "
                     "possibly written with separators")
    lines += [
        "",
        ('Reply with only a JSON object {"populations": [...]}, no other text, whose entries match this schema:'
         if json_mode else
         f"Answer by calling {_TOOL_NAME}. If you cannot call tools, reply with only a JSON object "
         '{"populations": [...]} whose entries match this schema:'),
        json.dumps(_schema(catalog)),
    ]
    return "\n".join(lines)


def _populations(message, catalog: Catalog) -> list[dict]:
    """The raw entries from the model's answer: tool calls first, else JSON in the content."""
    def entries_of(text: str) -> list[dict]:
        found = json.loads(text).get("populations") or []
        return [e for e in found if isinstance(e, dict)]

    entries: list[dict] = []
    parsed = False
    for tc in message.tool_calls or []:
        if tc.function.name != _TOOL_NAME:
            continue
        try:
            entries += entries_of(tc.function.arguments)
            parsed = True
        except (json.JSONDecodeError, AttributeError):
            continue
    if not parsed and message.content:
        text = message.content.strip().strip("`").removeprefix("json").strip()  # a ```json fence, if any
        try:
            entries = entries_of(text)
            parsed = True
        except (json.JSONDecodeError, AttributeError):
            pass
    if not parsed:
        print(f"  WARNING: the answer carried no {_TOOL_NAME} call and no JSON; nothing recorded")
    return entries


def _normalize_population(args: dict, catalog: Catalog) -> dict:
    """Convert one entry of the model's answer into the standard population format."""
    pop = {"page": args.get("page", 0), "quote": args.get("quote", ""), "vendor": catalog.vendor_words[0]}
    for attr in catalog.primary:
        value = args.get(f"{attr.name}_raw") or None
        pop[attr.name] = {"raw": value} if value else None
    return {**resolve_population(pop, catalog), "source": "model"}


def extract(stem: str, line: ProductLine) -> dict:
    """Extract populations from one paper using an LLM.

    Returns a dict in the same format as panda_db.extract.extract(), plus a
    top-level "model" field recording which model was used.
    """
    catalog = line.catalog
    prompt, schema = _prompt(catalog, _JSON_SCHEMA), _schema(catalog)
    page_texts = docling_io.pages(docling_io.load(stem, line))
    user_message = "\n\n".join(
        f"[Page {page}]\n{text.strip()}" for page, text in sorted(page_texts.items()) if text.strip()
    )

    kwargs: dict = {
        "model": _MODEL,
        "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": user_message}],
        "max_tokens": _MAX_TOKENS,
    }
    if _JSON_SCHEMA:
        kwargs["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "populations",
                "schema": {
                    "type": "object",
                    "properties": {"populations": {"type": "array", "items": schema}},
                    "required": ["populations"],
                },
            },
        }
    else:
        kwargs["tools"] = [_tool(catalog)]
        kwargs["tool_choice"] = "auto"
    if _BASE_URL:
        kwargs["api_base"] = _BASE_URL
    if _API_KEY:
        kwargs["api_key"] = _API_KEY
    if (_MODEL or "").startswith(("ollama/", "ollama_chat/")):
        # Three characters per token is a conservative estimate for scientific English with tables.
        kwargs["num_ctx"] = (len(prompt) + len(user_message)) // 3 + _MAX_TOKENS
    # For OpenAI-compatible endpoints (Ollama, LiteLLM proxy) without a
    # provider-prefixed model name, LiteLLM needs a provider hint.
    elif _BASE_URL and "/" not in (_MODEL or ""):
        kwargs["custom_llm_provider"] = "openai"

    response = litellm.completion(**kwargs)
    choice = response.choices[0]
    if getattr(choice, "finish_reason", None) == "length":
        # The answer was cut off at the cap; what arrived is not the paper's reading.
        return {"document": stem, "model": _MODEL, "populations": [], "truncated": True}
    populations = [_normalize_population(entry, catalog) for entry in _populations(choice.message, catalog)]
    return {"document": stem, "model": _MODEL, "populations": populations}


def extract_all(line: ProductLine, force: bool = False) -> None:
    """Run LLM extraction on all converted papers of a product line.

    Skips papers that already have an output file unless force=True.
    """
    if not _MODEL:
        print("LLM extraction: skipped, no model named (set PAPER_EXTRACTION_MODEL in .env, or CHAT_MODEL)")
        return
    if not (_API_KEY or _BASE_URL):
        print("LLM extraction: skipped, no gateway configured (PAPER_EXTRACTION_BASE_URL / _API_KEY, or LITELLM_*)")
        return
    catalog = line.catalog
    line.llm_extracted_dir.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in line.docling_dir.glob("*.json"))
    skipped, shown = 0, False
    for stem in stems:
        out = line.llm_extracted_dir / f"{stem}.json"
        if out.exists() and not force:
            skipped += 1
            continue
        if not shown:
            # The instruction as the model receives it, once per run, so that what was asked is on record.
            print(f"LLM extraction with {_MODEL}, instruction:\n{_prompt(catalog, _JSON_SCHEMA)}\n", flush=True)
            shown = True
        print(f"  {stem}...", flush=True)
        result = extract(stem, line)
        if result.pop("truncated", False):
            print(f"  WARNING {stem}: the answer was cut off at {_MAX_TOKENS} tokens and is not written; "
                  "raise PAPER_EXTRACTION_MAX_TOKENS and run again")
            continue
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    ran = len(stems) - skipped
    print(f"LLM extraction: {ran} ran, {skipped} skipped -> {line.llm_extracted_dir}")


if __name__ == "__main__":
    for _line in selected_lines():
        if "--prompt" in sys.argv:
            print(_prompt(_line.catalog, _JSON_SCHEMA))  # the instruction as the model sees it, no model call
        else:
            extract_all(_line, force="--force" in sys.argv)
