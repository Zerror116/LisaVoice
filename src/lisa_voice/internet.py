from __future__ import annotations

import ast
import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import quote_plus
import webbrowser

from lisa_voice.memory import ConversationMemory


ToolRunner = Callable[[str, dict[str, Any]], str]


@dataclass(frozen=True)
class SearchHit:
    title: str
    snippet: str
    url: str


@dataclass(frozen=True)
class InternetAgentSettings:
    max_results: int = 5
    openai_model: str = "gpt-4.1-mini"
    openai_vision_model: str = "gpt-4.1-mini"
    openai_timeout: float = 20.0
    ai_enabled: bool = True
    ai_memory_turns: int = 12
    ai_max_tool_steps: int = 4
    ai_max_tokens: int = 280
    ai_language: str = "ru"


class InternetAgent:
    """Answers free-form queries with optional AI tool-calling."""

    def __init__(
        self,
        settings: InternetAgentSettings | None = None,
        *,
        openai_client: Any | None = None,
        memory: ConversationMemory | None = None,
    ) -> None:
        self.settings = settings or InternetAgentSettings()
        self._openai_client = openai_client
        self._client_cache: Any | None = None
        self._memory = memory or ConversationMemory()

    def answer(self, query: str, *, tool_runner: ToolRunner | None = None) -> str:
        clean_query = re.sub(r"\s+", " ", query).strip()
        if not clean_query:
            return "Пустой запрос."

        math_answer = self._try_math_answer(clean_query)
        if math_answer is not None:
            return math_answer

        ai_answer = self._try_ai_assistant(clean_query, tool_runner=tool_runner)
        if ai_answer is not None:
            return ai_answer

        openai_answer = self._try_openai_answer(clean_query)
        if openai_answer is not None:
            return openai_answer

        hits = self.search(clean_query)
        openai_with_hits = self._try_openai_answer(clean_query, hits=hits)
        if openai_with_hits is not None:
            return openai_with_hits

        if not hits:
            search_url = f"https://www.google.com/search?q={quote_plus(clean_query)}"
            webbrowser.open(search_url, new=2)
            return (
                "Не смогла получить краткий ответ автоматически, "
                "поэтому открыла поиск в браузере."
            )
        return self._compose_search_answer(clean_query, hits)

    def search(self, query: str) -> list[SearchHit]:
        try:
            from ddgs import DDGS
        except Exception:
            try:
                from duckduckgo_search import DDGS
            except Exception:
                return []

        try:
            with DDGS() as search:
                raw_results = list(search.text(query, max_results=self.settings.max_results))
        except Exception:
            return []

        hits: list[SearchHit] = []
        for item in raw_results:
            title = str(item.get("title", "")).strip()
            snippet = str(item.get("body", "")).strip()
            url = str(item.get("href", "")).strip()
            if not title and not snippet:
                continue
            hits.append(SearchHit(title=title, snippet=snippet, url=url))
        return hits

    def describe_image(self, image_path: Path, *, context: str | None = None) -> str | None:
        if not image_path.exists():
            return None
        client = self._get_openai_client()
        if client is None or not hasattr(client, "responses"):
            return None

        try:
            image_bytes = image_path.read_bytes()
        except OSError:
            return None
        if not image_bytes:
            return None

        encoded = base64.b64encode(image_bytes).decode("ascii")
        prompt = "Опиши кратко, что видно на экране пользователя. Ответ на русском, 2-4 коротких предложения."
        if context:
            prompt += f" Контекст ассистента: {context}"

        try:
            response = client.responses.create(
                model=self._resolve_vision_model(),
                max_output_tokens=220,
                input=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": prompt},
                            {"type": "input_image", "image_url": f"data:image/png;base64,{encoded}"},
                        ],
                    }
                ],
            )
        except Exception:
            return None

        output_text = getattr(response, "output_text", "")
        answer = str(output_text).strip()
        return answer or None

    def _try_ai_assistant(self, query: str, *, tool_runner: ToolRunner | None = None) -> str | None:
        if not self.settings.ai_enabled:
            return None

        client = self._get_openai_client()
        if client is None:
            return None
        if not hasattr(client, "chat") or not hasattr(client.chat, "completions"):
            return None

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._assistant_system_prompt()},
        ]
        memory_items = self._memory.recent(self.settings.ai_memory_turns)
        messages.extend(memory_items)
        messages.append({"role": "user", "content": query})

        tools = self._tool_specs() if tool_runner is not None else None
        max_steps = self.settings.ai_max_tool_steps if tool_runner is not None else 1

        for _ in range(max_steps):
            message = self._chat_once(client=client, messages=messages, tools=tools)
            if message is None:
                return None

            assistant_text = self._message_text(message)
            tool_calls = getattr(message, "tool_calls", None) or []
            if tool_calls and tool_runner is not None:
                assistant_payload = {
                    "role": "assistant",
                    "content": assistant_text or "",
                    "tool_calls": [],
                }
                tool_payloads: list[tuple[str, str, dict[str, Any]]] = []
                for index, tool_call in enumerate(tool_calls):
                    tool_id = str(getattr(tool_call, "id", "")).strip() or f"tool_{index}"
                    function = getattr(tool_call, "function", None)
                    tool_name = str(getattr(function, "name", "")).strip()
                    raw_arguments = str(getattr(function, "arguments", "") or "{}")
                    arguments = self._safe_json_object(raw_arguments)
                    assistant_payload["tool_calls"].append(
                        {
                            "id": tool_id,
                            "type": "function",
                            "function": {
                                "name": tool_name,
                                "arguments": json.dumps(arguments, ensure_ascii=False),
                            },
                        }
                    )
                    tool_payloads.append((tool_id, tool_name, arguments))

                messages.append(assistant_payload)
                for tool_id, tool_name, arguments in tool_payloads:
                    try:
                        result = tool_runner(tool_name, arguments)
                    except Exception as error:
                        result = f"Ошибка выполнения инструмента: {error}"
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_id,
                            "content": result,
                        }
                    )
                continue

            if assistant_text:
                self._memory.append(role="user", content=query)
                self._memory.append(role="assistant", content=assistant_text)
                return assistant_text
            return None

        final_message = self._chat_once(client=client, messages=messages, tools=None)
        if final_message is None:
            return None
        final_text = self._message_text(final_message)
        if not final_text:
            return "Сделала действия. Уточните, что выполнить дальше."
        self._memory.append(role="user", content=query)
        self._memory.append(role="assistant", content=final_text)
        return final_text

    def _chat_once(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> Any | None:
        request: dict[str, Any] = {
            "model": self._resolve_chat_model(hint_text=self._latest_user_text(messages)),
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": self.settings.ai_max_tokens,
        }
        if tools:
            request["tools"] = tools
            request["tool_choice"] = "auto"
        try:
            response = client.chat.completions.create(**request)
        except Exception:
            return None

        choices = getattr(response, "choices", None)
        if not choices:
            return None
        choice = choices[0]
        return getattr(choice, "message", None)

    def _try_openai_answer(self, query: str, *, hits: list[SearchHit] | None = None) -> str | None:
        client = self._get_openai_client()
        if client is None or not hasattr(client, "responses"):
            return None

        hit_context = ""
        if hits:
            lines: list[str] = []
            for hit in hits[:3]:
                summary = hit.snippet or hit.title
                summary = re.sub(r"\s+", " ", summary).strip()
                title = re.sub(r"\s+", " ", hit.title).strip() or "Без названия"
                url = hit.url.strip()
                if url:
                    lines.append(f"- {title}: {summary} ({url})")
                else:
                    lines.append(f"- {title}: {summary}")
            hit_context = "\n".join(lines)

        user_query = query
        if hit_context:
            user_query = (
                f"Вопрос пользователя: {query}\n\n"
                "Найденные интернет-материалы:\n"
                f"{hit_context}\n\n"
                "Ответь кратко, по делу и укажи, если уверенность низкая."
            )

        try:
            response = client.responses.create(
                model=self._resolve_chat_model(hint_text=query),
                temperature=0.2,
                max_output_tokens=220,
                input=[
                    {
                        "role": "system",
                        "content": (
                            "Ты голосовой ассистент. Отвечай кратко и по-русски. "
                            "Если не уверен, прямо скажи это."
                        ),
                    },
                    {"role": "user", "content": user_query},
                ],
            )
        except Exception:
            return None

        output_text = getattr(response, "output_text", "")
        answer = str(output_text).strip()
        return answer or None

    def _get_openai_client(self) -> Any | None:
        if self._openai_client is not None:
            return self._openai_client
        if self._client_cache is not None:
            return self._client_cache

        api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("LISA_AI_API_KEY")
        base_url = os.environ.get("LISA_AI_BASE_URL")
        if not api_key and not base_url:
            return None

        try:
            from openai import OpenAI
        except Exception:
            return None

        kwargs: dict[str, Any] = {"api_key": api_key or "local", "timeout": self.settings.openai_timeout}
        if base_url:
            kwargs["base_url"] = base_url
        self._client_cache = OpenAI(**kwargs)
        return self._client_cache

    def _resolve_chat_model(self, *, hint_text: str | None = None) -> str:
        # Basic model router: fast model for short/simple requests, smart model for complex ones.
        explicit = os.environ.get("LISA_AI_MODEL")
        if explicit:
            return explicit
        fast_model = os.environ.get("LISA_AI_MODEL_FAST")
        smart_model = os.environ.get("LISA_AI_MODEL_SMART")
        default_model = self.settings.openai_model
        if not fast_model or not smart_model:
            return default_model
        text = (hint_text or "").lower()
        complexity_markers = (
            "сравни",
            "проанализируй",
            "пошагово",
            "подробно",
            "архитектур",
            "код",
            "debug",
            "plan",
            "strategy",
        )
        is_complex = len(text) > 140 or any(marker in text for marker in complexity_markers)
        return smart_model if is_complex else fast_model

    def _resolve_vision_model(self) -> str:
        return os.environ.get("LISA_AI_VISION_MODEL", self.settings.openai_vision_model)

    @staticmethod
    def _message_text(message: Any) -> str:
        content = getattr(message, "content", "")
        if content is None:
            return ""
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict):
                    text = str(item.get("text", "")).strip()
                    if text:
                        parts.append(text)
            return " ".join(parts).strip()
        return str(content).strip()

    @staticmethod
    def _safe_json_object(raw: str) -> dict[str, Any]:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if isinstance(data, dict):
            return data
        return {}

    def _assistant_system_prompt(self) -> str:
        language = os.environ.get("LISA_ASSISTANT_LANG", self.settings.ai_language).lower()
        assistant_name = os.environ.get("LISA_ASSISTANT_DISPLAY_NAME", "Энигма").strip() or "Энигма"
        language_hint = "Отвечай по-русски." if language != "en" else "Answer in English."
        return (
            f"Ты ИИ-помощник {assistant_name}. {language_hint} Отвечай кратко, дружелюбно и по делу. "
            "Если пользователь просит действие на ПК, используй инструменты. "
            "Не придумывай результаты инструментов: сначала вызови их, потом ответь. "
            "Если запрос опасный (выключение, перезагрузка), предложи пользователю явную команду подтверждения."
        )

    def _tool_specs(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "open_url",
                    "description": "Открыть URL в браузере.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "title": {"type": "string"},
                        },
                        "required": ["url"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_web",
                    "description": "Открыть веб-поиск в браузере.",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "open_file_manager",
                    "description": "Открыть Finder на macOS или Проводник на Windows.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "launch_app",
                    "description": (
                        "Открыть приложение по id. Поддерживаемые id: "
                        "browser_default, chrome, edge, firefox, safari, terminal, powershell, cmd, "
                        "settings, calculator, notes, notepad, calendar, mail, music, messages, app_store, "
                        "activity_monitor, task_manager, control_panel, paint, snipping_tool, textedit, "
                        "preview, photos, camera, steam."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {"app_id": {"type": "string"}},
                        "required": ["app_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "open_folder",
                    "description": "Открыть стандартную папку. id: desktop, downloads, documents, pictures, music, videos, home.",
                    "parameters": {
                        "type": "object",
                        "properties": {"folder_id": {"type": "string"}},
                        "required": ["folder_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "describe_screen",
                    "description": "Описать текущее содержимое экрана.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "add_note",
                    "description": "Добавить локальную заметку.",
                    "parameters": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_notes",
                    "description": "Показать список заметок.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "clear_notes",
                    "description": "Очистить список заметок.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_time",
                    "description": "Сказать текущее время.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_date",
                    "description": "Сказать текущую дату.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_preference",
                    "description": "Сохранить персональное предпочтение пользователя.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string"},
                            "value": {"type": "string"},
                        },
                        "required": ["key", "value"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_preference",
                    "description": "Прочитать персональное предпочтение.",
                    "parameters": {
                        "type": "object",
                        "properties": {"key": {"type": "string"}},
                        "required": ["key"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_preferences",
                    "description": "Показать список предпочтений.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_language",
                    "description": "Сменить язык ассистента (ru/en).",
                    "parameters": {
                        "type": "object",
                        "properties": {"lang": {"type": "string"}},
                        "required": ["lang"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_profile",
                    "description": "Установить профиль производительности fast/balanced/quality/server.",
                    "parameters": {
                        "type": "object",
                        "properties": {"profile": {"type": "string"}},
                        "required": ["profile"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "create_reminder",
                    "description": "Создать напоминание через seconds или at_iso.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "seconds": {"type": "integer"},
                            "at_iso": {"type": "string"},
                        },
                        "required": ["text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_reminders",
                    "description": "Показать напоминания.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "remove_reminder",
                    "description": "Удалить напоминание по id.",
                    "parameters": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                        "required": ["id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "create_schedule",
                    "description": "Создать расписание: текст + время + дни недели (0-6, пн=0).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "hour": {"type": "integer"},
                            "minute": {"type": "integer"},
                            "days": {"type": "array", "items": {"type": "integer"}},
                        },
                        "required": ["text", "hour", "minute"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_schedules",
                    "description": "Показать расписания.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "remove_schedule",
                    "description": "Удалить расписание по id.",
                    "parameters": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                        "required": ["id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "calendar_add",
                    "description": "Добавить событие календаря.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "at_iso": {"type": "string"},
                            "notes": {"type": "string"},
                        },
                        "required": ["title", "at_iso"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "calendar_list",
                    "description": "Показать события календаря.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "calendar_delete",
                    "description": "Удалить событие календаря по id.",
                    "parameters": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                        "required": ["id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "email_fetch",
                    "description": "Прочитать заголовки последних писем.",
                    "parameters": {
                        "type": "object",
                        "properties": {"limit": {"type": "integer"}},
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "telegram_send",
                    "description": "Отправить сообщение в Telegram ботом.",
                    "parameters": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "home_assistant_service",
                    "description": "Выполнить сервис Home Assistant (domain/service).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "domain": {"type": "string"},
                            "service": {"type": "string"},
                            "data": {"type": "object"},
                        },
                        "required": ["domain", "service"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "mqtt_publish",
                    "description": "Опубликовать сообщение в MQTT.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "topic": {"type": "string"},
                            "payload": {"type": "string"},
                        },
                        "required": ["topic", "payload"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_automate",
                    "description": "Автоматизация браузера: open/search/click/type.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string"},
                            "url": {"type": "string"},
                            "query": {"type": "string"},
                            "selector": {"type": "string"},
                            "text": {"type": "string"},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "open_path",
                    "description": "Открыть конкретный файл или папку по пути.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "find_path",
                    "description": "Найти файл/папку по имени.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "root": {"type": "string"},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "copy_path",
                    "description": "Копировать путь из source в destination.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "source": {"type": "string"},
                            "destination": {"type": "string"},
                            "overwrite": {"type": "boolean"},
                        },
                        "required": ["source", "destination"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "move_path",
                    "description": "Переместить путь из source в destination.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "source": {"type": "string"},
                            "destination": {"type": "string"},
                            "overwrite": {"type": "boolean"},
                        },
                        "required": ["source", "destination"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "delete_path",
                    "description": "Удалить файл или папку.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "recursive": {"type": "boolean"},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_shell_command",
                    "description": "Выполнить shell-команду локально.",
                    "parameters": {
                        "type": "object",
                        "properties": {"command": {"type": "string"}},
                        "required": ["command"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "ocr_image",
                    "description": "Извлечь текст из изображения (OCR).",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "rag_search",
                    "description": "Поиск по локальным документам.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "root": {"type": "string"},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "plugins_list",
                    "description": "Показать локальные плагины навыков.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "plugin_run",
                    "description": "Запустить локальный плагин навыка.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "args": {"type": "object"},
                        },
                        "required": ["name"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "undo_last_action",
                    "description": "Откатить последнее действие, если поддерживается.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_health",
                    "description": "Вернуть статус здоровья сервиса.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_metrics",
                    "description": "Вернуть базовые метрики сервиса.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "backup_state",
                    "description": "Создать backup состояния ассистента.",
                    "parameters": {
                        "type": "object",
                        "properties": {"label": {"type": "string"}},
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_backups",
                    "description": "Показать список backup-файлов.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "restore_backup",
                    "description": "Восстановить состояние из backup.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "filename": {"type": "string"},
                            "dry_run": {"type": "boolean"},
                        },
                        "required": ["filename"],
                    },
                },
            },
        ]

    @staticmethod
    def _latest_user_text(messages: list[dict[str, Any]]) -> str:
        for message in reversed(messages):
            if message.get("role") == "user":
                return str(message.get("content", "")).strip()
        return ""

    def _compose_search_answer(self, query: str, hits: list[SearchHit]) -> str:
        top_hits = hits[:3]
        parts: list[str] = [f"По запросу '{query}' нашла:"]
        for index, hit in enumerate(top_hits, start=1):
            summary = hit.snippet or hit.title
            summary = re.sub(r"\s+", " ", summary).strip()
            title = hit.title.strip() or "Без названия"
            if summary and summary != title:
                parts.append(f"{index}. {title}. {summary}.")
            else:
                parts.append(f"{index}. {title}.")
        return " ".join(parts)

    def _try_math_answer(self, query: str) -> str | None:
        expression = self._extract_math_expression(query)
        if expression is None:
            return None
        value = self._safe_eval(expression)
        if value is None:
            return None
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return f"Ответ: {value}."

    def _extract_math_expression(self, query: str) -> str | None:
        text = query.lower().replace("?", " ").replace(",", " ")
        text = text.replace("сколько будет", " ").replace("посчитай", " ").replace("вычисли", " ")
        text = text.replace("чему равно", " ").replace("равно", " ")

        number_words = {
            "ноль": "0",
            "один": "1",
            "одна": "1",
            "два": "2",
            "две": "2",
            "три": "3",
            "четыре": "4",
            "пять": "5",
            "шесть": "6",
            "семь": "7",
            "восемь": "8",
            "девять": "9",
            "десять": "10",
        }
        operator_words = (
            ("умножить на", "*"),
            ("разделить на", "/"),
            ("делить на", "/"),
            ("плюс", "+"),
            ("минус", "-"),
            ("x", "*"),
            ("*", "*"),
            ("/", "/"),
            ("+", "+"),
            ("-", "-"),
        )

        for source, target in operator_words:
            text = re.sub(rf"\b{re.escape(source)}\b", f" {target} ", text)
        for source, target in number_words.items():
            text = re.sub(rf"\b{re.escape(source)}\b", f" {target} ", text)

        text = re.sub(r"[^0-9+\-*/(). ]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()

        if not text:
            return None
        if not re.search(r"[+\-*/]", text):
            return None
        return text

    def _safe_eval(self, expression: str) -> float | int | None:
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError:
            return None
        if not self._is_safe_math_ast(tree):
            return None
        try:
            result = eval(compile(tree, "<math>", "eval"), {"__builtins__": {}}, {})
        except Exception:
            return None
        if isinstance(result, (int, float)):
            return result
        return None

    def _is_safe_math_ast(self, tree: ast.AST) -> bool:
        allowed_nodes = (
            ast.Expression,
            ast.BinOp,
            ast.UnaryOp,
            ast.Add,
            ast.Sub,
            ast.Mult,
            ast.Div,
            ast.USub,
            ast.UAdd,
            ast.Constant,
            ast.Load,
            ast.Pow,
            ast.Mod,
            ast.FloorDiv,
        )
        for node in ast.walk(tree):
            if not isinstance(node, allowed_nodes):
                return False
            if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
                return False
        return True
