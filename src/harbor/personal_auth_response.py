from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictInt


class PersonalTool(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    type: Literal["function"] = "function"
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    description: str = ""
    parameters: dict[str, JsonValue]
    strict: bool = True


class ResponseContent(BaseModel):
    model_config = ConfigDict(frozen=True)
    type: str
    text: str | None = None
    refusal: str | None = None


class ResponseOutput(BaseModel):
    model_config = ConfigDict(frozen=True)
    type: str
    id: str | None = None
    role: str | None = None
    status: str | None = None
    content: list[ResponseContent] = Field(default_factory=list, repr=False)
    summary: list[JsonValue] = Field(default_factory=list, repr=False)
    name: str | None = None
    namespace: str | None = None
    call_id: str | None = None
    arguments: str | None = None
    encrypted_content: str | None = Field(default=None, repr=False)


class CompletedOutputItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    type: Literal["response.output_item.done"]
    output_index: StrictInt = Field(ge=0, lt=64)
    item: ResponseOutput


class TokenDetails(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    cached_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)


class PersonalUsage(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    input_tokens_details: TokenDetails | None = None
    output_tokens_details: TokenDetails | None = None


class PersonalResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    status: Literal["completed"]
    output: list[ResponseOutput]
    usage: PersonalUsage | None = None

    @property
    def output_text(self) -> str:
        return "".join(
            content.text or ""
            for item in self.output
            for content in item.content
            if content.type == "output_text"
        )


class ProviderError(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    code: str | None = Field(default=None, repr=False)
    type: str | None = Field(default=None, repr=False)
    param: JsonValue = Field(default=None, repr=False)


class ProviderFailure(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    error: ProviderError | None = Field(default=None, repr=False)
    code: str | None = Field(default=None, repr=False)


class StreamEvent(ProviderFailure):
    type: str
    response: JsonValue = Field(default=None, repr=False)
