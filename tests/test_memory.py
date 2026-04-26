from lisa_voice.memory import ConversationMemory, ConversationMemorySettings


def test_conversation_memory_append_and_recent(tmp_path) -> None:
    memory = ConversationMemory(
        ConversationMemorySettings(path=tmp_path / "chat_memory.jsonl", max_items=10)
    )
    memory.append(role="user", content="привет")
    memory.append(role="assistant", content="привет, чем помочь?")

    items = memory.recent(2)
    assert items == [
        {"role": "user", "content": "привет"},
        {"role": "assistant", "content": "привет, чем помочь?"},
    ]


def test_conversation_memory_trims_old_items(tmp_path) -> None:
    memory = ConversationMemory(
        ConversationMemorySettings(path=tmp_path / "chat_memory.jsonl", max_items=3)
    )
    memory.append(role="user", content="1")
    memory.append(role="assistant", content="2")
    memory.append(role="user", content="3")
    memory.append(role="assistant", content="4")

    items = memory.recent(10)
    assert len(items) == 3
    assert items[0]["content"] == "2"
    assert items[-1]["content"] == "4"
