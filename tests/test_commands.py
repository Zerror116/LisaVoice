from lisa_voice.actions import (
    AddNoteAction,
    AskAction,
    CopyPathAction,
    CancelAction,
    ClearNotesAction,
    ConfirmAction,
    DeletePathAction,
    DescribeScreenAction,
    FindPathAction,
    FunAction,
    LaunchAppAction,
    ListNotesAction,
    MediaControlAction,
    OpenFileManagerAction,
    OpenFolderAction,
    OpenPathAction,
    OpenUrlAction,
    RunShellCommandAction,
    SystemAction,
    TimeInfoAction,
    VolumeAction,
    WebSearchAction,
)
from lisa_voice.commands import CommandParser, normalize_text


def test_normalize_text_keeps_urls_and_cyrillic() -> None:
    assert normalize_text("Энигма, открой YouTube!!!") == "энигма открой youtube"


def test_wake_word_without_command_requires_followup() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма")
    assert match.action is None
    assert match.wake_word_detected is True
    assert match.needs_followup is True


def test_open_youtube_after_wake_word() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма, открой ютуб")
    assert match.action == OpenUrlAction(title="YouTube", url="https://www.youtube.com")


def test_open_youtube_with_vkuchi_synonym() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма включи ютуб")
    assert match.action == OpenUrlAction(title="YouTube", url="https://www.youtube.com")


def test_enigma_latin_is_accepted_as_wake_word() -> None:
    parser = CommandParser()
    match = parser.parse("Enigma открой файндер")
    assert match.action == OpenFileManagerAction()
    assert match.wake_word_detected is True


def test_alisa_does_not_trigger_lisa_wake_word() -> None:
    parser = CommandParser(wake_words=["лиса"])
    match = parser.parse("алиса открой ютуб")
    assert match.wake_word_detected is False
    assert match.action is None


def test_short_followup_phrase_without_verb() -> None:
    parser = CommandParser()
    match = parser.parse("ютуб", armed=True)
    assert match.action == OpenUrlAction(title="YouTube", url="https://www.youtube.com")


def test_open_file_manager_in_followup_mode() -> None:
    parser = CommandParser()
    match = parser.parse("Открой Finder", armed=True)
    assert match.action == OpenFileManagerAction()


def test_open_folder_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой папку загрузки")
    assert match.action == OpenFolderAction(folder_id="downloads", title="Загрузки")


def test_open_app_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой калькулятор")
    assert match.action == LaunchAppAction(app_id="calculator", title="калькулятор")


def test_open_vscode_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой вс код")
    assert match.action == LaunchAppAction(app_id="vscode", title="Visual Studio Code")


def test_open_custom_app_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой фигма")
    assert match.action == LaunchAppAction(app_id="custom::фигма", title="фигма")


def test_open_steam_with_common_stt_variant() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой с тим")
    assert match.action == LaunchAppAction(app_id="steam", title="Steam")


def test_open_github_with_otkroet_and_hub_alias() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма откроет хаб")
    assert match.action == OpenUrlAction(title="GitHub", url="https://github.com")


def test_open_github_with_spoken_domain() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой гид хаб точка ком")
    assert match.action == OpenUrlAction(title="GitHub", url="https://github.com")


def test_open_github_with_stt_ih_ap_variant() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой их ап")
    assert match.action == OpenUrlAction(title="GitHub", url="https://github.com")


def test_open_youtube_with_utyup_stt_variant() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой ютуп")
    assert match.action == OpenUrlAction(title="YouTube", url="https://www.youtube.com")


def test_open_in_browser_searches_query() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой с тем в браузере")
    assert match.action == WebSearchAction(query="стим")


def test_open_site_in_browser_directly() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой github в браузере")
    assert match.action == OpenUrlAction(title="GitHub", url="https://github.com")


def test_open_browser_only_when_no_query() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открой в браузере")
    assert match.action == LaunchAppAction(app_id="browser_default", title="браузер")


def test_browser_query_without_open_verb_in_armed_phrase() -> None:
    parser = CommandParser()
    match = parser.parse("стим в браузере", armed=True)
    assert match.action == WebSearchAction(query="стим")


