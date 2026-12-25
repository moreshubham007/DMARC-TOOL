"""AI providers: one structured answer from a system prompt and a user message (complete),
or a conversation's next answer, looked up with tools the caller runs (chat).

Providers: Anthropic through its own SDK, and OpenAI-compatible APIs through the OpenAI SDK
at fixed addresses (no customer URLs, so no SSRF). Each one's API terms say it doesn't train
on API data; check that again before adding a provider (Gemini's free tier, Mistral's free
plan, DeepSeek and OpenRouter's default routing may, so they are not offered).

What the model reads is untrusted (emails, report data). complete gives it no tools, and
only an answer that passes the output model's validation is returned. chat's tools are the
caller's, read-only, and the answer is shown as plain text.
"""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

import anthropic
import openai
from anthropic.types import TextBlock, ToolUseBlock
from openai.types.chat import ChatCompletionMessageFunctionToolCall
from pydantic import BaseModel, ValidationError

from app.database.models.enums import AiProvider

TIMEOUT_SECONDS = 30
CHAT_SECONDS = 90  # a whole answer, lookups included; nginx waits 120 s
MAX_TOOL_ROUNDS = 6
BASE_URLS = {
    AiProvider.OPENAI: "https://api.openai.com/v1",
    AiProvider.XAI: "https://api.x.ai/v1",
    AiProvider.GROQ: "https://api.groq.com/openai/v1",
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"

T = TypeVar("T", bound=BaseModel)


class AiError(Exception):
    """Its message is safe to show to the organization's members."""


class AiKeyError(AiError):
    """The provider refused the key: retrying won't help until it is replaced."""


class AiRequestError(AiError):
    """The provider refused the request, for example an unknown model."""


class AiUnavailableError(AiError):
    """Rate limited, overloaded, timed out or unreachable: try again later."""


class AiInvalidOutputError(AiError):
    """The answer didn't match the schema."""


class AiRefusedError(AiError):
    """The model declined to answer."""


class ToolError(Exception):
    """A tool couldn't run with what the model gave it: the message goes back to the model."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema of its input


# Runs a tool by name with the model's input; returns its result as text, or raises ToolError.
RunTool = Callable[[str, dict[str, Any]], str]


class AiClient(Protocol):
    def complete(self, system: str, prompt: str, output: type[T]) -> T: ...

    def chat(
        self, system: str, messages: list[dict[str, str]], tools: list[Tool], run_tool: RunTool
    ) -> str:
        """The answer to the last of `messages` (role user or assistant, content text)."""
        ...


def client_for(provider: AiProvider, model: str, api_key: str) -> AiClient:
    if provider == AiProvider.ANTHROPIC:
        return AnthropicClient(model, api_key)
    return OpenAICompatibleClient(BASE_URLS[provider], model, api_key)


def json_schema(output: type[BaseModel]) -> dict[str, Any]:
    """The output model's JSON schema with its $defs written inline, without titles and with
    no extra properties: OpenAI-compatible APIs differ in how much of JSON Schema they follow."""
    schema = output.model_json_schema()
    defs = schema.pop("$defs", {})

    def inline(node: Any) -> Any:
        if isinstance(node, list):
            return [inline(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline(defs[node["$ref"].rsplit("/", 1)[-1]])
        # A "title" holding a string is an annotation; a property named title holds a dict.
        out = {k: inline(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
        if out.get("type") == "object":
            out.setdefault("additionalProperties", False)
        return out

    result: dict[str, Any] = inline(schema)
    return result


def _schema_name(output: type[BaseModel]) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", output.__name__).lower()  # ReplySummary: reply_summary


def _api_message(exc: Exception) -> str:
    """The provider's own error text: Anthropic {"error": {"message"}}, OpenAI-style
    {"message"} (the SDK unwraps "error"), xAI a plain string."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        body = body.get("error", body)
    if isinstance(body, dict):
        body = body.get("message")
    if isinstance(body, str) and body.strip():
        return body.strip()[:300]
    return f"error {getattr(exc, 'status_code', 'unknown')}"


def _provider_error(exc: Exception, auth: tuple[type[Exception], ...]) -> AiError:
    status = getattr(exc, "status_code", None)
    if isinstance(exc, auth):
        return AiKeyError(f"The AI provider refused the API key: {_api_message(exc)}")
    if status is None or status in (408, 409, 429) or status >= 500:
        return AiUnavailableError("The AI provider is busy or unreachable. It will be tried again.")
    return AiRequestError(f"The AI provider refused the request: {_api_message(exc)}")


REFUSED = "The AI model declined to answer."
INVALID = "The AI answer didn't have the expected form."
TOO_MANY_LOOKUPS = "Answering that took too many lookups. Try a narrower question."
TOO_SLOW = "Answering that took too long. Try a narrower question."


def _timeout(deadline: float) -> float:
    """What's left of a chat's time for its next request."""
    left = deadline - time.monotonic()
    if left < 1:
        raise AiRequestError(TOO_SLOW)
    return min(left, TIMEOUT_SECONDS)


def _run(run_tool: RunTool, name: str, arguments: object) -> tuple[str, bool]:
    """A tool's result, and whether it is an error for the model to correct."""
    try:
        if not isinstance(arguments, dict):
            raise ToolError("The input must be a JSON object.")
        return run_tool(name, arguments), False
    except ToolError as exc:
        return f"Error: {exc}", True


class AnthropicClient:
    def __init__(
        self, model: str, api_key: str, http_client: anthropic.DefaultHttpxClient | None = None
    ) -> None:
        self.model = model
        self.client = anthropic.Anthropic(
            api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=1, http_client=http_client
        )

    def complete(self, system: str, prompt: str, output: type[T]) -> T:
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=4096,  # thinking counts toward it
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_format=output,
                output_config={"effort": "low"},
                # If the model declines, the API retries on another model; on models
                # without a fallback it runs as asked.
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except ValidationError as exc:  # cut off at max_tokens, or not the schema
            raise AiInvalidOutputError(INVALID) from exc
        except anthropic.APIStatusError as exc:
            raise _provider_error(
                exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)
            ) from exc
        except anthropic.APIError as exc:  # connection errors and timeouts
            raise _provider_error(exc, ()) from exc
        if response.stop_reason == "refusal":
            raise AiRefusedError(REFUSED)
        if response.parsed_output is None:
            raise AiInvalidOutputError(INVALID)
        return response.parsed_output

    def chat(
        self, system: str, messages: list[dict[str, str]], tools: list[Tool], run_tool: RunTool
    ) -> str:
        # No refusal fallbacks here: a fallback partway through an answer changes which of
        # its blocks may be sent back. A declined question just says so.
        conversation: list[Any] = list(messages)
        definitions: list[Any] = [
            {"name": t.name, "description": t.description, "input_schema": t.parameters}
            for t in tools
        ]
        client = self.client.with_options(max_retries=0)  # the deadline leaves no room
        deadline = time.monotonic() + CHAT_SECONDS
        for lookups in range(MAX_TOOL_ROUNDS + 1):
            try:
                response = client.messages.create(
                    model=self.model,
                    max_tokens=4096,  # thinking counts toward it
                    system=system,
                    tools=definitions,
                    messages=conversation,
                    output_config={"effort": "low"},
                    timeout=_timeout(deadline),
                )
            except anthropic.APIStatusError as exc:
                raise _provider_error(
                    exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)
                ) from exc
            except anthropic.APIError as exc:
                raise _provider_error(exc, ()) from exc
            if response.stop_reason == "refusal":
                raise AiRefusedError(REFUSED)
            calls = [b for b in response.content if isinstance(b, ToolUseBlock)]
            if not calls:
                text = "".join(b.text for b in response.content if isinstance(b, TextBlock))
                if not text.strip():
                    raise AiInvalidOutputError(INVALID)
                return text.strip()
            if lookups == MAX_TOOL_ROUNDS:
                break
            # The answer so far goes back unchanged (thinking included), then the results.
            conversation.append({"role": "assistant", "content": response.content})
            results = []
            for call in calls:
                content, error = _run(run_tool, call.name, call.input)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": content,
                        "is_error": error,
                    }
                )
            conversation.append({"role": "user", "content": results})
        raise AiRequestError(TOO_MANY_LOOKUPS)


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        http_client: openai.DefaultHttpxClient | None = None,
    ) -> None:
        self.model = model
        self.client = openai.OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=TIMEOUT_SECONDS,
            max_retries=1,
            http_client=http_client,
        )

    def complete(self, system: str, prompt: str, output: type[T]) -> T:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                # Not strict: providers differ in what strict mode accepts; the answer is
                # validated below either way.
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": _schema_name(output), "schema": json_schema(output)},
                },
            )
        except openai.APIStatusError as exc:
            raise _provider_error(
                exc, (openai.AuthenticationError, openai.PermissionDeniedError)
            ) from exc
        except openai.APIError as exc:
            raise _provider_error(exc, ()) from exc
        choice = response.choices[0] if response.choices else None
        if choice is not None and (
            choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None)
        ):
            raise AiRefusedError(REFUSED)
        try:
            return output.model_validate_json(
                choice.message.content or "" if choice is not None else ""
            )
        except ValidationError as exc:
            raise AiInvalidOutputError(INVALID) from exc

    def chat(
        self, system: str, messages: list[dict[str, str]], tools: list[Tool], run_tool: RunTool
    ) -> str:
        conversation: list[Any] = [{"role": "system", "content": system}, *messages]
        definitions: list[Any] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]
        client = self.client.with_options(max_retries=0)  # the deadline leaves no room
        deadline = time.monotonic() + CHAT_SECONDS
        for lookups in range(MAX_TOOL_ROUNDS + 1):
            try:
                response = client.chat.completions.create(
                    model=self.model,
                    messages=conversation,
                    tools=definitions,
                    timeout=_timeout(deadline),
                )
            except openai.APIStatusError as exc:
                raise _provider_error(
                    exc, (openai.AuthenticationError, openai.PermissionDeniedError)
                ) from exc
            except openai.APIError as exc:
                raise _provider_error(exc, ()) from exc
            if not response.choices:
                raise AiInvalidOutputError(INVALID)
            choice = response.choices[0]
            message = choice.message
            if choice.finish_reason == "content_filter" or getattr(message, "refusal", None):
                raise AiRefusedError(REFUSED)
            calls = [
                c
                for c in message.tool_calls or []
                if isinstance(c, ChatCompletionMessageFunctionToolCall)
            ]
            if not calls:
                text = (message.content or "").strip()
                if not text:
                    raise AiInvalidOutputError(INVALID)
                return text
            if lookups == MAX_TOOL_ROUNDS:
                break
            conversation.append(
                {
                    "role": "assistant",
                    "content": message.content,
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {
                                "name": c.function.name,
                                "arguments": c.function.arguments,
                            },
                        }
                        for c in calls
                    ],
                }
            )
            for call in calls:
                try:
                    arguments = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    content = "Error: the input wasn't valid JSON."
                else:
                    content, _ = _run(run_tool, call.function.name, arguments)
                conversation.append({"role": "tool", "tool_call_id": call.id, "content": content})
        raise AiRequestError(TOO_MANY_LOOKUPS)
