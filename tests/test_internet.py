import json

from lisa_voice.internet import InternetAgent, SearchHit
from lisa_voice.memory import ConversationMemory, ConversationMemorySettings


class FakeResponses:
    def create(self, **kwargs):
        class Response:
            output_text = "Готовый ответ от модели."

        return Response()


class FakeOpenAIClient:
    def __init__(self) -> None:
        self.responses = FakeResponses()


class FakeToolFunction:
    def __init__(self, name: str, arguments: dict[str, str]) -> None:
        self.name = name
        self.arguments = json.dumps(arguments, ensure_ascii=False)


class FakeToolCall:
    def __init__(self, call_id: str, name: str, arguments: dict[str, str]) -> None:
        self.id = call_id
        self.function = FakeToolFunction(name=name, arguments=arguments)


class FakeChatMessage:
    def __init__(self, *, content: str | None = None, tool_calls: list[FakeToolCall] | None = None) -> None:
        self.content = content
        self.tool_calls = tool_calls or []


class FakeChoice:
    def __init__(self, message: FakeChatMessage) -> None:
        self.message = message


class FakeChatCompletionResponse:
    def __init__(self, message: FakeChatMessage) -> None:
        self.choices = [FakeChoice(message)]


class FakeChatCompletions:
    def __init__(self) -> None:
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return FakeChatCompletionResponse(
                FakeChatMessage(tool_calls=[FakeToolCall("call_1", "search_web", {"query": "steam"})])
            )
        return FakeChatCompletionResponse(FakeChatMessage(content="Сделала поиск и всё готово."))


class FakeChat:
    def __init__(self) -> None:
        self.completions = FakeChatCompletions()


class FakeChatOpenAIClient(FakeOpenAIClient):
    def __init__(self) -> None:
        super().__init__()
        self.chat = FakeChat()


def test_math_query_answer() -> None:
    agent = InternetAgent()
    answer = agent.answer("Сколько будет два плюс два")
    assert answer == "Ответ: 4."


def test_search_fallback_answer(monkeypatch) -> None:
    agent = InternetAgent()
    monkeypatch.setattr(
        agent,
        "search",
        lambda query: [SearchHit(title="Тест", snippet="Описание", url="https://example.com")],
    )
    answer = agent.answer("что такое python")
    assert "Тест" in answer


def test_browser_open_when_no_search_hits(monkeypatch) -> None:
    opened: list[tuple[str, int]] = []
    agent = InternetAgent()
    monkeypatch.setattr(agent, "search", lambda query: [])
    monkeypatch.setattr("lisa_voice.internet.webbrowser.open", lambda url, new=0: opened.append((url, new)) or True)

    answer = agent.answer("что такое rust")

    assert "открыла поиск в браузере" in answer
    assert opened
    assert "google.com/search?q=" in opened[0][0]


def test_openai_answer_when_api_key_present(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    agent = InternetAgent(openai_client=FakeOpenAIClient())
    answer = agent.answer("Объясни квантовую физику")
    assert answer == "Готовый ответ от модели."
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_describe_image_with_openai_when_api_key_present(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    image_path = tmp_path / "screen.png"
    image_path.write_bytes(b"\x89PNG\r\n\x1a\nfake-image")

    agent = InternetAgent(openai_client=FakeOpenAIClient())
    answer = agent.describe_image(image_path, context="На экране открыт браузер.")

    assert answer == "Готовый ответ от модели."
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_ai_tool_calling_flow_executes_tool_runner(tmp_path) -> None:
    called: list[tuple[str, dict[str, str]]] = []

    def runner(name: str, arguments: dict[str, str]) -> str:
        called.append((name, arguments))
        return "Открываю поиск: steam."

    memory = ConversationMemory(ConversationMemorySettings(path=tmp_path / "memory.jsonl"))
    agent = InternetAgent(openai_client=FakeChatOpenAIClient(), memory=memory)

    answer = agent.answer("Найди steam", tool_runner=runner)

    assert called == [("search_web", {"query": "steam"})]
    assert "готово" in answer.lower()
    recent = memory.recent(2)
    assert len(recent) == 2
    assert recent[0]["role"] == "user"
    assert recent[1]["role"] == "assistant"
