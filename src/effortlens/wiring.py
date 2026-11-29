"""Turn config and secrets into concrete adapters.

Adapters are imported inside the builders so that an unused provider
(and its dependencies) is never loaded.
"""

from __future__ import annotations

from effortlens.config import AppConfig, Secrets
from effortlens.core.errors import ConfigurationError
from effortlens.core.ports import LLMClient, Notifier, TicketSource
from effortlens.worker.pipeline import Deps


class ConfigError(ConfigurationError):
    """The configuration asks for something the environment cannot provide."""


def _require(value: str | None, name: str, needed_for: str) -> str:
    if not value:
        raise ConfigError(f"{name} is not set (needed for {needed_for})")
    return value


def build_llm(config: AppConfig, secrets: Secrets) -> LLMClient:
    llm = config.llm
    match llm.provider:
        case "anthropic":
            from effortlens.adapters.llm.anthropic import AnthropicLLM

            return AnthropicLLM(
                api_key=_require(secrets.anthropic_api_key, "ANTHROPIC_API_KEY", "llm.provider"),
                model=llm.model,
                prompt_version=llm.prompt_version,
                timeout=llm.timeout_seconds,
            )
        case "openai":
            from effortlens.adapters.llm.openai import OpenAILLM

            return OpenAILLM(
                api_key=_require(secrets.openai_api_key, "OPENAI_API_KEY", "llm.provider"),
                model=llm.model,
                prompt_version=llm.prompt_version,
                timeout=llm.timeout_seconds,
            )
        case "ollama":
            from effortlens.adapters.llm.ollama import OllamaLLM

            return OllamaLLM(
                base_url=secrets.ollama_base_url,
                model=llm.model,
                prompt_version=llm.prompt_version,
                timeout=llm.timeout_seconds,
            )
        case "laya":
            from effortlens.adapters.llm.laya import LayaLLM

            return LayaLLM()
        case "fake":
            from effortlens.adapters.llm.fake import FakeLLM

            return FakeLLM()


def build_source(config: AppConfig, secrets: Secrets) -> TicketSource:
    match config.source.type:
        case "zendesk":
            from effortlens.adapters.sources.zendesk import ZendeskSource

            return ZendeskSource(
                subdomain=_require(secrets.zendesk_subdomain, "ZENDESK_SUBDOMAIN", "source.type"),
                email=_require(secrets.zendesk_email, "ZENDESK_EMAIL", "source.type"),
                api_token=_require(secrets.zendesk_api_token, "ZENDESK_API_TOKEN", "source.type"),
                high_threshold=config.escalation.threshold,
            )
        case "file":
            from effortlens.adapters.sources.file import FileSource

            return FileSource(config.source.path, out_path=config.source.out_path)


def build_notifier(config: AppConfig, secrets: Secrets) -> Notifier:
    match config.notifier.type:
        case "slack":
            from effortlens.adapters.notifiers.slack import SlackNotifier

            return SlackNotifier(
                _require(secrets.slack_bot_token, "SLACK_BOT_TOKEN", "notifier.type"),
                base_url=config.ui.base_url,
            )
        case "console":
            from effortlens.adapters.notifiers.console import ConsoleNotifier

            return ConsoleNotifier()


def build_deps(config: AppConfig, secrets: Secrets) -> Deps:
    return Deps(
        source=build_source(config, secrets),
        llm=build_llm(config, secrets),
        notifier=build_notifier(config, secrets),
        config=config,
    )