def test_system_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма заблокируй экран")
    assert match.action == SystemAction(command="lock", title="блокировка экрана")


def test_show_desktop_system_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма сверни все окна")
    assert match.action == SystemAction(command="show_desktop", title="рабочий стол")


def test_search_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма найди лучший браузер")
    assert match.action == WebSearchAction(query="лучший браузер")


def test_screen_description_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма что ты видишь на экране")
    assert match.action == DescribeScreenAction()


def test_confirmation_and_cancellation() -> None:
    parser = CommandParser()
    assert parser.parse("подтверждаю").action == ConfirmAction()
    assert parser.parse("отмена").action == CancelAction()
    assert parser.parse("хватит").action == CancelAction()


def test_ignore_command_without_wake_word_when_not_armed() -> None:
    parser = CommandParser()
    match = parser.parse("Открой проводник")
    assert match.action is None
    assert match.wake_word_detected is False


def test_freeform_question_after_wake_word() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма сколько будет два плюс два")
    assert match.action == AskAction(query="сколько будет два плюс два")


def test_noisy_phrase_with_youtube_mention_falls_back_to_query() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма открываю и тут мы ютуб вечно краю")
    assert match.action == AskAction(query="открываю и тут мы ютуб вечно краю")


def test_currency_briefing_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма курс доллара")
    assert match.action == AskAction(query="Курс доллара к рублю на сегодня, кратко.")


def test_news_briefing_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма есть новости")
    assert match.action == AskAction(query="Дай краткую сводку главных новостей за сегодня.")


def test_add_note_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма запомни купить молоко")
    assert match.action == AddNoteAction(text="купить молоко")


def test_list_notes_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма покажи заметки")
    assert match.action == ListNotesAction()


def test_clear_notes_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма очисти заметки")
    assert match.action == ClearNotesAction()


def test_time_query_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма который час")
    assert match.action == TimeInfoAction(mode="time")


def test_date_query_command() -> None:
    parser = CommandParser()
    match = parser.parse("Энигма какое сегодня число")
    assert match.action == TimeInfoAction(mode="date")


def test_fun_commands() -> None:
    parser = CommandParser()
    assert parser.parse("Энигма расскажи шутку").action == FunAction(mode="joke")
    assert parser.parse("Энигма подбрось монетку").action == FunAction(mode="coin")
    assert parser.parse("Энигма брось кубик").action == FunAction(mode="dice")


def test_volume_commands() -> None:
    parser = CommandParser()
    assert parser.parse("Энигма сделай громче").action == VolumeAction(mode="up")
    assert parser.parse("Энигма сделай тише").action == VolumeAction(mode="down")
    assert parser.parse("Энигма без звука").action == VolumeAction(mode="mute")
    assert parser.parse("Энигма громкость 42").action == VolumeAction(mode="set", level=42)


def test_media_commands() -> None:
    parser = CommandParser()
    assert parser.parse("Энигма следующий трек").action == MediaControlAction(mode="next")
    assert parser.parse("Энигма предыдущий трек").action == MediaControlAction(mode="previous")
    assert parser.parse("Энигма останови музыку").action == MediaControlAction(mode="stop")
    assert parser.parse("Энигма пауза").action == MediaControlAction(mode="play_pause")


def test_file_actions_are_parsed() -> None:
    parser = CommandParser()
    assert parser.parse("Энигма открой файл ~/Desktop/test.txt").action == OpenPathAction(path="~/desktop/test.txt")
    assert parser.parse("Энигма найди файл report").action == FindPathAction(query="report", root=None)
    assert parser.parse("Энигма скопируй /tmp/a.txt в /tmp/b.txt").action == CopyPathAction(
        source="/tmp/a.txt",
        destination="/tmp/b.txt",
    )
    assert parser.parse("Энигма удали файл /tmp/b.txt").action == DeletePathAction(path="/tmp/b.txt", recursive=False)


def test_shell_action_is_parsed() -> None:
    parser = CommandParser()
    assert parser.parse("Энигма выполни команду echo test").action == RunShellCommandAction(command="echo test")
