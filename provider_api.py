"""Provider adapters that return JSON-action text and reported token usage."""
import base64
import json
import urllib.error
import urllib.parse
import urllib.request

PROVIDER_LABELS = {
    "gemini": "Google Gemini",
    "openai": "OpenAI",
    "anthropic": "Anthropic Claude",
    "openai_compatible": "OpenAI-compatible endpoint",
    "ollama": "Ollama",
}

ENV_KEYS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai_compatible": "OPENAI_COMPATIBLE_API_KEY",
}

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "ollama": "http://localhost:11434/v1",
}


class ProviderError(Exception):
    """A provider request could not be completed."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class ImagePart:
    def __init__(self, data, mime_type):
        self.data = data
        self.mime_type = mime_type


def _request_json(url, method="GET", payload=None, headers=None):
    request_headers = {"Accept": "application/json"}
    request_headers.update(headers or {})
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=body, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(details).get("error", {}).get("message", details)
        except (json.JSONDecodeError, AttributeError):
            message = details
        raise ProviderError(
            f"Provider returned HTTP {exc.code}: {str(message)[:300]}",
            status_code=exc.code) from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"Could not reach provider: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise ProviderError(f"Provider request failed: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProviderError("Provider returned invalid JSON.") from exc
    if not isinstance(result, dict):
        raise ProviderError("Provider returned an unexpected response.")
    return result


def _base_url(provider, config):
    value = str(config.get("base_url") or DEFAULT_BASE_URLS.get(provider, "")).strip()
    value = value.rstrip("/")
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ProviderError(
            f"Set a valid HTTP or HTTPS API base URL for {PROVIDER_LABELS[provider]}.")
    return value


def _auth_headers(provider, api_key):
    if provider == "anthropic":
        if not api_key:
            raise ProviderError("Add an Anthropic API key in Settings.")
        return {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
    if provider in ("openai", "openai_compatible") and not api_key:
        if provider == "openai":
            raise ProviderError("Add an OpenAI API key in Settings.")
        return {}
    if provider == "gemini" and not api_key:
        raise ProviderError("Add a Gemini API key in Settings.")
    if api_key:
        return {"Authorization": f"Bearer {api_key}"}
    return {}


def discover_models(provider, config, api_key):
    if provider == "gemini":
        if not api_key:
            raise ProviderError("Add a Gemini API key in Settings.")
        try:
            from google import genai

            client = genai.Client(api_key=api_key)
            models = []
            for model in client.models.list():
                actions = model.supported_actions or []
                if "generateContent" in actions:
                    name = model.name or ""
                    models.append(name.rsplit("/", 1)[-1])
        except Exception as exc:
            raise ProviderError(f"Could not load Gemini models: {exc}") from exc
        return sorted(set(models))

    url = _base_url(provider, config)
    headers = _auth_headers(provider, api_key)
    if provider == "anthropic":
        endpoint = url + "/v1/models"
        cursor_key = "after_id"
        page_size = 1000
    elif provider in ("openai", "openai_compatible", "ollama"):
        endpoint = url + "/models"
        cursor_key = "after"
        page_size = 10000 if provider == "openai" else None
    else:
        raise ProviderError(f"Unsupported provider: {provider}")

    models = []
    cursor = None
    while True:
        query = {}
        if page_size is not None:
            query["limit"] = page_size
        if cursor:
            query[cursor_key] = cursor
        request_url = endpoint
        if query:
            request_url += "?" + urllib.parse.urlencode(query)
        response = _request_json(request_url, headers=headers)
        page = response.get("data", [])
        if not isinstance(page, list):
            raise ProviderError("Provider model list has an unexpected format.")
        models.extend(page)
        next_cursor = response.get("last_id")
        if not response.get("has_more") or not isinstance(next_cursor, str):
            break
        if next_cursor == cursor:
            raise ProviderError("Provider model list pagination did not advance.")
        cursor = next_cursor

    names = []
    for model in models:
        if isinstance(model, dict) and isinstance(model.get("id"), str):
            names.append(model["id"])
    return sorted(set(names))


def _extract_content(contents):
    text_parts = []
    image_parts = []
    for item in (contents if isinstance(contents, (list, tuple)) else [contents]):
        if isinstance(item, str):
            text_parts.append(item)
            continue
        if isinstance(item, ImagePart):
            image_parts.append((item.mime_type, item.data))
            continue
        inline = getattr(item, "inline_data", None)
        if inline is not None and inline.data:
            image_parts.append((
                inline.mime_type or "image/jpeg",
                bytes(inline.data),
            ))
    return "\n".join(text_parts), image_parts


def _google_contents(contents):
    from google.genai import types

    items = contents if isinstance(contents, (list, tuple)) else [contents]
    return [
        types.Part.from_bytes(data=item.data, mime_type=item.mime_type)
        if isinstance(item, ImagePart) else item
        for item in items
    ]


def _openai_messages(system, text, images):
    system_text = system + "\nReturn exactly one valid JSON object and no Markdown."
    user_content = [{"type": "text", "text": text}]
    for mime_type, data in images:
        encoded = base64.b64encode(data).decode("ascii")
        user_content.append({
            "type": "image_url",
            "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
        })
    return [
        {"role": "system", "content": system_text},
        {"role": "user", "content": user_content},
    ]


def _anthropic_content(text, images):
    content = [{"type": "text", "text": text}]
    for mime_type, data in images:
        encoded = base64.b64encode(data).decode("ascii")
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": mime_type,
                "data": encoded,
            },
        })
    return content


def _optional_int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _generate_gemini_content(client, types, model, contents, system,
                             thinking_off):
    if thinking_off:
        generation_config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            thinking_config=types.ThinkingConfig(thinking_budget=0))
    else:
        generation_config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json")
    try:
        return client.models.generate_content(
            model=model, contents=_google_contents(contents),
            config=generation_config)
    except Exception as exc:
        if not thinking_off or getattr(exc, "code", None) != 400:
            raise

    # Thinking controls differ across Gemini model generations. Retry once
    # without the optional budget when the selected model rejects that option.
    generation_config = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json")
    return client.models.generate_content(
        model=model, contents=_google_contents(contents),
        config=generation_config)


def generate_json(provider, config, model, contents, system, api_key,
                  thinking_off=True):
    text, images = _extract_content(contents)
    if provider == "gemini":
        if not api_key:
            raise ProviderError("Add a Gemini API key in Settings.")
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=40000))
            response = _generate_gemini_content(
                client, types, model, contents, system, thinking_off)
        except Exception as exc:
            raise ProviderError(
                f"Gemini request failed: {exc}",
                status_code=getattr(exc, "code", None)) from exc
        usage = response.usage_metadata
        return {
            "text": response.text or "",
            "input_tokens": _optional_int(
                getattr(usage, "prompt_token_count", None)),
            "output_tokens": _optional_int(
                getattr(usage, "candidates_token_count", None)),
        }

    url = _base_url(provider, config)
    headers = _auth_headers(provider, api_key)
    if provider == "anthropic":
        if images and not all(mime.startswith("image/") for mime, _ in images):
            raise ProviderError("Anthropic vision accepts image content only.")
        payload = {
            "model": model,
            "max_tokens": 2048,
            "system": system + "\nReturn exactly one valid JSON object and no Markdown.",
            "messages": [{
                "role": "user",
                "content": _anthropic_content(text, images),
            }],
        }
        response = _request_json(
            url + "/v1/messages", "POST", payload, headers)
        content = response.get("content", [])
        result_text = "\n".join(
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text")
        usage = response.get("usage", {})
        return {
            "text": result_text,
            "input_tokens": _optional_int(usage.get("input_tokens")),
            "output_tokens": _optional_int(usage.get("output_tokens")),
        }

    if provider not in ("openai", "openai_compatible", "ollama"):
        raise ProviderError(f"Unsupported provider: {provider}")
    payload = {
        "model": model,
        "messages": _openai_messages(system, text, images),
        "response_format": {"type": "json_object"},
    }
    if provider == "ollama" and not api_key:
        headers = {"Accept": "application/json"}
    try:
        response = _request_json(
            url + "/chat/completions", "POST", payload, headers)
    except ProviderError as exc:
        # Some compatible servers support chat completions but not JSON mode.
        if "HTTP 400" not in str(exc):
            raise
        payload.pop("response_format")
        response = _request_json(
            url + "/chat/completions", "POST", payload, headers)
    choices = response.get("choices", [])
    if not choices or not isinstance(choices[0], dict):
        raise ProviderError("Provider returned no completion choices.")
    message = choices[0].get("message", {})
    result_text = message.get("content", "") if isinstance(message, dict) else ""
    usage = response.get("usage", {})
    return {
        "text": result_text if isinstance(result_text, str) else "",
        "input_tokens": _optional_int(usage.get("prompt_tokens")),
        "output_tokens": _optional_int(usage.get("completion_tokens")),
    }
