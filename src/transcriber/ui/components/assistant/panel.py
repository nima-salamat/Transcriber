"""ChatGPT-style general desktop Agent with persistent conversations and voice input."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPropertyAnimation,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from transcriber.assistant import secret_store
from transcriber.assistant.chat_sessions import ChatSessionStore
from transcriber.assistant.ollama_client import OllamaClient
from transcriber.assistant.permissions import DEFAULT_PERMISSIONS, AgentPermission
from transcriber.assistant.prompt_library import PromptLibrary
from transcriber.assistant.skills import AgentSkillManager
from transcriber.opencode.acp_client import OpenCodeACPClient
from transcriber.ui.components.assistant.composer import MessageComposer
from transcriber.ui.components.assistant.conversation import AssistantConversationMixin
from transcriber.ui.components.assistant.conversation_view import ConversationView
from transcriber.ui.components.assistant.header import ConversationHeader
from transcriber.ui.components.assistant.providers import AssistantProviderMixin
from transcriber.ui.components.assistant.sessions import AssistantSessionMixin
from transcriber.ui.components.assistant.sidebar import AssistantSidebar
from transcriber.ui.components.assistant.voice import AssistantVoiceMixin
from transcriber.ui.design.icon_registry import IconRegistry
from transcriber.ui.workers import FunctionWorker


class _AssistantSignals(QObject):
    notification = Signal(object)
    connected = Signal(object)
    error = Signal(str)
    prompt_complete = Signal(object)
    voice_state = Signal(str)
    voice_transcript = Signal(str)
    voice_audio = Signal(object)
    voice_error = Signal(str)
    voice_asr_complete = Signal(str)
    voice_asr_error = Signal(str)
    ollama_models_ready = Signal(object)
    ollama_refresh_error = Signal(str)
    ollama_connected = Signal(object)
    ollama_chunk = Signal(str)
    ollama_thinking = Signal(str)
    ollama_round_started = Signal(int)
    opencode_followup_started = Signal()
    ollama_complete = Signal(object)
    ollama_error = Signal(str)
    ollama_tool_status = Signal(str)
    new_session_ready = Signal(str)
    new_session_error = Signal(str)
    session_loaded = Signal(str)
    session_load_error = Signal(str)
    ollama_tool_result = Signal(object)
    opencode_models_ready = Signal(object)
    opencode_models_error = Signal(str)
    cancel_error = Signal(str)


class _ChatErrorToast(QFrame):
    """Dismissible, short-lived error notice overlayed below the conversation header."""

    def __init__(self, parent: QWidget, anchor: QWidget | None = None):
        super().__init__(parent)
        self.anchor = anchor
        self.setObjectName("AssistantErrorToast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMaximumHeight(150)
        self.hide()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 9, 10)
        layout.setSpacing(9)

        marker = QLabel("!", self)
        marker.setObjectName("AssistantErrorToastMark")
        marker.setAlignment(Qt.AlignmentFlag.AlignCenter)
        marker.setFixedSize(22, 22)
        layout.addWidget(marker, 0, Qt.AlignmentFlag.AlignTop)

        self.message_label = QLabel("", self)
        self.message_label.setObjectName("AssistantErrorToastText")
        self.message_label.setTextFormat(Qt.TextFormat.PlainText)
        self.message_label.setWordWrap(True)
        self.message_label.setMinimumWidth(0)
        layout.addWidget(self.message_label, 1)

        self.close_button = QToolButton(self)
        self.close_button.setObjectName("AssistantToastClose")
        self.close_button.setText("×")
        self.close_button.setToolTip("Dismiss error")
        self.close_button.setAccessibleName("Dismiss error notification")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setFixedSize(24, 24)
        self.close_button.clicked.connect(self._dismiss)
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)

        self.opacity_effect = QGraphicsOpacityEffect(self)
        self.opacity_effect.setOpacity(1.0)
        self.setGraphicsEffect(self.opacity_effect)

        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(6500)
        self.hide_timer.timeout.connect(self._fade_out)

        self.fade_animation = QPropertyAnimation(self.opacity_effect, b"opacity", self)
        self.fade_animation.setDuration(190)
        self.fade_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.fade_animation.finished.connect(self._on_fade_finished)
        self._hiding = False
        self._reposition_timer = QTimer(self)
        self._reposition_timer.setSingleShot(True)
        self._reposition_timer.timeout.connect(self._reposition)

        parent.installEventFilter(self)
        if anchor is not None:
            anchor.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched in (self.parentWidget(), self.anchor) and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
        ):
            self._reposition_timer.start(0)
        return super().eventFilter(watched, event)

    def _reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        width = max(220, min(440, parent.width() - 32))
        self.setFixedWidth(width)
        self.adjustSize()
        header_bottom = self.anchor.geometry().bottom() if self.anchor is not None else 0
        self.move(max(16, parent.width() - self.width() - 16), max(8, header_bottom + 10))

    def show_message(self, message: str):
        value = str(message or "").strip()
        if not value:
            return
        self.hide_timer.stop()
        self.fade_animation.stop()
        self._hiding = False
        self.message_label.setText(value)
        self._reposition()
        self.opacity_effect.setOpacity(0.0)
        self.show()
        self.raise_()
        self.fade_animation.setStartValue(0.0)
        self.fade_animation.setEndValue(1.0)
        self.fade_animation.start()
        self.hide_timer.start()

    def _fade_out(self):
        if not self.isVisible():
            return
        self._hiding = True
        self.fade_animation.stop()
        self.fade_animation.setStartValue(self.opacity_effect.opacity())
        self.fade_animation.setEndValue(0.0)
        self.fade_animation.start()

    def _on_fade_finished(self):
        if self._hiding:
            self.hide()
            self._hiding = False

    def _dismiss(self):
        self.hide_timer.stop()
        self.fade_animation.stop()
        self.hide()
        self._hiding = False



class AssistantPanel(QWidget, AssistantSessionMixin, AssistantProviderMixin, AssistantVoiceMixin, AssistantConversationMixin):
    """A chat-first surface for the persistent OpenCode session."""

    status_message = Signal(str)

    def __init__(
        self, paths, thread_pool, settings_store=None, parent=None, *,
        voice_transcriber=None, model_manager=None, voice_model_loader=None,
        auto_connect: bool = True,
    ):
        super().__init__(parent)
        self.paths = paths
        self.thread_pool = thread_pool
        self.settings_store = settings_store
        self.voice_transcriber = voice_transcriber
        self.voice_model_loader = voice_model_loader
        self.model_manager = model_manager
        self.voice_agent = None
        self.ollama_client: OllamaClient | None = None
        self._custom_api_key = ""
        self._ollama_connected = False
        self._ollama_model = ""
        self._opencode_model = ""
        self._session_requested_ollama_model = ""
        self._auto_connect_pending = False
        self._action_registry = None
        self._ollama_cancellation = None
        self.ui_icons = IconRegistry()
        session_directory = getattr(self.paths, "data", None) or self.paths.config
        self.session_store = ChatSessionStore(Path(session_directory) / "assistant_sessions.json")
        active_session = self.session_store.active_session()
        if active_session is None:
            default_provider = (
                self.settings_store.settings.chat_provider if self.settings_store else "opencode"
            )
            active_session = self.session_store.create_session(default_provider)
        self._active_session_id = active_session["id"]
        self._chat_provider = active_session["provider"]
        self._messages: list[dict[str, str]] = list(active_session["messages"])
        self._ollama_messages: list[dict] = list(active_session["provider_messages"])
        self._active_opencode_session_id = str(
            (active_session.get("metadata") or {}).get("opencode_session_id") or ""
        )
        self._session_requested_ollama_model = str(
            (active_session.get("metadata") or {}).get("ollama_model") or ""
        )
        self._start_voice_after_connect = False
        self._voice_conversation_mode = False
        self.prompt_library = PromptLibrary(self.paths.config / "agent_prompts")
        self.skill_manager = AgentSkillManager(self.paths.config / "agent-skills")
        self._resume_voice_after_prompt = False
        self._voice_asr_active = False
        self._last_voice_stage = ""
        self.signals = _AssistantSignals(self)
        self.signals.notification.connect(self._on_notification)
        self.signals.connected.connect(self._on_connected)
        self.signals.error.connect(self._on_error)
        self.signals.prompt_complete.connect(self._on_prompt_complete)
        self.signals.voice_state.connect(self._on_voice_state)
        self.signals.voice_transcript.connect(self._on_voice_transcript)
        self.signals.voice_audio.connect(self._on_voice_audio)
        self.signals.voice_error.connect(self._on_voice_error)
        self.signals.voice_asr_complete.connect(self._on_voice_asr_complete)
        self.signals.voice_asr_error.connect(self._on_voice_asr_error)
        self.signals.ollama_models_ready.connect(self._on_ollama_models_ready)
        self.signals.ollama_refresh_error.connect(self._on_ollama_refresh_error)
        self.signals.ollama_connected.connect(self._on_ollama_connected)
        self.signals.ollama_chunk.connect(self._append_stream_chunk)
        self.signals.ollama_round_started.connect(self._on_ollama_round_started)
        self.signals.opencode_followup_started.connect(self._on_opencode_followup_started)
        self.signals.ollama_complete.connect(self._on_ollama_chat_complete)
        self.signals.ollama_error.connect(self._on_ollama_error)
        self.signals.ollama_tool_status.connect(self._on_ollama_tool_status)
        self.signals.new_session_ready.connect(self._on_new_session_ready)
        self.signals.new_session_error.connect(self._on_new_session_error)
        self.signals.session_loaded.connect(self._on_session_loaded)
        self.signals.session_load_error.connect(self._on_session_load_error)
        self.signals.ollama_tool_result.connect(self._on_ollama_tool_result)
        self.signals.opencode_models_ready.connect(self._on_opencode_models_ready)
        self.signals.opencode_models_error.connect(self._on_opencode_models_error)
        self.signals.cancel_error.connect(self._on_cancel_error)

        self.client: OpenCodeACPClient | None = None
        self._worker_active = False
        self._agent_turn_active = False
        self._stop_requested = False
        self._pending_session_switch = None
        self._shutting_down = False
        self._model_load_cancellation = None
        self._shutdown_threads: list[threading.Thread] = []
        self._closing_voice_agents: list[object] = []
        self._closing_opencode_clients: list[object] = []
        self._connection_busy = False
        self._streaming_index: int | None = None
        self._session_file = self.paths.config / "opencode-session.json"
        self._session_persist_timer = QTimer(self)
        self._session_persist_timer.setSingleShot(True)
        self._session_persist_timer.setInterval(350)
        self._session_persist_timer.timeout.connect(self._persist_current_session)
        self.project_dir = Path.cwd()
        if self.settings_store:
            saved_project = self.settings_store.settings.opencode_project_directory
            if saved_project and Path(saved_project).is_dir():
                self.project_dir = Path(saved_project).resolve()

        root = QVBoxLayout(self)
        self.root_layout = root
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Provider lifecycle controls remain available to the connection mixin,
        # but the conversation surface has no redundant global title/settings bar.
        self.connection_state = QLabel("Disconnected", self)
        self.connection_state.setObjectName("AssistantStatus")
        self.connection_state.setProperty("state", "disconnected")
        self.connection_state.hide()
        self.connect_button = QPushButton("Connect", self)
        self.connect_button.setObjectName("AssistantConnectButton")
        self.connect_button.setIcon(self.ui_icons.icon("connect", size=16))
        self.connect_button.clicked.connect(self.connect_provider)
        self.connect_button.hide()
        self.disconnect_button = QPushButton("Disconnect", self)
        self.disconnect_button.setObjectName("AssistantDisconnectButton")
        self.disconnect_button.setIcon(self.ui_icons.icon("stop", size=15))
        self.disconnect_button.clicked.connect(self.disconnect_provider)
        self.disconnect_button.hide()

        self.page_stack = QStackedWidget(self)
        self.page_stack.setObjectName("AssistantPageStack")
        self.conversation_page = QWidget()
        self.conversation_page.setObjectName("AssistantConversationPage")
        self.conversation_layout = QHBoxLayout(self.conversation_page)
        self.conversation_layout.setContentsMargins(0, 0, 0, 0)
        self.conversation_layout.setSpacing(0)

        self.sidebar = AssistantSidebar(self.session_store, self.ui_icons, self)
        self.settings_button = self.sidebar.settings_button
        self.settings_button.setToolTip("Assistant settings")
        self.settings_button.setAccessibleName("Open assistant settings")
        self.sidebar.new_chat_requested.connect(self.new_chat)
        self.sidebar.session_selected.connect(self._on_session_item_clicked)
        self.sidebar.rename_requested.connect(self._rename_session)
        self.sidebar.delete_requested.connect(self._delete_session)
        self.sidebar.skills_requested.connect(self.show_skills)
        self.sidebar.settings_requested.connect(self.show_settings)
        self.agent_sidebar = self.sidebar  # compatibility alias
        self.new_chat_button = self.sidebar.new_chat_button
        self.session_list = self.sidebar.session_list
        self.skills_button = self.sidebar.skills_button
        self.conversation_layout.addWidget(self.agent_sidebar)
        self.chat_workspace = QWidget()
        chat_workspace = self.chat_workspace
        chat_workspace.setObjectName("AssistantChatWorkspace")
        chat_workspace.setMinimumWidth(0)
        self.chat_layout = QVBoxLayout(chat_workspace)
        self.chat_layout.setContentsMargins(6, 2, 6, 4)
        self.chat_layout.setSpacing(8)
        chat_workspace.installEventFilter(self)
        self.conversation_header = ConversationHeader(self)
        self.session_title_label = self.conversation_header.title_label
        self.session_subtitle_label = self.conversation_header.subtitle_label
        self.chat_layout.addWidget(self.conversation_header)
        self.error_toast = _ChatErrorToast(chat_workspace, self.conversation_header)
        self.conversation_layout.addWidget(chat_workspace, 1)

        self.settings_page = QWidget()
        self.settings_page.setObjectName("AssistantSettingsPage")
        settings_page_layout = QVBoxLayout(self.settings_page)
        settings_page_layout.setContentsMargins(0, 0, 0, 0)
        settings_page_layout.setSpacing(12)

        settings_header = QHBoxLayout()
        self.settings_back_button = QPushButton("←  Back to conversation")
        self.settings_back_button.setObjectName("Subtle")
        self.settings_back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_back_button.clicked.connect(self.show_conversation)
        settings_header.addWidget(self.settings_back_button)
        settings_heading = QLabel("Assistant settings")
        settings_heading.setObjectName("AssistantTitle")
        settings_header.addWidget(settings_heading)
        settings_header.addStretch(1)
        settings_page_layout.addLayout(settings_header)

        settings_body = QWidget(self.settings_page)
        settings_body_layout = QHBoxLayout(settings_body)
        settings_body_layout.setContentsMargins(0, 2, 0, 0)
        settings_body_layout.setSpacing(14)

        self.settings_section_nav = QListWidget(settings_body)
        self.settings_section_nav.setObjectName("AssistantSettingsNav")
        self.settings_section_nav.setFixedWidth(168)
        self.settings_section_nav.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.settings_section_nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.settings_section_stack = QStackedWidget(settings_body)
        self.settings_section_stack.setObjectName("AssistantSettingsSectionStack")
        self.settings_section_nav.currentRowChanged.connect(
            self.settings_section_stack.setCurrentIndex
        )
        settings_body_layout.addWidget(self.settings_section_nav)
        settings_body_layout.addWidget(self.settings_section_stack, 1)
        settings_page_layout.addWidget(settings_body, 1)

        self._settings_general_layout = self._create_settings_section("General")
        self._settings_agent_layout = self._create_settings_section("Agent")
        self._settings_voice_layout = self._create_settings_section("Voice")
        self._settings_privacy_layout = self._create_settings_section("Privacy")
        self.settings_section_nav.setCurrentRow(0)
        self.settings_layout = self._settings_general_layout

        self.page_stack.addWidget(self.conversation_page)
        self.page_stack.addWidget(self.settings_page)
        self.page_stack.setCurrentWidget(self.conversation_page)
        root.addWidget(self.page_stack, 1)


        self.ollama_controls = QFrame()
        self.ollama_controls.setObjectName("AssistantContext")
        ollama_layout = QVBoxLayout(self.ollama_controls)
        ollama_layout.setContentsMargins(10, 8, 10, 8)
        ollama_layout.setSpacing(6)
        ollama_url_row = QHBoxLayout()
        ollama_url_row.addWidget(QLabel("Ollama URL"))
        self.ollama_url = QLineEdit(
            self.settings_store.settings.ollama_base_url
            if self.settings_store else "http://127.0.0.1:11434"
        )
        self.ollama_url.setPlaceholderText("http://127.0.0.1:11434")
        self.ollama_url.editingFinished.connect(self._provider_base_url_changed)
        ollama_url_row.addWidget(self.ollama_url, 1)
        self.refresh_ollama_button = QPushButton("Refresh")
        self.refresh_ollama_button.setObjectName("Subtle")
        self.refresh_ollama_button.setToolTip("Refresh the Ollama model list")
        self.refresh_ollama_button.clicked.connect(self.refresh_provider_models)
        ollama_url_row.addWidget(self.refresh_ollama_button)
        ollama_layout.addLayout(ollama_url_row)
        self.ollama_help = QLabel(
            "Connects to the local Ollama API. Install models with ollama pull <model> first."
        )
        self.ollama_help.setObjectName("Muted")
        self.ollama_help.setWordWrap(True)
        ollama_layout.addWidget(self.ollama_help)
        self.ollama_controls.setVisible(self._chat_provider == "ollama")
        self.settings_layout.addWidget(self.ollama_controls)

        settings_snapshot = self.settings_store.settings if self.settings_store else None
        self.custom_controls = QFrame()
        self.custom_controls.setObjectName("AssistantContext")
        custom_layout = QVBoxLayout(self.custom_controls)
        custom_layout.setContentsMargins(10, 8, 10, 8)
        custom_layout.setSpacing(6)
        custom_url_row = QHBoxLayout()
        custom_url_row.addWidget(QLabel("API base URL"))
        self.custom_api_url = QLineEdit(
            settings_snapshot.custom_api_base_url if settings_snapshot else "https://api.openai.com/v1"
        )
        self.custom_api_url.setPlaceholderText("https://api.openai.com/v1")
        self.custom_api_url.setAccessibleName("Custom API base URL")
        self.custom_api_url.editingFinished.connect(self._custom_base_url_changed)
        custom_url_row.addWidget(self.custom_api_url, 1)
        custom_layout.addLayout(custom_url_row)

        custom_key_row = QHBoxLayout()
        custom_key_row.addWidget(QLabel("API key"))
        self.custom_api_key = QLineEdit()
        self.custom_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.custom_api_key.setPlaceholderText("Paste your API key")
        self.custom_api_key.setAccessibleName("Custom API key")
        self.custom_api_key.editingFinished.connect(self._custom_key_changed)
        custom_key_row.addWidget(self.custom_api_key, 1)
        custom_layout.addLayout(custom_key_row)

        custom_model_row = QHBoxLayout()
        custom_model_row.addWidget(QLabel("Model ID"))
        self.custom_model_edit = QLineEdit(settings_snapshot.custom_api_model if settings_snapshot else "")
        self.custom_model_edit.setPlaceholderText("for example gpt-4o-mini or deepseek-chat")
        self.custom_model_edit.setAccessibleName("Custom API model identifier")
        self.custom_model_edit.editingFinished.connect(self._custom_model_entered)
        custom_model_row.addWidget(self.custom_model_edit, 1)
        self.refresh_custom_button = QPushButton("Refresh")
        self.refresh_custom_button.setObjectName("Subtle")
        self.refresh_custom_button.setToolTip("Load the model list from this API")
        self.refresh_custom_button.clicked.connect(self.refresh_provider_models)
        custom_model_row.addWidget(self.refresh_custom_button)
        custom_layout.addLayout(custom_model_row)

        # The key lives in the OS credential vault when available; otherwise it stays in memory.
        vault_available = secret_store.is_persistent_storage_available()
        stored_key = secret_store.load_api_key() if vault_available else ""
        self._custom_api_key = stored_key
        if stored_key:
            self.custom_api_key.setText(stored_key)
        self.custom_remember_check = QCheckBox("Remember key in the system credential vault")
        self.custom_remember_check.setChecked(bool(stored_key))
        # Keep this option interactive before a key has been entered. The
        # provider handler validates persistence once a non-empty key exists.
        self.custom_remember_check.setEnabled(True)
        self.custom_remember_check.setToolTip(
            "Save the Custom API key in the operating-system credential vault."
            if vault_available else
            "Credential storage is currently unavailable. The key can only be kept for this session."
        )
        self.custom_remember_check.toggled.connect(self._custom_remember_toggled)
        custom_layout.addWidget(self.custom_remember_check)

        self.custom_consent_check = QCheckBox(
            "Allow chat messages, tool results and workspace context to be sent to this endpoint"
        )
        self.custom_consent_check.setChecked(bool(settings_snapshot and settings_snapshot.custom_api_consent))
        self.custom_consent_check.toggled.connect(self._custom_consent_toggled)
        custom_layout.addWidget(self.custom_consent_check)

        self.custom_help = QLabel(
            "Works with any OpenAI-compatible Chat Completions API (OpenAI, OpenRouter, Groq, "
            "DeepSeek, LM Studio, vLLM and similar). Remote endpoints must use https://."
            + ("" if vault_available else
               " The system credential vault is unavailable, so the key is kept only for this session.")
        )
        self.custom_help.setObjectName("Muted")
        self.custom_help.setWordWrap(True)
        custom_layout.addWidget(self.custom_help)
        self.custom_controls.setVisible(self._chat_provider == "custom")
        self.settings_layout.addWidget(self.custom_controls)

        project_card = QFrame()
        project_card.setObjectName("AssistantContext")
        project_layout = QHBoxLayout(project_card)
        project_layout.setContentsMargins(11, 8, 9, 8)
        project_layout.setSpacing(8)
        project_text = QVBoxLayout()
        project_text.setSpacing(2)
        project_caption = QLabel("PROJECT CONTEXT")
        project_caption.setObjectName("AssistantEyebrow")
        self.project_label = QLabel(str(self.project_dir))
        self.project_label.setObjectName("AssistantProject")
        self.project_label.setWordWrap(True)
        self.project_label.setToolTip(str(self.project_dir))
        project_text.addWidget(project_caption)
        project_text.addWidget(self.project_label)
        project_layout.addLayout(project_text, 1)

        self.project_button = QPushButton("Change")
        self.project_button.setObjectName("Subtle")
        self.project_button.setToolTip("Choose the project directory for the OpenCode session")
        self.project_button.clicked.connect(self.choose_project)
        project_layout.addWidget(self.project_button)
        self.project_card = project_card
        self.settings_layout.addWidget(project_card)
        self.settings_layout.addStretch(1)

        # Agent-only controls live in their own settings section, never in the chat dock.
        self.settings_layout = self._settings_agent_layout
        agent_mode_card = QFrame()
        agent_mode_card.setObjectName("AssistantSettingsCard")
        agent_mode_layout = QVBoxLayout(agent_mode_card)
        agent_mode_layout.setContentsMargins(14, 12, 14, 12)
        agent_mode_layout.setSpacing(7)
        agent_mode_title = QLabel("Agent mode")
        agent_mode_title.setObjectName("AssistantSectionTitle")
        agent_mode_description = QLabel(
            "Enable all permitted Agent tools for Ollama and Custom API, including PowerShell "
            "commands, desktop actions, browser actions, Transcriber app actions and Skills. "
            "OpenCode uses its separate native tools and the same host permission policies."
        )
        agent_mode_description.setObjectName("Muted")
        agent_mode_description.setWordWrap(True)
        self.agent_mode_check = QCheckBox("Enable Agent mode for Ollama and Custom API")
        self.agent_mode_check.setObjectName("AssistantAgentMode")
        self.agent_mode_check.setChecked(
            self.settings_store.settings.assistant_agent_mode
            if self.settings_store else True
        )
        self.agent_mode_check.toggled.connect(self._on_agent_mode_toggled)
        self.agent_mode_check.setToolTip(
            "When disabled, the selected direct provider receives no action tools (PowerShell, "
            "desktop, browser, Transcriber app actions or Skills)."
        )
        agent_mode_layout.addWidget(agent_mode_title)
        agent_mode_layout.addWidget(agent_mode_description)
        agent_mode_layout.addWidget(self.agent_mode_check)
        self.settings_layout.addWidget(agent_mode_card)

        # Keep capability grants visible and persistent in Assistant settings.
        permissions_card = QFrame()
        permissions_card.setObjectName("AssistantSettingsCard")
        permissions_layout = QVBoxLayout(permissions_card)
        permissions_layout.setContentsMargins(14, 12, 14, 14)
        permissions_layout.setSpacing(8)
        permissions_title = QLabel("Tool permissions")
        permissions_title.setObjectName("AssistantSectionTitle")
        permissions_description = QLabel(
            "Choose which built-in Transcriber tools the Agent can use. Grants are saved immediately "
            "and remain active after restarting the app. Sensitive actions may still ask for "
            "confirmation according to the approval policy below."
        )
        permissions_description.setObjectName("Muted")
        permissions_description.setWordWrap(True)
        permissions_layout.addWidget(permissions_title)
        permissions_layout.addWidget(permissions_description)

        permission_options = (
            (AgentPermission.READ_ONLY, "Read app and transcript data",
             "Allow reading the current page, audio state, transcript and project metadata."),
            (AgentPermission.EDIT_CONTENT, "Edit transcripts and subtitles",
             "Allow changing transcript text, timings, speakers and subtitle cues."),
            (AgentPermission.MODIFY_SETTINGS, "Change application settings",
             "Allow the Agent to change supported application preferences."),
            (AgentPermission.AUDIO_CAPTURE, "Capture microphone audio",
             "Allow microphone capture and voice-related actions."),
            (AgentPermission.FILE_EXPORT, "Export transcripts and subtitle files",
             "Allow writing supported exports to application-managed output locations."),
            (AgentPermission.MODEL_MANAGEMENT, "Manage and download AI models",
             "Allow model installation, removal and runtime management."),
            (AgentPermission.BROWSER_CONTROL, "Browser control",
             "Allow searching the web, opening pages and reading the controlled browser."),
            (AgentPermission.DESKTOP_CONTROL, "Desktop control",
             "Allow launching approved apps and opening local files or folders. Individual desktop "
             "actions still request confirmation."),
            (AgentPermission.COMMAND_EXECUTION, "Run PowerShell commands",
             "Allow the Agent to run general-purpose PowerShell commands and scripts available to your current Windows account, including local files, processes, repositories, development, builds, tests and system diagnostics. Every invocation still shows the command and requires your confirmation."),
            (AgentPermission.DESTRUCTIVE_ACTIONS, "Destructive actions",
             "Allow recognized destructive or system-changing PowerShell operations such as deletion, overwrite, moves, package installation, registry, disk and system configuration. These still require per-command confirmation."),
        )
        configured = set(
            str(value) for value in (
                self.settings_store.settings.agent_permissions
                if self.settings_store else [item.value for item in DEFAULT_PERMISSIONS]
            )
        )
        self.agent_permission_checks: dict[AgentPermission, QCheckBox] = {}
        for permission, label, help_text in permission_options:
            checkbox = QCheckBox(label)
            checkbox.setObjectName(f"AssistantPermission_{permission.value}")
            checkbox.setToolTip(help_text)
            checkbox.setChecked(permission.value in configured)
            checkbox.toggled.connect(
                lambda enabled, selected=permission: self._on_agent_permission_toggled(
                    selected, enabled
                )
            )
            self.agent_permission_checks[permission] = checkbox
            permissions_layout.addWidget(checkbox)

        trust_browser_row = QFrame()
        trust_browser_row.setObjectName("AssistantPermissionTrustRow")
        trust_browser_layout = QVBoxLayout(trust_browser_row)
        trust_browser_layout.setContentsMargins(8, 8, 8, 6)
        trust_browser_layout.setSpacing(4)
        self.agent_trust_browser_check = QCheckBox(
            "Remember browser approval — do not ask before each interaction"
        )
        self.agent_trust_browser_check.setObjectName("AssistantTrustBrowser")
        trusted_permissions = (
            self.settings_store.settings.agent_trusted_permissions
            if self.settings_store else []
        )
        self.agent_trust_browser_check.setChecked(
            AgentPermission.BROWSER_CONTROL.value in trusted_permissions
        )
        self.agent_trust_browser_check.setToolTip(
            "When enabled, browser clicks, form fills, key presses and browser close actions "
            "can run without a separate confirmation dialog. Search/open/read already run "
            "without a per-action prompt. This does not trust PowerShell or destructive actions."
        )
        self.agent_trust_browser_check.toggled.connect(
            self._on_agent_trust_browser_toggled
        )
        trust_browser_layout.addWidget(self.agent_trust_browser_check)
        trust_browser_note = QLabel(
            "Only applies to Browser control. Desktop actions, PowerShell commands and destructive "
            "operations still keep their own confirmation safeguards."
        )
        trust_browser_note.setObjectName("Muted")
        trust_browser_note.setWordWrap(True)
        trust_browser_layout.addWidget(trust_browser_note)
        permissions_layout.addWidget(trust_browser_row)
        self.settings_layout.addWidget(permissions_card)
        self._sync_agent_permission_controls()

        prompt_library_card = QFrame()
        prompt_library_card.setObjectName("AssistantSettingsCard")
        prompt_library_layout = QVBoxLayout(prompt_library_card)
        prompt_library_layout.setContentsMargins(14, 12, 14, 12)
        prompt_library_layout.setSpacing(7)
        prompt_library_title = QLabel("Agent instructions")
        prompt_library_title.setObjectName("AssistantSectionTitle")
        prompt_library_description = QLabel(
            "Manage the coordinator prompt and specialist instructions used by OpenCode."
        )
        prompt_library_description.setObjectName("Muted")
        prompt_library_description.setWordWrap(True)
        self.prompt_library_button = QPushButton("Open prompt library")
        self.prompt_library_button.setObjectName("Subtle")
        self.prompt_library_button.setToolTip(
            "Edit specialist instructions, paste prompts or copy the Agent coordinator prompt."
        )
        self.prompt_library_button.clicked.connect(self.open_prompt_library)
        prompt_library_layout.addWidget(prompt_library_title)
        prompt_library_layout.addWidget(prompt_library_description)
        prompt_library_layout.addWidget(self.prompt_library_button)
        self.settings_layout.addWidget(prompt_library_card)

        self.skills_card = QFrame()
        self.skills_card.setObjectName("AssistantSettingsCard")
        skills_layout = QVBoxLayout(self.skills_card)
        skills_layout.setContentsMargins(14, 12, 14, 14)
        skills_layout.setSpacing(8)
        skills_title = QLabel("Agent skills")
        skills_title.setObjectName("AssistantSectionTitle")
        skills_layout.addWidget(skills_title)
        skills_description = QLabel(
            "Skills add reusable workflows and specialist knowledge. The Agent loads a skill's "
            "instructions only when a task matches its description. Downloaded scripts are stored "
            "as resources and are never executed automatically."
        )
        skills_description.setObjectName("Muted")
        skills_description.setWordWrap(True)
        skills_layout.addWidget(skills_description)
        self.skills_catalog_combo = QComboBox()
        for item in self.skill_manager.CATALOG:
            self.skills_catalog_combo.addItem(item["label"], item["url"])
        skills_layout.addWidget(self.skills_catalog_combo)
        skills_actions = QHBoxLayout()
        self.skills_install_button = QPushButton("Install selected skill")
        self.skills_install_button.setObjectName("Primary")
        self.skills_install_button.clicked.connect(self.install_selected_skill)
        self.skills_refresh_button = QPushButton("Refresh")
        self.skills_refresh_button.setObjectName("Subtle")
        self.skills_refresh_button.clicked.connect(self.refresh_skills)
        skills_actions.addWidget(self.skills_install_button)
        skills_actions.addWidget(self.skills_refresh_button)
        skills_layout.addLayout(skills_actions)
        self.skills_custom_url = QLineEdit()
        self.skills_custom_url.setPlaceholderText(
            "Or paste a GitHub skill folder URL …/tree/main/path/to/skill"
        )
        skills_layout.addWidget(self.skills_custom_url)
        self.skills_custom_install_button = QPushButton("Install from GitHub URL")
        self.skills_custom_install_button.setObjectName("Subtle")
        self.skills_custom_install_button.clicked.connect(self.install_custom_skill)
        skills_layout.addWidget(self.skills_custom_install_button)
        self.skills_list_label = QLabel()
        self.skills_list_label.setObjectName("AssistantSkillsList")
        self.skills_list_label.setWordWrap(True)
        skills_layout.addWidget(self.skills_list_label)
        self.skills_status_label = QLabel("")
        self.skills_status_label.setObjectName("Muted")
        self.skills_status_label.setWordWrap(True)
        skills_layout.addWidget(self.skills_status_label)
        self.settings_layout.addWidget(self.skills_card)
        self.settings_layout.addStretch(1)
        self.refresh_skills()

        self.conversation_view = ConversationView(self.ui_icons, self)
        self.chat_layout.addWidget(self.conversation_view, 1)
        # Thinking tokens belong to the active assistant message, directly
        # above its answer. Do not render a detached footer/status widget.
        self.signals.ollama_thinking.connect(self._append_thinking_chunk)

        # Legacy inspection surface kept synchronized for integrations that
        # historically read chat_view.toPlainText().
        self.chat_view = QTextBrowser(self)
        self.chat_view.setObjectName("AssistantChatCompatibilityMirror")
        self.chat_view.hide()
        self.log = self.chat_view

        self.composer = MessageComposer(
            self.ui_icons, chat_workspace, provider=self._chat_provider
        )
        self.prompt = self.composer.prompt
        self.conversation_view.prompt_selected.connect(
            self.composer.prompt.setPlainText
        )
        self.conversation_view.prompt_selected.connect(
            lambda _text: self.composer.prompt.setFocus()
        )
        self.model_picker = self.composer.model_picker
        self.provider_combo = self.composer.provider_combo
        self.model_combo = self.composer.model_combo
        self.ollama_model_combo = self.model_combo
        self.activity_label = self.composer.status_label
        self.connection_state = self.model_picker.status_label
        self.voice_chat_button = self.composer.voice_chat_button
        self.voice_live_status = self.composer.voice_live_status
        self.stop_button = self.composer.stop_button
        self.send_button = self.composer.send_button
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.composer.connect_requested.connect(self.connect_provider)
        self.composer.disconnect_requested.connect(self.disconnect_provider)
        self.composer.send_requested.connect(self.send_prompt)
        self.composer.stop_requested.connect(self.cancel_prompt)
        self.composer.voice_requested.connect(self.start_voice_chat)
        self.composer.error_requested.connect(self.error_toast.show_message)
        self.composer.retry_requested.connect(self.retry_provider_connection)
        self.chat_layout.addWidget(self.composer)



        self.settings_layout = self._settings_voice_layout
        self.voice_panel = QFrame()
        self.voice_panel.setObjectName("AssistantSettingsCard")
        voice_layout = QVBoxLayout(self.voice_panel)
        voice_layout.setContentsMargins(14, 12, 14, 14)
        voice_layout.setSpacing(9)

        voice_header = QHBoxLayout()
        voice_section_title = QLabel("Voice input")
        voice_section_title.setObjectName("AssistantSectionTitle")
        voice_header.addWidget(voice_section_title)
        voice_header.addStretch(1)
        self.voice_state_label = QLabel("Voice off")
        self.voice_state_label.setObjectName("Muted")
        voice_header.addWidget(self.voice_state_label)
        voice_header.addStretch(1)
        voice_layout.addLayout(voice_header)

        wake_phrase_title = QLabel("Activation keyword / phrase")
        voice_layout.addWidget(wake_phrase_title)
        self.wake_phrase = QLineEdit(
            self.settings_store.settings.wake_phrase if self.settings_store else "transcriber"
        )
        self.wake_phrase.setPlaceholderText("For example: transcriber")
        self.wake_phrase.setToolTip(
            "Vosk listens for this phrase. Use words supported by the selected model's language."
        )
        voice_layout.addWidget(self.wake_phrase)

        asr_title = QLabel("Faster-Whisper speech-to-text model")
        voice_layout.addWidget(asr_title)
        self.voice_asr_combo = QComboBox()
        self.voice_asr_combo.setToolTip(
            "This local model turns each captured voice command into text before it is sent to the chat model."
        )
        self.voice_asr_combo.currentIndexChanged.connect(self._voice_asr_model_changed)
        voice_layout.addWidget(self.voice_asr_combo)
        self.refresh_voice_asr_models(
            self.settings_store.settings.voice_asr_model if self.settings_store else ""
        )

        model_title = QLabel("Vosk model used for wake-word detection")
        voice_layout.addWidget(model_title)
        model_row = QHBoxLayout()
        self.wake_model_combo = QComboBox()
        self.wake_model_combo.setMinimumWidth(170)
        self.wake_model_combo.setToolTip(
            "This model detects only the activation phrase. Faster-Whisper transcribes the command."
        )
        self.wake_model_refresh_button = QPushButton("Refresh")
        self.wake_model_refresh_button.setObjectName("Subtle")
        self.wake_model_refresh_button.clicked.connect(lambda: self.refresh_wake_models())
        self.wake_model_browse_button = QPushButton("Browse local…")
        self.wake_model_browse_button.setObjectName("Subtle")
        self.wake_model_browse_button.clicked.connect(self.choose_wake_model)
        model_row.addWidget(self.wake_model_combo, 1)
        model_row.addWidget(self.wake_model_refresh_button)
        model_row.addWidget(self.wake_model_browse_button)
        voice_layout.addLayout(model_row)
        self.wake_model_help = QLabel()
        self.wake_model_help.setObjectName("Muted")
        self.wake_model_help.setWordWrap(True)
        voice_layout.addWidget(self.wake_model_help)
        saved_model = (
            self.settings_store.settings.wake_model_directory if self.settings_store else ""
        )
        self.refresh_wake_models(saved_model)

        voice_actions = QHBoxLayout()
        self.wake_button = QPushButton("Enable local wake")
        self.wake_button.setObjectName("Subtle")
        self.wake_button.clicked.connect(self.toggle_voice_agent)
        self.ptt_button = QPushButton("Push to talk")
        self.ptt_button.setObjectName("Subtle")
        self.ptt_button.clicked.connect(self.push_to_talk)
        self.ptt_button.setEnabled(False)
        self.wake_button.hide()
        voice_actions.addWidget(self.ptt_button)
        voice_layout.addLayout(voice_actions)

        voice_options = QHBoxLayout()
        voice_options.addWidget(QLabel("Finish after"))
        self.voice_silence_spin = QDoubleSpinBox()
        self.voice_silence_spin.setRange(0.5, 8.0)
        self.voice_silence_spin.setDecimals(1)
        self.voice_silence_spin.setSingleStep(0.1)
        self.voice_silence_spin.setSuffix(" s silence")
        self.voice_silence_spin.setValue(
            getattr(self.settings_store.settings, "voice_silence_seconds", 1.5)
            if self.settings_store else 1.5
        )
        self.voice_silence_spin.valueChanged.connect(self._set_voice_silence_seconds)
        voice_options.addWidget(self.voice_silence_spin)
        voice_options.addStretch(1)
        voice_layout.addLayout(voice_options)

        self.voice_auto_submit_check = QCheckBox(
            "Send recognized commands to Agent automatically"
        )
        self.voice_auto_submit_check.setChecked(
            bool(self.settings_store and self.settings_store.settings.voice_auto_submit)
        )
        self.voice_auto_submit_check.toggled.connect(self._set_voice_auto_submit)
        voice_layout.addWidget(self.voice_auto_submit_check)
        voice_help = QLabel(
            "Vosk listens locally for the wake phrase. The app then records your command, "
            "waits for the full silence interval and transcribes it with the installed local Faster-Whisper model. "
            "Commands stay in memory and are not saved as recordings."
        )
        voice_help.setObjectName("Muted")
        voice_help.setWordWrap(True)
        voice_layout.addWidget(voice_help)

        self.voice_panel.setVisible(True)
        self.settings_layout.addWidget(self.voice_panel)
        self.settings_layout.addStretch(1)

        self.settings_layout = self._settings_privacy_layout
        privacy = QLabel(
            "Voice wake detection and command audio are processed locally. "
            "Only the recognized text is sent to the selected chat provider."
        )
        privacy.setObjectName("Muted")
        privacy.setWordWrap(True)
        privacy_card = QFrame()
        privacy_card.setObjectName("AssistantSettingsCard")
        privacy_layout = QVBoxLayout(privacy_card)
        privacy_layout.setContentsMargins(14, 10, 14, 10)
        privacy_layout.addWidget(privacy)
        self.settings_layout.addWidget(privacy_card)
        self.settings_layout.addStretch(1)

        self._chat_refresh_timer = QTimer(self)
        self._chat_refresh_timer.setSingleShot(True)
        self._chat_refresh_timer.setInterval(45)
        self._chat_refresh_timer.timeout.connect(self._refresh_chat)
        self._auto_connect_timer = QTimer(self)
        self._auto_connect_timer.setSingleShot(True)
        self._auto_connect_timer.timeout.connect(self._auto_connect_provider)
        self._refresh_chat()
        self._apply_provider_ui()
        self._refresh_session_list()
        self._refresh_chat()
        self._sync_voice_orb()
        if auto_connect:
            self._auto_connect_timer.start(0)

    def eventFilter(self, watched, event):
        if (
            watched is getattr(self, "chat_workspace", None)
            and event.type() == QEvent.Type.Resize
            and hasattr(self, "chat_layout")
        ):
            narrow = event.size().width() < 560
            margins = (2, 1, 2, 2) if narrow else (6, 2, 6, 4)
            if self.chat_layout.getContentsMargins() != margins:
                self.chat_layout.setContentsMargins(*margins)
                self.chat_layout.setSpacing(6 if narrow else 8)
        return super().eventFilter(watched, event)

    def _create_settings_section(self, title: str):
        """Create one scrollable settings page and its matching sidebar entry."""
        item = QListWidgetItem(str(title))
        self.settings_section_nav.addItem(item)

        scroll = QScrollArea(self.settings_section_stack)
        scroll.setObjectName("AssistantSettingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("AssistantSettingsContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 10, 12)
        layout.setSpacing(12)
        scroll.setWidget(content)
        self.settings_section_stack.addWidget(scroll)
        if title == "Agent":
            self.settings_scroll = scroll
        return layout

    def _on_agent_mode_toggled(self, enabled: bool):
        if self.settings_store:
            self.settings_store.update(assistant_agent_mode=bool(enabled))

    def _current_agent_permissions(self) -> set[AgentPermission]:
        if self.settings_store:
            values = self.settings_store.settings.agent_permissions or []
        elif self._action_registry is not None:
            return set(self._action_registry.permissions)
        else:
            return set(DEFAULT_PERMISSIONS)
        result = set()
        for value in values:
            try:
                result.add(AgentPermission(value))
            except ValueError:
                continue
        return result

    def _sync_agent_permission_controls(self):
        permissions = self._current_agent_permissions()
        for permission, checkbox in getattr(self, "agent_permission_checks", {}).items():
            checkbox.blockSignals(True)
            checkbox.setChecked(permission in permissions)
            checkbox.blockSignals(False)
        trusted = (
            self.settings_store.settings.agent_trusted_permissions
            if self.settings_store else []
        )
        trust_enabled = AgentPermission.BROWSER_CONTROL.value in trusted
        if not self.settings_store and self._action_registry is not None:
            trust_enabled = AgentPermission.BROWSER_CONTROL in self._action_registry.trusted_permissions
        checkbox = getattr(self, "agent_trust_browser_check", None)
        if checkbox is not None:
            checkbox.blockSignals(True)
            checkbox.setChecked(trust_enabled)
            checkbox.setEnabled(AgentPermission.BROWSER_CONTROL in permissions)
            checkbox.blockSignals(False)

    def _on_agent_permission_toggled(self, permission: AgentPermission, enabled: bool):
        permissions = self._current_agent_permissions()
        if enabled:
            permissions.add(permission)
        else:
            permissions.discard(permission)
        if self.settings_store:
            self.settings_store.update(
                agent_permissions=sorted(item.value for item in permissions)
            )
        if self._action_registry is not None:
            self._action_registry.set_permission(permission, bool(enabled))

        if permission == AgentPermission.BROWSER_CONTROL and not enabled:
            # Revoking browser control also clears its remembered trust grant.
            trust_checkbox = getattr(self, "agent_trust_browser_check", None)
            if trust_checkbox is not None:
                trust_checkbox.blockSignals(True)
                trust_checkbox.setChecked(False)
                trust_checkbox.setEnabled(False)
                trust_checkbox.blockSignals(False)
            if self.settings_store:
                trusted = set(self.settings_store.settings.agent_trusted_permissions)
                trusted.discard(AgentPermission.BROWSER_CONTROL.value)
                self.settings_store.update(agent_trusted_permissions=sorted(trusted))
            if self._action_registry is not None:
                self._action_registry.set_trusted_permission(
                    AgentPermission.BROWSER_CONTROL, False
                )
        elif permission == AgentPermission.BROWSER_CONTROL:
            trust_checkbox = getattr(self, "agent_trust_browser_check", None)
            if trust_checkbox is not None:
                trust_checkbox.setEnabled(True)

    def _on_agent_trust_browser_toggled(self, enabled: bool):
        if enabled and AgentPermission.BROWSER_CONTROL not in self._current_agent_permissions():
            browser_checkbox = self.agent_permission_checks[AgentPermission.BROWSER_CONTROL]
            browser_checkbox.setChecked(True)
        trusted = set(
            self.settings_store.settings.agent_trusted_permissions
            if self.settings_store else []
        )
        if enabled:
            trusted.add(AgentPermission.BROWSER_CONTROL.value)
        else:
            trusted.discard(AgentPermission.BROWSER_CONTROL.value)
        if self.settings_store:
            self.settings_store.update(agent_trusted_permissions=sorted(trusted))
        if self._action_registry is not None:
            self._action_registry.set_trusted_permission(
                AgentPermission.BROWSER_CONTROL, bool(enabled)
            )

    def refresh_skills(self):
        skills = self.skill_manager.list_skills()
        if not skills:
            self.skills_list_label.setText("No Agent Skills are installed.")
            return
        self.skills_list_label.setText(
            "Installed skills\\n"
            + "\\n".join(
                f"• {skill.name} — {skill.description}" for skill in skills
            )
        )

    def show_skills(self):
        self.show_settings()
        self.settings_section_nav.setCurrentRow(1)

    def install_selected_skill(self):
        url = str(self.skills_catalog_combo.currentData() or "").strip()
        if url:
            self._install_skill_url(url)

    def install_custom_skill(self):
        url = self.skills_custom_url.text().strip()
        if not url:
            self.skills_status_label.setText("Paste a public GitHub skill folder URL first.")
            return
        self._install_skill_url(url)

    def _install_skill_url(self, url: str):
        self.skills_install_button.setEnabled(False)
        self.skills_custom_install_button.setEnabled(False)
        self.skills_status_label.setText("Downloading and validating the Agent Skill…")
        worker = FunctionWorker(lambda _emit: self.skill_manager.install_from_github(url))
        worker.signals.result.connect(self._on_skill_installed)
        worker.signals.error.connect(
            lambda message: self.skills_status_label.setText(f"Skill installation failed: {message}")
        )
        worker.signals.finished.connect(
            lambda: (
                self.skills_install_button.setEnabled(True),
                self.skills_custom_install_button.setEnabled(True),
            )
        )
        self.thread_pool.start(worker)

    def _on_skill_installed(self, skill):
        self.refresh_skills()
        self.skills_status_label.setText(
            f"Installed {skill.name}. Its instructions are now available to the Agent."
        )
        self.skills_custom_url.clear()

    def set_agent_runtime(self, action_registry):
        """Attach the application's permission-aware action registry."""
        self._action_registry = action_registry
        self.agent_mode_check.setEnabled(action_registry is not None)
        if action_registry is not None:
            configured_permissions = self._current_agent_permissions()
            for permission in AgentPermission:
                action_registry.set_permission(
                    permission, permission in configured_permissions
                )
            trusted = (
                self.settings_store.settings.agent_trusted_permissions
                if self.settings_store else []
            )
            action_registry.set_trusted_permission(
                AgentPermission.BROWSER_CONTROL,
                AgentPermission.BROWSER_CONTROL.value in trusted,
            )
            self._sync_agent_permission_controls()
            self.agent_mode_check.setToolTip(
                "Ollama sees only tools enabled in the Tool permissions section. "
                "Browser interactions can be trusted persistently; desktop, PowerShell and destructive "
                "actions still require confirmation."
            )
        self._apply_provider_ui()

    def show_settings(self):
        """Switch to the dedicated assistant settings page."""
        self.page_stack.setCurrentWidget(self.settings_page)
        self.settings_button.setAccessibleName("Assistant settings open")

    def show_conversation(self):
        """Return to the uncluttered conversation surface."""
        self.page_stack.setCurrentWidget(self.conversation_page)
        self.settings_button.setAccessibleName("Open assistant settings")
        self.prompt.setFocus()

    @staticmethod
    def _markdown_fragment(value: str) -> str:
        """Render message Markdown using Qt's rich-text parser."""
        document = QTextDocument()
        document.setMarkdown(str(value or ""))
        rendered = document.toHtml()
        lowered = rendered.casefold()
        body_start = lowered.find("<body")
        if body_start >= 0:
            opening_end = rendered.find(">", body_start)
            closing_start = lowered.find("</body>", opening_end)
            if opening_end >= 0 and closing_start >= 0:
                fragment = rendered[opening_end + 1:closing_start]
            elif opening_end >= 0:
                fragment = rendered[opening_end + 1:]
            else:
                fragment = rendered
        else:
            fragment = rendered
        return fragment
    def sync_settings(self):
        if not self.settings_store:
            return
        settings = self.settings_store.settings
        self.wake_phrase.setText(settings.wake_phrase)
        self.ollama_url.setText(settings.ollama_base_url)
        self.custom_api_url.setText(settings.custom_api_base_url)
        self.custom_model_edit.setText(settings.custom_api_model)
        self.custom_consent_check.blockSignals(True)
        self.custom_consent_check.setChecked(settings.custom_api_consent)
        self.custom_consent_check.blockSignals(False)
        provider_index = self.provider_combo.findData(settings.chat_provider)
        if provider_index >= 0 and provider_index != self.provider_combo.currentIndex():
            self.provider_combo.setCurrentIndex(provider_index)
        self.refresh_voice_asr_models(settings.voice_asr_model)
        if hasattr(self, "voice_silence_spin"):
            self.voice_silence_spin.setValue(settings.voice_silence_seconds)
        if hasattr(self, "voice_auto_submit_check"):
            self.voice_auto_submit_check.setChecked(settings.voice_auto_submit)
        if hasattr(self, "agent_mode_check"):
            self.agent_mode_check.blockSignals(True)
            self.agent_mode_check.setChecked(settings.assistant_agent_mode)
            self.agent_mode_check.blockSignals(False)
        self._sync_agent_permission_controls()
        if self._action_registry is not None:
            for permission in AgentPermission:
                self._action_registry.set_permission(
                    permission, permission.value in settings.agent_permissions
                )
            self._action_registry.set_trusted_permission(
                AgentPermission.BROWSER_CONTROL,
                AgentPermission.BROWSER_CONTROL.value in settings.agent_trusted_permissions,
            )
        self.refresh_wake_models(settings.wake_model_directory)
        if not (self.client and self.client.connected) and settings.opencode_project_directory:
            candidate = Path(settings.opencode_project_directory).expanduser()
            if candidate.is_dir():
                self.project_dir = candidate.resolve()
                self._set_project_label()

    def _set_project_label(self):
        path = str(self.project_dir)
        self.project_label.setText(path if len(path) <= 54 else f"…{path[-51:]}")
        self.project_label.setToolTip(path)

    def choose_project(self):
        path = QFileDialog.getExistingDirectory(
            self, "Choose OpenCode project", str(self.project_dir)
        )
        if not path:
            return
        new_path = Path(path).resolve()
        if not new_path.is_dir():
            return
        if self.client and self.client.connected:
            QMessageBox.information(
                self, "Disconnect first",
                "The active ACP process is bound to its original working directory. "
                "Disconnect first, then change the project and reconnect.",
            )
            return
        self.project_dir = new_path
        self._set_project_label()
        if self.settings_store:
            self.settings_store.update(opencode_project_directory=str(new_path))

    @staticmethod
    def _mcp_child_environment(source=None):
        """Pass only the runtime environment needed by the local MCP process."""
        allowed = {
            "path", "systemroot", "windir", "temp", "tmp", "home",
            "userprofile", "appdata", "localappdata", "programdata",
            "virtual_env", "conda_prefix", "pythonpath", "pythonhome",
            "ld_library_path", "dyld_library_path",
        }
        source = os.environ if source is None else source
        return {
            str(key): str(value)
            for key, value in source.items()
            if str(key).casefold() in allowed
        }

    def _mcp_server_config(self):
        if getattr(sys, "frozen", False):
            command, args = sys.executable, ["--mcp-server"]
        else:
            command, args = sys.executable, ["-m", "transcriber.mcp_server"]
        return [{
            "type": "stdio",
            "name": "transcriber",
            "command": command,
            "args": args,
            "env": self._mcp_child_environment(),
        }]

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self):
        """Cancel active providers and queue owned-resource cleanup before pool drain."""
        if getattr(self, "_shutting_down", False):
            return
        self._shutting_down = True
        self._stop_requested = True
        self._start_voice_after_connect = False
        self._voice_conversation_mode = False
        self._pending_session_switch = None
        self._pending_opencode_browser_fallback = None
        self._pending_opencode_recovery = ""
        self._session_persist_timer.stop()
        self._chat_refresh_timer.stop()
        self._auto_connect_timer.stop()
        self.conversation_view.dispose()
        self._persist_current_session()

        if self._model_load_cancellation is not None:
            self._model_load_cancellation.cancel()
        refresh_cancellation = getattr(self, "_ollama_refresh_cancellation", None)
        if refresh_cancellation is not None:
            refresh_cancellation.cancel()
        if self._ollama_cancellation is not None:
            self._ollama_cancellation.cancel()

        cleanup_targets = []
        if self.voice_agent:
            agent, self.voice_agent = self.voice_agent, None
            close_agent = getattr(agent, "close", None)
            if callable(close_agent):
                self._closing_voice_agents.append(agent)
                cleanup_targets.append(("Transcriber-voice-shutdown", close_agent))

        client, self.client = self.client, None
        if client:
            close_client = getattr(client, "close", None)
            if callable(close_client):
                self._closing_opencode_clients.append(client)
                cleanup_targets.append(("Transcriber-opencode-shutdown", close_client))

        # Never queue cleanup behind Agent calls in the same QThreadPool.
        # A blocked ACP prompt or microphone start must not prevent its own close.
        for name, target in cleanup_targets:
            worker = threading.Thread(target=target, name=name, daemon=True)
            self._shutdown_threads.append(worker)
            worker.start()

    @property
    def shutdown_complete(self) -> bool:
        threads_stopped = all(
            not worker.is_alive() for worker in self._shutdown_threads
        )
        voice_stopped = all(
            bool(getattr(agent, "shutdown_complete", True))
            for agent in self._closing_voice_agents
        )
        opencode_stopped = all(
            bool(getattr(client, "shutdown_complete", True))
            for client in self._closing_opencode_clients
        )
        return threads_stopped and voice_stopped and opencode_stopped
