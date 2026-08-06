from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Env-driven backend settings.

    In ECS, AWS_REGION is set automatically by Fargate; locally it comes from
    the developer's AWS CLI config/env. Credentials always come from the
    standard AWS credential chain (task role in ECS, ~/.aws or env locally) -
    never read or stored here.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    aws_region: str = Field(default="us-east-1", validation_alias="AWS_REGION")
    default_language_code: str = "en-US"
    log_level: str = "INFO"

    # How long to wait for the client's `start` control message before closing.
    start_message_timeout_seconds: float = 5.0
