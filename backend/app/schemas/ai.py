from datetime import datetime

from pydantic import BaseModel, Field, SecretStr

from app.database.models.enums import AiLabel, AiMode, AiProvider

# A model name as providers write them: claude-sonnet-5-5, grok-4, openai/gpt-oss-120b.
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$"


class AiSettingsOut(BaseModel):
    enabled: bool
    mode: AiMode
    provider: AiProvider | None  # own key only
    model: str | None
    has_key: bool  # the key itself is never returned
    platform_available: bool  # Inbox Fairy AI is set up on this server
    used_this_month: int  # summaries with Inbox Fairy AI
    monthly_limit: int | None  # None = unlimited
    resets_at: datetime


class UpdateAiSettingsRequest(BaseModel):
    """Own key: provider and model default to the saved ones, and the saved key is kept
    unless a new one is given (it must be, when the provider changes)."""

    enabled: bool
    mode: AiMode
    provider: AiProvider | None = None
    model: str | None = Field(default=None, max_length=100, pattern=MODEL_PATTERN)
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=500)


class TestAiRequest(BaseModel):
    """Without api_key, the saved key is used (same provider only)."""

    provider: AiProvider
    model: str = Field(max_length=100, pattern=MODEL_PATTERN)
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=500)


class AiTestOut(BaseModel):
    summary: str
    label: AiLabel


class PlatformAiOut(BaseModel):
    """Inbox Fairy AI, for platform admins. The key itself is never returned."""

    saved: bool  # set in the admin panel: it replaces AI_PLATFORM_* from the environment
    environment_key: bool  # the environment has a key, used while none is saved
    provider: AiProvider | None  # in use; None when neither has a key
    model: str | None
    updated_at: datetime | None  # when it was saved


class UpdatePlatformAiRequest(TestAiRequest):
    """Without api_key, the saved key is kept (same provider only)."""
